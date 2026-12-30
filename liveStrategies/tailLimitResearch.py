import argparse
import datetime
import heapq
import json
import pathlib

import numpy as np

import coinAdaptiveResearch as selection
import marketDataLoader
import tailLimitRules as rules


def loadHistory(directory):
    history={}
    signals={}
    failures={}
    configurations=rules.parameterGrid()
    for asset in rules.assets:
        try:
            frame=marketDataLoader.loadMarketData(directory,asset,5,'spot',selection.warmupStart,selection.boundaries[-1])
            expected=(selection.epoch(selection.boundaries[-1])-selection.epoch(selection.warmupStart))//300
            prices=frame[rules.columns[1:]].to_numpy(dtype=float)
            if len(frame)!=expected or not np.isfinite(prices).all() or np.any(prices[:,:4]<=0) or np.any(prices[:,4]<0):
                raise ValueError('Incomplete data')
            if np.any(prices[:,1]<np.maximum(prices[:,0],prices[:,3])) or np.any(prices[:,2]>np.minimum(prices[:,0],prices[:,3])):
                raise ValueError('Invalid OHLC')
            features=rules.features(frame)
            scores={}
            for parameters in configurations:
                key=parameters['sensitivity']
                if key not in scores:
                    raw=rules.signalScores(features,parameters).to_numpy()
                    valid=np.flatnonzero(np.isfinite(raw))
                    scores[key]=(valid,raw[valid])
            history[asset]=dict(opening=prices[:,0].copy(),high=prices[:,1].copy(),low=prices[:,2].copy(),close=prices[:,3].copy())
            signals[asset]=scores
            print(f'Loaded {asset}: {len(frame)} candles',flush=True)
        except Exception as error:
            failures[asset]=str(error)
    if len(history)<20:
        raise RuntimeError(f'Incomplete history: {failures}')
    return history,signals,failures


def entryFill(low,submission,expiration,limit,penetration):
    reached=np.flatnonzero(low[submission:expiration]<=limit*(1-penetration))
    return submission+int(reached[0]) if len(reached) else None


def exitFill(prices,fillBar,end,limit,parameters,penetration,spread,delay):
    first=fillBar+1
    deadline=min(end-1,first+parameters['holdBars'])
    marketFactor=(1-spread)*(1-rules.slippage)
    hardStop=limit*(1-parameters['stop'])
    targetPrice=limit*(1+parameters['target'])
    if prices['close'][fillBar]<=hardStop:
        execution=min(end-1,first+delay)
        return execution,prices['opening'][execution]*marketFactor,'stop'
    if first>=deadline:
        return deadline,prices['opening'][deadline]*marketFactor,'periodEnd' if deadline==end-1 else 'timeout'
    close=prices['close'][first:deadline]
    high=prices['high'][first:deadline]
    stopLevels=np.full(len(close),hardStop)
    if parameters['protect'] and len(close)>1:
        previousPeak=np.maximum.accumulate(np.r_[prices['close'][fillBar],close[:-1]])
        stopLevels=np.where(previousPeak>=limit*(1+parameters['protect']),max(hardStop,limit*1.006),hardStop)
    targetIndexes=np.flatnonzero(high>=targetPrice*(1+penetration))
    stopIndexes=np.flatnonzero(close<=stopLevels)
    targetBar=first+int(targetIndexes[0]) if len(targetIndexes) else deadline
    stopBar=first+int(stopIndexes[0]) if len(stopIndexes) else deadline
    if targetBar<stopBar:
        return targetBar+1,targetPrice,'target'
    if stopBar<deadline:
        execution=min(end-1,stopBar+1+delay)
        reason='protectedStop' if stopLevels[stopBar-first]>hardStop else 'stop'
        return execution,prices['opening'][execution]*marketFactor,reason
    execution=min(end-1,deadline+delay)
    return execution,prices['opening'][execution]*marketFactor,'periodEnd' if deadline==end-1 else 'timeout'


