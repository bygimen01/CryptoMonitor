import argparse
import datetime
import heapq
import json
import pathlib

import numpy as np

import pairResearch as execution
import coinAdaptiveResearch as selection
import directionalFuturesRules as rules

warmupStart=execution.warmupStart
endDate=execution.boundaries[-1]


def exitTrade(history,leg,entry,end,parameters,spread,delay):
    asset=leg['asset']
    direction=leg['direction']
    price=leg['entryPrice']
    timeout=min(end-1,entry+parameters['holdHours']*rules.barsPerHour+delay)
    close=history['close'][entry:timeout,asset]
    movement=direction*(close/price-1)
    triggered=np.flatnonzero((movement>=parameters['target'])|(movement<=-parameters['stop']))
    if len(triggered):
        first=int(triggered[0])
        exitIndex=min(end-1,entry+first+1+delay)
        reason='target' if movement[first]>=parameters['target'] else 'stop'
    else:
        exitIndex=timeout
        reason='periodEnd' if timeout==end-1 else 'timeout'
    worst=history['low' if direction>0 else 'high'][entry:exitIndex,asset]
    marks=execution.markLeg(history,leg,entry,exitIndex,spread)
    closePrices=history['close'][entry:exitIndex,asset]
    worstFill=execution.filledPrice(worst,direction,False,spread)
    closeFill=execution.filledPrice(closePrices,direction,False,spread)
    adverse=marks+leg['quantity']*(direction-rules.fee)*(worstFill-closeFill)
    breached=np.flatnonzero(adverse<=rules.maintenance*leg['quantity']*worst)
    if len(breached):
        first=int(breached[0])
        exitIndex=entry+first+1
        reason='marginStress'
        exitPrice=float(worst[first])
        marks=execution.markLeg(history,leg,entry,exitIndex,spread)
    else:
        exitPrice=history['opening'][exitIndex,asset]
    profit,funding,exitFee=execution.legValue(history,leg,entry,exitIndex,exitPrice,spread)
    return dict(exitIndex=exitIndex,reason=reason,profit=float(profit),funding=funding,exitFee=float(exitFee),marks=marks)


def makeEvents(signal,history,first,last,delay):
    directions=signal['direction']
    score=signal['score']
    hourIndexes,assetIndexes=np.nonzero(directions)
    events=[]
    for hour,asset in zip(hourIndexes,assetIndexes):
        boundary=(int(hour)+1)*rules.barsPerHour
        entry=boundary+delay
        if entry<first or entry>=last-1:
            continue
        if abs(history['opening'][entry,asset]/history['close'][boundary-1,asset]-1)>.006:
            continue
        events.append((entry,-float(score[hour,asset]),int(asset),int(directions[hour,asset])))
    return sorted(events)


def replay(history,signal,parameters,start,end,spread,delay,startingCapital=rules.capital):
    first=(execution.epoch(start)-history['origin'])//300
    last=(execution.epoch(end)-history['origin'])//300
    events=makeEvents(signal,history,first,last,delay)
    cash=startingCapital
    changes=np.zeros(last-first)
    marks=np.zeros(last-first)
    queue=[]
    active=set()
    cooldown={}
    trades=[]
    fees=0.
    funding=0.
    longTrades=0
    shortTrades=0
    marginStress=0
    reasons={}
    skipped=0

    def closePending(moment):
        nonlocal cash,fees,funding,longTrades,shortTrades,marginStress
        while queue and queue[0][0]<=moment:
            exitIndex,asset,direction,trade=heapq.heappop(queue)
            proceeds=rules.legBudget+trade['profit']
            cash+=proceeds
            changes[exitIndex-first]+=proceeds
            active.remove(asset)
            cooldown[asset]=exitIndex+rules.cooldownHours*rules.barsPerHour
            trades.append(trade['profit'])
            fees+=trade['exitFee']
            funding+=trade['funding']
            longTrades+=int(direction>0)
            shortTrades+=int(direction<0)
            reasons[trade['reason']]=reasons.get(trade['reason'],0)+1
            marginStress+=int(trade['reason']=='marginStress')

    for entry,score,asset,direction in events:
        closePending(entry)
        if asset in active or entry<cooldown.get(asset,0) or len(active)>=rules.maxPositions or cash<rules.legBudget:
            skipped+=1
            continue
        leg=execution.openLeg(history,asset,direction,entry,spread)
        cash-=rules.legBudget
        changes[entry-first]-=rules.legBudget
        active.add(asset)
        fees+=leg['entryFee']
        trade=exitTrade(history,leg,entry,last,parameters,spread,delay)
        exitIndex=trade['exitIndex']
        marks[entry-first:exitIndex-first]+=trade.pop('marks')
        heapq.heappush(queue,(exitIndex,asset,direction,trade))
    closePending(last-1)
    if queue or active:
        raise RuntimeError('Unsettled futures position')
    equity=startingCapital+np.cumsum(changes)+marks
    peak=np.maximum.accumulate(np.r_[startingCapital,equity])[1:]
    grossProfit=sum(profit for profit in trades if profit>0)
    grossLoss=-sum(profit for profit in trades if profit<0)
    count=len(trades)
    return dict(endingEquity=round(float(cash),6),netPnl=round(float(cash-startingCapital),6),
                returnPct=round(float((cash/startingCapital-1)*100),6),
                maxDrawdownPct=round(float(np.max(1-equity/peak)*100),6),trades=count,
                wins=sum(profit>0 for profit in trades),profitFactor=round(grossProfit/grossLoss,6) if grossLoss else None,
                grossProfit=round(grossProfit,6),grossLoss=round(grossLoss,6),feesPaid=round(float(fees),6),
                funding=round(float(funding),6),tradesPerDay=round(count/((last-first)/288),6),
                longTrades=longTrades,shortTrades=shortTrades,marginStress=marginStress,signalsSkipped=skipped,reasons=reasons)


