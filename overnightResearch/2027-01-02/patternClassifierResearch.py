import itertools
import json
import pathlib
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from returnModelResearch import load, assets, makeFeatures, periods, frictions, fee, capital, qualified

patterns = ('rebound','breakout','pullback','volumeShock')
exitPolicies = {'fast':(.018,.012,12),'balanced':(.035,.020,36),'wide':(.055,.030,72)}


def eventData(index,history):
    features,_ = makeFeatures(history,index)
    frames = []
    for assetIndex,asset in enumerate(assets):
        opening,high,low,close,volume,buy = map(pd.Series,history[asset]['spot'].T)
        ret6 = close.pct_change(6)
        ret24 = close.pct_change(24)
        body = close/opening-1
        wick = (close-low)/(high-low).replace(0,np.nan)
        volumeRatio = volume/volume.shift(1).rolling(72).median()
        flow = 2*buy/volume-1
        trend = close>close.rolling(168).mean()
        masks = [(ret6<=-.012)&(body>0)&(wick>.6), (close>high.shift(1).rolling(24).max())&(volumeRatio>=1.15), trend&(ret6<=-.008)&(body>0)&(flow>0), (volumeRatio>=2)&(ret24<=-.025)&(wick>=.55)]
        flag = np.column_stack(masks)
        eligible = flag.any(axis=1)&np.isfinite(features[:,assetIndex,:]).all(axis=1)
        for signalHour in np.flatnonzero(eligible):
            patternIndex = int(np.flatnonzero(flag[signalHour])[0])
            frames.append((signalHour,assetIndex,patternIndex,features[signalHour,assetIndex],flag[signalHour].astype(float)))
    frames.sort(key=lambda row:(row[0],row[1]))
    hours = np.array([row[0] for row in frames],dtype=int)
    assetIndexes = np.array([row[1] for row in frames],dtype=int)
    patternIndexes = np.array([row[2] for row in frames],dtype=int)
    matrix = np.column_stack([np.stack([row[3] for row in frames]),np.stack([row[4] for row in frames]),np.eye(len(assets))[assetIndexes]])
    return hours,assetIndexes,patternIndexes,matrix


def tradeOutcomes(history,hours,assetIndexes,policy,friction):
    target,stop,hold = policy
    opens = np.column_stack([history[asset]['spot'][:,0] for asset in assets])
    closes = np.column_stack([history[asset]['spot'][:,3] for asset in assets])
    entries = hours+2
    exits = np.full(len(hours),-1,dtype=int)
    profits = np.full(len(hours),np.nan)
    entryPrices = np.full(len(hours),np.nan)
    valid = entries+hold<len(opens)
    for eventIndex in np.flatnonzero(valid):
        entry = entries[eventIndex]
        assetIndex = assetIndexes[eventIndex]
        price = opens[entry,assetIndex]*(1+friction)
        entryPrices[eventIndex] = price
        relative = closes[entry:entry+hold,assetIndex]/price-1
        reached = np.flatnonzero((relative>=target)|(relative<=-stop))
        exitHour = entry+int(reached[0])+1 if len(reached) else entry+hold
        exits[eventIndex] = exitHour
        profits[eventIndex] = opens[exitHour,assetIndex]*(1-friction)*(1-fee)/(price*(1+fee))-1
    return entries,exits,profits,entryPrices