def ordersFor(history,signals,parameters,start,end,delay):
    events=[]
    for asset,assetSignals in signals.items():
        indexes,scores=assetSignals[parameters['sensitivity']]
        valid=(indexes+1+delay>=start)&(indexes+1+delay<end-2)
        for signal,score in zip(indexes[valid],scores[valid]):
            boundary=int(signal)+1+delay
            limit=float(history[asset]['close'][signal]*(1-parameters['entryOffset']))
            events.append((boundary,-float(score),asset,limit))
    return sorted(events)


def replay(history,events,parameters,start,end,penetration,spread,delay,startingCapital=rules.capital):
    budget=parameters['positionBudget']
    cash=startingCapital
    changes=np.zeros(end-start)
    marks=np.zeros(end-start)
    pending=[]
    occupied=set()
    cooldown={}
    sequence=0
    submitted=0
    filled=0
    expired=0
    skipped=0
    fees=0.
    profits=[]
    reasons={}
    totalHoldBars=0

    def process(moment):
        nonlocal cash,fees,filled,expired,totalHoldBars
        while pending and pending[0][0]<=moment:
            timestamp,identifier,asset,kind,order=heapq.heappop(pending)
            if kind=='expire':
                cash+=budget
                changes[timestamp-start]+=budget
                marks[order['submitted']-start:timestamp-start]+=budget
                occupied.remove(asset)
                expired+=1
                continue
            if kind=='fill':
                filled+=1
                fillBar=timestamp-1
                limit=order['limit']
                quantity=budget/(limit*(1+rules.fee))
                fees+=quantity*limit*rules.fee
                marks[order['submitted']-start:fillBar-start]+=budget
                exitIndex,exitPrice,reason=exitFill(history[asset],fillBar,end,limit,parameters,penetration,spread,delay)
                proceeds=quantity*exitPrice*(1-rules.fee)
                fees+=quantity*exitPrice*rules.fee
                marks[fillBar-start:exitIndex-start]+=quantity*history[asset]['close'][fillBar:exitIndex]*(1-spread)*(1-rules.slippage)*(1-rules.fee)
                heapq.heappush(pending,(exitIndex,identifier,asset,'close',dict(proceeds=proceeds,reason=reason,fillBar=fillBar)))
                continue
            cash+=order['proceeds']
            changes[timestamp-start]+=order['proceeds']
            occupied.remove(asset)
            cooldown[asset]=timestamp+rules.cooldownBars
            profits.append(float(order['proceeds']-budget))
            reasons[order['reason']]=reasons.get(order['reason'],0)+1
            totalHoldBars+=timestamp-order['fillBar']

    for boundary,score,asset,limit in events:
        process(boundary)
        if asset in occupied or boundary<cooldown.get(asset,0) or len(occupied)>=rules.maxPositions or cash<budget:
            skipped+=1
            continue
        expiration=min(end-1,boundary+rules.orderLifetime)
        fillBar=entryFill(history[asset]['low'],boundary,expiration,limit,penetration)
        if fillBar is not None and fillBar>=end-2:
            fillBar=None
        sequence+=1
        submitted+=1
        cash-=budget
        changes[boundary-start]-=budget
        occupied.add(asset)
        kind='fill' if fillBar is not None else 'expire'
        timestamp=fillBar+1 if fillBar is not None else expiration
        heapq.heappush(pending,(timestamp,sequence,asset,kind,dict(submitted=boundary,limit=limit)))

    process(end-1)
    if pending or occupied:
        raise RuntimeError('Unsettled quote or position')
    equity=startingCapital+np.cumsum(changes)+marks
    peak=np.maximum.accumulate(np.r_[startingCapital,equity])[1:]
    grossProfit=sum(profit for profit in profits if profit>0)
    grossLoss=-sum(profit for profit in profits if profit<0)
    count=len(profits)
    return dict(endingEquity=round(float(cash),6),netPnl=round(float(cash-startingCapital),6),
                returnPct=round(float((cash/startingCapital-1)*100),6),
                maxDrawdownPct=round(float(np.max(1-equity/peak)*100),6),trades=count,wins=sum(profit>0 for profit in profits),
                profitFactor=round(grossProfit/grossLoss,6) if grossLoss else None,grossProfit=round(grossProfit,6),
                grossLoss=round(grossLoss,6),feesPaid=round(float(fees),6),tradesPerDay=round(count/((end-start)/288),6),
                meanHoldMinutes=round(totalHoldBars*5/count,2) if count else None,
                ordersSubmitted=submitted,ordersFilled=filled,ordersExpired=expired,signalsSkipped=skipped,reasons=reasons)


