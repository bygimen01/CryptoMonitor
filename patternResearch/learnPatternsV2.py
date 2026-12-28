import argparse
import itertools
import json
import math
import pathlib
import sys
from types import SimpleNamespace

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import learnPatterns as base

families={
    'quick4h':(16,.015,.025),
    'rebound12h':(48,.02,.03),
    'patient24h':(96,.02,1.),
    'wide24h':(96,.04,.06),
    'patient48h':(192,.03,1.)
}
modelTypes=('tree','linear','blend')
eventTypes=('any','wick','shock','relative')
returnThresholds=(0.,.0025,.005,.01)
profitGates=(.48,.55,.62)


def extendedFeatures(bars):
    features,eligible,names=base.makeFeatures(bars)
    columns={name:features[:,:,index] for index,name in enumerate(names)}
    additions={}
    for distance in (4,16,48,96):
        scale=np.maximum(columns['volatility96']*np.sqrt(distance),.002)
        additions[f'normalizedReturn{distance}']=np.clip(columns[f'return{distance}']/scale,-12,12)
        additions[f'normalizedRelative{distance}']=np.clip(columns[f'relativeReturn{distance}']/scale,-12,12)
        raw=columns[f'return{distance}']
        dispersion=np.std(raw,axis=1,keepdims=True)
        additions[f'marketDispersion{distance}']=np.broadcast_to(dispersion,raw.shape)
        additions[f'marketBreadth{distance}']=np.broadcast_to(np.mean(raw>0,axis=1,keepdims=True),raw.shape)
    for distance in (24,48,96):
        additions[f'normalizedDrawdown{distance}']=np.clip(columns[f'fromHigh{distance}']/np.maximum(columns['volatility96']*np.sqrt(distance),.002),-12,0)
    additions['distanceFromMarket']=columns['bitcoinReturn96']-columns['marketReturn96']
    additions['reboundStrength']=columns['return1']-columns['return4']/4
    additions['volatilityRatio']=np.clip(columns['volatility16']/np.maximum(columns['volatility96'],.0003),0,8)
    normalized=np.stack(list(additions.values()),axis=-1).astype(np.float32)
    result=np.concatenate((features,normalized),axis=-1)
    eligible=eligible&np.isfinite(result).all(axis=-1)
    return result,eligible,names+list(additions)


def eventMasks(features,names,eligible):
    columns={name:features[:,:,index] for index,name in enumerate(names)}
    dip=columns['fromHigh48']<=-.035
    meaningfulVolume=columns['volumeRatio96']>=np.log1p(1.5)
    wick=dip&(columns['closeLocation']>=.6)&meaningfulVolume&(columns['rangePct']>=.01)
    shock=(columns['fromHigh48']<=-.035)&((columns['return4']<=-.025)|(columns['normalizedReturn4']<=-2.0))&meaningfulVolume
    relative=(columns['fromHigh24']<=-.025)&(columns['relativeReturn16']<=-.025)&(columns['closeLocation']>=.50)&meaningfulVolume
    def fresh(mask):
        result=mask.copy()
        for distance in (1,2,3):
            result[distance:]&=~mask[:-distance]
        return result&eligible
    masks={'wick':fresh(wick),'shock':fresh(shock),'relative':fresh(relative)}
    masks['any']=np.logical_or.reduce(list(masks.values()))
    return masks


def allowedFill(raw,bars,delay=1,slippage=base.stressSlip):
    result=np.zeros(bars.closes.shape,dtype=bool)
    result[1:]=raw.opens[3+delay:len(bars.time)*3+delay:3]*(1+slippage)<=bars.closes[:-1]*1.005
    return result