def fitScores(index,hours,patternIndexes,matrix,exits,profits,patternNames=patterns):
    names = ('patternAverage','logistic','boost','perPattern','consensus')
    scores = {name:np.full(len(hours),np.nan) for name in names}
    dates = pd.date_range('2025-03-01','2026-12-01',freq='MS',tz='UTC')
    for startDate,endDate in zip(dates[:-1],dates[1:]):
        start,end = index.searchsorted(startDate),index.searchsorted(endDate)
        train = (hours>=max(168,start-180*24))&(hours<start)&(exits>=0)&(exits<start)&np.isfinite(profits)
        test = (hours>=start)&(hours<end)
        if train.sum()<100 or not test.any():
            continue
        training = matrix[train]
        labels = (profits[train]>0).astype(int)
        if len(np.unique(labels))<2:
            continue
        logistic = make_pipeline(StandardScaler(),LogisticRegression(C=.1,max_iter=300)).fit(training,labels)
        boosting = HistGradientBoostingClassifier(max_iter=55,max_leaf_nodes=7,min_samples_leaf=40,l2_regularization=2.,learning_rate=.06,random_state=42).fit(training,labels)
        testing = matrix[test]
        logisticProb = logistic.predict_proba(testing)[:,1]
        boostingProb = boosting.predict_proba(testing)[:,1]
        testIndexes = np.flatnonzero(test)
        for patternIndex in range(len(patternNames)):
            selectedTrain = train&(patternIndexes==patternIndex)
            if selectedTrain.sum()<35:
                continue
            trainPnl = profits[selectedTrain]
            positive = trainPnl[trainPnl>0]
            negative = trainPnl[trainPnl<=0]
            if len(positive)<5 or len(negative)<5:
                continue
            gain,loss = float(np.mean(positive)),float(np.mean(negative))
            sub = patternIndexes[test]==patternIndex
            indexes = testIndexes[sub]
            scores['patternAverage'][indexes] = np.mean(trainPnl)
            for name,probabilities in (('logistic',logisticProb),('boost',boostingProb),('consensus',np.minimum(logisticProb,boostingProb))):
                scores[name][indexes] = probabilities[sub]*gain+(1-probabilities[sub])*loss
            individual = make_pipeline(StandardScaler(),LogisticRegression(C=.1,max_iter=300)).fit(matrix[selectedTrain],(trainPnl>0).astype(int))
            probability = individual.predict_proba(matrix[indexes])[:,1] if len(indexes) else np.array([])
            scores['perPattern'][indexes] = probability*gain+(1-probability)*loss
    return scores


def replay(index,history,hours,assetIndexes,patternIndexes,outcomes,scores,threshold,period,friction,risk):
    first,last = (int(index.searchsorted(pd.Timestamp(value,tz='UTC'))) for value in period)
    entries,exits,profits,entryPrices = outcomes
    opens = np.column_stack([history[asset]['spot'][:,0] for asset in assets])
    closes = np.column_stack([history[asset]['spot'][:,3] for asset in assets])
    cash = peak = capital
    drawdown = fees = 0.
    positions = {}
    result = []
    patternTrades = dict.fromkeys(patterns,0)
    eventStart = int(np.searchsorted(entries,first+2))
    eventEnd = int(np.searchsorted(entries,last-1))
    for hour in range(first,last):
        for assetIndex,position in list(positions.items()):
            quantity,spent,eventIndex = position
            if hour==min(exits[eventIndex],last-1):
                proceeds = quantity*opens[hour,assetIndex]*(1-friction)
                closingFee = proceeds*fee
                cash += proceeds-closingFee
                fees += closingFee
                result.append(proceeds-closingFee-spent)
                patternTrades[patterns[patternIndexes[eventIndex]]] += 1
                del positions[assetIndex]
        while eventStart<eventEnd and entries[eventStart]<hour:
            eventStart += 1
        nextEvent = eventStart
        while nextEvent<eventEnd and entries[nextEvent]==hour:
            nextEvent += 1
        if len(positions)<2 and cash>=100 and hour<last-1:
            selected = sorted(range(eventStart,nextEvent),key=lambda eventIndex: scores[eventIndex] if np.isfinite(scores[eventIndex]) else -np.inf,reverse=True)
            for eventIndex in selected:
                assetIndex = assetIndexes[eventIndex]
                score = scores[eventIndex]
                if len(positions)>=2 or cash<100:
                    break
                if assetIndex in positions or not np.isfinite(score) or score<threshold or exits[eventIndex]<0:
                    continue
                budget = 300. if risk=='fixed' else 150.+150.*float(np.clip(score/.012,0,1))
                spent = min(budget,cash)
                purchase = spent/(1+fee)
                quantity = purchase/entryPrices[eventIndex]
                cash -= spent
                fees += purchase*fee
                positions[assetIndex] = (quantity,spent,eventIndex)
        eventStart = nextEvent
        equity = cash+sum(position[0]*closes[hour,assetIndex]*(1-friction)*(1-fee) for assetIndex,position in positions.items())
        peak = max(peak,equity)
        drawdown = max(drawdown,(peak-equity)/peak*100)
    gains = sum(value for value in result if value>0)
    losses = -sum(value for value in result if value<0)
    return dict(returnPct=round((cash/capital-1)*100,4),maxDrawdownPct=round(drawdown,4),trades=len(result),wins=int(sum(value>0 for value in result)),profitFactor=round(gains/losses,4) if losses else None,fees=round(fees,4),withoutBest=round(sum(result)-max(result,default=0),4),patternTrades=patternTrades)