def evaluate(history,signals,parameters,start,end,scenario):
    first,last=selection.indexes(start,end)
    penetration,spread,delay=(rules.normalPenetration,rules.normalHalfSpread,0) if scenario=='normal' else (
        rules.stressPenetration,rules.stressHalfSpread,1)
    events=ordersFor(history,signals,parameters,first,last,delay)
    return replay(history,events,parameters,first,last,penetration,spread,delay)


def trainingMetrics(history,signals,parameters):
    return [evaluate(history,signals,parameters,start,end,scenario)
            for start,end,scenario in (('2025-01-01','2025-07-01','normal'),('2025-07-01','2026-01-01','normal'),
                                       ('2025-07-01','2026-01-01','stress'))]


def evaluateRetrospective(row,history,signals):
    parameters=row['parameters']
    for name,start,end in (('retrospective2026','2026-01-01','2026-12-01'),
                           ('full2026','2026-01-01',selection.boundaries[-1])):
        row[name]={scenario:evaluate(history,signals,parameters,start,end,scenario) for scenario in ('normal','stress')}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    options=parser.parse_args()
    history,signals,failures=loadHistory(options.history)
    rows=[]
    for parameters in rules.parameterGrid():
        metrics=trainingMetrics(history,signals,parameters)
        rank=selection.resultRank(*metrics,120,15,1.3)
        row=dict(parameters=parameters,train=metrics[0],validation=metrics[1],validationStress=metrics[2],rank=rank)
        rows.append(row)
        print(json.dumps(row),flush=True)
    ranked=sorted(rows,key=lambda row:(row['rank']['qualified'],row['rank']['active'],row['rank']['score']),reverse=True)
    selected=ranked[0]
    riskFirst=max(rows,key=lambda row:(row['rank']['qualified'],row['rank']['score']))
    moderate=[row for row in rows if min(row['train']['trades'],row['validation']['trades'],row['validationStress']['trades'])>=36]
    balanced=max(moderate,key=lambda row:(row['rank']['qualified'],row['rank']['score'])) if moderate else riskFirst
    for row in (selected,riskFirst,balanced):
        if 'full2026' not in row:
            evaluateRetrospective(row,history,signals)
    report=dict(schemaVersion=1,mode='researchOnly',strategy=rules.accountName,
                createdAt=datetime.datetime.now(datetime.timezone.utc).isoformat(),initialCapital=rules.capital,
                feePerSide=rules.fee,marketSlippagePerSide=rules.slippage,normalHalfSpread=rules.normalHalfSpread,
                stressHalfSpread=rules.stressHalfSpread,normalPenetration=rules.normalPenetration,
                stressPenetration=rules.stressPenetration,stressDelayMinutes=5,orderLifetimeMinutes=rules.orderLifetime*5,
                configurations=len(rows),availableAssets=sorted(history),excludedAssets=failures,selected=selected,
                riskFirst=riskFirst,balanced=balanced,qualifiedCount=sum(row['rank']['qualified'] for row in rows),
                rows=ranked,limitations='Selection only on 2025; 2026 is reused retrospective data. Resting orders require price to cross beyond limit; full fills at limit are modeled without queue/depth. Entry candle cannot supply target fill. Stops use closed candles and next-open market execution; stress delays placement and market exits one bar. No real orders.')
    options.output.parent.mkdir(parents=True,exist_ok=True)
    options.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:value for key,value in report.items() if key!='rows'},indent=2),flush=True)


if __name__=='__main__':
    main()
