import argparse
import datetime
import heapq
import json
import pathlib

import numpy as np

import pairResearch as execution
import coinAdaptiveResearch as selection
import directionalLimitRules as rules

warmupStart=execution.warmupStart
endDate=execution.boundaries[-1]


def makeEvents(signal,history,first,last,parameters,delay):
    hours,assets=np.nonzero(signal['direction'])
    events=[]
    for hour,asset in zip(hours,assets):
        boundary=(int(hour)+1)*rules.barsPerHour
        entry=boundary+delay
        if entry<first or entry>=last-2:
            continue
        direction=int(signal['direction'][hour,asset])
        price=history['close'][boundary-1,asset]*(1-direction*parameters['entryOffset'])
        events.append((entry,-float(signal['score'][hour,asset]),int(asset),direction,float(price)))
    return sorted(events)


def findFill(history,asset,direction,submission,expiration,limit,penetration):
    if direction>0:
        hits=np.flatnonzero(history['low'][submission:expiration,asset]<=limit*(1-penetration))
    else:
        hits=np.flatnonzero(history['high'][submission:expiration,asset]>=limit*(1+penetration))
    return submission+int(hits[0]) if len(hits) else None


def fillLeg(asset,direction,price):
    notional=rules.legBudget/(1+rules.fee)
    return dict(asset=asset,direction=direction,quantity=notional/price,entryPrice=price,entryFee=notional*rules.fee)


def conservativeFunding(history,leg,entry,exitIndex):
    events=history['events'][leg['asset']]
    entryTime=history['time'][entry]
    exitTime=history['time'][exitIndex]
    first=np.searchsorted(events[:,0],entryTime,side='left')
    last=np.searchsorted(events[:,0],exitTime,side='right')
    selected=events[first:last]
    payments=-leg['direction']*leg['quantity']*selected[:,1]*selected[:,2]
    uncertain=(selected[:,0]<entryTime+300000)|(selected[:,0]>=exitTime)
    payments=np.where(uncertain&(payments>0),0.,payments)
    changes=np.zeros(exitIndex-entry)
    indexes=np.searchsorted(history['time'][entry+1:exitIndex+1],selected[:,0],side='left')
    np.add.at(changes,indexes,payments)
    return np.cumsum(changes)


def markLeg(history,leg,entry,exitIndex,spread):
    prices=history['close'][entry:exitIndex,leg['asset']]
    fills=execution.filledPrice(prices,leg['direction'],False,spread)
    funding=conservativeFunding(history,leg,entry,exitIndex)
    return rules.legBudget+leg['direction']*leg['quantity']*(fills-leg['entryPrice'])+funding-leg['entryFee']-leg['quantity']*fills*rules.fee


