import argparse
import base64
import gzip
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

assetNames='AAVE ADA APT ARB ATOM AVAX BCH BNB BTC DOGE DOT ETC ETH FIL HBAR INJ LINK LTC NEAR OP PEPE SOL SUI TRX UNI WIF XRP'.split()
carryAssets=['BTC','ETH','SOL','BNB','XRP','DOGE']
capital=1000.
size=300.
spotFee=.002
futureFee=.0005
normalSlip=.0005
stressSlip=.0015
barMs=14400000
startTime=pd.Timestamp('2024-12-01',tz='UTC')
endTime=pd.Timestamp('2026-12-27',tz='UTC')
firstTest=pd.Timestamp('2025-07-01',tz='UTC')


def utc(value):
    return pd.Timestamp(value,unit='ms',tz='UTC').isoformat()


def loadSpot(directory,fromCache=False):
    expected=pd.date_range(startTime,endTime,freq='4h',inclusive='left')
    frames={}
    for asset in assetNames:
        if fromCache:
            folder=directory/'spot'/'5m'/asset
            files=[]
            for month in pd.date_range(startTime,endTime,freq='MS'):
                key=month.strftime('%Y-%m')
                full=folder/(key+'.npz')
                files.extend([full] if full.exists() else sorted(folder.glob(key+'-??.npz')))
            batches=[]
            for path in files:
                with np.load(path,allow_pickle=False) as archive:
                    batches.append(archive['rows'])
            if not batches:
                raise ValueError(f'No cached candles for {asset}')
            frame=pd.DataFrame(np.concatenate(batches),columns=['time','open','high','low','close','volume'])
            frame.index=pd.to_datetime(frame.pop('time'),unit='s',utc=True)
            frame=frame[(frame.index>=startTime)&(frame.index<endTime)]
            if not frame.index.equals(pd.date_range(startTime,endTime,freq='5min',inclusive='left')):
                raise ValueError(f'Incomplete 5m history for {asset}')
            frame=frame.resample('4h').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'})
        else:
            frame=pd.DataFrame(json.loads((directory/(asset+'.json')).read_text()),columns=['time','open','high','low','close','volume'])
            frame.index=pd.to_datetime(frame.pop('time'),unit='s',utc=True)
        if not frame.index.equals(expected) or not np.isfinite(frame.to_numpy()).all():
            raise ValueError(f'Invalid historical calendar for {asset}')
        if (frame[['open','high','low','close']]<=0).any().any() or (frame['volume']<0).any():
            raise ValueError(f'Invalid prices or turnover for {asset}')
        if (frame['high']<frame[['open','close']].max(axis=1)).any() or (frame['low']>frame[['open','close']].min(axis=1)).any():
            raise ValueError(f'Invalid OHLC for {asset}')
        frames[asset]=frame
    return {field:pd.DataFrame({asset:frames[asset][field] for asset in assetNames},index=expected) for field in ['open','high','low','close','volume']}


def loadCarry(directory,index):
    columns={name:[] for name in ['futureOpen','futureClose','markHigh','markClose']}
    timestamps=index.asi8//1000000
    events={}
    fundingAt={}
    fundingMean={}
    fundingSum={}
    for asset in carryAssets:
        raw=directory/(asset+'.json')
        compressed=directory/(asset+'.json.gz.b64')
        data=json.loads(raw.read_text()) if raw.exists() else json.loads(gzip.decompress(base64.b64decode(compressed.read_bytes())))
        for field in ['futures','mark']:
            frame=pd.DataFrame(data[field],columns=['time','open','high','low','close'])
            if not pd.to_datetime(frame['time'],unit='s',utc=True).equals(pd.Series(index)):
                raise ValueError(f'Invalid {field} calendar for {asset}')
            if not np.isfinite(frame.to_numpy()).all() or (frame[['open','high','low','close']]<=0).any().any():
                raise ValueError(f'Invalid {field} prices for {asset}')
            if field=='futures':
                columns['futureOpen'].append(frame['open'].to_numpy())
                columns['futureClose'].append(frame['close'].to_numpy())
            else:
                columns['markHigh'].append(frame['high'].to_numpy())
                columns['markClose'].append(frame['close'].to_numpy())
        funding=np.asarray(data['funding'],dtype=float)
        if not len(funding) or not np.isfinite(funding).all() or (np.diff(funding[:,0])<=0).any() or (funding[:,2]<=0).any():
            raise ValueError(f'Invalid funding events for {asset}')
        if funding[0,0]-timestamps[0]>43200000 or timestamps[-1]+barMs-funding[-1,0]>43200000 or (np.diff(funding[:,0])>43200000).any():
            raise ValueError(f'Incomplete funding for {asset}')
        events[asset]=funding
        knownCount=np.searchsorted(funding[:,0],timestamps,side='left')
        fundingAt[asset]=np.where(knownCount>0,funding[np.maximum(knownCount-1,0),1],np.nan)
        for days in (3,7):
            earlierCount=np.searchsorted(funding[:,0],timestamps-days*86400000,side='left')
            sums=np.r_[0.,np.cumsum(funding[:,1])]
            total=sums[knownCount]-sums[earlierCount]
            count=knownCount-earlierCount
            fundingSum[(asset,days)]=np.where(count>=days*2,total,np.nan)
            fundingMean[(asset,days)]=np.divide(total,count,out=np.full(len(index),np.nan),where=count>=days*2)
    result={name:np.column_stack(values) for name,values in columns.items()}
    result.update(events=events,fundingAt=fundingAt,fundingMean=fundingMean,fundingSum=fundingSum)
    return result


