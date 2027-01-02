import itertools
import json
import pathlib
import sys

import numpy as np
import pandas as pd

from returnModelResearch import load, assets, makeFeatures, predict, replay, qualified, periods, frictions


def adaptiveForecasts(index, history, forecasts, horizon):
    length = len(index)
    models = np.stack(list(forecasts.values()))
    with np.errstate(invalid='ignore'):
        ensemble = np.mean(models,axis=0)
        consensus = np.where(np.sum(models>0,axis=0)==3,ensemble,np.nan)
    opens = np.column_stack([history[asset]['spot'][:,0] for asset in assets])
    closes = pd.DataFrame({asset:history[asset]['spot'][:,3] for asset in assets})
    marketBreadth = (closes>closes.rolling(168).mean()).mean(axis=1).to_numpy()
    bitcoinTrend = (closes['BTC']>closes['BTC'].rolling(168).mean()).to_numpy()
    marketGate = np.where((marketBreadth>=.5)[:,None]&bitcoinTrend[:,None],ensemble,np.nan)
    actual = np.full_like(ensemble,np.nan)
    actual[:-horizon-2] = opens[horizon+2:]/opens[2:-horizon]-1
    error = actual-ensemble
    settledError = pd.DataFrame(error).shift(horizon+3)
    bias = settledError.rolling(30*24,min_periods=7*24).mean().clip(-.025,.025).to_numpy()
    correction = ensemble+bias
    spread = np.std(models,axis=0)
    confidence = correction-.5*spread
    return dict(consensus=consensus,marketGate=marketGate,onlineCorrection=confidence)


def main():
    directory = pathlib.Path(sys.argv[1]) if len(sys.argv)>1 else pathlib.Path('carryData')
    index,history = load(directory)
    features,_ = makeFeatures(history,index)
    results = []
    for horizon in tuple(int(value) for value in sys.argv[3:]) if len(sys.argv)>3 else (24,72):
        forecasts = predict(index,history,features,horizon)
        for (family,predictions),threshold in itertools.product(adaptiveForecasts(index,history,forecasts,horizon).items(),(.005,.010,.015)):
            scores = {scenario:{name:replay(index,history,predictions,horizon,threshold,period,friction) for name,period in periods.items()} for scenario,friction in frictions.items()}
            results.append(dict(policy=dict(family=family,horizon=horizon,threshold=threshold),scores=scores))
        print('Completed adaptive horizon',horizon,flush=True)
    selected = {}
    for family in ('consensus','marketGate','onlineCorrection'):
        group = [result for result in results if result['policy']['family']==family]
        training = [result for result in group if qualified(result['scores']['stress']['calibration'],1,24)]
        best = max(training or group,key=lambda result:result['scores']['stress']['calibration']['returnPct'])
        selected[family] = dict(result=best,trainingPassed=len(training),passed=bool(training) and qualified(best['scores']['stress']['validation'],1,36) and qualified(best['scores']['stress']['retrospective'],3,60))
        print(family,best['policy'],'passed',selected[family]['passed'],'trainingPassed',len(training),[(name,best['scores']['stress'][name]['returnPct'],best['scores']['stress'][name]['maxDrawdownPct'],best['scores']['stress'][name]['trades']) for name in periods],flush=True)
    output = dict(configurations=len(results),periods=periods,assets=list(assets),selected=selected,results=results)
    outputPath = pathlib.Path(sys.argv[2]) if len(sys.argv)>2 else pathlib.Path('returnModelAdaptiveResults.json')
    outputPath.write_text(json.dumps(output,separators=(',',':'),default=float))


if __name__=='__main__':
    main()