def exitTrade(history,leg,entry,end,parameters,penetration,spread,delay):
    asset=leg['asset']
    direction=leg['direction']
    price=leg['entryPrice']
    first=entry+1
    deadline=min(end-1,first+parameters['holdHours']*rules.barsPerHour)
    targetPrice=price*(1+direction*parameters['target'])
    firstMovement=direction*(history['close'][entry,asset]/price-1)
    passive=False
    if firstMovement<=-parameters['stop']:
        exitIndex=min(end-1,first+delay)
        reason='stop'
    else:
        close=history['close'][first:deadline,asset]
        favorable=direction*(close/price-1)
        if direction>0:
            hits=np.flatnonzero(history['high'][first:deadline,asset]>=targetPrice*(1+penetration))
        else:
            hits=np.flatnonzero(history['low'][first:deadline,asset]<=targetPrice*(1-penetration))
        floor=np.full(len(close),-parameters['stop'])
        if parameters['protect'] and len(close)>1:
            previousPeak=np.maximum.accumulate(np.r_[firstMovement,favorable[:-1]])
            floor=np.where(previousPeak>=parameters['protect'],.003,-parameters['stop'])
        stopped=np.flatnonzero(favorable<=floor)
        targetBar=first+int(hits[0]) if len(hits) else deadline
        stopBar=first+int(stopped[0]) if len(stopped) else deadline
        if targetBar<stopBar:
            exitIndex=targetBar+1
            reason='target'
            passive=True
        elif stopBar<deadline:
            exitIndex=min(end-1,stopBar+1+delay)
            reason='protectedStop' if floor[stopBar-first]>-parameters['stop'] else 'stop'
        else:
            exitIndex=min(end-1,deadline+delay)
            reason='periodEnd' if deadline==end-1 else 'timeout'
    worst=history['low' if direction>0 else 'high'][entry:exitIndex,asset]
    marks=markLeg(history,leg,entry,exitIndex,spread)
    closeValues=history['close'][entry:exitIndex,asset]
    worstFill=execution.filledPrice(worst,direction,False,spread)
    closeFill=execution.filledPrice(closeValues,direction,False,spread)
    adverse=marks+leg['quantity']*(direction-rules.fee)*(worstFill-closeFill)
    breached=np.flatnonzero(adverse<=rules.maintenance*leg['quantity']*worst)
    if len(breached):
        firstBreach=int(breached[0])
        exitIndex=entry+firstBreach+1
        reason='marginStress'
        passive=False
        marketPrice=float(worst[firstBreach])
        marks=markLeg(history,leg,entry,exitIndex,spread)
    else:
        marketPrice=history['opening'][exitIndex,asset]
    funding=conservativeFunding(history,leg,entry,exitIndex)[-1]
    exitPrice=targetPrice if passive else execution.filledPrice(marketPrice,direction,False,spread)
    exitFee=leg['quantity']*exitPrice*rules.fee
    profit=direction*leg['quantity']*(exitPrice-price)+funding-leg['entryFee']-exitFee
    return dict(exitIndex=exitIndex,reason=reason,profit=float(profit),funding=float(funding),exitFee=float(exitFee),marks=marks)


