import json
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
import numpy as np
import pandas as pd
from independentBreakout import download,timestamp,capital
from slowStrategyResearch import candidates,evaluate

step = 900000
universe = ['BTC','ETH','SOL','XRP','DOGE','LINK','AVAX','ADA','LTC','BCH','DOT','UNI','AAVE','NEAR','ATOM','ETC','FIL','TRX','SUI','APT']
fixedRank = ['LINK','AVAX','ETH','DOGE','FIL','AAVE','ETC']

def loadShortMonth(symbol,month):
    candles = download(f'klines/{symbol}/15m/{symbol}-15m-{month}.zip')
    marks = download(f'markPriceKlines/{symbol}/15m/{symbol}-15m-{month}.zip')
    funding = download(f'fundingRate/{symbol}/{symbol}-fundingRate-{month}.zip')
    if not candles or not marks or not funding:
        raise ValueError(f'Empty archive for {symbol} {month}')
    return candles,marks,funding

def loadHistory(asset):
    symbol = asset+'USDT'
    start = '2024-05-01'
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



def selection(frames,signals,assetNames):
    dates = pd.date_range('2025-01-01','2026-12-01',freq='MS',inclusive='left')
    datasets = [tuple(frame[key].to_numpy() for key in ('time','open','high','low','close','mark','funding')) for frame in frames]
    dynamic = {}
    fixed = {}
    selectionRows = {}
    for date in dates:
        boundary = timestamp(date.strftime('%Y-%m-%d'))
        lookback = timestamp((date-pd.DateOffset(months=6)).strftime('%Y-%m-%d'))
        eligible = []
        for assetIndex,(data,direction) in enumerate(zip(datasets,signals)):
            normal = evaluate(data,direction,lookback,boundary,.001)
            stress = evaluate(data,direction,lookback,boundary,.002)
            if normal['profit']>0 and stress['profit']>0 and normal['trades']>=5 and stress['drawdown']<=25:
                score = stress['profit']/(10+stress['drawdown'])
                eligible.append((score,assetIndex,normal['profit'],stress['profit'],stress['drawdown'],normal['trades']))
        ranked = sorted(eligible,reverse=True)[:7]
        dynamic[boundary] = [entry[1] for entry in ranked]
        fixed[boundary] = [assetNames.index(asset) for asset in fixedRank if asset in assetNames]
        selectionRows[date.strftime('%Y-%m')] = [dict(asset=assetNames[entry[1]],score=round(entry[0],4),normal=entry[2],stress=entry[3],drawdown=entry[4],trades=entry[5]) for entry in ranked]
    return dynamic,fixed,selectionRows