@dataclass(frozen=True)
class SpotRule:
    label:str
    mask:np.ndarray
    score:np.ndarray
    mode:np.ndarray
    target:float
    stop:float
    hold:int


def features(spot):
    closes=spot['close']
    lows=spot['low']
    highs=spot['high']
    volume=spot['volume']
    returns=closes.pct_change()
    median=returns.median(axis=1)
    excess=returns.sub(median,axis=0)
    recovery=(closes-lows)/(highs-lows).clip(lower=1e-14)
    rebound=closes/lows-1
    burst=volume/volume.rolling(30).mean().shift()
    liquid=volume.rolling(6).sum()>=2e6
    lowDrop=1-lows/closes.shift()
    previousHigh=highs.rolling(12).max().shift()
    breakout=closes/previousHigh-1
    ema20=closes.ewm(span=20,adjust=False,min_periods=20).mean()
    ema50=closes.ewm(span=50,adjust=False,min_periods=50).mean()
    btcClose=closes['BTC']
    btcAverage=btcClose.ewm(span=60,adjust=False,min_periods=60).mean()
    btcTrend=(btcClose>btcAverage)&(btcAverage>btcAverage.shift(6))
    breadth=(closes/closes.shift(6)>1).mean(axis=1)
    bull=btcTrend&(breadth>=.50)
    panic=(median<=-.015)&(breadth<=.35)
    sideways=(abs(btcClose/btcAverage-1)<=.025)&~bull&~panic
    bullMode=np.broadcast_to(bull.to_numpy()[:,None],closes.shape)
    panicMode=np.broadcast_to(panic.to_numpy()[:,None],closes.shape)
    rangeMode=np.broadcast_to(sideways.to_numpy()[:,None],closes.shape)
    momentum=(breakout>0)&(burst>1.3)&(closes>ema50)&liquid
    pullback=(closes>ema20)&(closes.shift()<=ema20.shift())&(closes>ema50)&(ema50>ema50.shift(6))&liquid
    rangeZ=(closes-closes.rolling(20).mean().shift())/closes.rolling(20).std().shift()
    rangeBounce=(rangeZ<=-1.6)&(rebound>=.008)&(recovery>=.6)&(returns<0)&liquid
    return dict(returns=returns,median=median,excess=excess,recovery=recovery,rebound=rebound,burst=burst,liquid=liquid,
                lowDrop=lowDrop,breakout=breakout,momentum=momentum,pullback=pullback,rangeZ=rangeZ,rangeBounce=rangeBounce,
                bullMode=bullMode,panicMode=panicMode,rangeMode=rangeMode,ema20=ema20,ema50=ema50)


