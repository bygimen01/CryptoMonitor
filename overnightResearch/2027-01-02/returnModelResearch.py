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

from overnightFlowResearch import load, assets

periods = {'calibration': ('2025-03-01', '2025-07-01'), 'validation': ('2025-07-01', '2026-01-01'), 'retrospective': ('2026-01-01', '2026-12-01')}
fee = .002
frictions = {'normal': .001, 'stress': .003}
capital = 1000.


def makeFeatures(history, index):
    closes = pd.DataFrame({asset: history[asset]['spot'][:, 3] for asset in assets})
    logPrices = np.log(closes)
    returns = logPrices.diff()
    breadth = (closes > closes.rolling(168).mean()).mean(axis=1)
    marketReturn = logPrices.diff(24).mean(axis=1)
    features = []
    for asset in assets:
        opening, high, low, close, volume, buy = map(pd.Series, history[asset]['spot'].T)
        assetReturn = returns[asset]
        volatility = assetReturn.rolling(24).std()
        flow = 2 * buy / volume - 1
        values = {f'return{window}': logPrices[asset].diff(window) for window in (1, 3, 6, 12, 24, 72, 168)}
        values.update({f'volatility{window}': assetReturn.rolling(window).std() for window in (6, 24, 72, 168)})
        values.update(rangeRatio=(high-low)/close, body=(close-opening)/opening, wick=(close-low)/(high-low).replace(0, np.nan), logVolume=np.log(volume/volume.rolling(72).median()), flow=flow, flow6=flow.rolling(6).mean(), flow24=flow.rolling(24).mean(), relative24=logPrices[asset].diff(24)-marketReturn, relative72=logPrices[asset].diff(72)-logPrices.diff(72).mean(axis=1), market24=marketReturn, market72=logPrices.diff(72).mean(axis=1), btc6=logPrices['BTC'].diff(6), btc24=logPrices['BTC'].diff(24), breadth=breadth, zPrice=(logPrices[asset]-logPrices[asset].rolling(72).mean())/logPrices[asset].rolling(72).std(), drawdown=close/close.rolling(168).max()-1, hourSin=np.sin(index.hour*2*np.pi/24), hourCos=np.cos(index.hour*2*np.pi/24))
        features.append(pd.DataFrame(values).replace([np.inf,-np.inf], np.nan).to_numpy())
    return np.stack(features, axis=1), logPrices.diff(24).to_numpy()


def learner(family):
    if family == 'ridgeIndividual':
        return make_pipeline(StandardScaler(), Ridge(alpha=100.))
    return HistGradientBoostingRegressor(max_iter=45, max_leaf_nodes=7, min_samples_leaf=50, l2_regularization=2., learning_rate=.07, random_state=41)


def predict(index, history, features, horizon, market='spot', assetNames=assets):
    length, count, dimensions = features.shape
    opens = np.column_stack([history[asset][market][:,0] for asset in assetNames])
    labels = np.full((length,count), np.nan)
    labels[:-horizon-2] = opens[horizon+2:] / opens[2:-horizon] - 1
    forecasts = {family: np.full((length,count), np.nan) for family in ('ridgeIndividual','boostIndividual','boostPooled')}
    dates = pd.date_range('2025-03-01','2026-12-01',freq='MS',tz='UTC')
    for startDate, endDate in zip(dates[:-1],dates[1:]):
        start, end = index.searchsorted(startDate), index.searchsorted(endDate)
        trainEnd = start-horizon-2
        trainStart = max(168, start-180*24)
        trainHours = np.arange(trainStart,trainEnd,3)
        if trainHours.size < 200:
            raise ValueError('Insufficient training history')
        trainValues = features[trainHours]
        trainTargets = labels[trainHours]
        testValues = features[start:end]
        for family in forecasts:
            if family == 'boostPooled':
                values = trainValues.reshape(-1, dimensions)
                targets = trainTargets.reshape(-1)
                valid = np.isfinite(values).all(axis=1)&np.isfinite(targets)
                model = learner(family).fit(values[valid],targets[valid])
                test = testValues.reshape(-1,dimensions)
                usable = np.isfinite(test).all(axis=1)
                predictions = np.full(len(test),np.nan)
                predictions[usable] = model.predict(test[usable])
                forecasts[family][start:end] = predictions.reshape(-1,count)
            else:
                for assetIndex in range(count):
                    values = trainValues[:,assetIndex,:]
                    targets = trainTargets[:,assetIndex]
                    valid = np.isfinite(values).all(axis=1)&np.isfinite(targets)
                    model = learner(family).fit(values[valid], targets[valid])
                    test = testValues[:,assetIndex,:]
                    usable = np.isfinite(test).all(axis=1)
                    forecasts[family][start:end,assetIndex][usable] = model.predict(test[usable])
    return forecasts