def calculate(frames,signals,start,end,cost,assetNames,selectionSchedule):
    shared = True
    weight = .4
    riskGuard = True
    times = frames[0].time.to_numpy()
    left = int(np.searchsorted(times,timestamp(start)))
    right = int(np.searchsorted(times,timestamp(end)))
    opens = np.stack([frame.open.to_numpy() for frame in frames],axis=1)
    closes = np.stack([frame.close.to_numpy() for frame in frames],axis=1)
    highs = np.stack([frame.high.to_numpy() for frame in frames],axis=1)
    lows = np.stack([frame.low.to_numpy() for frame in frames],axis=1)
    settlements = np.stack([(frame.mark*frame.funding).to_numpy() for frame in frames],axis=1)
    direction = np.stack(signals,axis=1)
    count = len(frames)
    cash = np.full(1 if shared else count,capital if shared else capital/count)
    quantities = np.zeros(count)
    entries = np.zeros(count)
    tradeStart = np.zeros(count)
    tradeFunding = np.zeros(count)
    fees = fundingPnl = 0.0
    peak = capital
    drawdown = 0.0
    trades = wins = 0
    exposure = []
    equityHistory = []
    closedByAsset = dict.fromkeys(assetNames,0)
    riskExits = 0
    blocked = {}
    activeIndices = []
    for index in range(left,right):
        if int(times[index]) in selectionSchedule:
            activeIndices = selectionSchedule[int(times[index])]
        price = opens[index]
        payment = -quantities*settlements[index]
        fundingPnl += payment.sum()
        tradeFunding += payment
        if shared:
            cash[0] += payment.sum()
        else:
            cash += payment
        if riskGuard:
            boundary = times[index]//14400000
            currentEquity = cash[0]+np.dot(quantities,price-entries)
            while np.any(quantities) and (currentEquity<=0 or np.dot(np.abs(quantities),price)>.95*currentEquity):
                assetIndex = int(np.argmax(np.abs(quantities)*price))
                fee = abs(quantities[assetIndex])*price[assetIndex]*cost
                pnl = quantities[assetIndex]*(price[assetIndex]-entries[assetIndex])
                cash[0] += pnl-fee
                fees += fee
                trades += 1
                wins += pnl-fee-tradeStart[assetIndex]+tradeFunding[assetIndex]>0
                closedByAsset[assetNames[assetIndex]] += 1
                riskExits += 1
                blocked[assetIndex] = boundary
                quantities[assetIndex] = 0.0
                tradeFunding[assetIndex] = 0.0
                currentEquity = cash[0]+np.dot(quantities,price-entries)
        if index==left or times[index]%14400000==0:
            desired = direction[index]
            for assetIndex in range(count):
                if quantities[assetIndex] and np.sign(quantities[assetIndex])!=desired[assetIndex]:
                    account = 0 if shared else assetIndex
                    fee = abs(quantities[assetIndex])*price[assetIndex]*cost
                    pnl = quantities[assetIndex]*(price[assetIndex]-entries[assetIndex])
                    cash[account] += pnl-fee
                    fees += fee
                    trades += 1
                    wins += pnl-fee-tradeStart[assetIndex]+tradeFunding[assetIndex]>0
                    closedByAsset[assetNames[assetIndex]] += 1
                    quantities[assetIndex] = 0.0
                    tradeFunding[assetIndex] = 0.0
            for assetIndex in activeIndices:
                if quantities[assetIndex] or not desired[assetIndex] or blocked.get(assetIndex)==times[index]//14400000:
                    continue
                account = 0 if shared else assetIndex
                if shared:
                    currentEquity = cash[0]+np.dot(quantities,price-entries)
                    if np.count_nonzero(quantities)>=2:
                        continue
                    remaining = 2*weight*currentEquity-np.dot(np.abs(quantities),price)
                    notional = min(weight*currentEquity,remaining)
                else:
                    notional = .9*cash[account]
                if notional<=0:
                    continue
                entries[assetIndex] = price[assetIndex]
                quantities[assetIndex] = desired[assetIndex]*notional/price[assetIndex]
                fee = notional*cost
                tradeStart[assetIndex] = fee
                cash[account] -= fee
                fees += fee
        equity = cash.sum()+np.dot(quantities,closes[index]-entries)
        adverse = cash.sum()+np.dot(quantities,np.where(quantities>=0,lows[index],highs[index])-entries)
        if equity<=0 or adverse<=0:
            raise RuntimeError('Portfolio insolvency: liquidation rules not modeled')
        peak = max(peak,equity)
        drawdown = max(drawdown,1-min(equity,adverse)/peak)
        if index==right-1:
            for assetIndex in range(count):
                if quantities[assetIndex]:
                    fee = abs(quantities[assetIndex])*closes[index,assetIndex]*cost
                    pnl = quantities[assetIndex]*(closes[index,assetIndex]-entries[assetIndex])
                    fees += fee
                    equity -= fee
                    trades += 1
                    wins += pnl-fee-tradeStart[assetIndex]+tradeFunding[assetIndex]>0
                    closedByAsset[assetNames[assetIndex]] += 1
        equityHistory.append(equity)
        exposure.append(float(np.dot(np.abs(quantities),closes[index])/equity))
    monthly = pd.Series(equityHistory,index=pd.to_datetime(times[left:right],unit='ms',utc=True)).resample('ME').last()
    return dict(profit=round(float(equityHistory[-1]-capital),2),drawdown=round(float(drawdown*100),2),trades=trades,wins=int(wins),costs=round(float(fees),2),funding=round(float(fundingPnl),2),averageExposure=round(float(np.mean(exposure)*100),2),maxExposure=round(float(np.max(exposure)*100),2),monthlyEquity={date.strftime('%Y-%m'):round(float(value),2) for date,value in monthly.items()},closedByAsset=closedByAsset,riskExits=riskExits)


if __name__=='__main__':
    histories = {}
    failures = {}
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = {executor.submit(loadHistory,asset):asset for asset in universe}
        for future in as_completed(futures):
            asset = futures[future]
            try:
                histories[asset] = future.result()
                print(json.dumps(dict(asset=asset,candles=len(histories[asset][0]),fundingEvents=histories[asset][1],markProxyEvents=histories[asset][2])),flush=True)
            except Exception as error:
                failures[asset] = str(error)
                print(json.dumps(dict(asset=asset,error=str(error))),flush=True)
    assetNames = [asset for asset in universe if asset in histories]
    if len(assetNames)<len(universe) or any(asset not in histories for asset in fixedRank):
        raise RuntimeError(f'Incomplete universe: {failures}')
    frames = [histories[asset][0] for asset in assetNames]
    for frame in frames[1:]:
        if not np.array_equal(frame.time.to_numpy(),frames[0].time.to_numpy()):
            raise ValueError('Mismatched market timestamps')
    signals = [candidates(frame)['4h-TrendPullback20-longShort'] for frame in frames]
    dynamic,fixed,selectionRows = selection(frames,signals,assetNames)
    rows = []
    for period,start,end in (('2025','2025-01-01','2026-01-01'),('2026','2026-01-01','2026-12-01')):
        for name,schedule in (('dynamic',dynamic),('fixed',fixed)):
            for cost in (.001,.002):
                result = calculate(frames,signals,start,end,cost,assetNames,schedule)
                row = dict(period=period,mode=name,costPerOperation=cost,**result)
                rows.append(row)
                print(json.dumps(row,allow_nan=False),flush=True)
    metadata = dict(assets=assetNames,selection=selectionRows,failures=failures,markProxyEvents=sum(histories[asset][2] for asset in assetNames))
    print(json.dumps(dict(summary=True,selection=selectionRows),allow_nan=False),flush=True)
    with open('dynamicUniverseResearch.json','w') as output:
        json.dump(dict(metadata=metadata,results=rows),output,indent=2,allow_nan=False)