def buildSpotRules(spot):
    values=features(spot)
    rules={'anomaly':[],'adaptive':[]}
    def rawMask(kind,threshold):
        bounce=(values['rebound']>=.01)&(values['recovery']>=.55)&(values['burst']>=1.5)&values['liquid']
        if kind=='relative':
            return (bounce&(values['returns']<=-.02)&(values['excess']<=-threshold)).to_numpy(),(-values['excess']).to_numpy()
        if kind=='panic':
            broad=(values['median']<=-.015).to_numpy()[:,None]
            return (bounce&(values['lowDrop']>=threshold)).to_numpy()&broad,values['lowDrop'].to_numpy()
        if kind=='volumeShock':
            return (bounce&(values['lowDrop']>=threshold)&(values['burst']>=2.5)).to_numpy(),values['lowDrop'].to_numpy()
        raise ValueError(kind)
    for kind,thresholds in [('relative',(.025,.04)),('panic',(.05,.075)),('volumeShock',(.06,.09))]:
        for threshold in thresholds:
            mask,score=rawMask(kind,threshold)
            for target,stop,hold in ((.025,.045,3),(.04,.06,6)):
                label=f'{kind}-{threshold}-{target}-{stop}-{hold}'
                rules['anomaly'].append(SpotRule(label,mask,score,np.where(mask,1,0),target,stop,hold))
    for trendKind in ['momentum','pullback']:
        trendMask=values[trendKind].to_numpy()&values['bullMode']
        trendScore=(values['breakout'] if trendKind=='momentum' else values['ema20']/values['ema50']-1).to_numpy()
        for panicThreshold in (.05,.075):
            panicMask,panicScore=rawMask('panic',panicThreshold)
            panicMask&=values['panicMode']
            for useRange in (False,True):
                rangeMask=values['rangeBounce'].to_numpy()&values['rangeMode'] if useRange else np.zeros_like(trendMask)
                mode=np.where(trendMask,2,np.where(panicMask,1,np.where(rangeMask,3,0)))
                score=np.where(trendMask,trendScore,np.where(panicMask,panicScore,-values['rangeZ'].to_numpy()/100))
                label=f'{trendKind}-panic{panicThreshold}-range{useRange}'
                rules['adaptive'].append(SpotRule(label,mode>0,score,mode,.04,.05,12))
    return rules


def ruleExit(rule,mode):
    if mode==1:
        return rule.target,rule.stop,rule.hold
    if mode==2:
        return .06,.04,12
    return .025,.035,3


def blankAccount():
    return dict(cash=capital,positions={},trades=[],equity=[],signals=0,fees=0.,policy=[])


def spotEpisode(spot,rulesByBar,left,right,slip,finish=True,account=None):
    account=blankAccount() if account is None else account
    opens=spot['open'].to_numpy()
    closes=spot['close'].to_numpy()
    index=spot['close'].index
    positions=account['positions']
    def sell(coin,price,when,reason):
        position=positions.pop(coin)
        gross=position['qty']*price*(1-slip)
        fee=gross*spotFee
        proceeds=gross-fee
        account['cash']+=proceeds
        account['fees']+=fee
        account['trades'].append(dict(asset=assetNames[coin],strategy=position['label'],regime=position['mode'],
                                      signalTime=position['signalTime'],entryTime=index[position['entry']].isoformat(),
                                      exitTime=when.isoformat(),entryReference=position['price'],exitReference=float(price),
                                      entryFee=position['fee'],exitFee=fee,pnl=proceeds-size,reason=reason))
    for current in range(left,right):
        signal=current-1
        exited=set()
        for coin,position in list(positions.items()):
            movement=closes[signal,coin]/position['price']-1
            hold=current-position['entry']
            reason='target' if movement>=position['target'] else 'stop' if movement<=-position['stop'] else 'timeout' if hold>=position['hold'] else None
            if reason:
                sell(coin,opens[current,coin],index[current],reason)
                exited.add(coin)
        rule=rulesByBar(current)
        if rule is not None:
            candidates=np.flatnonzero(rule.mask[signal])
            account['signals']+=len(candidates)
            order=sorted(candidates,key=lambda coin:(-rule.score[signal,coin],assetNames[coin]))
            for coin in order:
                if len(positions)>=3 or account['cash']<size:
                    break
                if coin in positions or coin in exited:
                    continue
                price=float(opens[current,coin])
                notional=size/(1+spotFee)
                fee=notional*spotFee
                target,stop,hold=ruleExit(rule,int(rule.mode[signal,coin]))
                positions[coin]=dict(label=rule.label,mode=int(rule.mode[signal,coin]),entry=current,price=price,
                                     qty=notional/(price*(1+slip)),fee=fee,target=target,stop=stop,hold=hold,
                                     signalTime=index[current].isoformat())
                account['cash']-=size
                account['fees']+=fee
        equity=account['cash']+sum(position['qty']*closes[current,coin]*(1-slip)*(1-spotFee) for coin,position in positions.items())
        account['equity'].append((index[current]+pd.Timedelta(hours=4),float(equity),account['cash'],len(positions)))
    if finish:
        for coin in list(positions):
            sell(coin,closes[right-1,coin],index[right-1]+pd.Timedelta(hours=4),'sampleEnd')
        account['equity'][-1]=(account['equity'][-1][0],account['cash'],account['cash'],0)
    return account


