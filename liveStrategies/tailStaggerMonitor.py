import json
from types import SimpleNamespace

import pandas as pd

import monitor as live
import pulseMonitor as pulse
import pulseRules as originalRules

accountName='Tail Stagger 14 400-100'
branch='live-tail-stagger-data'
stateFile='tailStaggerState.json'
policyFile='tailStaggerPolicy.json'
balanceFolder='tailStaggerBalances'
parameters=dict(family='earliest',depth=14,anchorBudget=400.,shiftBudget=100.,maxPositions=3,signalCooldownBars=36,target=.02,stop=0.,holdBars=288)
settings=SimpleNamespace(**vars(originalRules))
settings.accountName=accountName
settings.positionBudget=400.
settings.maxPositions=3
settings.entryCap=.005
settings.maxSpread=None
settings.cooldownBars=0
settings.warmupBars=360
originalSnapshot=pulse.snapshot


def expectedPolicy():
    return dict(schemaVersion=1,mode='paper',account=accountName,status='exploratoryRiskFrequencyTradeoff',parameters=parameters,
                assets=originalRules.assets,startingCapital=1000.,positionBudget=400.,maxPositions=3,feesPerSide=.002,slippagePerSide=.0005)


def readPolicy(path):
    policy=json.loads(path.read_text())
    if any(policy.get(key)!=value for key,value in expectedPolicy().items()) or not policy.get('selectedAt'):
        raise ValueError('Frozen stagger policy differs')
    return policy


def signalScores(frame):
    grouped=pd.DataFrame(dict(time=frame.time,close=frame.close,high=frame.high.rolling(3).max(),low=frame.low.rolling(3).min(),volume=frame.volume.rolling(3).sum()))
    scores=pd.Series(float('nan'),index=frame.index)
    for phase in range(3):
        candles=grouped[(grouped.time//settings.barMs)%3==phase]
        if candles.empty:
            continue
        peak=candles.close.shift().rolling(48).max()
        turnover=candles.volume.rolling(96).sum()
        draw=1-candles.low/peak
        location=(candles.close-candles.low)/(candles.high-candles.low).clip(lower=1e-14)
        mask=(draw>=.14)&(location>=.65)&(candles.close>candles.low*1.01)&(candles.volume>turnover.shift()/96*3)
        liquid=(turnover>=2e6)&(candles.volume>0)
        scores.loc[candles.index]=draw.where(mask&~mask.shift(fill_value=False)&liquid)
    return scores


def processCandles(state,boundary,policyParameters,getFrame=None):
    import concurrent.futures
    getFrame=getFrame or pulse.candleFrame
    candidates=[]
    errors={}
    ledger=pulse.ledgerFor(state)
    lastSignals=state.setdefault('lastSignals',{})
    needed=[asset for asset in state['configuration']['assets'] if state['lastBoundaries'].get(asset)!=boundary]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        futures={executor.submit(getFrame,asset,boundary):asset for asset in needed}
        for future in concurrent.futures.as_completed(futures):
            asset=futures[future]
            try:
                frame=future.result()
                previousBoundary=state['lastBoundaries'].get(asset)
                position=ledger['positions'].get(asset)
                if position and position['pendingExit'] is None:
                    for candle in frame.itertuples(index=False):
                        elapsed=int(candle.time)-position['entryBoundary']
                        if candle.time<=max(position['entryBoundary'],previousBoundary or 0) or elapsed%(3*settings.barMs):
                            continue
                        reason='target' if candle.close>=position['referencePrice']*(1+parameters['target']) else 'timeout' if elapsed>=parameters['holdBars']*settings.barMs else None
                        if reason:
                            position['pendingExit']=dict(reason=reason,signalTime=int(candle.time),signalClose=float(candle.close))
                            break
                scores=signalScores(frame)
                lastSignal=lastSignals.get(asset,0)
                for index,score in scores.dropna().items():
                    timestamp=int(frame.time.loc[index])
                    if previousBoundary is not None and timestamp<=previousBoundary:
                        continue
                    if timestamp<lastSignal+parameters['signalCooldownBars']*settings.barMs:
                        continue
                    lastSignal=timestamp
                    if previousBoundary is not None and timestamp==boundary:
                        candidates.append((float(score),asset,timestamp,float(frame.close.loc[index])))
                lastSignals[asset]=lastSignal
                state['lastBoundaries'][asset]=boundary
            except Exception as error:
                errors[asset]=str(error)
    return candidates,errors


def allocation(timestamp):
    return parameters['anchorBudget'] if timestamp//settings.barMs%3==0 else parameters['shiftBudget']


def buyFill(book,budget):
    remaining=budget/((1+settings.fee)*(1+settings.slippage))
    rawCost=0.
    quantity=0.
    for price,available in live.levels(book,'asks'):
        cost=min(remaining,price*available)
        rawCost+=cost
        quantity+=cost/price
        remaining-=cost
        if remaining<=1e-8:
            break
    if remaining>1e-8 or quantity<=0:
        raise ValueError('Insufficient ask liquidity')
    effectiveCost=rawCost*(1+settings.slippage)
    return dict(quantity=quantity,referencePrice=rawCost/quantity,fillPrice=effectiveCost/quantity,fee=effectiveCost*settings.fee,
                slippageCost=effectiveCost-rawCost,cashSpent=budget)


def openPositions(state,candidates,getBook,exited):
    ledger=pulse.ledgerFor(state)
    for score,asset,timestamp,signalClose in sorted(candidates,key=lambda item:(-item[0],item[1])):
        budget=allocation(timestamp)
        if live.nowMs()-timestamp>settings.maxSignalAgeMs or asset in exited or asset in ledger['positions'] or len(ledger['positions'])>=parameters['maxPositions'] or ledger['cash']+1e-9<budget:
            continue
        details=dict(strategy=accountName,asset=asset,signalTime=live.utc(timestamp),signalClose=signalClose,score=score,allocation=budget)
        try:
            book,observedAt=getBook(asset)
            if observedAt-timestamp>settings.maxSignalAgeMs or live.nowMs()-observedAt>5000:
                raise ValueError('Stale entry book')
            fill=buyFill(book,budget)
            if fill['fillPrice']>signalClose*(1+settings.entryCap):
                raise ValueError('Entry price cap exceeded')
            ledger['cash']-=fill['cashSpent']
            ledger['feesPaid']+=fill['fee']
            ledger['positions'][asset]=dict(**fill,entryAt=live.utc(observedAt),entryBoundary=timestamp,pendingExit=None)
            live.event(state,'BUY',observedAt,**details,cash=ledger['cash'],bookUpdateId=book['lastUpdateId'],**fill)
        except Exception as error:
            live.event(state,'SKIP',live.nowMs(),**details,reason=str(error))


def snapshot(state,timestamp,quotes,errors,marketError=None):
    value=originalSnapshot(state,timestamp,quotes,errors,marketError)
    for position in value['balances'][accountName]['positions'].values():
        position['stopClose']=None
    return value


def configure():
    pulse.rules=settings
    pulse.stateFile=stateFile
    pulse.policyFile=policyFile
    pulse.balanceFolder=balanceFolder
    pulse.branch=branch
    pulse.readPolicy=readPolicy
    pulse.processCandles=processCandles
    pulse.openPositions=openPositions
    pulse.snapshot=snapshot


if __name__=='__main__':
    configure()
    pulse.main()
