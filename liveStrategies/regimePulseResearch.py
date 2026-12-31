import argparse
import json
import pathlib

import numpy as np
import pandas as pd

import coinAdaptiveResearch as replay
import pulseRules as rules
import marketDataLoader


def marketFeatures(closes):
    panel=pd.DataFrame(closes)
    returns=panel.pct_change(12,fill_method=None)
    trend=panel.pct_change(48,fill_method=None)
    return dict(breadth=(returns>0).mean(axis=1).where(returns.notna().all(axis=1)),
                median=returns.median(axis=1,skipna=False),
                trendBreadth=(trend>0).mean(axis=1).where(trend.notna().all(axis=1)),
                btc=returns['BTC'],btcTrend=trend['BTC'])


def signalFamilies(frame,market):
    features=rules.features(frame)
    close=frame.close
    atr=features['atr']
    hourly=close.pct_change(12,fill_method=None)
    relative=hourly-market['median']
    fourHour=close.pct_change(48,fill_method=None)
    bullish=(market['breadth']>=.55)&(market['trendBreadth']>=.55)&(market['btcTrend']>0)
    recovery=(market['breadth']>=.45)&(market['median']>=market['median'].shift(3))&(market['btc']>-.008)
    baseline=rules.signalScores(features,replay.baselineParameters)
    confirmed=(features['common'])&(close>features['previousHigh'])&(features['location']>=.65)&(features['volumeRatio']>=1.1)
    shock=confirmed&(relative<=-.012)&(features['depth']>=.018)&(features['impulse']>=.45)&(close>=features['trend']*.94)
    reload=confirmed&(fourHour>=.012)&(relative>=-.008)&(features['fast']>features['slow'])&(features['depth']>=np.maximum(.008,2.5*atr))&(features['depth']<=.045)
    score=(features['depth']/atr+features['impulse']+.25*features['volumeRatio'].clip(upper=4))
    strength=(fourHour/atr+features['impulse']+.25*features['volumeRatio'].clip(upper=4))
    edges=lambda mask,values: values.where(mask&~mask.shift(fill_value=False))
    return dict(baseline=baseline,bullReclaim=baseline.where(bullish),recoveryReclaim=baseline.where(recovery),
                relativeShock=edges(shock&recovery,score),bullishShock=edges(shock&bullish,score),
                trendReload=edges(reload&bullish,strength),relativeReload=edges(reload&recovery,strength))


def configurations():
    candidates=[dict(family=family,target=target,stop=stop,holdBars=hold,sensitivity=3.5)
                for family in ('bullReclaim','recoveryReclaim','relativeShock','bullishShock','trendReload','relativeReload')
                for target,stop,hold in ((.022,.014,36),(.035,.022,72),(.05,.03,144))]
    return [dict(replay.baselineParameters,family='baseline'),*candidates]


def loadData(directory,policies):
    frames={}
    failures={}
    for asset in rules.assets:
        try:
            frame=marketDataLoader.loadMarketData(directory,asset,5,'spot',replay.warmupStart,replay.boundaries[-1])
            raw=frame[rules.columns[1:]].to_numpy(dtype=float)
            if not np.all(np.isfinite(raw)) or np.any(raw[:,:4]<=0) or np.any(raw[:,4]<0):
                raise ValueError('Invalid prices or volume')
            if np.any(raw[:,1]<np.maximum(raw[:,0],raw[:,3])) or np.any(raw[:,2]>np.minimum(raw[:,0],raw[:,3])):
                raise ValueError('Invalid OHLC')
            frames[asset]=frame
        except Exception as error:
            failures[asset]=str(error)
    if len(frames)<20 or 'BTC' not in frames:
        raise RuntimeError(f'Insufficient history: {failures}')
    market=marketFeatures({asset:frame.close for asset,frame in frames.items()})
    history={}
    signals={}
    for asset,frame in frames.items():
        families={name:values.to_numpy(dtype=np.float32) for name,values in signalFamilies(frame,market).items()}
        history[asset]=dict(opening=frame.open.to_numpy(),close=frame.close.to_numpy())
        signals[asset]=[families[policy['family']] for policy in policies]
    return history,signals,failures


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    options=parser.parse_args()
    policies=configurations()
    history,signals,failures=loadData(options.history,policies)
    rows=[]
    for policyIndex,policy in enumerate(policies):
        profiles={asset:policyIndex for asset in history}
        train,validation,stress=replay.trainingMetrics(history,signals,policies,profiles)
        rank=replay.resultRank(train,validation,stress,120,15,1.3)
        rows.append(dict(index=policyIndex,parameters=policy,train=train,validation=validation,validationStress=stress,rank=rank))
        print(json.dumps(rows[-1]),flush=True)
    selected=max(rows[1:],key=lambda row:(row['rank']['qualified'],row['rank']['active'],row['rank']['score']))
    for row in (rows[0],selected):
        profiles={asset:row['index'] for asset in history}
        row['retrospective2026']={scenario:replay.evaluate(history,signals,policies,profiles,replay.boundaries[2],replay.boundaries[-1],scenario) for scenario in ('normal','stress')}
    retrospective=selected['retrospective2026']['stress']
    eligible=selected['rank']['qualified'] and retrospective['returnPct']>0 and retrospective['trades']>=120 and retrospective['maxDrawdownPct']<=15 and replay.profitFactorEnough(retrospective,1.3)
    report=dict(method='Closed five-minute candles, causal market panel, next-open replay, fixed exit policies, 2025 ranking, reused 2026 retrospective',
                assets=sorted(history),failures=failures,periods=replay.boundaries,selected=selected,baseline=rows[0],eligibleForPaperReview=eligible,policies=rows)
    options.output.parent.mkdir(parents=True,exist_ok=True)
    options.output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(dict(selected=selected,baseline=rows[0],eligibleForPaperReview=eligible)),flush=True)


if __name__=='__main__':
    main()
