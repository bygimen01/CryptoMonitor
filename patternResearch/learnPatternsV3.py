import argparse
import itertools
import json
import pathlib
import sys

import numpy as np
import pandas as pd

import learnPatterns as base
import learnPatternsV2 as second

families=dict(second.families,protected24h=(96,.02,.04),protected48h=(192,.03,.05))
quarterLossLimit=.08
minimumTrades=8
drawdownLimit=15.


def guardedReplay(raw,bars,begin,stop,scores,probabilities,rule,threshold,gate,delay,slippage,account=None,finish=True):
    account=base.newAccount() if account is None else account
    quarterStart=account['equity'][-1]
    halted=False
    haltAt=None
    for left in range(begin,stop,96):
        right=min(stop,left+96)
        if account['equity'][-1]<=quarterStart*(1-quarterLossLimit) and not halted:
            halted=True
            haltAt=bars.time[left].isoformat()
        offset=left-begin
        data=scores[offset:offset+right-left]
        confidence=probabilities[offset:offset+right-left]
        if halted:
            data=np.full(data.shape,-np.inf,dtype=np.float32)
            confidence=np.zeros(confidence.shape,dtype=np.float32)
        account=base.replay(raw,bars,left,right,data,confidence,rule,threshold,gate,delay,slippage,account,finish and right==stop)
    return account,halted,haltAt


def shortlistForFamily(raw,bars,events,fill,outcome,rule,folds,boundaries,name):
    screens=[]
    for model,event,threshold,gate in itertools.product(second.modelTypes,second.eventTypes,second.returnThresholds,second.profitGates):
        assessments=[second.screenConfig(predictions,events,fill,outcome,begin,stop,rule,model,event,threshold,gate)
                     for predictions,begin,stop in zip(folds,boundaries,boundaries[1:])]
        screens.append(dict(family=name,model=model,event=event,threshold=threshold,gate=gate,
                            minSamples=min(item['samples'] for item in assessments),quality=min(item['quality'] for item in assessments),
                            totalMean=sum(item['netMean'] for item in assessments)))
    ranked=sorted(screens,key=lambda item:(item['minSamples']>=minimumTrades,item['quality'],item['totalMean']),reverse=True)
    shortlist=ranked[:6]
    for event in second.eventTypes:
        shortlist.extend([item for item in ranked if item['event']==event][:2])
    shortlist={(item['model'],item['event'],item['threshold'],item['gate']):item for item in shortlist}
    results=[]
    for candidate in shortlist.values():
        performance=[]
        for predictions,begin,stop in zip(folds,boundaries,boundaries[1:]):
            scores,probabilities=second.selectedScores(*predictions[candidate['model']],events[candidate['event']][begin:stop])
            account,halted,_=guardedReplay(raw,bars,begin,stop,scores,probabilities,rule,candidate['threshold'],candidate['gate'],1,base.stressSlip)
            performance.append(dict(base.stats(account),halted=halted))
        qualified=all(item['net']>0 and item['trades']>=minimumTrades and item['maxDrawdownPct']<=drawdownLimit and not item['halted'] for item in performance)
        results.append(dict(candidate,qualified=qualified,weakestNet=min(item['net'] for item in performance),totalNet=sum(item['net'] for item in performance),
                            firstNet=performance[0]['net'],secondNet=performance[1]['net'],firstTrades=performance[0]['trades'],secondTrades=performance[1]['trades'],
                            firstDrawdown=performance[0]['maxDrawdownPct'],secondDrawdown=performance[1]['maxDrawdownPct'],
                            firstHalted=performance[0]['halted'],secondHalted=performance[1]['halted']))
    return results