@dataclass(frozen=True)
class CarryRule:
    label:str
    days:int
    threshold:float
    maxDays:int
    minimumBasis:float


def carryRules():
    return [CarryRule(f'carry-{days}d-{threshold}-{maxDays}d-{basis}',days,threshold,maxDays,basis)
            for days in (3,7) for threshold in (.00005,.0001,.0002) for maxDays,basis in ((14,-.001),(30,-.003))]


def carryEpisode(spot,carry,rulesByBar,left,right,slip,finish=True,account=None):
    if account is None:
        account=blankAccount()
        account.update(funding=0.,marginStress=0)
    index=spot['close'].index
    timestamps=index.asi8//1000000
    spotOpen=spot['open'][carryAssets].to_numpy()
    spotClose=spot['close'][carryAssets].to_numpy()
    futOpen=carry['futureOpen']
    futClose=carry['futureClose']
    markHigh=carry['markHigh']
    markClose=carry['markClose']
    positions=account['positions']
    def addFunding(position,asset,barStart,barEnd,exact=False):
        funding=carry['events'][asset]
        low=np.searchsorted(funding[:,0],barStart,side='left' if exact else 'right')
        high=np.searchsorted(funding[:,0],barEnd,side='right' if exact else 'left')
        for timestamp,rate,mark in funding[low:high]:
            if timestamp<position['entryMs']:
                continue
            payment=position['qty']*mark*rate
            if timestamp-position['entryMs']<60000 and payment>0:
                continue
            position['funding']+=payment
            account['funding']+=payment
    def exitPair(coin,spotPrice,futurePrice,when,reason):
        position=positions.pop(coin)
        qty=position['qty']
        spotProceeds=qty*spotPrice*(1-slip)
        spotExitFee=spotProceeds*spotFee
        futureCover=qty*futurePrice*(1+slip)
        futureExitFee=futureCover*futureFee
        margin=position['margin']+position['funding']+qty*position['futureEntry']-futureCover-futureExitFee
        proceeds=spotProceeds-spotExitFee+margin
        account['cash']+=proceeds
        account['fees']+=spotExitFee+futureExitFee
        account['trades'].append(dict(asset=carryAssets[coin],strategy=position['rule'].label,signalTime=position['signalTime'],
                                      entryTime=index[position['entry']].isoformat(),exitTime=when.isoformat(),
                                      entrySpot=position['spotEntry'],exitSpot=float(spotPrice),
                                      entryFuture=position['futureEntry'],exitFuture=float(futurePrice),
                                      funding=position['funding'],entryFees=position['fees'],exitFees=spotExitFee+futureExitFee,
                                      pnl=proceeds-size,reason=reason))
    for current in range(left,right):
        boundary=timestamps[current]
        exited=set()
        for coin,position in list(positions.items()):
            asset=carryAssets[coin]
            addFunding(position,asset,boundary,boundary,True)
            average=carry['fundingMean'][(asset,position['rule'].days)][current]
            expired=current-position['entry']>=position['rule'].maxDays*6
            meanExit=np.isfinite(average) and average<=0
            if position['marginStress'] or expired or meanExit:
                futurePrice=max(futOpen[current,coin],position['adverseMark']) if position['marginStress'] else futOpen[current,coin]
                exitPair(coin,spotOpen[current,coin],futurePrice,index[current],
                         'marginStress' if position['marginStress'] else 'timeout' if expired else 'fundingReversal')
                exited.add(coin)
        rule=rulesByBar(current)
        if rule is not None:
            candidates=[]
            for coin,asset in enumerate(carryAssets):
                average=carry['fundingMean'][(asset,rule.days)][current]
                last=carry['fundingAt'][asset][current]
                basis=futClose[current-1,coin]/spotClose[current-1,coin]-1
                if coin not in positions and coin not in exited and np.isfinite(average) and average>=rule.threshold and last>0 and basis>=rule.minimumBasis:
                    candidates.append((average,coin))
            account['signals']+=len(candidates)
            for average,coin in sorted(candidates,key=lambda item:(-item[0],carryAssets[item[1]])):
                if len(positions)>=3 or account['cash']<size:
                    break
                spotNotional=120/(1+spotFee)
                qty=spotNotional/(spotOpen[current,coin]*(1+slip))
                shortEntry=futOpen[current,coin]*(1-slip)
                openFee=qty*shortEntry*futureFee
                fees=spotNotional*spotFee+openFee
                positions[coin]=dict(qty=qty,entry=current,entryMs=boundary,spotEntry=float(spotOpen[current,coin]),futureEntry=float(shortEntry),
                                     margin=180-openFee,funding=0.,rule=rule,fees=fees,marginStress=False,adverseMark=0.,
                                     signalTime=index[current].isoformat())
                account['cash']-=size
                account['fees']+=fees
        for coin,position in positions.items():
            fundingBefore=position['funding']
            addFunding(position,carryAssets[coin],boundary,boundary+barMs)
            adverse=markHigh[current,coin]
            marginAtHigh=position['margin']+min(fundingBefore,position['funding'])+position['qty']*(position['futureEntry']-adverse)
            if marginAtHigh<=.005*position['qty']*adverse and not position['marginStress']:
                position['marginStress']=True
                position['adverseMark']=float(adverse)
                account['marginStress']+=1
        equity=account['cash']
        for coin,position in positions.items():
            qty=position['qty']
            cover=max(markClose[current,coin],position['adverseMark']) if position['marginStress'] else markClose[current,coin]
            equity+=qty*spotClose[current,coin]*(1-slip)*(1-spotFee)+position['margin']+position['funding']+qty*(position['futureEntry']-cover*(1+slip)*(1+futureFee))
        account['equity'].append((index[current]+pd.Timedelta(hours=4),float(equity),account['cash'],len(positions)))
    if finish:
        for coin in list(positions):
            position=positions[coin]
            futurePrice=max(futClose[right-1,coin],position['adverseMark']) if position['marginStress'] else futClose[right-1,coin]
            exitPair(coin,spotClose[right-1,coin],futurePrice,index[right-1]+pd.Timedelta(hours=4),'sampleEnd')
        account['equity'][-1]=(account['equity'][-1][0],account['cash'],account['cash'],0)
    return account


