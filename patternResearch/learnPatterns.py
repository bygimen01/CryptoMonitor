import argparse
import json
import pathlib
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

capital=1000.
positionBudget=400.
fee=.002
stressSlip=.0015
normalSlip=.0005
stressDelay=1
families={'bounce4h':(16,.02,.015),'bounce12h':(48,.03,.025)}
thresholds=(0.,.0025,.005,.01,.02)
gates=(0.,.55)


def rolling(values,window,operation):
    return getattr(pd.DataFrame(values).rolling(window,min_periods=window),operation)().to_numpy()


def lag(values,distance):
    result=np.full_like(values,np.nan,dtype=float)
    result[distance:]=values[:-distance]
    return result


def makeFeatures(bars):
    close,opening,high,low,volume=(bars.closes,bars.opens,bars.highs,bars.lows,bars.volume)
    result={}
    for distance in (1,2,4,8,16,48,96):
        result[f'return{distance}']=close/lag(close,distance)-1
    for distance in (8,24,48,96):
        result[f'fromHigh{distance}']=close/rolling(high,distance,'max')-1
        result[f'fromLow{distance}']=close/rolling(low,distance,'min')-1
    returns=result['return1']
    for distance in (16,96):
        result[f'volatility{distance}']=rolling(returns,distance,'std')
        result[f'volumeRatio{distance}']=np.log1p(volume/np.maximum(lag(rolling(volume,distance,'mean'),1),1.))
    spread=np.maximum(high-low,close*1e-12)
    result.update(body=close/opening-1,rangePct=spread/close,lowerWick=(np.minimum(opening,close)-low)/spread,
                  upperWick=(high-np.maximum(opening,close))/spread,closeLocation=(close-low)/spread,
                  logTurnover=np.log1p(rolling(volume,96,'sum')))
    for distance in (4,16,48,96):
        market=pd.DataFrame(result[f'return{distance}']).mean(axis=1,skipna=False).to_numpy()[:,None]
        result[f'marketReturn{distance}']=np.broadcast_to(market,close.shape)
        result[f'relativeReturn{distance}']=result[f'return{distance}']-market
    for distance in (4,16,96):
        bitcoin=result[f'return{distance}'][:,bars.names.index('BTC'):bars.names.index('BTC')+1]
        result[f'bitcoinReturn{distance}']=np.broadcast_to(bitcoin,close.shape)
    featureNames=list(result)
    features=np.stack([lag(value,1) for value in result.values()],axis=-1).astype(np.float32)
    eligible=np.isfinite(features).all(axis=-1)&(lag(rolling(volume,96,'sum'),1)>=2e6)
    return features,eligible,featureNames


def createLabels(raw,bars,rule,delay=stressDelay,slippage=stressSlip):
    horizon,target,stop=rule
    count=len(bars.time)
    end=count-horizon
    outcome=np.full(bars.closes.shape,np.nan,dtype=np.float32)
    oracle=np.full(bars.closes.shape,np.nan,dtype=np.float32)
    eligibleCount=end-1
    if eligibleCount<1:
        return outcome,oracle
    entries=raw.opens[3+delay:3*end+delay:3]
    exitPrices=np.full_like(entries,np.nan)
    attainable=np.zeros_like(entries)
    for offset in range(1,horizon+1):
        nextCloses=bars.closes[offset:end+offset-1]
        nextOpens=raw.opens[(1+offset)*3+delay:(end+offset)*3+delay:3]
        move=nextCloses/entries-1
        trigger=np.isnan(exitPrices)&((move>=target)|(move<=-stop)|(offset==horizon))
        exitPrices[trigger]=nextOpens[trigger]
        attainable=np.maximum(attainable,nextOpens)
    factor=(1-slippage)*(1-fee)/((1+slippage)*(1+fee))
    outcome[1:end]=exitPrices/entries*factor-1
    oracle[1:end]=attainable/entries*factor-1
    return outcome,oracle


