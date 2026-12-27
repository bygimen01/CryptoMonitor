import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import numpy as np
import pandas as pd
from rangeScalpHistory import assets,months,cache
from rangeScalpMonitor import frameFeatures,signalMask,feeFloor,extraSlippage,positionWeight

startTrain=int(pd.Timestamp('2025-01-01',tz='UTC').timestamp())
startValidation=int(pd.Timestamp('2025-07-01',tz='UTC').timestamp())
startTest=int(pd.Timestamp('2026-01-01',tz='UTC').timestamp())
end=int(pd.Timestamp('2026-12-01',tz='UTC').timestamp())


def load(asset):
    paths=[cache/f'{asset}-{month}.npz' for month in months]
    if not all(path.exists() for path in paths): raise ValueError(f'{sum(path.exists() for path in paths)}/{len(paths)} months')
    rows=np.concatenate([np.load(path)['rows'] for path in paths])
    expected=np.arange(int(pd.Timestamp('2024-12-01',tz='UTC').timestamp()),end,900)
    if not np.array_equal(rows[:,0],expected): raise ValueError('Historical candle gaps')
    return pd.DataFrame(rows,columns=['time','open','high','low','close','volume'])


def tradeList(frame,features,parameters,mask,slippage):
    timestamps,opens,highs,lows,closes=(frame[key].to_numpy() for key in ('time','open','high','low','close'))
    lower,upper,signalClose=(features[key].to_numpy() for key in ('lower','upper','close'))
    indexes=np.flatnonzero(mask.to_numpy())
    output=[]
    blocked=-1
    targetFactor=1+parameters['target']
    stopFactor=1-parameters['stop']
    maxBars=parameters['maxBars']
    for signalIndex in indexes:
        entryIndex=signalIndex+1
        if entryIndex<=blocked or entryIndex>=len(frame)-maxBars-1: continue
        market=opens[entryIndex]
        if market<lower[signalIndex]*(1-.001) or market>signalClose[signalIndex]*(1+.0025): continue
        entry=market*(1+slippage)
        target=entry*targetFactor
        stop=entry*stopFactor
        if target>upper[signalIndex]: continue
        limit=entryIndex+maxBars
        exitIndex=limit
        exitPrice=opens[limit]*(1-slippage)
        reason='maxHold'
        for index in range(entryIndex,limit):
            openExit=opens[index]*(1-slippage)
            if openExit<=stop:
                exitPrice=openExit
                exitIndex=index
                reason='stopGap'
                break
            if lows[index]*(1-slippage)<=stop:
                exitPrice=stop
                exitIndex=index
                reason='stop'
                break
            if highs[index]*(1-slippage)>=target:
                exitPrice=target
                exitIndex=index
                reason='target'
                break
        tradeReturn=exitPrice*(1-feeFloor)/(entry*(1+feeFloor))-1
        adversePrice=min(lows[entryIndex:exitIndex+1])*(1-slippage)
        adverseReturn=min(tradeReturn,adversePrice*(1-feeFloor)/(entry*(1+feeFloor))-1)
        if reason in ('stop','stopGap'): adverseReturn=tradeReturn
        output.append((int(timestamps[entryIndex]),int(timestamps[exitIndex]),float(tradeReturn),float(adverseReturn),reason))
        blocked=exitIndex
    return output


def summarize(trades,left,right):
    values=[item for item in trades if item[0]>=left and item[1]<right]
    cash=peak=1000.
    maxDrawdown=0.
    wins=0
    for opened,closed,net,adverse,reason in values:
        maxDrawdown=max(maxDrawdown,1-(cash*(1+adverse*positionWeight))/peak)
        cash*=1+net*positionWeight
        peak=max(peak,cash)
        wins+=int(net>0)
    return dict(pct=round((cash/1000-1)*100,3),dd=round(maxDrawdown*100,3),trades=len(values),wins=wins,meanNetBps=round(float(np.mean([item[2] for item in values]))*10000,2) if values else 0.,holdMinutes=round(float(np.median([(item[1]-item[0])/60+15 for item in values])),1) if values else 0.)


def evaluate(asset):
    try:
        frame=load(asset)
        results=[]
        for window in (24,48):
            features=frameFeatures(frame,window)
            for target in (.008,.012,.016):
                for stop in (.008,.012):
                    for maxBars in (4,8,16):
                        parameters=dict(window=window,target=target,stop=stop,maxBars=maxBars)
                        mask=signalMask(features,parameters)
                        normal=tradeList(frame,features,parameters,mask,extraSlippage)
                        stress=tradeList(frame,features,parameters,mask,.0015)
                        train=summarize(normal,startTrain,startValidation)
                        validation=summarize(normal,startValidation,startTest)
                        validationStress=summarize(stress,startValidation,startTest)
                        eligible=train['pct']>0 and validation['pct']>0 and validationStress['pct']>0 and train['trades']>=25 and validation['trades']>=25 and max(train['dd'],validation['dd'])<=15
                        score=min(train['pct'],validationStress['pct'])/(2+max(train['dd'],validation['dd']))
                        results.append(dict(parameters=parameters,train=train,validation=validation,validationStress=validationStress,eligible=bool(eligible),score=score,test=summarize(normal,startTest,end),testStress=summarize(stress,startTest,end)))
        eligible=[row for row in results if row['eligible']]
        best=max(eligible or results,key=lambda row:row['score'])
        return dict(asset=asset,selected=best,eligible=len(eligible),configurations=len(results))
    except Exception as error: return dict(asset=asset,error=str(error))

if __name__=='__main__':
    results=[]
    with ThreadPoolExecutor(max_workers=4) as executor:
        for future in as_completed([executor.submit(evaluate,asset) for asset in assets]):
            row=future.result()
            results.append(row)
            print(json.dumps(row),flush=True)
            Path('rangeScalpResearch.json').write_text(json.dumps(results,indent=2,allow_nan=False))
    selected=[row for row in results if row.get('eligible')]
    parameters={row['asset']:row['selected']['parameters'] for row in selected}
    print('SUMMARY',json.dumps(dict(total=len(results),complete=sum('error' not in row for row in results),selected=len(selected),positiveTest=sum(row['selected']['test']['pct']>0 for row in selected),positiveStress=sum(row['selected']['testStress']['pct']>0 for row in selected),parameters=parameters)),flush=True)
