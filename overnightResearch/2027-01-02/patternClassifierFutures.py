import itertools
import json
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'fundingResearch'))
from fundingCarryResearch import load as loadCarry
from patternClassifierResearch import load,assets,makeFeatures,periods,frictions,capital,qualified,fitScores,exitPolicies

names = ('BTC','ETH','SOL')
patterns = ('reboundLong','breakoutLong','pullbackLong','shockLong','reboundShort','breakoutShort','pullbackShort','shockShort')
fee = .0005


def eventData(index,spot,history):
    features,_ = makeFeatures(spot,index)
    frames = []
    for assetIndex,asset in enumerate(names):
        opening,high,low,close = map(pd.Series,history[asset]['perp'].T)
        volume = pd.Series(spot[asset]['spot'][:,4])
        buy = pd.Series(spot[asset]['spot'][:,5])
        ret6,ret24,body = close.pct_change(6),close.pct_change(24),close/opening-1
        wick = (close-low)/(high-low).replace(0,np.nan)
        volumeRatio = volume/volume.shift(1).rolling(72).median()
        flow = 2*buy/volume-1
        trend = close>close.rolling(168).mean()
        masks = [(ret6<=-.012)&(body>0)&(wick>.6),(close>high.shift(1).rolling(24).max())&(volumeRatio>=1.15),trend&(ret6<=-.008)&(body>0)&(flow>0),(volumeRatio>=2)&(ret24<=-.025)&(wick>=.55),(ret6>=.012)&(body<0)&(wick<.4),(close<low.shift(1).rolling(24).min())&(volumeRatio>=1.15),~trend&(ret6>=.008)&(body<0)&(flow<0),(volumeRatio>=2)&(ret24>=.025)&(wick<=.45)]
        flag = np.column_stack(masks)
        assetFeatures = features[:,assets.index(asset),:]
        eligible = flag.any(axis=1)&np.isfinite(assetFeatures).all(axis=1)
        for signalHour in np.flatnonzero(eligible):
            patternIndex = int(np.flatnonzero(flag[signalHour])[0])
            frames.append((signalHour,assetIndex,patternIndex,assetFeatures[signalHour],flag[signalHour].astype(float)))
    frames.sort(key=lambda row:(row[0],row[1]))
    hours = np.array([row[0] for row in frames],dtype=int)
    assetIndexes = np.array([row[1] for row in frames],dtype=int)
    patternIndexes = np.array([row[2] for row in frames],dtype=int)
    matrix = np.column_stack([np.stack([row[3] for row in frames]),np.stack([row[4] for row in frames]),np.eye(len(names))[assetIndexes]])
    return hours,assetIndexes,patternIndexes,matrix


def outcomes(history,hours,assetIndexes,patternIndexes,policy,friction):
    target,stop,hold = policy
    entries = hours+2
    exits = np.full(len(hours),-1,dtype=int)
    profits = np.full(len(hours),np.nan)
    prices = np.full(len(hours),np.nan)
    valid = entries+hold<len(history[names[0]]['perp'])
    for eventIndex in np.flatnonzero(valid):
        entry = entries[eventIndex]
        asset = names[assetIndexes[eventIndex]]
        values = history[asset]
        side = 1 if patternIndexes[eventIndex]<4 else -1
        price = values['perp'][entry,0]*(1+side*friction)
        prices[eventIndex] = price
        relative = side*(values['perp'][entry:entry+hold,3]/price-1)
        reached = np.flatnonzero((relative>=target)|(relative<=-stop))
        exitHour = entry+int(reached[0])+1 if len(reached) else entry+hold
        exitPrice = values['perp'][exitHour,0]*(1-side*friction)
        funding = -side*np.dot(values['mark'][entry+1:exitHour+1,0],values['funding'][entry+1:exitHour+1])/price
        exits[eventIndex] = exitHour
        profits[eventIndex] = side*(exitPrice/price-1)-fee*(1+exitPrice/price)+funding
    return entries,exits,profits,prices