def trainModels(features,eligible,outcome,oracle,begin,stop,horizon):
    last=stop-horizon
    if last<=begin:
        raise ValueError('Insufficient purged training history')
    mask=eligible[begin:last]&np.isfinite(outcome[begin:last])&np.isfinite(oracle[begin:last])
    rows=np.flatnonzero(mask.ravel())
    generator=np.random.default_rng(92)
    if len(rows)>220000:
        rows=np.sort(generator.choice(rows,220000,replace=False))
    count=features.shape[1]
    times=rows//count+begin
    assets=rows%count
    inputs=features[times,assets]
    targets=np.clip(outcome[times,assets],-.12,.12)
    opportunities=oracle[times,assets]>=.01
    if len(inputs)<1000 or len(np.unique(opportunities))<2:
        raise ValueError('Insufficient eligible samples or opportunity labels')
    parameters=dict(max_iter=100,max_leaf_nodes=19,min_samples_leaf=100,learning_rate=.07,l2_regularization=1.5,
                    early_stopping=False,random_state=92)
    predictor=HistGradientBoostingRegressor(**parameters).fit(inputs,targets)
    opportunityModel=HistGradientBoostingClassifier(**parameters).fit(inputs,opportunities)
    print(f'Trained {len(inputs)} samples ending before decision {stop}, horizon {horizon}, opportunity rate {opportunities.mean():.3f}',flush=True)
    return predictor,opportunityModel


def predict(models,features,eligible,begin,stop):
    predictor,opportunityModel=models
    count=features.shape[1]
    local=eligible[begin:stop]
    values=np.full(local.shape,-np.inf,dtype=np.float32)
    probabilities=np.zeros(local.shape,dtype=np.float32)
    rows=np.flatnonzero(local.ravel())
    for start in range(0,len(rows),100000):
        batch=rows[start:start+100000]
        times=batch//count
        assets=batch%count
        inputs=features[times+begin,assets]
        values[times,assets]=predictor.predict(inputs)
        probabilities[times,assets]=opportunityModel.predict_proba(inputs)[:,1]
    return values,probabilities


def newAccount():
    return dict(cash=capital,positions={},trades=[],equity=[capital],fees=0.,skipped=0)


def replay(raw,bars,begin,stop,predictions,probabilities,rule,threshold,gate,delay,slippage,account=None,finish=True):
    account=newAccount() if account is None else account
    positions=account['positions']
    horizon,target,stopLoss=rule
    sellFactor=(1-slippage)*(1-fee)
    entryFee=positionBudget-positionBudget/(1+fee)
    def mark(rawIndex):
        market=raw.closes[rawIndex]
        value=account['cash']+sum(position['quantity']*market[asset]*sellFactor for asset,position in positions.items())
        account['equity'].append(float(value))
    def close(asset,price,when,reason):
        position=positions.pop(asset)
        gross=position['quantity']*price*(1-slippage)
        exitFee=gross*fee
        proceeds=gross-exitFee
        account['cash']+=proceeds
        account['fees']+=exitFee
        account['trades'].append(dict(asset=raw.names[asset],entryTime=position['entryTime'],exitTime=when.isoformat(),
                                      entryReference=position['price'],exitReference=float(price),pnl=proceeds-positionBudget,
                                      entryFee=entryFee,exitFee=exitFee,reason=reason,expectedReturn=position['forecast'],
                                      oracleProbability=position['probability']))
    for decision in range(begin,stop):
        local=decision-begin
        execution=decision*3+delay
        for rawIndex in range(decision*3,execution):
            mark(rawIndex)
        exited=set()
        for asset,position in list(positions.items()):
            move=bars.closes[decision-1,asset]/position['price']-1
            reason='target' if move>=position['target'] else 'stop' if move<=-position['stopLoss'] else 'timeout' if decision-position['decision']>=position['horizon'] else None
            if reason:
                close(asset,raw.opens[execution,asset],raw.time[execution],reason)
                exited.add(asset)
        if account['cash']>=positionBudget and len(positions)<3:
            scores=predictions[local]
            probability=probabilities[local]
            candidates=np.flatnonzero((scores>=threshold)&(probability>=gate))
            if len(candidates):
                candidates=candidates[np.argsort(-scores[candidates],kind='stable')]
            for asset in candidates:
                asset=int(asset)
                if len(positions)>=3 or account['cash']<positionBudget:
                    break
                if asset in positions or asset in exited:
                    continue
                price=float(raw.opens[execution,asset])
                if price*(1+slippage)>bars.closes[decision-1,asset]*1.005:
                    account['skipped']+=1
                    continue
                quantity=positionBudget/((1+fee)*(1+slippage)*price)
                positions[asset]=dict(quantity=quantity,price=price,decision=decision,target=target,stopLoss=stopLoss,horizon=horizon,
                                      entryTime=raw.time[execution].isoformat(),forecast=float(scores[asset]),probability=float(probability[asset]))
                account['cash']-=positionBudget
                account['fees']+=entryFee
        for rawIndex in range(execution,decision*3+3):
            mark(rawIndex)
    if finish:
        finalIndex=stop*3-1
        for asset in list(positions):
            close(asset,raw.closes[finalIndex,asset],raw.time[finalIndex]+pd.Timedelta(minutes=5),'sampleEnd')
        account['equity'][-1]=account['cash']
        if not np.isclose(account['cash']-capital,sum(item['pnl'] for item in account['trades']),atol=1e-7):
            raise AssertionError('Ledger mismatch')
    return account


