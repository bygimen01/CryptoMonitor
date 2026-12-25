import json
import math
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
from independentBreakout import download,timestamp,capital
from slowStrategyResearch import evaluate

step = 900000
normalCost = .001
stressCost = .002

def loadShortMonth(symbol,month):
    candles = download(f'klines/{symbol}/15m/{symbol}-15m-{month}.zip')
    marks = download(f'markPriceKlines/{symbol}/15m/{symbol}-15m-{month}.zip')
    funding = download(f'fundingRate/{symbol}/{symbol}-fundingRate-{month}.zip')
    if not candles or not marks or not funding:
        raise ValueError(f'Empty archive for {symbol} {month}')
    return candles,marks,funding

def loadHistory(asset):
    symbol = asset+'USDT'
    start = '2020-11-01'
    end = '2026-12-01'
    months = pd.date_range(start,end,freq='MS',inclusive='left').strftime('%Y-%m')
    with ThreadPoolExecutor(max_workers=5) as executor:
        batches = list(executor.map(lambda month:loadShortMonth(symbol,month),months))
    candleRows = [tuple([int(row[0])]+[float(value) for value in row[1:5]]) for candles,marks,funding in batches for row in candles]
    markRows = [(int(row[0]),float(row[1])) for candles,marks,funding in batches for row in marks]
    fundingRows = [(int(row[0]),float(row[1]),float(row[2])) for candles,marks,funding in batches for row in funding]
    frame = pd.DataFrame(candleRows,columns=['time','open','high','low','close']).sort_values('time').reset_index(drop=True)
    expected = np.arange(timestamp(start),timestamp(end),step,dtype=np.int64)
    if not np.array_equal(frame.time.to_numpy(),expected):
        raise ValueError(f'Candle gaps or duplicates: {len(frame)} of {len(expected)}')
    if not np.isfinite(frame.iloc[:,1:].to_numpy()).all() or (frame.iloc[:,1:]<=0).any().any():
        raise ValueError('Invalid candle prices')
    if ((frame.high<frame[['open','close','low']].max(axis=1))|(frame.low>frame[['open','close','high']].min(axis=1))).any():
        raise ValueError('Invalid candle bounds')
    marks = pd.DataFrame(markRows,columns=['time','mark']).sort_values('time')
    marks = marks.drop_duplicates()
    if marks.time.duplicated().any():
        raise ValueError('Conflicting mark prices at matching timestamp')
    markIndex = marks.set_index('time').mark
    markValues = np.zeros(len(frame))
    fundingRows.sort()
    rates = np.zeros(len(frame))
    previous = None
    previousInterval = None
    markProxyEvents = 0
    for eventTime,interval,rate in fundingRows:
        boundary = round(eventTime/step)*step
        if abs(eventTime-boundary)>60000 or not math.isfinite(rate) or not 0<interval<=24:
            raise ValueError(f'Invalid funding event {eventTime} {interval} {rate}')
        if previous is not None and (boundary<=previous or min(abs(boundary-previous-interval*3600000),abs(boundary-previous-previousInterval*3600000))>60000):
            raise ValueError(f'Funding gap or interval change: {previous} {boundary} {interval}')
        previous = boundary
        previousInterval = interval
        if expected[0]<=boundary<timestamp(end):
            index = (boundary-expected[0])//step
            rates[index] = rate
            if boundary not in markIndex.index or not math.isfinite(markIndex.loc[boundary]) or markIndex.loc[boundary]<=0:
                markProxyEvents += 1
                markValues[index] = frame.open.iloc[index]
            else:
                markValues[index] = markIndex.loc[boundary]
    if not fundingRows or fundingRows[0][0]-expected[0]>24*3600000 or timestamp(end)-fundingRows[-1][0]>24*3600000+60000:
        raise ValueError('Incomplete funding endpoints')
    if markProxyEvents>len(fundingRows)*.01:
        raise ValueError(f'Too many missing settlement mark prices: {markProxyEvents}')
    frame['mark'] = markValues
    frame['funding'] = rates
    return frame,len(fundingRows),markProxyEvents