def metrics(account):
    equity=np.asarray([capital,*[row[1] for row in account['equity']]],dtype=float)
    peak=np.maximum.accumulate(equity)
    trades=account['trades']
    net=float(equity[-1]-capital)
    if not account['positions'] and abs(net-sum(trade['pnl'] for trade in trades))>1e-6:
        raise ArithmeticError('Ledger reconciliation failed')
    return dict(net=round(net,4),returnPct=round(net/capital*100,4),
                maxDrawdownPct=round(float((1-equity/peak).max()*100),4),
                trades=len(trades),winningTrades=sum(trade['pnl']>0 for trade in trades),fees=round(account['fees'],4),
                funding=round(account.get('funding',0.),4),marginStress=account.get('marginStress',0),
                signals=account['signals'],activeBars=sum(row[3]>0 for row in account['equity']),
                bestTrade=round(max((trade['pnl'] for trade in trades),default=0.),4),
                worstTrade=round(min((trade['pnl'] for trade in trades),default=0.),4))


def train(runner,rules,left,middle,right,minTrades):
    diagnostics=[]
    for rule in rules:
        halves=[]
        for begin,end in ((left,middle),(middle,right)):
            account=runner(lambda current:rule,begin,end,stressSlip)
            halves.append(metrics(account))
        eligible=all(half['net']>0 and half['trades']>=minTrades and half['maxDrawdownPct']<=20 and half['marginStress']==0 for half in halves)
        score=min(half['net'] for half in halves)
        diagnostics.append(dict(candidate=rule.label,eligible=eligible,score=round(score,4),
                                firstNet=halves[0]['net'],secondNet=halves[1]['net'],
                                firstTrades=halves[0]['trades'],secondTrades=halves[1]['trades'],
                                firstDrawdown=halves[0]['maxDrawdownPct'],secondDrawdown=halves[1]['maxDrawdownPct']))
    passing=sorted((row for row in diagnostics if row['eligible']),key=lambda row:(-row['score'],row['candidate']))
    chosen=next((rule for rule in rules if passing and rule.label==passing[0]['candidate']),None)
    return chosen,diagnostics


