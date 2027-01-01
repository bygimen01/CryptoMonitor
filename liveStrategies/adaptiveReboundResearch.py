import argparse
import json
import pathlib

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import coinAdaptiveResearch as replay
import marketDataLoader
import pulseRules as originalRules

periods=dict(train=('2025-01-01','2025-04-01'),calibration=('2025-04-01','2025-07-01'),validation=('2025-07-01','2026-01-01'),retrospective=('2026-01-01','2026-12-29'))
profiles=[dict(name='balanced',targetScale=5.,stopScale=4.,minimumTarget=.018,maximumTarget=.045,minimumStop=.015,maximumStop=.04,holdBars=144),dict(name='patient',targetScale=7.,stopScale=6.,minimumTarget=.025,maximumTarget=.065,minimumStop=.022,maximumStop=.06,holdBars=288),dict(name='wide',targetScale=6.,stopScale=9.,minimumTarget=.022,maximumTarget=.055,minimumStop=.035,maximumStop=.09,holdBars=288)]
thresholds=(-.003,-.001,0.,.0005,.002,.004,.006,.009)
positionBudget=100.
maxPositions=4


def marketFeatures(closes):
    panel=pd.DataFrame(closes)
    hourly=panel.pct_change(12,fill_method=None)
    fourHour=panel.pct_change(48,fill_method=None)
    return pd.DataFrame(dict(medianHour=hourly.median(axis=1,skipna=False),medianFourHour=fourHour.median(axis=1,skipna=False),breadthHour=(hourly>0).mean(axis=1).where(hourly.notna().all(axis=1)),btcHour=hourly['BTC'],btcFourHour=fourHour['BTC']))


def candidateFeatures(frame,market):
    close=frame.close
    previous=close.shift()
    trueRange=pd.concat([frame.high-frame.low,(frame.high-previous).abs(),(frame.low-previous).abs()],axis=1).max(axis=1)
    atr=trueRange.rolling(36).mean()/close
    recentLow=frame.low.rolling(3).min()
    recentHigh=frame.high.rolling(3).max()
    peak=frame.high.shift(3).rolling(48).max()
    depth=1-recentLow/peak
    volumeRatio=frame.volume.rolling(3).sum()/frame.volume.shift(3).rolling(96).mean().replace(0,np.nan)/3
    location=(close-recentLow)/(recentHigh-recentLow).replace(0,np.nan)
    impulse=(close/previous-1)/atr
    hourly=close.pct_change(12,fill_method=None)
    fourHour=close.pct_change(48,fill_method=None)
    daily=close.pct_change(288,fill_method=None)
    dailyVolume=frame.volume.rolling(288).sum()
    fast=close.rolling(12).mean()
    slow=close.rolling(48).mean()
    features=pd.DataFrame(dict(atr=atr,depth=depth,depthAtr=depth/atr,volumeRatio=np.log1p(volumeRatio.clip(upper=50)),location=location,impulse=impulse,hourly=hourly,fourHour=fourHour,daily=daily,relativeHour=hourly-market.medianHour,relativeFourHour=fourHour-market.medianFourHour,trend=fast/slow-1,turnover=np.log1p(dailyVolume),rebound=close/recentLow-1,shortReturn=close.pct_change(3,fill_method=None)))
    features=pd.concat([features,market],axis=1).replace([np.inf,-np.inf],np.nan)
    mask=(depth>=np.maximum(.022,3*atr))&(depth<=.22)&(location>=.60)&(impulse>=.25)&(close>frame.open)&(volumeRatio>=1.15)&(dailyVolume>=2e6)&(atr>=.001)&(atr<=.04)&features.notna().all(axis=1)
    edges=mask&~mask.shift(fill_value=False)
    return features.loc[edges].copy()