def replay(index,history,hours,assetIndexes,patternIndexes,tradeData,scores,threshold,period,friction,risk):
    first,last = (int(index.searchsorted(pd.Timestamp(value,tz='UTC'))) for value in period)
    entries,exits,profits,prices = tradeData
    balance = peak = capital
    drawdown = fees = funding = 0.
    positions = {}
    result = []
    patternTrades = dict.fromkeys(patterns,0)
    marginStress = 0
    eventStart = int(np.searchsorted(entries,first+2))
    eventEnd = int(np.searchsorted(entries,last-1))
    for hour in range(first,last):
        for assetIndex,position in list(positions.items()):
            quantity,price,eventIndex,entryFee,received = position
            values = history[names[assetIndex]]
            payment = -quantity*values['mark'][hour,0]*values['funding'][hour]
            funding += payment
            balance += payment
            received += payment
            positions[assetIndex] = (quantity,price,eventIndex,entryFee,received)
            if hour==min(exits[eventIndex],last-1):
                exitPrice = values['perp'][hour,0]*(1-np.sign(quantity)*friction)
                closingFee = abs(quantity)*exitPrice*fee
                profit = quantity*(exitPrice-price)
                balance += profit-closingFee
                fees += closingFee
                result.append(profit+received-entryFee-closingFee)
                patternTrades[patterns[patternIndexes[eventIndex]]] += 1
                del positions[assetIndex]
        while eventStart<eventEnd and entries[eventStart]<hour:
            eventStart += 1
        nextEvent = eventStart
        while nextEvent<eventEnd and entries[nextEvent]==hour:
            nextEvent += 1
        if len(positions)<2 and balance>=500 and hour<last-1:
            selected = sorted(range(eventStart,nextEvent),key=lambda eventIndex:scores[eventIndex] if np.isfinite(scores[eventIndex]) else -np.inf,reverse=True)
            for eventIndex in selected:
                assetIndex = assetIndexes[eventIndex]
                score = scores[eventIndex]
                if len(positions)>=2:
                    break
                if assetIndex in positions or not np.isfinite(score) or score<threshold or exits[eventIndex]<0:
                    continue
                budget = min(300.,balance*.3)
                if risk=='adaptive':
                    budget *= .5+.5*float(np.clip(score/.012,0,1))
                side = 1 if patternIndexes[eventIndex]<4 else -1
                quantity = side*budget/prices[eventIndex]
                entryFee = budget*fee
                balance -= entryFee
                fees += entryFee
                positions[assetIndex] = (quantity,prices[eventIndex],eventIndex,entryFee,0.)
        eventStart = nextEvent
        equity = worst = balance
        gross = 0.
        for assetIndex,position in positions.items():
            quantity,price,*unused = position
            values = history[names[assetIndex]]
            close = values['perp'][hour,3]*(1-np.sign(quantity)*friction)
            adverse = values['mark'][hour,2 if quantity>0 else 1]
            equity += quantity*(close-price)-abs(quantity)*close*fee
            worst += quantity*(adverse-price)-abs(quantity)*adverse*fee
            gross += abs(quantity)*values['mark'][hour,3]
        if gross and worst<=.02*gross:
            marginStress += 1
            break
        peak = max(peak,equity)
        drawdown = max(drawdown,(peak-equity)/peak*100)
    gains = sum(value for value in result if value>0)
    losses = -sum(value for value in result if value<0)
    return dict(returnPct=round((balance/capital-1)*100,4),maxDrawdownPct=round(drawdown,4),trades=len(result),wins=int(sum(value>0 for value in result)),profitFactor=round(gains/losses,4) if losses else None,fees=round(fees,4),funding=round(funding,4),withoutBest=round(sum(result)-max(result,default=0),4),patternTrades=patternTrades,marginStress=marginStress)


def passed(score,minReturn,minTrades):
    return qualified(score,minReturn,minTrades) and score['marginStress']==0


def main():
    directory = pathlib.Path(sys.argv[1]) if len(sys.argv)>1 else pathlib.Path('carryData')
    index,spot = load(directory)
    carryIndex,history = loadCarry(directory)
    if not index.equals(carryIndex):
        raise ValueError('Mismatched market history')
    hours,assetIndexes,patternIndexes,matrix = eventData(index,spot,history)
    counts = {pattern:int(sum(patternIndexes==patternIndex)) for patternIndex,pattern in enumerate(patterns)}
    print('Events',len(hours),counts,flush=True)
    results = []
    for exitName,policy in exitPolicies.items():
        tradeData = {scenario:outcomes(history,hours,assetIndexes,patternIndexes,policy,friction) for scenario,friction in frictions.items()}
        stress = tradeData['stress']
        scores = fitScores(index,hours,patternIndexes,matrix,stress[1],stress[2],patterns)
        configurations = [(family,threshold,risk) for family,threshold,risk in itertools.product(scores,(0.,.003,.006),('fixed','adaptive'))] + [('unfiltered',0.,'fixed')]
        scores['unfiltered'] = np.zeros(len(hours))
        for family,threshold,risk in configurations:
            values = {scenario:{name:replay(index,history,hours,assetIndexes,patternIndexes,tradeData[scenario],scores[family],threshold,period,friction,risk) for name,period in periods.items()} for scenario,friction in frictions.items()}
            results.append(dict(policy=dict(family=family,exit=exitName,threshold=threshold,risk=risk),scores=values))
        print('Completed futures',exitName,flush=True)
    selected = {}
    for family in ('patternAverage','logistic','boost','perPattern','consensus','unfiltered'):
        group = [result for result in results if result['policy']['family']==family]
        training = [result for result in group if passed(result['scores']['stress']['calibration'],1,24)]
        best = max(training or group,key=lambda result:result['scores']['stress']['calibration']['returnPct'])
        selected[family] = dict(result=best,trainingPassed=len(training),passed=bool(training) and passed(best['scores']['stress']['validation'],1,36) and passed(best['scores']['stress']['retrospective'],3,60))
        print(family,best['policy'],'passed',selected[family]['passed'],'trainingPassed',len(training),[(name,best['scores']['stress'][name]['returnPct'],best['scores']['stress'][name]['maxDrawdownPct'],best['scores']['stress'][name]['trades']) for name in periods],flush=True)
    output = dict(configurations=len(results),periods=periods,assets=list(names),events=len(hours),patternCounts=counts,selected=selected,results=results)
    outputPath = pathlib.Path(sys.argv[2]) if len(sys.argv)>2 else pathlib.Path('patternClassifierFuturesResults.json')
    outputPath.write_text(json.dumps(output,separators=(',',':'),default=float))


if __name__=='__main__':
    main()