def run(directory,output):
    sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'walkForwardResearch'))
    import legacyReplay as legacy
    raw=legacy.readHistory(directory)
    bars=legacy.aggregate(raw,15)
    features,eligible,featureNames=second.extendedFeatures(bars)
    events=second.eventMasks(features,featureNames,eligible)
    fill=second.allowedFill(raw,bars)
    trainingStart=base.indexAt(bars,'2025-01-01')
    boundaries=[base.indexAt(bars,date) for date in ('2025-07-01','2025-10-01','2026-01-01','2026-04-01','2026-07-01','2026-10-01')]+[len(bars.time)]
    testStart=boundaries[2]
    testEnd=boundaries[-1]
    output.mkdir(parents=True,exist_ok=True)
    labels={name:base.createLabels(raw,bars,rule) for name,rule in families.items()}
    predictionHistory={}
    accounts={('stress',1,base.stressSlip):None,('normal',0,base.normalSlip):None}
    selections=[]
    allValidation=[]
    quarterly=[]
    for period,(begin,stop) in enumerate(zip(boundaries,boundaries[1:])):
        historical=dict()
        for name,rule in families.items():
            outcome,oracle=labels[name]
            models=second.fitModels(features,events['any'],fill,outcome,oracle,max(trainingStart,begin-365*96),begin,rule[0])
            historical[name]=second.predictModels(models,features,events['any'],begin,stop)
        predictionHistory[period]=historical
        if period<2:
            continue
        validation=[]
        previousBoundaries=boundaries[period-2:period+1]
        for name,rule in families.items():
            folds=[predictionHistory[previous][name] for previous in (period-2,period-1)]
            validation.extend(shortlistForFamily(raw,bars,events,fill,labels[name][0],rule,folds,previousBoundaries,name))
        qualified=[item for item in validation if item['qualified']]
        selected=sorted(qualified,key=lambda item:(-item['weakestNet'],-item['totalNet'],item['family'],item['model'],item['event'],item['threshold'],item['gate']))[0] if qualified else None
        timestamp=bars.time[begin].isoformat()
        allValidation.extend(dict(testStart=timestamp,**item) for item in validation)
        choices=dict(testStart=timestamp,firstValidationStart=bars.time[previousBoundaries[0]].isoformat(),
                     secondValidationStart=bars.time[previousBoundaries[1]].isoformat(),validationEnd=timestamp,
                     candidates=len(validation),qualifiedCandidates=len(qualified),selected=selected['family'] if selected else 'CASH')
        if selected:
            choices.update({key:value for key,value in selected.items() if key not in ('family','qualified')})
        selections.append(choices)
        print('Adaptive recipe:',choices,flush=True)
        if selected:
            rule=families[selected['family']]
            scores,probabilities=second.selectedScores(*historical[selected['family']][selected['model']],events[selected['event']][begin:stop])
            threshold,gate=selected['threshold'],selected['gate']
        else:
            rule=(96,.02,.04)
            scores=np.full((stop-begin,len(raw.names)),-np.inf,dtype=np.float32)
            probabilities=np.zeros(scores.shape,dtype=np.float32)
            threshold,gate=0.,0.
        for key,account in list(accounts.items()):
            scenario,delay,slippage=key
            before=base.capital if account is None else account['equity'][-1]
            tradesBefore=0 if account is None else len(account['trades'])
            account,halted,haltAt=guardedReplay(raw,bars,begin,stop,scores,probabilities,rule,threshold,gate,delay,slippage,account,stop==testEnd)
            accounts[key]=account
            quarterly.append(dict(scenario=scenario,start=timestamp,end=(bars.time[stop-1]+pd.Timedelta(minutes=15)).isoformat(),
                                  selected=choices['selected'],balanceBefore=before,balanceAfter=account['equity'][-1],net=account['equity'][-1]-before,
                                  tradesClosed=len(account['trades'])-tradesBefore,halted=halted,haltAt=haltAt))
            print(quarterly[-1],flush=True)
        del predictionHistory[period-2]
    summary=[]
    allTrades=[]
    equityRows=[]
    groups=legacy.buildSignals(bars)
    legacy.size=base.positionBudget
    for (scenario,delay,slippage),account in accounts.items():
        summary.append(dict(strategy='learnedPatternV3',period='2026-reusedEvaluation',scenario=scenario,positionBudget=base.positionBudget,
                            delayMinutes=delay*5,slippage=slippage,**base.stats(account)))
        allTrades.extend(dict(strategy='learnedPatternV3',scenario=scenario,**item) for item in account['trades'])
        baseline=legacy.episode(raw,bars,groups,lambda current:'Tail Bounce 12 priceCap',testStart,testEnd,delay,slippage)
        summary.append(dict(strategy='Tail Bounce 12 priceCap',period='2026-reusedEvaluation',scenario=scenario,positionBudget=base.positionBudget,
                            delayMinutes=delay*5,slippage=slippage,**legacy.stats(baseline)))
        for index in range(288,len(account['equity']),288):
            timestamp=raw.time[testStart*3+index-1]+pd.Timedelta(minutes=5)
            equityRows.append(dict(scenario=scenario,time=timestamp.isoformat(),learnedEquity=account['equity'][index],
                                   baselineEquity=baseline['equity'][index-1][1]))
    base.saveRows(output,'summaryV3.csv',summary)
    base.saveRows(output,'selectionV3.csv',selections)
    base.saveRows(output,'validationV3.csv',allValidation)
    base.saveRows(output,'quartersV3.csv',quarterly)
    base.saveRows(output,'tradesV3.csv',allTrades)
    base.saveRows(output,'dailyEquityV3.csv',equityRows)
    metadata=dict(families=families,features=featureNames,assets=raw.names,selection='Only preceding two chronological 90-day-ish quarter replays, with strictly earlier model training. Positive net, minimum trades and drawdown cap on both, no loss pause. Otherwise CASH.',
                  maximumValidationDrawdownPct=drawdownLimit,minimumTradesPerQuarter=minimumTrades,
                  quarterLossPausePct=quarterLossLimit*100,quarterLossPauseDescription='Pause new entries at next daily decision boundary if equity down 8% from quarter start; existing positions follow original rules. Not a guaranteed loss cap.',
                  positionBudget=base.positionBudget,initialCapital=base.capital,noLeverage=True,stressDelayMinutes=5,
                  feesPerSide=base.fee,stressSlippagePerSide=base.stressSlip,
                  limitations='2026 is reused and informed research direction; not a new independent holdout. Simulated price execution without historical order-book depth. No live deployment.')
    (output/'recipeV3.json').write_text(json.dumps(metadata,indent=2)+'\n')
    print(summary,flush=True)