def loadData(directory):
    frames={}
    for asset in originalRules.assets:
        frame=marketDataLoader.loadMarketData(directory,asset,5,'spot',replay.warmupStart,periods['retrospective'][1])
        raw=frame[originalRules.columns[1:]].to_numpy(dtype=float)
        if not np.isfinite(raw).all() or np.any(raw[:,:4]<=0) or np.any(raw[:,4]<0) or np.any(raw[:,1]<np.maximum(raw[:,0],raw[:,3])) or np.any(raw[:,2]>np.minimum(raw[:,0],raw[:,3])):
            raise ValueError(f'Invalid historical OHLCV: {asset}')
        frames[asset]=frame
    market=marketFeatures({asset:frame.close for asset,frame in frames.items()})
    history={}
    candidates={}
    for asset,frame in frames.items():
        features=candidateFeatures(frame,market)
        history[asset]=dict(opening=frame.open.to_numpy(),close=frame.close.to_numpy())
        candidates[asset]=features
        print(f'{asset}: {len(features)} candidate signals',flush=True)
    return history,candidates


def eventRows(asset,prices,features,profile,period,scenario):
    first,last=replay.indexes(*period)
    spread,delay=(originalRules.normalHalfSpread,0) if scenario=='normal' else (originalRules.stressHalfSpread,1)
    indices=features.index.to_numpy(dtype=int)
    inPeriod=(indices>=first)&(indices+1+delay+profile['holdBars']+delay+1<last)
    indices=indices[inPeriod]
    matrix=features.loc[indices]
    volatility=matrix.atr.to_numpy()
    target=np.clip(volatility*profile['targetScale'],profile['minimumTarget'],profile['maximumTarget'])
    stop=np.clip(volatility*profile['stopScale'],profile['minimumStop'],profile['maximumStop'])
    entry=indices+1+delay
    reference=prices['opening'][entry]*(1+spread)
    eligible=(reference*(1+originalRules.slippage)<=prices['close'][indices]*1.005)&(reference>=prices['close'][indices]*(1-stop))
    exitIndex=entry+profile['holdBars']+delay
    reason=np.full(len(entry),'timeout',dtype='<U12')
    unresolved=eligible.copy()
    for offset in range(profile['holdBars']):
        if not unresolved.any():
            break
        observed=entry+offset
        sampled=prices['close'][observed]
        loss=sampled<=reference*(1-stop)
        gain=sampled>=reference*(1+target)
        triggered=unresolved&(loss|gain)
        exitIndex[triggered]=observed[triggered]+1+delay
        reason[triggered&loss]='stop'
        reason[triggered&~loss]='target'
        unresolved[triggered]=False
    fill=reference*(1+originalRules.slippage)
    exitFill=prices['opening'][exitIndex]*(1-spread)*(1-originalRules.slippage)
    net=exitFill*(1-originalRules.fee)/(fill*(1+originalRules.fee))-1
    net=np.where(eligible,net,0.)
    return dict(asset=asset,features=matrix.to_numpy(dtype=np.float32),indices=indices,entry=entry,exit=exitIndex,reference=reference,reason=reason,eligible=eligible,net=net)


def fitModels(rows):
    features=np.concatenate([row['features'] for row in rows])
    targets=np.concatenate([row['net'] for row in rows])
    if len(targets)<1000:
        raise ValueError('Insufficient model observations')
    models=dict(linear=make_pipeline(StandardScaler(),Ridge(alpha=200.)),tree=HistGradientBoostingRegressor(max_iter=100,max_leaf_nodes=15,min_samples_leaf=60,l2_regularization=2.,learning_rate=.07,random_state=42,early_stopping=False))
    for model in models.values():
        model.fit(features,targets)
    return models,len(targets)


def eventsFrom(rows,model,threshold):
    events=[]
    for row in rows:
        if not len(row['entry']):
            continue
        predictions=model.predict(row['features']) if model is not None else np.zeros(len(row['entry']))
        eligible=row['eligible']&(predictions>=threshold)
        for entry,score,exitIndex,reference,reason in zip(row['entry'][eligible],predictions[eligible],row['exit'][eligible],row['reference'][eligible],row['reason'][eligible]):
            events.append((int(entry),-float(score),row['asset'],int(exitIndex),float(reference),str(reason)))
    return events


