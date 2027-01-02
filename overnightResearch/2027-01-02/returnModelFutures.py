import itertools
import json
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'fundingResearch'))
from fundingCarryResearch import load as loadCarry
from returnModelResearch import load, assets, makeFeatures, predict, qualified, periods, frictions

names = ('BTC','ETH','SOL')
capital = 1000.
fee = .0005


def replay(index, history, predictions, horizon, threshold, period, friction, directionMode):
    first,last = (int(index.searchsorted(pd.Timestamp(value,tz='UTC'))) for value in period)
    balance = peak = capital
    drawdown = fees = funding = 0.
    positions = {}
    profits = []
    longTrades = shortTrades = marginStress = 0
    for hour in range(first,last):
        for assetIndex, position in list(positions.items()):
            asset = names[assetIndex]
            quantity, entry, opened, entryFee, received = position
            values = history[asset]
            payment = -quantity*values['mark'][hour,0]*values['funding'][hour]
            balance += payment
            funding += payment
            received += payment
            positions[assetIndex] = (quantity,entry,opened,entryFee,received)
            if hour-opened >= horizon or hour == last-1:
                exitPrice = values['perp'][hour,0]*(1-np.sign(quantity)*friction)
                exitFee = abs(quantity)*exitPrice*fee
                profit = quantity*(exitPrice-entry)
                balance += profit-exitFee
                fees += exitFee
                profits.append(profit+received-entryFee-exitFee)
                longTrades += int(quantity>0)
                shortTrades += int(quantity<0)
                del positions[assetIndex]
        if hour%6 == 2 and hour-2 >= first and hour < last-1 and balance>500 and len(positions)<2:
            scores = predictions[hour-2]
            ranking = scores if directionMode=='long' else np.abs(scores)
            for assetIndex in np.argsort(np.where(np.isfinite(ranking),ranking,-np.inf))[::-1]:
                if len(positions)>=2:
                    break
                if assetIndex in positions or not np.isfinite(ranking[assetIndex]) or ranking[assetIndex]<threshold:
                    continue
                side = 1 if scores[assetIndex]>0 else -1
                budget = min(300.,balance*.3)
                price = history[names[assetIndex]]['perp'][hour,0]*(1+side*friction)
                quantity = side*budget/price
                entryFee = budget*fee
                balance -= entryFee
                fees += entryFee
                positions[assetIndex] = (quantity,price,hour,entryFee,0.)
        equity = worst = balance
        gross = 0.
        for assetIndex,position in positions.items():
            quantity,entry,*unused = position
            values = history[names[assetIndex]]
            close = values['perp'][hour,3]*(1-np.sign(quantity)*friction)
            adverse = values['mark'][hour,2 if quantity>0 else 1]
            equity += quantity*(close-entry)-abs(quantity)*close*fee
            worst += quantity*(adverse-entry)-abs(quantity)*adverse*fee
            gross += abs(quantity)*values['mark'][hour,3]
        if gross and worst<=.02*gross:
            marginStress += 1
            break
        peak = max(peak,equity)
        drawdown = max(drawdown,(peak-equity)/peak*100)
    gains = sum(value for value in profits if value>0)
    losses = -sum(value for value in profits if value<0)
    return dict(returnPct=round((balance/capital-1)*100,4),maxDrawdownPct=round(drawdown,4),trades=len(profits),wins=int(sum(value>0 for value in profits)),profitFactor=round(gains/losses,4) if losses else None,fees=round(fees,4),funding=round(funding,4),withoutBest=round(sum(profits)-max(profits,default=0),4),longTrades=longTrades,shortTrades=shortTrades,marginStress=marginStress)


def passed(score,minReturn,minTrades):
    return qualified(score,minReturn,minTrades) and score['marginStress']==0


def main():
    directory = pathlib.Path(sys.argv[1]) if len(sys.argv)>1 else pathlib.Path('carryData')
    index,spot = load(directory)
    carryIndex,history = loadCarry(directory)
    if not index.equals(carryIndex):
        raise ValueError('Mismatched prices')
    features,_ = makeFeatures(spot,index)
    features = features[:,[assets.index(asset) for asset in names],:]
    results = []
    for horizon in (6,24,72):
        forecasts = predict(index,history,features,horizon,market='perp',assetNames=names)
        ensemble = np.mean(np.stack(list(forecasts.values())),axis=0)
        for (family,predictions),threshold,directionMode in itertools.product((('boostPooled',forecasts['boostPooled']),('consensus',ensemble)),(.005,.010,.015),('long','both')):
            if family=='consensus':
                models = np.stack(list(forecasts.values()))
                predictions = np.where((models>0).all(axis=0)|(models<0).all(axis=0),predictions,np.nan)
            scores = {scenario:{name:replay(index,history,predictions,horizon,threshold,period,friction,directionMode) for name,period in periods.items()} for scenario,friction in frictions.items()}
            results.append(dict(policy=dict(family=family,horizon=horizon,threshold=threshold,directionMode=directionMode),scores=scores))
        print('Completed futures horizon',horizon,flush=True)
    selected = {}
    for family,directionMode in itertools.product(('boostPooled','consensus'),('long','both')):
        group = [result for result in results if result['policy']['family']==family and result['policy']['directionMode']==directionMode]
        training = [result for result in group if passed(result['scores']['stress']['calibration'],1,24)]
        best = max(training or group,key=lambda result:result['scores']['stress']['calibration']['returnPct'])
        name = family+'-'+directionMode
        selected[name] = dict(result=best,trainingPassed=len(training),passed=bool(training) and passed(best['scores']['stress']['validation'],1,36) and passed(best['scores']['stress']['retrospective'],3,60))
        print(name,best['policy'],'passed',selected[name]['passed'],'trainingPassed',len(training),[(period,best['scores']['stress'][period]['returnPct'],best['scores']['stress'][period]['maxDrawdownPct'],best['scores']['stress'][period]['trades']) for period in periods],flush=True)
    output = dict(configurations=len(results),periods=periods,assets=list(names),selected=selected,results=results)
    outputPath = pathlib.Path(sys.argv[2]) if len(sys.argv)>2 else pathlib.Path('returnModelFuturesResults.json')
    outputPath.write_text(json.dumps(output,separators=(',',':'),default=float))


if __name__=='__main__':
    main()