def fitModels(features,events,fill,outcome,oracle,begin,stop,horizon):
    last=stop-horizon
    if last<=begin:
        raise ValueError('Training window too short')
    available=events[begin:last]&fill[begin:last]&np.isfinite(outcome[begin:last])
    rows=np.flatnonzero(available.ravel())
    if len(rows)<250:
        raise ValueError(f'Sparse event history: {len(rows)} samples')
    count=features.shape[1]
    times=rows//count+begin
    assets=rows%count
    inputs=features[times,assets]
    targets=np.clip(outcome[times,assets],-.15,.15)
    profitable=outcome[times,assets]>0
    age=(stop-times)/96.
    weights=np.exp(-age/180.)
    weights/=weights.mean()
    if len(np.unique(profitable))<2:
        raise ValueError('Insufficient outcome variation')
    parameters=dict(max_iter=130,max_leaf_nodes=9,min_samples_leaf=50,learning_rate=.045,l2_regularization=4.,
                    early_stopping=False,random_state=42)
    trees=(HistGradientBoostingRegressor(**parameters).fit(inputs,targets,sample_weight=weights),
           HistGradientBoostingClassifier(**parameters).fit(inputs,profitable,sample_weight=weights))
    linear=(make_pipeline(StandardScaler(),Ridge(alpha=150.)).fit(inputs,targets,ridge__sample_weight=weights),
            make_pipeline(StandardScaler(),LogisticRegression(C=.04,max_iter=400)).fit(inputs,profitable,logisticregression__sample_weight=weights))
    print(f'Event training rows={len(rows)}, wins={profitable.mean():.3f}, oracle profit rate={(oracle[times,assets]>=.01).mean():.3f}, horizon={horizon}, cutoff={stop}',flush=True)
    return dict(tree=trees,linear=linear)


def predictModels(models,features,events,begin,stop):
    local=events[begin:stop]
    rows=np.flatnonzero(local.ravel())
    count=features.shape[1]
    times=rows//count
    assets=rows%count
    inputs=features[times+begin,assets]
    predictions={}
    for name,pair in models.items():
        scores=np.full(local.shape,-np.inf,dtype=np.float32)
        probabilities=np.zeros(local.shape,dtype=np.float32)
        if len(rows):
            scores[times,assets]=pair[0].predict(inputs)
            probabilities[times,assets]=pair[1].predict_proba(inputs)[:,1]
        predictions[name]=(scores,probabilities)
    scores=np.full(local.shape,-np.inf,dtype=np.float32)
    probabilities=np.zeros_like(scores)
    scores[local]=(predictions['tree'][0][local]+predictions['linear'][0][local])/2
    probabilities[local]=(predictions['tree'][1][local]+predictions['linear'][1][local])/2
    predictions['blend']=(scores,probabilities)
    return predictions


def selectedScores(scores,probabilities,mask):
    return np.where(mask,scores,-np.inf),np.where(mask,probabilities,0.)


def screenConfig(predictions,events,fill,outcome,begin,stop,rule,model,event,threshold,gate):
    scores,probabilities=predictions[model]
    effectiveStop=stop-rule[0]
    count=effectiveStop-begin
    if count<=0:
        return dict(samples=0,netMean=0.,winRate=0.,quality=-1.)
    mask=events[event][begin:effectiveStop]&fill[begin:effectiveStop]&(scores[:count]>=threshold)&(probabilities[:count]>=gate)
    result=outcome[begin:effectiveStop][mask]
    result=result[np.isfinite(result)]
    if not len(result):
        return dict(samples=0,netMean=0.,winRate=0.,quality=-1.)
    mean=float(result.mean())
    deviation=float(result.std())
    quality=mean-.75*deviation/math.sqrt(len(result))
    return dict(samples=int(len(result)),netMean=mean,winRate=float((result>0).mean()),quality=quality)