def evaluate(history,rows,model,threshold,period,scenario):
    first,last=replay.indexes(*period)
    spread=originalRules.normalHalfSpread if scenario=='normal' else originalRules.stressHalfSpread
    events=eventsFrom(rows,model,threshold)
    originalBudget,originalPositions=replay.rules.positionBudget,replay.rules.maxPositions
    try:
        replay.rules.positionBudget=positionBudget
        replay.rules.maxPositions=maxPositions
        return replay.replay(history,events,first,last,spread)
    finally:
        replay.rules.positionBudget=originalBudget
        replay.rules.maxPositions=originalPositions


def passes(metrics,months):
    return metrics['trades']>=20*months and metrics['netPnl']>0 and metrics['maxDrawdownPct']<=10 and replay.profitFactorEnough(metrics,1.15)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    arguments=parser.parse_args()
    history,candidates=loadData(arguments.history)
    rows=[]
    modelCache={}
    baseline=[]
    for profile in profiles:
        def makeRows(period,scenario):
            return [eventRows(asset,history[asset],features,profile,period,scenario) for asset,features in candidates.items()]
        trainRows=makeRows(periods['train'],'stress')
        models,observations=fitModels(trainRows)
        modelCache[profile['name']]=models
        calibrationRows={scenario:makeRows(periods['calibration'],scenario) for scenario in ('normal','stress')}
        baseline.append(dict(profile=profile,calibration={scenario:evaluate(history,records,None,0.,periods['calibration'],scenario) for scenario,records in calibrationRows.items()}))
        for modelName,model in models.items():
            for threshold in thresholds:
                metrics={scenario:evaluate(history,records,model,threshold,periods['calibration'],scenario) for scenario,records in calibrationRows.items()}
                qualified=all(passes(value,3) for value in metrics.values())
                score=min(value['netPnl'] for value in metrics.values())-3*max(value['maxDrawdownPct'] for value in metrics.values())
                row=dict(profile=profile,model=modelName,threshold=threshold,trainingObservations=observations,calibration=metrics,calibrationQualified=qualified,score=round(score,6))
                rows.append(row)
                print(json.dumps(row),flush=True)
    selected=max(rows,key=lambda row:(row['calibrationQualified'],min(value['trades'] for value in row['calibration'].values())>=60,row['score']))
    profile=selected['profile']
    model=modelCache[profile['name']][selected['model']]
    for section in ('validation','retrospective'):
        selected[section]={scenario:evaluate(history,[eventRows(asset,history[asset],features,profile,periods[section],scenario) for asset,features in candidates.items()],model,selected['threshold'],periods[section],scenario) for scenario in ('normal','stress')}
    eligible=selected['calibrationQualified'] and all(passes(value,6) for value in selected['validation'].values()) and all(passes(value,12) for value in selected['retrospective'].values())
    report=dict(method='Predict stressed per-signal net return using causal OHLCV and cross-market features. Training Jan-Mar 2025; threshold and model selected only in Apr-Jun 2025; Jul-Dec 2025 temporal validation; 2026 reused retrospective. Full round trip fees, spread, slippage, delayed next open, price cap, dynamic ATR exits, no order depth archive.',periods=periods,assets=sorted(history),startingCapital=1000,positionBudget=positionBudget,maxPositions=maxPositions,qualifiedCount=sum(row['calibrationQualified'] for row in rows),eligibleForPaperReview=eligible,selected=selected,baseline=baseline,rows=rows)
    arguments.output.parent.mkdir(exist_ok=True,parents=True)
    arguments.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:value for key,value in report.items() if key!='rows'},indent=2),flush=True)


if __name__=='__main__':
    main()