def replay(history,signal,parameters,start,end,penetration,spread,delay,startingCapital=rules.capital):
    first=(execution.epoch(start)-history['origin'])//300
    last=(execution.epoch(end)-history['origin'])//300
    events=makeEvents(signal,history,first,last,parameters,delay)
    cash=startingCapital
    changes=np.zeros(last-first)
    marks=np.zeros(last-first)
    queue=[]
    occupied=set()
    cooldown={}
    sequence=0
    profits=[]
    fees=0.
    funding=0.
    submitted=0
    filled=0
    expired=0
    skipped=0
    longTrades=0
    shortTrades=0
    marginStress=0
    reasons={}

    def process(moment):
        nonlocal cash,fees,funding,filled,expired,longTrades,shortTrades,marginStress
        while queue and queue[0][0]<=moment:
            timestamp,identifier,asset,kind,order=heapq.heappop(queue)
            if kind=='expire':
                cash+=rules.legBudget
                changes[timestamp-first]+=rules.legBudget
                marks[order['submitted']-first:timestamp-first]+=rules.legBudget
                occupied.remove(asset)
                expired+=1
                continue
            if kind=='fill':
                filled+=1
                entry=timestamp-1
                leg=fillLeg(asset,order['direction'],order['limit'])
                fees+=leg['entryFee']
                marks[order['submitted']-first:entry-first]+=rules.legBudget
                trade=exitTrade(history,leg,entry,last,parameters,penetration,spread,delay)
                exitIndex=trade['exitIndex']
                marks[entry-first:exitIndex-first]+=trade.pop('marks')
                trade['direction']=leg['direction']
                heapq.heappush(queue,(exitIndex,identifier,asset,'close',trade))
                continue
            proceeds=rules.legBudget+order['profit']
            cash+=proceeds
            changes[timestamp-first]+=proceeds
            occupied.remove(asset)
            cooldown[asset]=timestamp+rules.cooldownHours*rules.barsPerHour
            profits.append(order['profit'])
            fees+=order['exitFee']
            funding+=order['funding']
            longTrades+=int(order['direction']>0)
            shortTrades+=int(order['direction']<0)
            reasons[order['reason']]=reasons.get(order['reason'],0)+1
            marginStress+=int(order['reason']=='marginStress')

    for submission,score,asset,direction,limit in events:
        process(submission)
        if asset in occupied or submission<cooldown.get(asset,0) or len(occupied)>=rules.maxPositions or cash<rules.legBudget:
            skipped+=1
            continue
        expiration=min(last-1,submission+rules.orderLifetime)
        fillBar=findFill(history,asset,direction,submission,expiration,limit,penetration)
        if fillBar is not None and fillBar>=last-2:
            fillBar=None
        sequence+=1
        submitted+=1
        cash-=rules.legBudget
        changes[submission-first]-=rules.legBudget
        occupied.add(asset)
        kind='fill' if fillBar is not None else 'expire'
        timestamp=fillBar+1 if fillBar is not None else expiration
        heapq.heappush(queue,(timestamp,sequence,asset,kind,dict(submitted=submission,direction=direction,limit=limit)))

    process(last-1)
    if queue or occupied:
        raise RuntimeError('Unsettled futures position')
    equity=startingCapital+np.cumsum(changes)+marks
    peak=np.maximum.accumulate(np.r_[startingCapital,equity])[1:]
    grossProfit=sum(profit for profit in profits if profit>0)
    grossLoss=-sum(profit for profit in profits if profit<0)
    count=len(profits)
    return dict(endingEquity=round(float(cash),6),netPnl=round(float(cash-startingCapital),6),
                returnPct=round(float((cash/startingCapital-1)*100),6),
                maxDrawdownPct=round(float(np.max(1-equity/peak)*100),6),trades=count,
                wins=sum(profit>0 for profit in profits),profitFactor=round(grossProfit/grossLoss,6) if grossLoss else None,
                grossProfit=round(grossProfit,6),grossLoss=round(grossLoss,6),feesPaid=round(float(fees),6),
                funding=round(float(funding),6),tradesPerDay=round(count/((last-first)/288),6),
                longTrades=longTrades,shortTrades=shortTrades,marginStress=marginStress,
                ordersSubmitted=submitted,ordersFilled=filled,ordersExpired=expired,signalsSkipped=skipped,reasons=reasons)


def evaluate(history,signal,parameters,start,end,scenario):
    penetration,spread,delay=(rules.normalPenetration,rules.normalHalfSpread,0) if scenario=='normal' else (
        rules.stressPenetration,rules.stressHalfSpread,1)
    return replay(history,signal,parameters,start,end,penetration,spread,delay)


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
                initialCapital=rules.capital,positionBudget=rules.legBudget,maxPositions=rules.maxPositions,feePerSide=rules.fee,
                marketSlippagePerSide=rules.slippage,normalHalfSpread=rules.normalHalfSpread,stressHalfSpread=rules.stressHalfSpread,
                normalPenetration=rules.normalPenetration,stressPenetration=rules.stressPenetration,stressDelayMinutes=5,
                orderLifetimeMinutes=rules.orderLifetime*5,noIntentionalLeverage=True,configurations=len(rows),
                qualifiedCount=sum(row['rank']['qualified'] for row in rows),selected=selected,riskFirst=riskFirst,rows=ranked,
                limitations='Selection uses 2025 only; 2026 reused retrospective data through 2026-12-26 UTC. Closed hourly breakout signals, resting orders must trade through quotes, no queue or depth data. No target from entry candle. Next-open market exits, stress delay, actual mark funding and adverse-candle maintenance proxy. No real orders.')
    options.output.parent.mkdir(parents=True,exist_ok=True)
    options.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:value for key,value in report.items() if key!='rows'},indent=2),flush=True)


if __name__=='__main__':
    main()