def main():
    directory = pathlib.Path(sys.argv[1]) if len(sys.argv)>1 else pathlib.Path('carryData')
    index,history = load(directory)
    hours,assetIndexes,patternIndexes,matrix = eventData(index,history)
    counts = {pattern:int(sum(patternIndexes==patternIndex)) for patternIndex,pattern in enumerate(patterns)}
    print('Events',len(hours),counts,flush=True)
    results = []
    diagnostics = {}
    for exitName,policy in exitPolicies.items():
        outcomes = {scenario:tradeOutcomes(history,hours,assetIndexes,policy,friction) for scenario,friction in frictions.items()}
        stress = outcomes['stress']
        scores = fitScores(index,hours,patternIndexes,matrix,stress[1],stress[2])
        diagnostics[exitName] = {pattern:dict(events=int(np.sum((patternIndexes==patternIndex)&np.isfinite(stress[2]))),positive=int(np.sum((patternIndexes==patternIndex)&(stress[2]>0)))) for patternIndex,pattern in enumerate(patterns)}
        configurations = [(family,threshold,risk) for family,threshold,risk in itertools.product(scores,(0.,.003,.006),('fixed','adaptive'))] + [('unfiltered',0.,'fixed')]
        scores['unfiltered'] = np.zeros(len(hours))
        for family,threshold,risk in configurations:
            values = {scenario:{name:replay(index,history,hours,assetIndexes,patternIndexes,outcomes[scenario],scores[family],threshold,period,friction,risk) for name,period in periods.items()} for scenario,friction in frictions.items()}
            results.append(dict(policy=dict(family=family,exit=exitName,threshold=threshold,risk=risk),scores=values))
        print('Completed',exitName,flush=True)
    selected = {}
    for family in ('patternAverage','logistic','boost','perPattern','consensus','unfiltered'):
        group = [result for result in results if result['policy']['family']==family]
        training = [result for result in group if qualified(result['scores']['stress']['calibration'],1,24)]
        best = max(training or group,key=lambda result:result['scores']['stress']['calibration']['returnPct'])
        selected[family] = dict(result=best,trainingPassed=len(training),passed=bool(training) and qualified(best['scores']['stress']['validation'],1,36) and qualified(best['scores']['stress']['retrospective'],3,60))
        print(family,best['policy'],'passed',selected[family]['passed'],'trainingPassed',len(training),[(name,best['scores']['stress'][name]['returnPct'],best['scores']['stress'][name]['maxDrawdownPct'],best['scores']['stress'][name]['trades']) for name in periods],flush=True)
    output = dict(configurations=len(results),periods=periods,assets=list(assets),events=len(hours),patternCounts=counts,diagnostics=diagnostics,selected=selected,results=results)
    outputPath = pathlib.Path(sys.argv[2]) if len(sys.argv)>2 else pathlib.Path('patternClassifierResults.json')
    outputPath.write_text(json.dumps(output,separators=(',',':'),default=float))


if __name__=='__main__':
    main()