def stats(account):
    equity=np.asarray(account['equity'])
    net=float(equity[-1]-capital)
    return dict(net=round(net,4),returnPct=round(net/capital*100,4),
                maxDrawdownPct=round(float((1-equity/np.maximum.accumulate(equity)).max()*100),4),
                trades=len(account['trades']),winningTrades=sum(trade['pnl']>0 for trade in account['trades']),
                fees=round(account['fees'],4),skipped=account['skipped'])


def featureDiagnostics(models,features,eligible,outcome,oracle,featureNames,begin,stop,horizon):
    mask=eligible[begin:stop-horizon]&np.isfinite(outcome[begin:stop-horizon])
    rows=np.flatnonzero(mask.ravel())
    generator=np.random.default_rng(101)
    rows=generator.choice(rows,min(len(rows),12000),replace=False)
    times=rows//features.shape[1]+begin
    assets=rows%features.shape[1]
    inputs=features[times,assets].copy()
    expected=np.clip(outcome[times,assets],-.12,.12)
    actual=outcome[times,assets]
    predictor,opportunityModel=models
    forecast=predictor.predict(inputs)
    baseError=float(np.mean((forecast-expected)**2))
    diagnostics=[]
    for index,name in enumerate(featureNames):
        altered=inputs.copy()
        altered[:,index]=generator.permutation(altered[:,index])
        error=float(np.mean((predictor.predict(altered)-expected)**2))
        diagnostics.append(dict(feature=name,validationMseIncrease=error-baseError))
    calibration=[]
    for threshold in thresholds:
        chosen=forecast>=threshold
        if chosen.any():
            calibration.append(dict(threshold=threshold,samples=int(chosen.sum()),meanPredictedNet=float(forecast[chosen].mean()),
                                    meanRealizedNet=float(actual[chosen].mean()),winningFraction=float((actual[chosen]>0).mean()),
                                    oracleOpportunityFraction=float((oracle[times,assets][chosen]>=.01).mean())))
    return diagnostics,calibration


def indexAt(bars,date):
    return int(bars.time.searchsorted(pd.Timestamp(date,tz='UTC')))


def saveRows(output,filename,rows):
    pd.DataFrame(rows).to_csv(output/filename,index=False)