def verify():
    second.verify()
    from types import SimpleNamespace
    rows=960
    times=pd.date_range('2026-01-01',periods=rows*3,freq='5min',tz='UTC')
    values=np.full((rows*3,1),100.)
    values[9:]=50.
    raw=SimpleNamespace(names=['BTC'],time=times,opens=values,closes=values)
    bars=SimpleNamespace(names=['BTC'],time=times[::3],closes=values[2::3])
    scores=np.full((rows-1,1),.01)
    probabilities=np.ones_like(scores)
    with np.testing.suppress_warnings() as suppress:
        suppress.filter(RuntimeWarning)
        account,halted,haltAt=guardedReplay(raw,bars,1,rows,scores,probabilities,(16,.02,.04),0.,0.,1,base.stressSlip)
    if not halted or not haltAt or not account['trades']:
        raise AssertionError('Quarterly loss pause failed')
    cutoff=pd.Timestamp(haltAt)
    if any(pd.Timestamp(item['entryTime'])>=cutoff for item in account['trades']):
        raise AssertionError('Entry after the loss pause')
    print('PASS: V3 pauses future entries after its daily marked quarter loss limit',flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path)
    parser.add_argument('--output',type=pathlib.Path)
    parser.add_argument('--testOnly',action='store_true')
    options=parser.parse_args()
    verify()
    if not options.testOnly:
        if not options.directory or not options.output:
            parser.error('History and output directories required')
        run(options.directory,options.output)


if __name__=='__main__':
    main()