def selectionSchedule(index,runner,rules,direction):
    boundaries=list(pd.date_range(firstTest,endTime,freq='QS'))+[endTime]
    plans=[]
    diagnostics=[]
    for begin,end in zip(boundaries,boundaries[1:]):
        left=index.get_loc(begin-pd.Timedelta(days=180))
        middle=index.get_loc(begin-pd.Timedelta(days=90))
        right=index.get_loc(begin)
        chosen,rows=train(runner,rules,left,middle,right,3 if direction=='carry' else 5)
        plans.append((right,index.searchsorted(end),chosen))
        diagnostics.extend(dict(direction=direction,trainingStart=index[left].isoformat(),trainingEnd=begin.isoformat(),
                                testEnd=end.isoformat(),selected=chosen.label if chosen is not None else 'CASH',**row) for row in rows)
    return plans,diagnostics


def runForward(index,runner,plans,slip):
    account=None
    quarters=[]
    for number,(left,right,rule) in enumerate(plans):
        previousEquity=capital if account is None else account['equity'][-1][1]
        previousTrades=0 if account is None else len(account['trades'])
        previousFees=0. if account is None else account['fees']
        previousFunding=0. if account is None else account.get('funding',0.)
        account=runner(lambda current:rule,left,right,slip,finish=number==len(plans)-1,account=account)
        newEquity=account['equity'][-1][1]
        quarters.append(dict(start=index[left].isoformat(),end=(index[right-1]+pd.Timedelta(hours=4)).isoformat(),
                             candidate=rule.label if rule else 'CASH',startEquity=round(previousEquity,4),endEquity=round(newEquity,4),
                             net=round(newEquity-previousEquity,4),returnPct=round((newEquity/previousEquity-1)*100,4),
                             closedTrades=len(account['trades'])-previousTrades,fees=round(account['fees']-previousFees,4),
                             funding=round(account.get('funding',0.)-previousFunding,4)))
    return account,quarters


def auditSignals(spot,carry,rules):
    cut=spot['close'].index.get_loc(pd.Timestamp('2026-01-01',tz='UTC'))
    prefix={key:frame.iloc[:cut].copy() for key,frame in spot.items()}
    truncated=buildSpotRules(prefix)
    for direction,group in rules.items():
        for original,shortened in zip(group,truncated[direction],strict=True):
            if original.label!=shortened.label or not np.array_equal(original.mask[:cut],shortened.mask) or not np.allclose(original.score[:cut],shortened.score,equal_nan=True) or not np.array_equal(original.mode[:cut],shortened.mode):
                raise AssertionError(f'Prefix mismatch for {original.label}')
    adversarial={key:frame.copy() for key,frame in spot.items()}
    for key in adversarial:
        adversarial[key].iloc[cut:]*=7
    changed=buildSpotRules(adversarial)
    for direction,group in rules.items():
        for original,perturbed in zip(group,changed[direction],strict=True):
            if not np.array_equal(original.mask[:cut],perturbed.mask[:cut]) or not np.allclose(original.score[:cut],perturbed.score[:cut],equal_nan=True):
                raise AssertionError(f'Future perturbation mismatch for {original.label}')
    index=spot['close'].index
    left=index.get_loc(firstTest)
    for direction in rules:
        rule=rules[direction][0]
        shortRule=truncated[direction][0]
        whole=spotEpisode(spot,lambda current:rule,left,cut,normalSlip,False)
        partial=spotEpisode(prefix,lambda current:shortRule,left,cut,normalSlip,False)
        if whole['trades']!=partial['trades'] or whole['equity']!=partial['equity']:
            raise AssertionError(f'Prefix replay mismatch for {direction}')
    timestamps=index.asi8//1000000
    for asset in carryAssets:
        events=carry['events'][asset]
        for current in range(50,cut,37):
            boundary=timestamps[current]
            past=events[events[:,0]<boundary]
            if not len(past):
                continue
            if carry['fundingAt'][asset][current]!=past[-1,1]:
                raise AssertionError('Future funding used')
            for days in (3,7):
                window=past[past[:,0]>=boundary-days*86400000]
                if len(window)>=days*2 and not np.isclose(carry['fundingMean'][(asset,days)][current],window[:,1].mean(),atol=1e-12):
                    raise AssertionError('Funding window mismatch')
    rule=carryRules()[0]
    restricted={key: value[:cut] if isinstance(value,np.ndarray) else value for key,value in carry.items()}
    restricted['events']={asset:events[events[:,0]<timestamps[cut]] for asset,events in carry['events'].items()}
    for field in ('fundingAt','fundingMean','fundingSum'):
        restricted[field]={key:value[:cut] for key,value in carry[field].items()}
    whole=carryEpisode(spot,carry,lambda current:rule,left,cut,normalSlip,False)
    partial=carryEpisode(prefix,restricted,lambda current:rule,left,cut,normalSlip,False)
    if whole['trades']!=partial['trades'] or whole['equity']!=partial['equity']:
        raise AssertionError('Future funding replay mismatch')
    print('PASS: all signal masks/scores are prefix invariant; future perturbation and spot/funding replay prefix checks passed.',flush=True)


