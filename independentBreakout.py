import csv
import io
import json
import math
import time
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import numpy as np
import pandas as pd

capital = 1000.0
step = 900000
baseUrl = 'https://data.binance.vision/data/futures/um/monthly'
assets = ['AAVE','SOL','BTC','ETH','XRP','DOGE','LINK','AVAX','ADA','LTC','BCH','DOT','UNI','NEAR','ATOM','ETC','FIL','TRX','SUI','APT']

def timestamp(value):
    return int(pd.Timestamp(value,tz='UTC').timestamp()*1000)

def download(path):
    for attempt in range(3):
        try:
            request = urllib.request.Request(baseUrl+'/'+path,headers={'User-Agent':'CryptoResearch/1.0'})
            with urllib.request.urlopen(request,timeout=25) as response:
                data = response.read()
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if archive.testzip() is not None:
                    raise ValueError('Corrupt archive')
                files = [name for name in archive.namelist() if name.endswith('.csv')]
                if len(files)!=1:
                    raise ValueError('Unexpected archive contents')
                with archive.open(files[0]) as file:
                    return [row for row in csv.reader(io.TextIOWrapper(file,encoding='utf-8-sig')) if row and row[0].isdigit()]
        except Exception as error:
            if attempt==2:
                raise RuntimeError(f'{path}: {error}') from error
            time.sleep(2**attempt)

def loadMonth(symbol,month):
    suffix = f'{symbol}-15m-{month}.zip'
    candles = download(f'klines/{symbol}/15m/{suffix}')
    marks = download(f'markPriceKlines/{symbol}/15m/{suffix}')
    funding = download(f'fundingRate/{symbol}/{symbol}-fundingRate-{month}.zip')
    if not candles or not marks or not funding:
        raise ValueError(f'Empty archive for {symbol} {month}')
    return candles,marks,funding

def loadHistory(asset):
    symbol = asset+'USDT'
    start = '2024-01-01' if asset in ('AAVE','SOL') else '2025-01-01'
    end = '2026-09-01'
    months = pd.date_range(start,end,freq='MS',inclusive='left').strftime('%Y-%m')
    with ThreadPoolExecutor(max_workers=5) as executor:
        batches = list(executor.map(lambda month:loadMonth(symbol,month),months))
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

def signals(frame,window):
    close = frame.close
    upper = frame.high.rolling(window).max().shift()
    lower = frame.low.rolling(window).min().shift()
    middle = close.rolling(window//2).mean()
    crossed = ((close<middle)&(close.shift()>=middle.shift()))|((close>middle)&(close.shift()<=middle.shift()))
    direction = pd.Series(np.where(close>upper,1,np.where(close<lower,-1,np.where(crossed,0,np.nan)))).ffill().fillna(0).shift().fillna(0).to_numpy()
    trueRange = pd.concat([frame.high-frame.low,(frame.high-close.shift()).abs(),(frame.low-close.shift()).abs()],axis=1).max(axis=1)
    atr = trueRange.ewm(alpha=1/14,adjust=False).mean().shift().fillna(0).to_numpy()
    return direction,atr

def evaluate(frame,window,stopMultiple,targetMultiple,cost):
    direction,atr = signals(frame,window)
    times,opens,highs,lows,closes,marks,rates = [frame[column].to_numpy() for column in ('time','open','high','low','close','mark','funding')]
    cash = peak = capital
    quantity = entry = stop = target = 0.0
    blocked = trades = wins = 0
    drawdown = fees = fundingPnl = 0.0
    entryCash = capital
    monthEquity = {}
    for index in range(200,len(frame)):
        price = opens[index]
        desired = int(direction[index])
        position = int(np.sign(quantity))
        if quantity and rates[index]:
            payment = -quantity*marks[index]*rates[index]
            cash += payment
            fundingPnl += payment
        if desired!=blocked:
            blocked = 0
        if quantity and position!=desired:
            fee = abs(quantity)*price*cost
            cash += quantity*(price-entry)-fee
            fees += fee
            quantity = 0.0
            trades += 1
            wins += cash>entryCash
        if not quantity and desired and desired!=blocked and cash>0:
            entryCash = cash
            entry = price
            quantity = desired*cash*.9/price
            fee = abs(quantity)*price*cost
            cash -= fee
            fees += fee
            stop = entry-desired*atr[index]*stopMultiple
            target = entry+desired*atr[index]*targetMultiple
        if quantity:
            position = int(np.sign(quantity))
            stopHit = stopMultiple and (lows[index]<=stop if position>0 else highs[index]>=stop)
            targetHit = targetMultiple and (highs[index]>=target if position>0 else lows[index]<=target)
            exitPrice = None
            if stopHit:
                exitPrice = min(price,stop) if position>0 else max(price,stop)
            elif targetHit:
                exitPrice = target
            adverse = lows[index] if position>0 else highs[index]
            if stopHit:
                adverse = exitPrice
            drawdown = max(drawdown,1-(cash+quantity*(adverse-entry))/peak)
            if exitPrice is not None:
                fee = abs(quantity)*exitPrice*cost
                cash += quantity*(exitPrice-entry)-fee
                fees += fee
                blocked = position
                quantity = 0.0
                trades += 1
                wins += cash>entryCash
        equity = cash+quantity*(closes[index]-entry)
        if index==len(frame)-1 and quantity:
            fee = abs(quantity)*closes[index]*cost
            equity -= fee
            fees += fee
            trades += 1
            wins += equity>entryCash
        peak = max(peak,equity)
        drawdown = max(drawdown,1-equity/peak)
        month = datetime.fromtimestamp(times[index]/1000,timezone.utc).strftime('%Y-%m')
        monthEquity[month] = equity
        if equity<=0:
            break
    previous = capital
    monthly = {}
    for month,equity in monthEquity.items():
        monthly[month] = round(100*(equity/previous-1),3)
        previous = equity
    return dict(profit=round(previous-capital,2),endingEquity=round(previous,2),drawdown=round(drawdown*100,2),trades=trades,wins=int(wins),costs=round(fees,2),fundingPnl=round(fundingPnl,2),positiveMonths=sum(value>0 for value in monthly.values()),months=len(monthly),monthlyReturns=monthly)

def run(asset):
    try:
        frame,events,markProxyEvents = loadHistory(asset)
        configurations = [(96,3,6)]
        if asset=='SOL':
            configurations.append((96,0,0))
        results = []
        for window,stop,target in configurations:
            results.append(dict(window=window,stop=stop,target=target,normal=evaluate(frame,window,stop,target,.001),stress=evaluate(frame,window,stop,target,.002)))
        return dict(asset=asset,venue='Binance USD-M archive',start=int(frame.time.iloc[0]),end=int(frame.time.iloc[-1]),candles=len(frame),fundingEvents=events,markProxyEvents=markProxyEvents,results=results)
    except Exception as error:
        return dict(asset=asset,error=str(error))

if __name__=='__main__':
    successful = 0
    with open('independentBreakout.jsonl','w') as output, ThreadPoolExecutor(max_workers=3) as executor:
        futures = {executor.submit(run,asset):asset for asset in assets}
        for future in as_completed(futures):
            row = future.result()
            successful += 'error' not in row
            line = json.dumps(row,allow_nan=False,default=lambda value:value.item())
            output.write(line+'\n')
            output.flush()
            print(line,flush=True)
    if not successful:
        raise RuntimeError('No complete market histories')