def evaluate(history,signal,parameters,start,end,scenario):
    spread,delay=(rules.normalHalfSpread,0) if scenario=='normal' else (rules.stressHalfSpread,1)
    return replay(history,signal,parameters,start,end,spread,delay)


def trainingRank(history,signal,parameters):
    metrics=[evaluate(history,signal,parameters,start,end,scenario) for start,end,scenario in (
        ('2025-01-01','2025-07-01','normal'),('2025-07-01','2026-01-01','normal'),
        ('2025-07-01','2026-01-01','stress'))]
    rank=selection.resultRank(*metrics,120,15,1.3)
    if any(value['marginStress'] for value in metrics):
        rank['qualified']=False
    return dict(parameters=parameters,train=metrics[0],validation=metrics[1],validationStress=metrics[2],rank=rank)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',required=True,type=pathlib.Path)
    parser.add_argument('--carry',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    options=parser.parse_args()
    history=execution.loadHistory(options.history,options.carry,warmupStart,endDate)
    features=rules.features(history)
    rows=[]
    for parameters in rules.parameterGrid():
        signal=rules.signals(features,parameters)
        row=trainingRank(history,signal,parameters)
        rows.append(row)
        print(json.dumps(row),flush=True)
    ranked=sorted(rows,key=lambda row:(row['rank']['qualified'],row['rank']['active'],row['rank']['score']),reverse=True)
    selected=ranked[0]
    riskFirst=max(rows,key=lambda row:(row['rank']['qualified'],row['rank']['score']))
    for row in (selected,riskFirst):
        if 'full2026' in row:
            continue
        parameters=row['parameters']
        signal=rules.signals(features,parameters)
        row['retrospective2026']={scenario:evaluate(history,signal,parameters,'2026-01-01','2026-12-01',scenario)
                                  for scenario in ('normal','stress')}
        row['full2026']={scenario:evaluate(history,signal,parameters,'2026-01-01',endDate,scenario)
                         for scenario in ('normal','stress')}
    report=dict(schemaVersion=1,mode='researchOnly',strategy=rules.accountName,
                createdAt=datetime.datetime.now(datetime.timezone.utc).isoformat(),assets=rules.assets,
                initialCapital=rules.capital,positionBudget=rules.legBudget,maxPositions=rules.maxPositions,
                feePerSide=rules.fee,slippagePerSide=rules.slippage,normalHalfSpread=rules.normalHalfSpread,
                stressHalfSpread=rules.stressHalfSpread,stressDelayMinutes=5,noIntentionalLeverage=True,
                configurations=len(rows),qualifiedCount=sum(row['rank']['qualified'] for row in rows),
                selected=selected,riskFirst=riskFirst,rows=ranked,
                limitations='Selection uses 2025 only; 2026 reused retrospective data through 2026-12-26 UTC. One-hour closed-bar signals, five-minute close exit rules, modeled next-open fills, one-bar stress delay, actual historical mark funding. Notional is at most allocated collateral, liquidation proxy is conservative adverse-candle maintenance check, not an exchange liquidation engine. No real orders.')
    options.output.parent.mkdir(parents=True,exist_ok=True)
    options.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:value for key,value in report.items() if key!='rows'},indent=2),flush=True)


if __name__=='__main__':
    main()
