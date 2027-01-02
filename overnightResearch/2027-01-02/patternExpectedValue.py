import itertools
import json
import pathlib
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import patternClassifierResearch as spot
import patternClassifierFutures as futures


def expectedScores(index,hours,matrix,exits,profits):
    scores = {family:np.full(len(hours),np.nan) for family in ('ridgeNet','boostNet','conservativeNet')}
    dates = pd.date_range('2025-03-01','2026-12-01',freq='MS',tz='UTC')
    for startDate,endDate in zip(dates[:-1],dates[1:]):
        start,end = index.searchsorted(startDate),index.searchsorted(endDate)
        train = (hours>=max(168,start-180*24))&(hours<start)&(exits>=0)&(exits<start)&np.isfinite(profits)
        test = (hours>=start)&(hours<end)
        if train.sum()<100 or not test.any():
            continue
        values = matrix[train]
        targets = profits[train]
        ridge = make_pipeline(StandardScaler(),Ridge(alpha=150.)).fit(values,targets)
        boost = HistGradientBoostingRegressor(max_iter=60,max_leaf_nodes=7,min_samples_leaf=50,l2_regularization=2.,learning_rate=.06,random_state=42).fit(values,targets)
        ridgePrediction = ridge.predict(matrix[test])
        boostPrediction = boost.predict(matrix[test])
        scores['ridgeNet'][test] = ridgePrediction
        scores['boostNet'][test] = boostPrediction
        scores['conservativeNet'][test] = np.minimum(ridgePrediction,boostPrediction)
    return scores


def main():
    directory = pathlib.Path(sys.argv[1]) if len(sys.argv)>1 else pathlib.Path('carryData')
    index,spotHistory = spot.load(directory)
    carryIndex,futuresHistory = futures.loadCarry(directory)
    if not index.equals(carryIndex):
        raise ValueError('Mismatched data')
    results = []
    for market in ('spot','futures'):
        history = spotHistory if market=='spot' else futuresHistory
        hours,assetIndexes,patternIndexes,matrix = spot.eventData(index,history) if market=='spot' else futures.eventData(index,spotHistory,history)
        for exitName,policy in spot.exitPolicies.items():
            outcomes = {scenario:(spot.tradeOutcomes(history,hours,assetIndexes,policy,friction) if market=='spot' else futures.outcomes(history,hours,assetIndexes,patternIndexes,policy,friction)) for scenario,friction in spot.frictions.items()}
            scores = expectedScores(index,hours,matrix,outcomes['stress'][1],outcomes['stress'][2])
            for family,threshold,risk in itertools.product(scores,(0.,.003,.006),('fixed','adaptive')):
                replay = spot.replay if market=='spot' else futures.replay
                values = {scenario:{name:replay(index,history,hours,assetIndexes,patternIndexes,outcomes[scenario],scores[family],threshold,period,friction,risk) for name,period in spot.periods.items()} for scenario,friction in spot.frictions.items()}
                results.append(dict(policy=dict(market=market,family=family,exit=exitName,threshold=threshold,risk=risk),scores=values))
            print('Completed expected value',market,exitName,flush=True)
    selected = {}
    for market,family in itertools.product(('spot','futures'),('ridgeNet','boostNet','conservativeNet')):
        group = [result for result in results if result['policy']['family']==family and result['policy']['market']==market]
        qualifies = spot.qualified if market=='spot' else futures.passed
        training = [result for result in group if qualifies(result['scores']['stress']['calibration'],1,24)]
        best = max(training or group,key=lambda result:result['scores']['stress']['calibration']['returnPct'])
        name = market+'-'+family
        selected[name] = dict(result=best,trainingPassed=len(training),passed=bool(training) and qualifies(best['scores']['stress']['validation'],1,36) and qualifies(best['scores']['stress']['retrospective'],3,60))
        print(name,best['policy'],'passed',selected[name]['passed'],'trainingPassed',len(training),[(period,best['scores']['stress'][period]['returnPct'],best['scores']['stress'][period]['maxDrawdownPct'],best['scores']['stress'][period]['trades']) for period in spot.periods],flush=True)
    output = dict(configurations=len(results),periods=spot.periods,selected=selected,results=results)
    outputPath = pathlib.Path(sys.argv[2]) if len(sys.argv)>2 else pathlib.Path('patternExpectedValueResults.json')
    outputPath.write_text(json.dumps(output,separators=(',',':'),default=float))


if __name__=='__main__':
    main()