def options(frame):
    indexed = frame.set_index(pd.to_datetime(frame.time,unit='ms',utc=True))
    output = {}
    for timeframe in ('15min','1h','4h','1D'):
        bars = indexed.resample(timeframe,closed='left',label='left').agg({'open':'first','high':'max','low':'min','close':'last'})
        close = bars.close
        trend = close.ewm(span=200,adjust=False,min_periods=200).mean()
        def add(name,direction):
            direction = pd.Series(direction,index=bars.index).fillna(0)
            direction.index = direction.index+pd.Timedelta(timeframe)
            aligned = direction.reindex(indexed.index,method='ffill').fillna(0).to_numpy(dtype=np.int8)
            output[timeframe+'-'+name+'-longShort'] = aligned
            output[timeframe+'-'+name+'-longOnly'] = np.maximum(aligned,0)
        for fast,slow in ((8,32),(12,48),(24,96)):
            fastEma = close.ewm(span=fast,adjust=False,min_periods=fast).mean()
            slowEma = close.ewm(span=slow,adjust=False,min_periods=slow).mean()
            add(f'EMA{fast}-{slow}',np.where(fastEma>slowEma,1,np.where(fastEma<slowEma,-1,0)))
        for window,exitWindow in ((20,10),(55,20),(96,48)):
            upper = bars.high.rolling(window).max().shift()
            lower = bars.low.rolling(window).min().shift()
            exitUpper = bars.high.rolling(exitWindow).max().shift()
            exitLower = bars.low.rolling(exitWindow).min().shift()
            direction = np.zeros(len(bars),dtype=np.int8)
            holding = 0
            for index,(price,upperPrice,lowerPrice,exitUpperPrice,exitLowerPrice) in enumerate(zip(close,upper,lower,exitUpper,exitLower)):
                if price>upperPrice:
                    holding = 1
                elif price<lowerPrice:
                    holding = -1
                elif (holding>0 and price<exitLowerPrice) or (holding<0 and price>exitUpperPrice):
                    holding = 0
                direction[index] = holding
            add(f'Channel{window}-{exitWindow}',direction)
        for window in (24,72):
            momentum = close.pct_change(window)
            add(f'Momentum{window}',np.where(momentum>0,1,np.where(momentum<0,-1,0)))
        mean = close.rolling(20).mean()
        distance = (close-mean)/close.rolling(20).std()
        crossed = ((distance>0)&(distance.shift()<=0))|((distance<0)&(distance.shift()>=0))
        for threshold in (2,2.7):
            direction = pd.Series(np.where((distance<-threshold)&(close>trend),1,np.where((distance>threshold)&(close<trend),-1,np.where((distance.abs()<.3)|crossed,0,np.nan))),index=bars.index).ffill().fillna(0)
            add(f'Pullback{threshold}',direction)
        change = close.diff()
        gain = change.clip(lower=0).ewm(alpha=1/14,adjust=False,min_periods=14).mean()
        loss = (-change.clip(upper=0)).ewm(alpha=1/14,adjust=False,min_periods=14).mean()
        rsi = 100-100/(1+gain/loss)
        for threshold in (30,35):
            direction = pd.Series(np.where((rsi<threshold)&(close>trend),1,np.where((rsi>100-threshold)&(close<trend),-1,np.where(((rsi>=50)&(rsi.shift()<50))|((rsi<=50)&(rsi.shift()>50)),0,np.nan))),index=bars.index).ffill().fillna(0)
            add(f'RSI{threshold}',direction)
    return output

def compound(metrics):
    return round(capital*(np.prod([1+metric['profit']/capital for metric in metrics])-1),2)

def compact(metric):
    return {key:value for key,value in metric.items() if key not in ('monthlyReturns','monthlyEquity')}

if __name__=='__main__':
    frame,events,proxies = loadHistory('BTC')
    data = tuple(frame[key].to_numpy() for key in ('time','open','high','low','close','mark','funding'))
    configs = options(frame)
    yearly = {}
    for name,direction in configs.items():
        history = {}
        for year in range(2021,2026):
            start = timestamp(f'{year}-01-01')
            end = timestamp(f'{year+1}-01-01')
            normal = evaluate(data,direction,start,end,normalCost)
            stress = evaluate(data,direction,start,end,stressCost)
            history[year] = dict(normal=compact(normal),stress=compact(stress))
        yearly[name] = history
    folds = []
    for year in range(2023,2027):
        start = timestamp(f'{year}-01-01')
        end = timestamp(f'{year+1}-01-01' if year<2026 else '2026-12-01')
        eligible = []
        for name,history in yearly.items():
            train = history[year-2]
            validation = history[year-1]
            if min(train['normal']['profit'],train['stress']['profit'],validation['normal']['profit'],validation['stress']['profit'])<=0:
                continue
            if min(train['normal']['trades'],validation['normal']['trades'])<4:
                continue
            if max(train['stress']['drawdown'],validation['stress']['drawdown'])>40:
                continue
            score = min(train['stress']['profit'],validation['stress']['profit'])/(10+max(train['stress']['drawdown'],validation['stress']['drawdown']))
            eligible.append((score,name))
        selected = max(eligible)[1] if eligible else None
        direction = configs[selected] if selected else np.zeros(len(frame),dtype=np.int8)
        row = dict(year=year,selected=selected,eligible=len(eligible),train=yearly[selected][year-2] if selected else None,validation=yearly[selected][year-1] if selected else None,test=evaluate(data,direction,start,end,normalCost),stress=evaluate(data,direction,start,end,stressCost),hold=evaluate(data,np.ones(len(frame),dtype=np.int8),start,end,normalCost))
        folds.append(row)
        print(json.dumps(row,allow_nan=False),flush=True)
    robust = []
    for name,history in yearly.items():
        positive = sum(history[year]['stress']['profit']>0 for year in range(2021,2026))
        if positive<4 or min(history[year]['normal']['trades'] for year in range(2021,2026))<4 or max(history[year]['stress']['drawdown'] for year in range(2021,2026))>40:
            continue
        returns = [history[year]['stress']['profit'] for year in range(2021,2026)]
        if compound([history[year]['stress'] for year in range(2021,2026)])<=0:
            continue
        score = np.median(returns)/(10+max(history[year]['stress']['drawdown'] for year in range(2021,2026)))
        robust.append((float(score),name))
    fixed = max(robust)[1] if robust else None
    fixedResult = None
    if fixed:
        fixedResult = dict(name=fixed,history=yearly[fixed],test=evaluate(data,configs[fixed],timestamp('2026-01-01'),timestamp('2026-12-01'),normalCost),stress=evaluate(data,configs[fixed],timestamp('2026-01-01'),timestamp('2026-12-01'),stressCost))
    summary = dict(summary=True,asset='BTC',candles=len(frame),fundingEvents=events,markProxyEvents=proxies,configurations=len(configs),walkForwardProfit=compound([row['test'] for row in folds]),walkForwardStress=compound([row['stress'] for row in folds]),holdProfit=compound([row['hold'] for row in folds]),positiveYears=sum(row['test']['profit']>0 for row in folds),fixedEligible=len(robust),fixed=fixedResult)
    print(json.dumps(summary,allow_nan=False),flush=True)
    with open('bitcoinStrategyResearch.json','w') as output:
        json.dump(dict(summary=summary,folds=folds,development=yearly),output,indent=2,allow_nan=False)