def validateFamily(raw,bars,features,events,fill,outcome,oracle,rule,trainingStart,boundaries,name):
    folds=[]
    for begin,stop in zip(boundaries,boundaries[1:]):
        models=fitModels(features,events['any'],fill,outcome,oracle,trainingStart,begin,rule[0])
        folds.append(predictModels(models,features,events['any'],begin,stop))
    screens=[]
    for model,event,threshold,gate in itertools.product(modelTypes,eventTypes,returnThresholds,profitGates):
        values=[screenConfig(predictions,events,fill,outcome,begin,stop,rule,model,event,threshold,gate)
                for predictions,begin,stop in zip(folds,boundaries,boundaries[1:])]
        screens.append(dict(family=name,model=model,event=event,threshold=threshold,gate=gate,
                            minSamples=min(value['samples'] for value in values),
                            quality=min(value['quality'] for value in values),
                            totalMean=sum(value['netMean'] for value in values),
                            firstSamples=values[0]['samples'],secondSamples=values[1]['samples'],
                            firstMean=values[0]['netMean'],secondMean=values[1]['netMean'],
                            firstWinRate=values[0]['winRate'],secondWinRate=values[1]['winRate']))
    candidates=sorted(screens,key=lambda item:(item['minSamples']>=8,item['quality'],item['totalMean']),reverse=True)
    shortlist=[]
    for event in eventTypes:
        viable=[item for item in candidates if item['event']==event]
        shortlist.extend(viable[:4])
    shortlist.extend(candidates[:12])
    unique={(item['model'],item['event'],item['threshold'],item['gate']):item for item in shortlist}
    validation=[]
    for item in unique.values():
        halfResults=[]
        for predictions,begin,stop in zip(folds,boundaries,boundaries[1:]):
            scores,probabilities=selectedScores(*predictions[item['model']],events[item['event']][begin:stop])
            account=base.replay(raw,bars,begin,stop,scores,probabilities,rule,item['threshold'],item['gate'],1,base.stressSlip)
            halfResults.append(base.stats(account))
        qualified=all(result['net']>0 and result['trades']>=8 and result['maxDrawdownPct']<=25 for result in halfResults)
        validation.append(dict(item,qualified=qualified,enoughTrades=all(result['trades']>=8 for result in halfResults),
                               weakestNet=min(result['net'] for result in halfResults),totalNet=sum(result['net'] for result in halfResults),
                               firstNet=halfResults[0]['net'],secondNet=halfResults[1]['net'],firstTrades=halfResults[0]['trades'],secondTrades=halfResults[1]['trades'],
                               firstDrawdown=halfResults[0]['maxDrawdownPct'],secondDrawdown=halfResults[1]['maxDrawdownPct']))
    print(f'{name}: screened {len(screens)}, replayed {len(validation)}, qualified {sum(item["qualified"] for item in validation)}',flush=True)
    return screens,validation


def verify():
    base.verify()
    generator=np.random.default_rng(42)
    count=1000
    prices=100*np.exp(np.cumsum(generator.normal(0,.018,(count*3,3)),axis=0))
    times=pd.date_range('2025-01-01',periods=count*3,freq='5min',tz='UTC')
    raw=SimpleNamespace(names=['BTC','ETH','SOL'],time=times,opens=prices,closes=prices*1.001)
    bars=SimpleNamespace(names=raw.names,time=times[::3],opens=prices[::3],closes=raw.closes[2::3],
                         highs=prices.reshape(count,3,-1).max(axis=1)*1.002,lows=prices.reshape(count,3,-1).min(axis=1)*.998,
                         volume=generator.uniform(30000,200000,(count,3)))
    features,eligible,names=extendedFeatures(bars)
    masks=eventMasks(features,names,eligible)
    shortBars=SimpleNamespace(names=bars.names,time=bars.time[:600],**{field:getattr(bars,field)[:600] for field in ('opens','closes','highs','lows','volume')})
    shorter,shortEligible,shortNames=extendedFeatures(shortBars)
    shortMasks=eventMasks(shorter,shortNames,shortEligible)
    np.testing.assert_array_equal(features[:600],shorter)
    for name in masks:
        np.testing.assert_array_equal(masks[name][:600],shortMasks[name])
        for distance in (1,2,3):
            if name!='any' and (masks[name][distance:]&masks[name][:-distance]).any():
                raise AssertionError('Repeated same event')
    fill=allowedFill(raw,bars)
    for decision in (1,49,599):
        expected=raw.opens[decision*3+1]*(1+base.stressSlip)<=bars.closes[decision-1]*1.005
        np.testing.assert_array_equal(fill[decision],expected)
    outcome,oracle=base.createLabels(raw,bars,families['patient48h'])
    for decision in (200,400):
        entry=raw.opens[decision*3+1,0]
        exitDecision=decision+192
        for offset in range(1,193):
            if bars.closes[decision+offset-1,0]/entry-1>=.03:
                exitDecision=decision+offset
                break
        factor=(1-base.stressSlip)*(1-base.fee)/((1+base.stressSlip)*(1+base.fee))
        np.testing.assert_allclose(outcome[decision,0],raw.opens[exitDecision*3+1,0]/entry*factor-1,atol=1e-7)
    print('PASS: V2 event eligibility, prefix invariance, price cap and long holding window',flush=True)


