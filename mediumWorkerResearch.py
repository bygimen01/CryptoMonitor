import json
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
import numpy as np
import pandas as pd
from independentBreakout import download,timestamp,capital
from slowStrategyResearch import evaluate

step = 900000
assets = ['BTC','ETH','SOL','XRP','DOGE','LINK','AVAX','ADA','LTC','BCH','DOT','UNI','AAVE','NEAR','ATOM','ETC','FIL','TRX','SUI','APT']
trainStart = timestamp('2025-01-01')
validationStart = timestamp('2025-07-01')
testStart = timestamp('2026-01-01')
freshStart = timestamp('2026-09-01')
end = timestamp('2026-12-01')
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
    start = '2024-11-01'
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
    for trendTimeframe in ('1h','4h'):
        highBars = indexed.resample(trendTimeframe,closed='left',label='left').agg({'close':'last'})
        highTrend = highBars.close.ewm(span=200,adjust=False,min_periods=200).mean()
        trendDirection = pd.Series(np.where(highBars.close>highTrend,1,np.where(highBars.close<highTrend,-1,0)),index=highBars.index+pd.Timedelta(trendTimeframe))
        for timeframe in ('15min','30min'):
            bars = indexed.resample(timeframe,closed='left',label='left').agg({'open':'first','high':'max','low':'min','close':'last'})
            close = bars.close
            trend = trendDirection.reindex(bars.index,method='ffill').fillna(0)
            mean = close.rolling(20).mean()
            distance = (close-mean)/close.rolling(20).std()
            crossed = ((distance>0)&(distance.shift()<=0))|((distance<0)&(distance.shift()>=0))
            expectedMove = (mean-close).abs()/close
            trueRange = pd.concat([bars.high-bars.low,(bars.high-close.shift()).abs(),(bars.low-close.shift()).abs()],axis=1).max(axis=1)
            volatility = trueRange.ewm(alpha=1/14,adjust=False).mean()/close
            window = int(pd.Timedelta('14d')/pd.Timedelta(timeframe))
            elevated = volatility>volatility.rolling(window,min_periods=window).quantile(.75).shift()
            for threshold in (2,2.7):
                for confirmation in (False,True):
                    for highVolatilityOnly in (False,True):
                        allowed = (expectedMove>=.006)&(elevated if highVolatilityOnly else True)
                        if confirmation:
                            longEntry = (distance.shift()<=-threshold)&(distance>-threshold)&(distance<-.3)
                            shortEntry = (distance.shift()>=threshold)&(distance<threshold)&(distance>.3)
                        else:
                            longEntry = distance<-threshold
                            shortEntry = distance>threshold
                        raw = pd.Series(np.where(longEntry&(trend>0)&allowed,1,np.where(shortEntry&(trend<0)&allowed,-1,np.where((distance.abs()<.3)|crossed,0,np.nan))),index=bars.index).ffill().fillna(0)
                        ages = raw.groupby(raw.ne(raw.shift()).cumsum()).cumcount()
                        desired = raw.where(ages<12,0)
                        desired.index = desired.index+pd.Timedelta(timeframe)
                        name = f'{timeframe}-trend{trendTimeframe}-z{threshold}-confirm{int(confirmation)}-highVol{int(highVolatilityOnly)}'
                        output[name] = desired.reindex(indexed.index,method='ffill').fillna(0).to_numpy(dtype=np.int8)
    return output

def run(asset):
    try:
        frame,events,proxies = loadHistory(asset)
        data = tuple(frame[key].to_numpy() for key in ('time','open','high','low','close','mark','funding'))
        daily = frame.set_index(pd.to_datetime(frame.time,unit='ms',utc=True)).close.resample('1D').last()
        daily = daily[(daily.index>=pd.Timestamp('2025-01-01',tz='UTC'))&(daily.index<pd.Timestamp('2025-07-01',tz='UTC'))]
        dailyVolatility = float(np.log(daily).diff().std()*100)
        configs = options(frame)
        screening = []
        for name,direction in configs.items():
            train = evaluate(data,direction,trainStart,validationStart,normalCost)
            validation = evaluate(data,direction,validationStart,testStart,normalCost)
            stress = evaluate(data,direction,validationStart,testStart,stressCost)
            screening.append(dict(name=name,train=train['profit'],validation=validation['profit'],validationStress=stress['profit'],trainTrades=train['trades'],validationTrades=validation['trades'],validationDrawdown=validation['drawdown']))
        eligible = [row for row in screening if row['train']>0 and row['validation']>0 and row['validationStress']>0 and row['trainTrades']>=15 and row['validationTrades']>=15 and row['validationDrawdown']<=35]
        selected = max(eligible,key=lambda row:row['validationStress']/(10+row['validationDrawdown'])) if eligible else None
        row = dict(asset=asset,trainingDailyVolatility=round(dailyVolatility,3),candles=len(frame),fundingEvents=events,markProxyEvents=proxies,configurations=len(configs),eligible=len(eligible),selected=selected,bestScreened=max(screening,key=lambda item:min(item['train'],item['validationStress'])))
        if selected:
            direction = configs[selected['name']]
            row['test'] = evaluate(data,direction,testStart,freshStart,normalCost)
            row['stress'] = evaluate(data,direction,testStart,freshStart,stressCost)
            row['fresh'] = evaluate(data,direction,freshStart,end,normalCost)
            row['freshStress'] = evaluate(data,direction,freshStart,end,stressCost)
        return row
    except Exception as error:
        return dict(asset=asset,error=str(error))

if __name__=='__main__':
    rows = []
    with open('mediumWorkerResearch.jsonl','w') as output, ThreadPoolExecutor(max_workers=3) as executor:
        futures = {executor.submit(run,asset):asset for asset in assets}
        for future in as_completed(futures):
            row = future.result()
            rows.append(row)
            line = json.dumps(row,allow_nan=False,default=lambda value:value.item())
            output.write(line+'\n')
            output.flush()
            print(line,flush=True)
    completed = [row for row in rows if 'error' not in row]
    selected = [row for row in completed if row.get('selected')]
    if not completed:
        raise RuntimeError('No complete market histories')
    summary = dict(summary=True,completed=len(completed),candidateCount=sum(row['configurations'] for row in completed),selected=len(selected),positiveTest=sum(row['test']['profit']>0 for row in selected),positiveFresh=sum(row['fresh']['profit']>0 for row in selected),positiveFreshStress=sum(row['freshStress']['profit']>0 for row in selected))
    for metric in ('test','stress','fresh','freshStress'):
        summary[metric] = round(sum(row[metric]['profit'] for row in selected)/len(selected),2) if selected else 0
    print(json.dumps(summary,allow_nan=False),flush=True)
