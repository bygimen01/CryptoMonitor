import io
import json
import math
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd
from numba import njit

capital = 1000.
minute = 60000
assets = ('BTC','ETH')
leverages = (50,75,100,150,200)
fee = .0005
maintenance = .003
normalSlip = .0002
stressSlip = .0005
marginWeight = .05
maxNotional = 40000.
archive = 'https://download.gatedata.org/futures_usdt'
start = '2025-01-01'
validationStart = '2025-07-01'
testStart = '2026-01-01'
recentStart = '2026-09-01'
end = '2026-12-01'
columns = ('open','high','low','close','volume','markOpen','markHigh','markLow','markClose','funding')


def timestamp(value):
    return int(pd.Timestamp(value,tz='UTC').timestamp()*1000)


def download(asset,month,kind,usecols):
    symbol = asset+'_USDT'
    url = f'{archive}/{kind}/{month}/{symbol}-{month}.csv.gz'
    for attempt in range(3):
        try:
            request = urllib.request.Request(url,headers={'User-Agent':'MarketResearch/1.0'})
            with urllib.request.urlopen(request,timeout=40) as response:
                payload = response.read()
            return pd.read_csv(io.BytesIO(payload),compression='gzip',header=None,usecols=usecols,dtype=np.float64)
        except Exception as error:
            if attempt==2:
                raise RuntimeError(f'{url}: {error}') from error
            time.sleep(2**attempt)