def run(directory,output):
    sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'walkForwardResearch'))
    import legacyReplay as legacy
    raw=legacy.readHistory(directory)
    bars=legacy.aggregate(raw,15)
    features,eligible,featureNames=extendedFeatures(bars)
    events=eventMasks(features,featureNames,eligible)
    fill=allowedFill(raw,bars)
    print({name:int(mask.sum()) for name,mask in events.items()},flush=True)
    trainingStart=base.indexAt(bars,'2025-01-01')
    validationBoundaries=[base.indexAt(bars,date) for date in ('2025-07-01','2025-10-01','2026-01-01')]
    testStart=validationBoundaries[-1]
    testEnd=len(bars.time)
    output.mkdir(parents=True,exist_ok=True)
    allScreens=[]
    allValidation=[]
    for name,rule in families.items():
        outcome,oracle=base.createLabels(raw,bars,rule)
        screens,validation=validateFamily(raw,bars,features,events,fill,outcome,oracle,rule,trainingStart,validationBoundaries,name)
        allScreens.extend(screens)
        allValidation.extend(validation)
    base.saveRows(output,'screeningV2.csv',allScreens)
    base.saveRows(output,'validationV2.csv',allValidation)
    qualified=[item for item in allValidation if item['qualified']]
    candidates=qualified or [item for item in allValidation if item['enoughTrades']] or allValidation
    selected=sorted(candidates,key=lambda item:(-item['weakestNet'],-item['totalNet'],item['family'],item['model'],item['event'],item['threshold'],item['gate']))[0]
    print('Frozen recipe before 2026 replay:',selected,flush=True)
    rule=families[selected['family']]
    outcome,oracle=base.createLabels(raw,bars,rule)
    boundaries=[base.indexAt(bars,date) for date in ('2026-01-01','2026-04-01','2026-07-01','2026-10-01')]+[testEnd]
    accounts={('stress',1,base.stressSlip):None,('normal',0,base.normalSlip):None}
    quarterly=[]
    diagnostics=[]
    for begin,stop in zip(boundaries,boundaries[1:]):
        trainingLeft=max(trainingStart,begin-365*96)
        models=fitModels(features,events['any'],fill,outcome,oracle,trainingLeft,begin,rule[0])
        predictions=predictModels(models,features,events['any'],begin,stop)
        scores,probabilities=selectedScores(*predictions[selected['model']],events[selected['event']][begin:stop])
        diagnostic=screenConfig(predictions,events,fill,outcome,begin,stop,rule,selected['model'],selected['event'],selected['threshold'],selected['gate'])
        diagnostics.append(dict(start=bars.time[begin].isoformat(),end=(bars.time[stop-1]+pd.Timedelta(minutes=15)).isoformat(),**diagnostic))
        for key,account in list(accounts.items()):
            scenario,delay,slippage=key
            before=base.capital if account is None else account['equity'][-1]
            tradesBefore=0 if account is None else len(account['trades'])
            account=base.replay(raw,bars,begin,stop,scores,probabilities,rule,selected['threshold'],selected['gate'],delay,slippage,account,stop==testEnd)
            accounts[key]=account
            quarterly.append(dict(scenario=scenario,start=bars.time[begin].isoformat(),end=(bars.time[stop-1]+pd.Timedelta(minutes=15)).isoformat(),
                                  trainedFrom=bars.time[trainingLeft].isoformat(),trainLabelDeadline=bars.time[begin].isoformat(),
                                  balanceBefore=before,balanceAfter=account['equity'][-1],net=account['equity'][-1]-before,tradesClosed=len(account['trades'])-tradesBefore))
            print(quarterly[-1],flush=True)
    summary=[]
    allTrades=[]
    equityRows=[]
    groups=legacy.buildSignals(bars)
    legacy.size=base.positionBudget
    for (scenario,delay,slippage),account in accounts.items():
        summary.append(dict(strategy='learnedPatternV2',period='2026-reusedEvaluation',scenario=scenario,positionBudget=base.positionBudget,
                            delayMinutes=delay*5,slippage=slippage,**base.stats(account)))
        allTrades.extend(dict(strategy='learnedPatternV2',scenario=scenario,**item) for item in account['trades'])
        baseline=legacy.episode(raw,bars,groups,lambda current:'Tail Bounce 12 priceCap',testStart,testEnd,delay,slippage)
        summary.append(dict(strategy='Tail Bounce 12 priceCap',period='2026-reusedEvaluation',scenario=scenario,positionBudget=base.positionBudget,
                            delayMinutes=delay*5,slippage=slippage,**legacy.stats(baseline)))
        allTrades.extend(dict(item,scenario=scenario) for item in baseline['trades'])
        for index in range(288,len(account['equity']),288):
            timestamp=raw.time[testStart*3+index-1]+pd.Timedelta(minutes=5)
            equityRows.append(dict(scenario=scenario,time=timestamp.isoformat(),learnedEquity=account['equity'][index],
                                   baselineEquity=baseline['equity'][index-1][1]))
    base.saveRows(output,'summaryV2.csv',summary)
    base.saveRows(output,'quartersV2.csv',quarterly)
    base.saveRows(output,'tradesV2.csv',allTrades)
    base.saveRows(output,'dailyEquityV2.csv',equityRows)
    base.saveRows(output,'signalDiagnosticsV2.csv',diagnostics)
    checkpointModels=fitModels(features,events['any'],fill,outcome,oracle,max(trainingStart,testEnd-365*96),testEnd,rule[0])
    modelPath=output/'researchCheckpointV2.joblib'
    joblib.dump(checkpointModels,modelPath,compress=3)
    metadata=dict(selected=selected,exitHorizonBars=rule[0],target=rule[1],stop=rule[2],features=featureNames,assets=raw.names,
                  validation='2025 Q3 and Q4, refit before each quarter; recipe screened using stressed outcome labels and then replayed with capital constraints',
                  evaluation='2026 Q1-Q4 reused after V1; quarterly refit on 365 trailing days, recipe frozen from 2025 validation; not pristine holdout',
                  models='Shallow boosted trees, L2 regularized linear model, average ensemble; train only price-dislocation events and simulated fill-eligible training rows; profitable-net classifier and elapsed-day recency weighting',
                  feesPerSide=base.fee,normalSlippagePerSide=base.normalSlip,stressSlippagePerSide=base.stressSlip,stressDelayMinutes=5,
                  positionBudget=base.positionBudget,initialCapital=base.capital,noLeverage=True,maximumPositions=3,
                  entryPriceCapPct=.5,minimumDayTurnover=2e6,
                  checkpointTrainedThrough=(bars.time[-1]+pd.Timedelta(minutes=15)).isoformat(),
                  checkpointFile=modelPath.name,qualifiedOn2025Validation=bool(selected['qualified']),
                  limitations='Retrospective repeated evaluation, no actual order-book history for simulated fills, no deployment approved by research.')
    (output/'recipeV2.json').write_text(json.dumps(metadata,indent=2)+'\n')
    print(summary,flush=True)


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