def verify():
    generator=np.random.default_rng(24)
    candles=450
    assets=['BTC','ETH','SOL']
    prices=100*np.exp(np.cumsum(generator.normal(0,.01,(candles*3,len(assets))),axis=0))
    timestamps=pd.date_range('2025-01-01',periods=candles*3,freq='5min',tz='UTC')
    raw=SimpleNamespace(names=assets,time=timestamps,opens=prices,closes=prices*1.001)
    bars=SimpleNamespace(names=assets,time=timestamps[::3],opens=prices[::3],closes=raw.closes[2::3],
                         highs=prices.reshape(candles,3,-1).max(axis=1)*1.002,lows=prices.reshape(candles,3,-1).min(axis=1)*.998,
                         volume=generator.uniform(30000,80000,(candles,len(assets))))
    features,eligible,names=makeFeatures(bars)
    shortBars=SimpleNamespace(names=assets,time=bars.time[:300],**{name:getattr(bars,name)[:300] for name in ('opens','closes','highs','lows','volume')})
    shortFeatures,shortEligible,shortNames=makeFeatures(shortBars)
    np.testing.assert_array_equal(features[:300],shortFeatures)
    np.testing.assert_array_equal(eligible[:300],shortEligible)
    for rule in families.values():
        horizon,target,stop=rule
        outcome,oracle=createLabels(raw,bars,rule)
        for decision in (120,210,300):
            for asset in range(len(assets)):
                entry=prices[decision*3+1,asset]
                exitIndex=decision+horizon
                for offset in range(1,horizon+1):
                    move=bars.closes[decision+offset-1,asset]/entry-1
                    if move>=target or move<=-stop:
                        exitIndex=decision+offset
                        break
                factor=(1-stressSlip)*(1-fee)/((1+stressSlip)*(1+fee))
                expected=prices[exitIndex*3+1,asset]/entry*factor-1
                best=max(prices[(decision+offset)*3+1,asset] for offset in range(1,horizon+1))/entry*factor-1
                np.testing.assert_allclose(outcome[decision,asset],expected,atol=1e-7)
                np.testing.assert_allclose(oracle[decision,asset],best,atol=1e-7)
        predictions=np.full((220,len(assets)),.01)
        probabilities=np.ones_like(predictions)
        account=replay(raw,bars,200,420,predictions,probabilities,rule,0,0,1,stressSlip)
        if not account['trades'] or account['positions']:
            raise AssertionError('Replay failed to close positions')
    print('PASS: chronological features, brute-force oracle labels, causal exits and ledger invariants',flush=True)


