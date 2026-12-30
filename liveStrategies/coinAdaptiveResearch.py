import argparse
import datetime
import heapq
import json
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))

import marketDataLoader
import coinAdaptiveRules as rules
import pulseRules
import pulseSelectiveRules

warmupStart='2024-12-01'
boundaries=('2025-01-01','2025-07-01','2026-01-01','2026-12-01','2026-12-29')
baselineParameters=dict(family='reclaim',sensitivity=3.5,target=.022,stop=.014,holdBars=36)
selectiveParameters=dict(family='dropReversal',sensitivity=.08,target=.05,stop=.06,holdBars=288)


def epoch(value):
    return int(pd.Timestamp(value,tz='UTC').timestamp())


def indexes(start,end):
    return ((epoch(start)-epoch(warmupStart))//300,(epoch(end)-epoch(warmupStart))//300)


def makeEvents(asset,opening,close,scores,parameters,startIndex,endIndex,spread,delay):
    signalIndexes=np.flatnonzero(np.isfinite(scores[max(0,startIndex-1-delay):endIndex-1]))+max(0,startIndex-1-delay)
    entryIndexes=signalIndexes+1+delay
    valid=(entryIndexes>=startIndex)&(entryIndexes<endIndex-2)
    signalIndexes,entryIndexes=signalIndexes[valid],entryIndexes[valid]
    reference=opening[entryIndexes]*(1+spread)
    valid=(reference<=close[signalIndexes]*(1+rules.entryCap))&(reference>=close[signalIndexes]*(1-parameters['stop']))
    signalIndexes,entryIndexes,reference=signalIndexes[valid],entryIndexes[valid],reference[valid]
    if not len(entryIndexes):
        return []
    exitIndexes=np.minimum(entryIndexes+parameters['holdBars']+delay,endIndex-1)
    unresolved=np.ones(len(entryIndexes),dtype=bool)
    reason=np.where(entryIndexes+parameters['holdBars']+delay>=endIndex-1,'periodEnd','timeout').astype('<U12')
    for offset in range(parameters['holdBars']):
        observed=entryIndexes+offset
        sampled=close[np.minimum(observed,len(close)-1)]
        stop=sampled<=reference*(1-parameters['stop'])
        target=sampled>=reference*(1+parameters['target'])
        triggered=unresolved&(observed+1+delay<endIndex)&(stop|target)
        exitIndexes[triggered]=observed[triggered]+1+delay
        reason[triggered&stop]='stop'
        reason[triggered&~stop]='target'
        unresolved[triggered]=False
        if not unresolved.any():
            break
    return [(int(entry),-float(scores[signal]),asset,int(exitIndex),float(price),str(exitReason))
            for signal,entry,exitIndex,price,exitReason in zip(signalIndexes,entryIndexes,exitIndexes,reference,reason)]


def replay(history,events,startIndex,endIndex,halfSpread,startingCapital=rules.capital):
    cash=startingCapital
    positionQueue=[]
    active=set()
    cooldown={}
    profits=[]
    reasons={}
    cashDeltas=np.zeros(endIndex-startIndex)
    marks=np.zeros(endIndex-startIndex)
    fees=0.
    totalHoldBars=0
    skipped=0
    for entryIndex,score,asset,exitIndex,reference,reason in sorted(events):
        while positionQueue and positionQueue[0][0]<=entryIndex:
            closedIndex,closedAsset,proceeds,profit,exitReason=heapq.heappop(positionQueue)
            cash+=proceeds
            profits.append(profit)
            reasons[exitReason]=reasons.get(exitReason,0)+1
            active.remove(closedAsset)
            cooldown[closedAsset]=closedIndex+rules.cooldownBars
        if asset in active or entryIndex<cooldown.get(asset,0) or len(active)>=rules.maxPositions or cash<rules.positionBudget:
            skipped+=1
            continue
        fill=reference*(1+rules.slippage)
        quantity=rules.positionBudget/(fill*(1+rules.fee))
        rawExit=history[asset]['opening'][exitIndex]
        exitFill=rawExit*(1-halfSpread)*(1-rules.slippage)
        proceeds=quantity*exitFill*(1-rules.fee)
        profit=proceeds-rules.positionBudget
        cash-=rules.positionBudget
        active.add(asset)
        heapq.heappush(positionQueue,(exitIndex,asset,proceeds,profit,reason))
        cashDeltas[entryIndex-startIndex]-=rules.positionBudget
        cashDeltas[exitIndex-startIndex]+=proceeds
        marks[entryIndex-startIndex:exitIndex-startIndex]+=quantity*history[asset]['close'][entryIndex:exitIndex]*(1-halfSpread)*(1-rules.slippage)*(1-rules.fee)
        fees+=quantity*(fill+exitFill)*rules.fee
        totalHoldBars+=exitIndex-entryIndex
    while positionQueue:
        _,_,proceeds,profit,reason=heapq.heappop(positionQueue)
        profits.append(profit)
        cash+=proceeds
        reasons[reason]=reasons.get(reason,0)+1
    equity=startingCapital+np.cumsum(cashDeltas)+marks
    peak=np.maximum.accumulate(np.r_[startingCapital,equity])[1:]
    grossProfit=sum(profit for profit in profits if profit>0)
    grossLoss=-sum(profit for profit in profits if profit<0)
    count=len(profits)
    return dict(endingEquity=round(float(cash),6),netPnl=round(float(cash-startingCapital),6),
                returnPct=round(float((cash/startingCapital-1)*100),6),
                maxDrawdownPct=round(float(np.max(1-equity/peak)*100),6),trades=count,
                wins=int(sum(profit>0 for profit in profits)),profitFactor=round(float(grossProfit/grossLoss),6) if grossLoss else None,
                grossProfit=round(float(grossProfit),6),grossLoss=round(float(grossLoss),6),
                feesPaid=round(float(fees),6),tradesPerDay=round(count/((endIndex-startIndex)/288),6),
                meanHoldMinutes=round(totalHoldBars*5/count,2) if count else None,
                eligibleSignals=len(events),signalsSkipped=skipped,reasons=reasons)


def profitFactorEnough(metrics,minimum):
    return metrics['profitFactor']>=minimum if metrics['profitFactor'] is not None else metrics['grossProfit']>0


def resultRank(train,valid,stress,minimumTrades,maximumDrawdown,minimumProfitFactor):
    values=(train,valid,stress)
    count=min(value['trades'] for value in values)
    drawdown=max(value['maxDrawdownPct'] for value in values)
    weakest=min(value['returnPct'] for value in values)
    qualified=count>=minimumTrades and weakest>0 and drawdown<=maximumDrawdown and all(profitFactorEnough(value,minimumProfitFactor) for value in values)
    score=weakest-.3*drawdown+.1*sum(value['returnPct'] for value in values)
    return dict(qualified=bool(qualified),active=count>=minimumTrades,score=round(score,6),
                minimumTrades=count,maximumDrawdownPct=drawdown,weakestReturnPct=weakest)


def loadSignals(directory):
    history={}
    signals={}
    failures={}
    configurations=rules.parameterGrid()
    for asset in rules.assets:
        try:
            frame=marketDataLoader.loadMarketData(directory,asset,5,'spot',warmupStart,boundaries[-1])
            raw=frame[rules.columns[1:]].to_numpy(dtype=float)
            expected=(epoch(boundaries[-1])-epoch(warmupStart))//300
            if len(frame)!=expected or not np.all(np.isfinite(raw)) or np.any(raw[:,:4]<=0) or np.any(raw[:,4]<0):
                raise ValueError('Invalid or incomplete history')
            if np.any(raw[:,1]<np.maximum(raw[:,0],raw[:,3])) or np.any(raw[:,2]>np.minimum(raw[:,0],raw[:,3])):
                raise ValueError('Invalid OHLC')
            features=rules.features(frame)
            scores={}
            for index,parameters in enumerate(configurations):
                familyKey=(parameters['family'],parameters['sensitivity'])
                if familyKey not in scores:
                    scores[familyKey]=rules.signalScores(features,parameters).to_numpy(dtype=np.float32)
            signalList=[scores[(parameters['family'],parameters['sensitivity'])] for parameters in configurations]
            signalList.extend([pulseRules.signalScores(pulseRules.features(frame),baselineParameters).to_numpy(dtype=np.float32),
                               pulseSelectiveRules.signalScores(pulseSelectiveRules.features(frame),selectiveParameters).to_numpy(dtype=np.float32)])
            history[asset]=dict(opening=raw[:,0].copy(),close=raw[:,3].copy())
            signals[asset]=signalList
            print(f'Loaded {asset}: {len(frame)} candles',flush=True)
        except Exception as error:
            failures[asset]=str(error)
    if len(history)<20:
        raise RuntimeError(f'Insufficient complete asset histories: {failures}')
    return history,signals,failures


def eventsFor(history,signals,configurations,profiles,start,end,scenario):
    first,last=indexes(start,end)
    spread,delay=(rules.normalHalfSpread,0) if scenario=='normal' else (rules.stressHalfSpread,1)
    events=[]
    for asset,configurationIndex in profiles.items():
        events.extend(makeEvents(asset,history[asset]['opening'],history[asset]['close'],signals[asset][configurationIndex],
                                 configurations[configurationIndex],first,last,spread,delay))
    return events


def evaluate(history,signals,configurations,profiles,start,end,scenario):
    first,last=indexes(start,end)
    spread=rules.normalHalfSpread if scenario=='normal' else rules.stressHalfSpread
    return replay(history,eventsFor(history,signals,configurations,profiles,start,end,scenario),first,last,spread)


def trainingMetrics(history,signals,configurations,profiles):
    return [evaluate(history,signals,configurations,profiles,start,end,scenario)
            for start,end,scenario in ((boundaries[0],boundaries[1],'normal'),(boundaries[1],boundaries[2],'normal'),
                                       (boundaries[1],boundaries[2],'stress'))]


def evaluatePolicy(history,signals,configurations,profiles,name):
    train,validation,stress=trainingMetrics(history,signals,configurations,profiles)
    rank=resultRank(train,validation,stress,120,15,1.3)
    return dict(name=name,profiles=profiles,train=train,validation=validation,validationStress=stress,rank=rank)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    options=parser.parse_args()
    history,signals,failures=loadSignals(options.history)
    configurations=rules.parameterGrid()+[baselineParameters,selectiveParameters]
    candidateCount=len(rules.parameterGrid())
    individual={}
    exploratory={}
    individualDiagnostics={}
    allAssetNames=sorted(history)
    for asset in allAssetNames:
        rows=[]
        for configurationIndex in range(candidateCount):
            metrics=trainingMetrics(history,signals,configurations,{asset:configurationIndex})
            rank=resultRank(*metrics,12,10,1.15)
            rows.append(dict(configurationIndex=configurationIndex,train=metrics[0],validation=metrics[1],validationStress=metrics[2],rank=rank))
        ordered=sorted(rows,key=lambda row:(row['rank']['qualified'],row['rank']['active'],row['rank']['score']),reverse=True)
        chosen=ordered[0]
        if chosen['rank']['qualified']:
            individual[asset]=chosen['configurationIndex']
        relaxed=[row for row in rows if resultRank(row['train'],row['validation'],row['validationStress'],6,10,1.05)['qualified']]
        if relaxed:
            exploratory[asset]=max(relaxed,key=lambda row:row['rank']['score'])['configurationIndex']
        individualDiagnostics[asset]=dict(best=chosen,qualifiedCount=sum(row['rank']['qualified'] for row in rows),exploratoryQualifiedCount=len(relaxed),configurations=rows)
        print(f'Individual {asset}: {json.dumps(chosen)}',flush=True)
    policies=[evaluatePolicy(history,signals,configurations,{asset:configurationIndex for asset in allAssetNames},f'pooled-{configurationIndex}')
              for configurationIndex in range(candidateCount)]
    if individual:
        policies.append(evaluatePolicy(history,signals,configurations,individual,'individualScreen'))
    if exploratory and exploratory!=individual:
        policies.append(evaluatePolicy(history,signals,configurations,exploratory,'exploratoryIndividualScreen'))
    selected=max(policies,key=lambda policy:(policy['rank']['qualified'],policy['rank']['active'],policy['rank']['score']))
    baseline=evaluatePolicy(history,signals,configurations,{asset:candidateCount for asset in allAssetNames},'pulseBaseline')
    selective=evaluatePolicy(history,signals,configurations,{asset:candidateCount+1 for asset in allAssetNames},'selectiveBaseline')
    screened=[policy for policy in policies if policy['name'].endswith('Screen') and policy is not selected]
    for item in (selected,baseline,selective,*screened):
        profiles=item['profiles']
        item['retrospective2026']={scenario:evaluate(history,signals,configurations,profiles,boundaries[2],boundaries[3],scenario) for scenario in ('normal','stress')}
        item['december']={scenario:evaluate(history,signals,configurations,profiles,boundaries[3],boundaries[4],scenario) for scenario in ('normal','stress')}
        item['retrospectiveFull2026']={scenario:evaluate(history,signals,configurations,profiles,boundaries[2],boundaries[4],scenario) for scenario in ('normal','stress')}
        item['assetParameters']={asset:configurations[index] for asset,index in profiles.items()}
    retrospective=selected['retrospective2026']
    historicalPassed=selected['rank']['qualified'] and all(
        metrics['returnPct']>0 and metrics['maxDrawdownPct']<=15 and metrics['tradesPerDay']>=.65 and profitFactorEnough(metrics,1.3)
        for metrics in retrospective.values())
    report=dict(schemaVersion=1,mode='researchOnly',strategy=rules.accountName,
                createdAt=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                initialCapital=rules.capital,positionBudget=rules.positionBudget,maxPositions=rules.maxPositions,
                feePerSide=rules.fee,slippagePerSide=rules.slippage,normalHalfSpread=rules.normalHalfSpread,
                stressHalfSpread=rules.stressHalfSpread,stressDelayMinutes=5,boundaries=boundaries,
                configurations=candidateCount,individualTests=candidateCount*len(history),
                availableAssets=allAssetNames,excludedAssets=failures,individualDiagnostics=individualDiagnostics,
                individualQualifiedAssets=sorted(individual),exploratoryQualifiedAssets=sorted(exploratory),screenedPolicies=screened,
                selected=selected,pooledPolicies=policies,baseline=baseline,selective=selective,historicalPassed=bool(historicalPassed),
                limitations='2025-only selection; 2026 is reused retrospective data, not a fresh holdout. OHLC next-open simulation with fees, spread and slippage; stress delays both entry and exit by one 5-minute bar. No real orders.')
    options.output.parent.mkdir(parents=True,exist_ok=True)
    options.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    summary={key:value for key,value in report.items() if key not in ('individualDiagnostics','pooledPolicies')}
    options.output.with_name('coinAdaptiveSummary.json').write_text(json.dumps(summary,indent=2,allow_nan=False)+'\n')
    print(json.dumps(summary,indent=2),flush=True)


if __name__=='__main__':
    main()
