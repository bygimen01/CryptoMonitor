import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import numpy as np
import pandas as pd
from marketDataCollector import assets
from marketDataLoader import loadMarketData
from rangeScalpMonitor import minVolume,signalMask,extraSlippage
from rangeScalpResearch import tradeList,summarize,startTrain,startValidation,startTest,end

def featuresFor(frame,window,minutes):
    close=frame.close
    lower=frame.low.rolling(window).min().shift()
    upper=frame.high.rolling(window).max().shift()
    width=(upper-lower)/close
    location=(close-lower)/(upper-lower)
    average=close.ewm(span=20,adjust=False,min_periods=20).mean()
    slope=(average/average.shift(max(1,120//minutes))-1).abs()
    volume=frame.volume.rolling(1440//minutes,min_periods=1440//minutes).sum()
    touched=frame.low.rolling(3).min()<=lower*(1+.003)
    bounce=(close>frame.open)&(close>close.shift())
    candidate=(location>=0)&(location<=.35)&(slope<=.012)&(width<=.12)&touched&bounce&(volume>=minVolume)
    return pd.DataFrame(dict(lower=lower,upper=upper,width=width,location=location,slope=slope,volume=volume,candidate=candidate,close=close),index=frame.index)

def stats(trades,left,right,minutes):
    result=summarize(trades,left,right)
    if result['trades']: result['holdMinutes']+=minutes-15
    return result

def evaluate(directory,asset,minutes,endDate):
    try:
        testEnd=int(pd.Timestamp(endDate,tz='UTC').timestamp())
        frame=loadMarketData(directory,asset,minutes,start='2024-12-01',end=endDate)
        rows=[]
        for window in (24,48):
            features=featuresFor(frame,window,minutes)
            for target in (.008,.012,.016):
                for stop in (.008,.012):
                    for maxBars in (4,8,16):
                        parameters=dict(window=window,target=target,stop=stop,maxBars=maxBars)
                        mask=signalMask(features,parameters)
                        normal=tradeList(frame,features,parameters,mask,extraSlippage)
                        stress=tradeList(frame,features,parameters,mask,.0015)
                        train=stats(normal,startTrain,startValidation,minutes)
                        validation=stats(normal,startValidation,startTest,minutes)
                        validationStress=stats(stress,startValidation,startTest,minutes)
                        eligible=train['pct']>0 and validation['pct']>0 and validationStress['pct']>0 and min(train['trades'],validation['trades'])>=25 and max(train['dd'],validation['dd'])<=15
                        score=min(train['pct'],validationStress['pct'])/(2+max(train['dd'],validation['dd']))
                        rows.append(dict(parameters=parameters,train=train,validation=validation,validationStress=validationStress,eligible=bool(eligible),score=score,test=stats(normal,startTest,testEnd,minutes),testStress=stats(stress,startTest,testEnd,minutes)))
        qualified=[row for row in rows if row['eligible']]
        return dict(asset=asset,minutes=minutes,candles=len(frame),configurations=len(rows),eligible=len(qualified),selected=max(qualified or rows,key=lambda row:row['score']))
    except Exception as error: return dict(asset=asset,minutes=minutes,error=str(error))

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',default='cachedMarketData')
    parser.add_argument('--output',default='cachedStrategyResearch.json')
    parser.add_argument('--timeframes',nargs='+',type=int,default=[5,15,30,60,240])
    parser.add_argument('--workers',type=int,default=3)
    arguments=parser.parse_args()
    manifest=json.loads((Path(arguments.directory)/'manifest.json').read_text())
    endDate=str(pd.Timestamp(manifest['through']).replace(day=1).date())
    rows=[]
    destination=Path(arguments.output)
    destination.parent.mkdir(parents=True,exist_ok=True)
    with ThreadPoolExecutor(max_workers=arguments.workers) as executor:
        for future in as_completed([executor.submit(evaluate,arguments.directory,asset,minutes,endDate) for asset in assets for minutes in arguments.timeframes]):
            row=future.result()
            rows.append(row)
            print(json.dumps(row,allow_nan=False),flush=True)
            destination.write_text(json.dumps(rows,indent=2,allow_nan=False))
    print(json.dumps(dict(completed=sum('error' not in row for row in rows),configurations=sum(row.get('configurations',0) for row in rows),qualified=sum(bool(row.get('eligible')) for row in rows),positiveTest=sum(bool(row.get('eligible')) and row['selected']['test']['pct']>0 for row in rows))),flush=True)
    if not any('selected' in row for row in rows): raise RuntimeError('No complete cached history')