def loadMonth(asset,month,cache):
    path = cache/f'{asset}-{month}.npz'
    if path.exists():
        with np.load(path) as saved:
            return saved['rows'],int(saved['markSamples']),int(saved['fundingEvents'])
    beginning = pd.Timestamp(month+'01',tz='UTC')
    finish = beginning+pd.offsets.MonthBegin(1)
    lower = int(beginning.timestamp())
    upper = int(finish.timestamp())
    times = np.arange(lower,upper,60,dtype=np.int64)
    candles = download(asset,month,'candlesticks_1m',[0,1,2,3,4,5])
    candles.columns = ['time','volume','close','high','low','open']
    candles = candles[(candles.time>=lower)&(candles.time<upper)].drop_duplicates().sort_values('time')
    if candles.time.duplicated().any() or not np.isin(candles.time.to_numpy(),times).all() or len(candles)<len(times)*.995:
        raise ValueError(f'Excessive traded candle gaps or conflicting timestamps {asset} {month}: {len(candles)}/{len(times)}')
    if (candles[['open','high','low','close']]<=0).any().any() or not np.isfinite(candles.to_numpy()).all():
        raise ValueError(f'Invalid traded candles {asset} {month}')
    if ((candles.high<candles[['open','close','low']].max(axis=1))|(candles.low>candles[['open','close','high']].min(axis=1))).any():
        raise ValueError(f'Invalid traded candle bounds {asset} {month}')
    candles = candles.set_index('time').reindex(times)
    marks = download(asset,month,'mark_prices',[0,2])
    marks.columns = ['time','mark']
    marks = marks[(marks.time>=lower)&(marks.time<upper)&(marks.mark>0)].sort_values('time')
    markCount = len(marks)
    marks['bucket'] = (marks.time//60*60).astype(np.int64)
    grouped = marks.groupby('bucket').mark.agg(['first','max','min','last']).reindex(times)
    gaps = int(grouped['first'].isna().sum())
    if gaps>len(times)*.005:
        raise ValueError(f'Too many missing mark minutes {asset} {month}: {gaps}')
    funding = download(asset,month,'funding_applies',[0,1])
    funding.columns = ['time','rate']
    funding = funding[(funding.time>=lower)&(funding.time<upper)].drop_duplicates().sort_values('time')
    funding['bucket'] = (funding.time//60*60).astype(np.int64)
    if funding.bucket.duplicated().any() or not len(funding) or not np.isfinite(funding.rate).all():
        raise ValueError(f'Invalid funding archive {asset} {month}')
    if funding.time.iloc[0]-lower>86400 or upper-funding.time.iloc[-1]>86400+60 or funding.time.diff().dropna().max()>86400+60:
        raise ValueError(f'Incomplete funding archive {asset} {month}')
    fundingRates = funding.set_index('bucket').rate.reindex(times,fill_value=0.).to_numpy()
    rows = np.column_stack((times*1000,candles[['open','high','low','close','volume']].to_numpy(),grouped.to_numpy(),fundingRates))
    np.savez_compressed(path,rows=rows,markSamples=markCount,fundingEvents=len(funding))
    return rows,markCount,len(funding)


def loadHistory(asset,cache):
    months = pd.date_range(start,end,freq='MS',inclusive='left').strftime('%Y%m')
    batches = {}
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {executor.submit(loadMonth,asset,month,cache):month for month in months}
        for future in as_completed(futures):
            month = futures[future]
            try:
                batches[month] = future.result()
            except Exception as error:
                print(f'{asset} {month}: {error}',flush=True)
                raise
            print(f'{asset} {month}: {len(batches[month][0])} candles, {batches[month][1]} mark observations',flush=True)
    rows = np.concatenate([batches[month][0] for month in months])
    times = rows[:,0].astype(np.int64)
    if not np.array_equal(times,np.arange(timestamp(start),timestamp(end),minute,dtype=np.int64)):
        raise ValueError(f'Incomplete history: {asset}')
    return rows,sum(batch[1] for batch in batches.values()),sum(batch[2] for batch in batches.values())


def signals(rows):
    index = pd.to_datetime(rows[:,0].astype(np.int64),unit='ms',utc=True)
    frame = pd.DataFrame(rows[:,1:6],columns=columns[:5],index=index)
    result = {}
    for minutes in (1,3,5):
        interval = f'{minutes}min'
        bars = frame.resample(interval,origin='epoch').agg(dict(open='first',high='max',low='min',close='last',volume='sum'))
        complete = frame.close.resample(interval,origin='epoch').count()==minutes
        bars = bars.where(complete,axis=0)
        warmed = complete.rolling(60,min_periods=60).sum()==60
        close = bars.close
        trend = close.ewm(span=60,adjust=False,min_periods=60).mean()
        fast = close.ewm(span=15,adjust=False,min_periods=15).mean()
        up = (close>trend)&(fast>trend)
        down = (close<trend)&(fast<trend)
        mean = close.rolling(20).mean()
        zscore = (close-mean)/close.rolling(20).std().replace(0,np.nan)
        trueRange = pd.concat([bars.high-bars.low,(bars.high-close.shift()).abs(),(bars.low-close.shift()).abs()],axis=1).max(axis=1)
        atr = trueRange.rolling(20).mean()
        volume = bars.volume>bars.volume.rolling(40).median().shift()*1.5
        returns = close.diff(3)
        rsiChange = close.diff()
        gain = rsiChange.clip(lower=0).ewm(alpha=1/14,adjust=False,min_periods=14).mean()
        loss = (-rsiChange.clip(upper=0)).ewm(alpha=1/14,adjust=False,min_periods=14).mean()
        rsi = 100-100/(1+gain/loss.replace(0,np.nan))
        patterns = {}
        for lookback in (20,40):
            upper = bars.high.rolling(lookback).max().shift()
            lower = bars.low.rolling(lookback).min().shift()
            patterns[f'breakout{lookback}'] = ((close>upper)&up&volume,(close<lower)&down&volume)
        patterns['impulse'] = ((returns>atr*2)&up&volume,(returns<-atr*2)&down&volume)
        for threshold in (1.5,2.5):
            long = (zscore.shift()<-threshold)&(zscore>=-threshold)
            short = (zscore.shift()>threshold)&(zscore<=threshold)
            patterns[f'pullback{threshold}'] = (long&up,short&down)
            patterns[f'reversal{threshold}'] = (long,short)
        previousAtr = atr.shift()
        strongVolume = bars.volume>bars.volume.rolling(60).median().shift()*2.5
        spread = (bars.high-bars.low).replace(0,np.nan)
        location = (close-bars.low)/spread
        channelUpper = bars.high.rolling(30).max().shift()
        channelLower = bars.low.rolling(30).min().shift()
        width = close.rolling(20).std()/mean
        compressed = width.shift()<width.rolling(200).quantile(.20).shift(2)
        patterns['squeezeBreakout'] = ((close>channelUpper)&compressed&up&volume,(close<channelLower)&compressed&down&volume)
        patterns['rangeExpansion'] = ((spread>previousAtr*2.5)&(location>.85)&strongVolume&up,(spread>previousAtr*2.5)&(location<.15)&strongVolume&down)
        patterns['failedBreakout'] = ((bars.low<channelLower)&(location>.80)&(close>channelLower)&volume,(bars.high>channelUpper)&(location<.20)&(close<channelUpper)&volume)
        patterns['strongTrendPullback'] = ((zscore.shift()<-2.5)&(zscore>=-2.5)&up&(trend.diff(15)>0)&(close>bars.open),(zscore.shift()>2.5)&(zscore<=2.5)&down&(trend.diff(15)<0)&(close<bars.open))
        patterns['extremeReversal'] = ((zscore.shift()<-3)&(zscore>=-3)&(close>bars.open),(zscore.shift()>3)&(zscore<=3)&(close<bars.open))
        patterns['rsiReversal'] = ((rsi.shift()<25)&(rsi>=25),(rsi.shift()>75)&(rsi<=75))
        for name,(long,short) in patterns.items():
            direction = np.where(long&warmed,1,np.where(short&warmed,-1,0)).astype(np.int8)
            selected = np.flatnonzero(direction)
            entryTimes = bars.index.as_unit('ms').asi8[selected]+minutes*minute
            indices = np.searchsorted(rows[:,0],entryTimes)
            valid = indices<len(rows)
            result[f'{minutes}m-{name}'] = (indices[valid].astype(np.int64),direction[selected][valid])
    return result


@njit(cache=True)
def evaluate(rows,entries,directions,beginning,finish,leverage,stopFraction,target,maxHold,slip,weight,makerOffset=0.):
    cash = 1000.
    peak = cash
    drawdown = 0.
    closed = 0
    wins = 0
    liquidations = 0
    gapLiquidations = 0
    fees = 0.
    fundingTotal = 0.
    grossProfit = 0.
    grossLoss = 0.
    nextAllowed = beginning
    stopDistance = (1./leverage-.003-.0005)*stopFraction
    cursor = np.searchsorted(entries,beginning)
    for eventIndex in range(cursor,len(entries)):
        entryIndex = entries[eventIndex]
        if entryIndex>=finish-maxHold-4:
            break
        if entryIndex<nextAllowed or cash<10 or stopDistance<=0:
            continue
        if not np.isfinite(rows[entryIndex,6]) or not np.isfinite(rows[entryIndex,1]):
            continue
        direction = directions[eventIndex]
        maker = makerOffset>0.
        entry = rows[entryIndex,1]*(1+direction*slip)
        fillBuffer = .00005 if slip<=.0002 else .0002
        if maker:
            if entryIndex==0 or not np.isfinite(rows[entryIndex-1,4]):
                continue
            entry = rows[entryIndex-1,4]*(1-direction*makerOffset)
            if direction*(rows[entryIndex,1]-entry)<=0:
                continue
            submitted = entryIndex
            filled = False
            for pending in range(submitted,submitted+3):
                if not np.isfinite(rows[pending,1]) or not np.isfinite(rows[pending,6]):
                    break
                if (direction>0 and rows[pending,3]<=entry*(1-fillBuffer)) or (direction<0 and rows[pending,2]>=entry*(1+fillBuffer)):
                    entryIndex = pending
                    filled = True
                    break
            if not filled:
                nextAllowed = submitted+3
                continue
        notional = min(cash*weight*leverage,40000.)
        allocated = notional/leverage
        entryFee = notional*(.0002 if maker else .0005)
        if notional<10 or allocated+entryFee>cash:
            continue
        quantity = notional/entry
        stop = entry*(1-direction*stopDistance)
        take = entry*(1+direction*target)
        netFunding = 0.
        exitPrice = entry
        exitIndex = entryIndex+maxHold
        liquidated = False
        gap = False
        makerExit = False
        for barIndex in range(entryIndex,entryIndex+maxHold+1):
            bar = rows[barIndex]
            if barIndex>entryIndex and bar[10]!=0.:
                if np.isfinite(bar[6]):
                    netFunding -= direction*quantity*bar[6]*bar[10]
            collateral = max(0.,allocated+min(0.,netFunding))
            if not np.isfinite(bar[6]) or not np.isfinite(bar[1]):
                liquidated = True
                gap = True
            else:
                worstMark = bar[8] if direction>0 else bar[7]
                mark = bar[6] if barIndex==entryIndex+maxHold else worstMark
                remaining = collateral+direction*quantity*(mark-entry)
                required = quantity*mark*(.003+.0005)
                if remaining<=required:
                    liquidated = True
            if liquidated:
                exitIndex = barIndex
                break
            if barIndex==entryIndex+maxHold:
                exitPrice = bar[1]*(1-direction*slip)
                break
            if direction>0:
                stopHit = bar[3]<=stop
                targetHit = bar[2]>=take*(1+fillBuffer if maker else 1.)
                stopFill = min(stop,bar[1])
            else:
                stopHit = bar[2]>=stop
                targetHit = bar[3]<=take*(1-fillBuffer if maker else 1.)
                stopFill = max(stop,bar[1])
            if stopHit:
                exitPrice = stopFill*(1-direction*slip)
                exitIndex = barIndex
                break
            if targetHit and (not maker or barIndex>entryIndex):
                makerExit = maker
                exitPrice = take if maker else take*(1-direction*slip)
                exitIndex = barIndex
                break
        if liquidated:
            net = -max(0.,allocated+min(0.,netFunding))-entryFee+netFunding
            exitFee = 0.
            liquidations += 1
            gapLiquidations += int(gap)
        else:
            exitFee = quantity*exitPrice*(.0002 if makerExit else .0005)
            net = direction*quantity*(exitPrice-entry)-entryFee-exitFee+netFunding
        cash += net
        fees += entryFee+exitFee
        fundingTotal += netFunding
        closed += 1
        wins += int(net>0)
        grossProfit += max(0.,net)
        grossLoss += max(0.,-net)
        peak = max(peak,cash)
        drawdown = max(drawdown,1-cash/peak)
        nextAllowed = exitIndex+1
    return cash-1000.,closed,wins,liquidations,drawdown,fees,fundingTotal,gapLiquidations,grossProfit,grossLoss


def metrics(rows,entry,direction,fromDate,toDate,leverage,configuration,slip,weight=marginWeight):
    beginning = int(np.searchsorted(rows[:,0],timestamp(fromDate)))
    finish = int(np.searchsorted(rows[:,0],timestamp(toDate)))
    stop,target,hold,makerOffset = configuration
    values = evaluate(rows,entry,direction,beginning,finish,leverage,stop,target,hold,slip,weight,makerOffset)
    names = ('profit','trades','wins','liquidations','drawdown','fees','funding','gapLiquidations','grossProfit','grossLoss')
    return {name:int(value) if name in ('trades','wins','liquidations','gapLiquidations') else round(float(value),4) for name,value in zip(names,values)}


def rankCandidate(record):
    return min(record['train']['profit'],record['validationStress']['profit'])/(1+100*record['validationStress']['drawdown'])


def runAsset(asset,cache):
    rows,markSamples,fundingEvents = loadHistory(asset,cache)
    candidates = signals(rows)
    results = []
    for leverage in leverages:
        screened = []
        for name,(entries,directions) in candidates.items():
            for stop in (.4,.7):
                for target in (.0025,.004,.007,.012):
                    for hold in (5,15,30,60):
                      for makerOffset in (.0003,.0007):
                        configuration = (stop,target,hold,makerOffset)
                        train = metrics(rows,entries,directions,start,validationStart,leverage,configuration,normalSlip)
                        validation = metrics(rows,entries,directions,validationStart,testStart,leverage,configuration,normalSlip)
                        validationStress = metrics(rows,entries,directions,validationStart,testStart,leverage,configuration,stressSlip)
                        screened.append(dict(signal=name,stopFraction=stop,target=target,maxHold=hold,makerOffset=makerOffset,train=train,validation=validation,validationStress=validationStress))
        eligible = [record for record in screened if record['train']['profit']>0 and record['validation']['profit']>0 and record['validationStress']['profit']>0 and record['train']['trades']>=50 and record['validation']['trades']>=50 and record['validationStress']['drawdown']<=.30]
        sufficient = [record for record in screened if record['train']['trades']>=50 and record['validation']['trades']>=50]
        best = max(eligible,key=rankCandidate) if eligible else max(sufficient or screened,key=lambda record:min(record['train']['profit'],record['validationStress']['profit']))
        result = dict(asset=asset,leverage=leverage,configurations=len(screened),eligible=len(eligible),best=best,markSamples=markSamples,candles=len(rows),markGaps=int(np.isnan(rows[:,6]).sum()),tradedGaps=int(np.isnan(rows[:,1]).sum()),fundingEvents=fundingEvents)
        name = best['signal']
        entries,directions = candidates[name]
        configuration = (best['stopFraction'],best['target'],best['maxHold'],best['makerOffset'])
        if eligible:
            result['test'] = metrics(rows,entries,directions,testStart,recentStart,leverage,configuration,normalSlip)
            result['testStress'] = metrics(rows,entries,directions,testStart,recentStart,leverage,configuration,stressSlip)
            result['recent'] = metrics(rows,entries,directions,recentStart,end,leverage,configuration,normalSlip)
            result['recentStress'] = metrics(rows,entries,directions,recentStart,end,leverage,configuration,stressSlip)
            result['test20Margin'] = metrics(rows,entries,directions,testStart,end,leverage,configuration,normalSlip,.20)
            result['passed'] = all(result[key]['profit']>0 and result[key]['drawdown']<=.30 for key in ('test','testStress','recent','recentStress')) and result['test']['trades']>=50 and result['recent']['trades']>=20
        else:
            result['passed'] = False
            result['diagnostic2026'] = metrics(rows,entries,directions,testStart,end,leverage,configuration,normalSlip)
            result['diagnostic2026Stress'] = metrics(rows,entries,directions,testStart,end,leverage,configuration,stressSlip)
            result['diagnostic2026Margin20'] = metrics(rows,entries,directions,testStart,end,leverage,configuration,normalSlip,.20)
        results.append(result)
        print(json.dumps(result,allow_nan=False),flush=True)
    return results


def selfTest():
    rows = np.array([[index*60000.,100.,100.,100.,100.,10.,100.,100.,100.,100.,0.] for index in range(10)])
    entries = np.array([1],dtype=np.int64)
    directions = np.array([1],dtype=np.int8)
    result = evaluate(rows,entries,directions,0,10,200,.7,.004,3,.0002,.05)
    assert result[1]==1 and result[0]<0 and result[2]==0 and result[3]==0
    rows[2,8] = 99.7
    result = evaluate(rows,entries,directions,0,10,200,.7,.004,3,.0002,.05)
    assert result[3]==1 and abs(result[0]+55.)<1e-8
    rows[2,8] = 100.
    rows[2,2] = 101.
    result = evaluate(rows,entries,directions,0,10,50,.7,.004,3,.0002,.05)
    assert result[0]>0 and result[2]==1
    rows[2,2] = 100.
    rows[1,3] = 99.95
    rows[2,2] = 100.6
    result = evaluate(rows,entries,directions,0,10,50,.7,.004,3,.0002,.05,.0003)
    assert result[1]==1 and result[2]==1 and result[5]<3.
    print('Backtest accounting, fees, maker execution assumptions and intrabar liquidation checks passed',flush=True)


if __name__=='__main__':
    selfTest()
    if '--selfTest' not in sys.argv:
        cache = Path('extremeScalpCache')
        cache.mkdir(exist_ok=True)
        output = Path('extremeScalpResearchMaker.json')
        result = []
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = {executor.submit(runAsset,asset,cache):asset for asset in assets}
            for future in as_completed(futures):
                asset = futures[future]
                try:
                    result.extend(future.result())
                except Exception as error:
                    result.append(dict(asset=asset,error=str(error)))
                    print(f'{asset}: {error}',flush=True)
                output.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
        print(json.dumps(dict(completed=len([row for row in result if 'error' not in row]),passed=sum(row.get('passed',False) for row in result))),flush=True)