def writeCsv(output,name,rows):
    pd.DataFrame(rows).to_csv(output/name,index=False)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--spot',type=Path,required=True)
    parser.add_argument('--carry',type=Path,required=True)
    parser.add_argument('--fromCache',action='store_true')
    parser.add_argument('--output',type=Path,default=Path(__file__).parent/'results')
    arguments=parser.parse_args()
    spot=loadSpot(arguments.spot,arguments.fromCache)
    index=spot['close'].index
    carry=loadCarry(arguments.carry,index)
    spotRules=buildSpotRules(spot)
    auditSignals(spot,carry,spotRules)
    arguments.output.mkdir(exist_ok=True,parents=True)
    summary=[]
    allQuarters=[]
    diagnostics=[]
    allTrades=[]
    allEquity=[]
    staticResults=[]
    for direction,rules in [*spotRules.items(),('carry',carryRules())]:
        if direction=='carry':
            def runner(policy,left,right,slip,finish=True,account=None):
                return carryEpisode(spot,carry,policy,left,right,slip,finish,account)
        else:
            def runner(policy,left,right,slip,finish=True,account=None):
                return spotEpisode(spot,policy,left,right,slip,finish,account)
        plans,rows=selectionSchedule(index,runner,rules,direction)
        diagnostics.extend(rows)
        print(direction,'selected:',[(index[left].date().isoformat(),rule.label if rule else 'CASH') for left,right,rule in plans],flush=True)
        for slip in (normalSlip,stressSlip):
            account,quarters=runForward(index,runner,plans,slip)
            result=dict(direction=direction,method='walkForward',slippage=slip,**metrics(account))
            summary.append(result)
            allQuarters.extend(dict(direction=direction,slippage=slip,**row) for row in quarters)
            allTrades.extend(dict(direction=direction,slippage=slip,**row) for row in account['trades'])
            allEquity.extend(dict(direction=direction,slippage=slip,time=time.isoformat(),equity=round(equity,8),cash=round(cash,8),positions=positions) for time,equity,cash,positions in account['equity'])
            print(result,flush=True)
        for rule in rules:
            for slip in (normalSlip,stressSlip):
                static=runner(lambda current:rule,index.get_loc(firstTest),len(index),slip)
                staticResults.append(dict(direction=direction,method='fixedDiagnosticNotSelected',candidate=rule.label,slippage=slip,**metrics(static)))
    writeCsv(arguments.output,'summary.csv',summary)
    writeCsv(arguments.output,'quarters.csv',allQuarters)
    writeCsv(arguments.output,'selection.csv',diagnostics)
    writeCsv(arguments.output,'trades.csv',allTrades)
    writeCsv(arguments.output,'equity.csv',allEquity)
    writeCsv(arguments.output,'fixedDiagnostics.csv',staticResults)
    print(pd.DataFrame(summary).to_string(index=False),flush=True)


if __name__=='__main__':
    main()