def run(directory,output):
    sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'walkForwardResearch'))
    import legacyReplay as legacy
    raw=legacy.readHistory(directory)
    bars=legacy.aggregate(raw,15)
    features,eligible,featureNames=makeFeatures(bars)
    trainingStart=indexAt(bars,'2025-01-01')
    validationStart=indexAt(bars,'2025-07-01')
    validationMiddle=indexAt(bars,'2025-10-01')
    testStart=indexAt(bars,'2026-01-01')
    testEnd=len(bars.time)
    output.mkdir(parents=True,exist_ok=True)
    validation=[]
    diagnostics={}
    labels={}
    for name,rule in families.items():
        outcome,oracle=createLabels(raw,bars,rule)
        labels[name]=(outcome,oracle)
        models=trainModels(features,eligible,outcome,oracle,trainingStart,validationStart,rule[0])
        predicted,probabilities=predict(models,features,eligible,validationStart,testStart)
        diagnostics[name]=featureDiagnostics(models,features,eligible,outcome,oracle,featureNames,validationStart,testStart,rule[0])
        for threshold in thresholds:
            for gate in gates:
                splits=[]
                for begin,stop in ((validationStart,validationMiddle),(validationMiddle,testStart)):
                    offset=begin-validationStart
                    result=replay(raw,bars,begin,stop,predicted[offset:offset+stop-begin],probabilities[offset:offset+stop-begin],
                                  rule,threshold,gate,1,stressSlip)
                    splits.append(stats(result))
                qualified=all(item['net']>0 and item['trades']>=10 and item['maxDrawdownPct']<=25 for item in splits)
                enoughTrades=all(item['trades']>=10 for item in splits)
                value=dict(family=name,threshold=threshold,oracleGate=gate,qualified=qualified,enoughTrades=enoughTrades,
                           weakestNet=min(item['net'] for item in splits),totalNet=sum(item['net'] for item in splits),
                           firstNet=splits[0]['net'],secondNet=splits[1]['net'],firstTrades=splits[0]['trades'],secondTrades=splits[1]['trades'],
                           firstDrawdown=splits[0]['maxDrawdownPct'],secondDrawdown=splits[1]['maxDrawdownPct'])
                validation.append(value)
        print(f'Finished validation of {name}',flush=True)
    saveRows(output,'validation.csv',validation)
    candidates=[item for item in validation if item['qualified']] or [item for item in validation if item['enoughTrades']] or validation
    selected=sorted(candidates,key=lambda item:(-item['weakestNet'],-item['totalNet'],item['family'],item['threshold'],item['oracleGate']))[0]
    name=selected['family']
    rule=families[name]
    threshold=selected['threshold']
    gate=selected['oracleGate']
    print('Frozen recipe before test:',selected,flush=True)
    saveRows(output,'featureDiagnostics.csv',sorted(diagnostics[name][0],key=lambda item:-item['validationMseIncrease']))
    saveRows(output,'validationCalibration.csv',diagnostics[name][1])
    outcome,oracle=labels[name]
    boundaries=[testStart,indexAt(bars,'2026-04-01'),indexAt(bars,'2026-07-01'),indexAt(bars,'2026-10-01'),testEnd]
    accounts={('stress',1,stressSlip):None,('normal',0,normalSlip):None}
    quarterly=[]
    for begin,stop in zip(boundaries,boundaries[1:]):
        trainingLeft=max(trainingStart,begin-365*96)
        models=trainModels(features,eligible,outcome,oracle,trainingLeft,begin,rule[0])
        predicted,probabilities=predict(models,features,eligible,begin,stop)
        for key,account in list(accounts.items()):
            scenario,delay,slippage=key
            before=capital if account is None else account['equity'][-1]
            tradesBefore=0 if account is None else len(account['trades'])
            account=replay(raw,bars,begin,stop,predicted,probabilities,rule,threshold,gate,delay,slippage,account,stop==testEnd)
            accounts[key]=account
            quarterly.append(dict(scenario=scenario,start=bars.time[begin].isoformat(),end=(bars.time[stop-1]+pd.Timedelta(minutes=15)).isoformat(),
                                  trainedFrom=bars.time[trainingLeft].isoformat(),trainLabelDeadline=bars.time[begin].isoformat(),
                                  balanceBefore=before,balanceAfter=account['equity'][-1],net=account['equity'][-1]-before,tradesClosed=len(account['trades'])-tradesBefore))
            print(quarterly[-1],flush=True)
    summary=[]
    allTrades=[]
    equityRows=[]
    groups=legacy.buildSignals(bars)
    legacy.size=positionBudget
    for (scenario,delay,slippage),account in accounts.items():
        summary.append(dict(strategy='learnedPattern',period='2026-holdout',scenario=scenario,positionBudget=positionBudget,
                            delayMinutes=delay*5,slippage=slippage,**stats(account)))
        allTrades.extend(dict(strategy='learnedPattern',scenario=scenario,**item) for item in account['trades'])
        baseline=legacy.episode(raw,bars,groups,lambda current:'Tail Bounce 12 priceCap',testStart,testEnd,delay,slippage)
        summary.append(dict(strategy='Tail Bounce 12 priceCap',period='2026-holdout',scenario=scenario,positionBudget=positionBudget,
                            delayMinutes=delay*5,slippage=slippage,**legacy.stats(baseline)))
        allTrades.extend(dict(strategy='Tail Bounce 12 priceCap',scenario=scenario,**item) for item in baseline['trades'])
        for index in range(288,len(account['equity']),288):
            timestamp=raw.time[testStart*3+index-1]+pd.Timedelta(minutes=5)
            equityRows.append(dict(scenario=scenario,time=timestamp.isoformat(),learnedEquity=account['equity'][index],
                                   baselineEquity=baseline['equity'][index-1][1]))
    saveRows(output,'summary.csv',summary)
    saveRows(output,'quarters.csv',quarterly)
    saveRows(output,'trades.csv',allTrades)
    saveRows(output,'dailyEquity.csv',equityRows)
    recipe=dict(selected=selected,exitHorizonBars=rule[0],target=rule[1],stop=rule[2],features=featureNames,assets=raw.names,
                training='2025-01-01 through 2025-06-30, purged by label horizon; validation July-December 2025 in two halves',
                test='2026-01-01 through 2026-12-26; quarterly refit on preceding up to 365 days, recipe frozen',
                model='Histogram gradient-boosted regression of executable net return, classifier of whether ideal exit produces at least 1% net',
                hindsight='Labels only: all potential delayed future exit prices; features strictly closed before entry; validation and holdout use rule-driven exits',
                feesPerSide=fee,normalSlippagePerSide=normalSlip,stressSlippagePerSide=stressSlip,stressDelayMinutes=5,
                positionBudget=positionBudget,initialCapital=capital,noLeverage=True,maximumPositions=3,
                entryPriceCapPct=.5,minimumDayTurnover=2e6,
                limitations='Retrospective selection, no historical order-book depth, finite candidate family, 2026 may have influenced earlier unrelated research; no live deployment implied.')
    (output/'recipe.json').write_text(json.dumps(recipe,indent=2)+'\n')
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