def replay(index, history, predictions, horizon, threshold, period, friction):
    first,last = (int(index.searchsorted(pd.Timestamp(value,tz='UTC'))) for value in period)
    opens = np.column_stack([history[asset]['spot'][:,0] for asset in assets])
    closes = np.column_stack([history[asset]['spot'][:,3] for asset in assets])
    cash = peak = capital
    drawdown = fees = 0.
    positions = {}
    profits = []
    counts = dict.fromkeys(assets,0)
    for hour in range(first,last):
        for assetIndex, position in list(positions.items()):
            quantity, entry, opened, spent = position
            if hour-opened >= horizon or hour == last-1:
                proceeds = quantity*opens[hour,assetIndex]*(1-friction)
                exitFee = proceeds*fee
                cash += proceeds-exitFee
                fees += exitFee
                profits.append(proceeds-exitFee-spent)
                counts[assets[assetIndex]] += 1
                del positions[assetIndex]
        if hour%6 == 2 and hour-2 >= first and hour < last-1 and len(positions) < 2 and cash >= 101:
            scores = predictions[hour-2]
            for assetIndex in np.argsort(np.where(np.isfinite(scores),scores,-np.inf))[::-1]:
                if len(positions)>=2 or cash<101:
                    break
                if assetIndex in positions or not np.isfinite(scores[assetIndex]) or scores[assetIndex] < threshold:
                    continue
                spent = min(300.,cash)
                purchase = spent/(1+fee)
                entry = opens[hour,assetIndex]*(1+friction)
                quantity = purchase/entry
                cash -= spent
                fees += purchase*fee
                positions[assetIndex] = (quantity,entry,hour,spent)
        equity = cash + sum(position[0]*closes[hour,assetIndex]*(1-friction)*(1-fee) for assetIndex,position in positions.items())
        peak = max(peak,equity)
        drawdown = max(drawdown,(peak-equity)/peak*100)
    gains = sum(value for value in profits if value>0)
    losses = -sum(value for value in profits if value<0)
    return dict(returnPct=round((cash/capital-1)*100,4),maxDrawdownPct=round(drawdown,4),trades=len(profits),wins=int(sum(value>0 for value in profits)),profitFactor=round(gains/losses,4) if losses else None,fees=round(fees,4),withoutBest=round(sum(profits)-max(profits,default=0),4),assetTrades=counts)


def qualified(score, minimumReturn, minimumTrades):
    return bool(score['returnPct']>=minimumReturn and score['maxDrawdownPct']<=20 and score['trades']>=minimumTrades and score['withoutBest']>0 and score['profitFactor'] is not None and score['profitFactor']>=1.15)


def main():
    directory = pathlib.Path(sys.argv[1]) if len(sys.argv)>1 else pathlib.Path('carryData')
    index,history = load(directory)
    features,dailyReturn = makeFeatures(history,index)
    results = []
    for horizon in (6,24,72):
        forecasts = predict(index,history,features,horizon)
        forecasts['ruleMomentum'] = dailyReturn*.25
        forecasts['ruleReversal'] = -dailyReturn*.25
        for family, threshold in itertools.product(forecasts,(.005,.010,.015)):
            predictions = forecasts[family]
            scores = {scenario:{name:replay(index,history,predictions,horizon,threshold,period,friction) for name,period in periods.items()} for scenario,friction in frictions.items()}
            results.append(dict(policy=dict(family=family,horizon=horizon,threshold=threshold),scores=scores))
        print('Completed horizon',horizon,flush=True)
    selected = {}
    for family in ('ridgeIndividual','boostIndividual','boostPooled','ruleMomentum','ruleReversal'):
        group = [result for result in results if result['policy']['family']==family]
        training = [result for result in group if qualified(result['scores']['stress']['calibration'],1,24)]
        best = max(training or group,key=lambda result:result['scores']['stress']['calibration']['returnPct'])
        selected[family] = dict(result=best,trainingPassed=len(training),passed=bool(training) and qualified(best['scores']['stress']['validation'],1,36) and qualified(best['scores']['stress']['retrospective'],3,60))
        print(family, best['policy'], 'passed',selected[family]['passed'], 'trainingPassed',len(training),[(name,best['scores']['stress'][name]['returnPct'],best['scores']['stress'][name]['maxDrawdownPct'],best['scores']['stress'][name]['trades']) for name in periods],flush=True)
    output = dict(configurations=len(results),periods=periods,assets=list(assets),selected=selected,results=results)
    outputPath = pathlib.Path(sys.argv[2]) if len(sys.argv)>2 else pathlib.Path('returnModelResults.json')
    outputPath.write_text(json.dumps(output,separators=(',',':'),default=float))


if __name__=='__main__':
    main()
