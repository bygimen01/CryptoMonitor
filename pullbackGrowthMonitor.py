import ccxt
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd

rankedAssets = ['LINK','AVAX','ETH','DOGE','FIL','AAVE','ETC']
capital = 1000.0
step = 14400000
targetWeight = .45
entryLimit = .9
strategy = 'fixed-pullback-4h-growth-45'
maxPositions = 2
stateVersion = 1

def signal(exchange,symbol):
    boundary = exchange.milliseconds()//step*step
    rows = exchange.fetch_ohlcv(symbol,'4h',since=boundary-600*step,limit=600)
    fundingReference = {int(row[0]):float(row[1]) for row in rows if row[1]>0}
    frame = pd.DataFrame(rows,columns=['time','open','high','low','close','volume']).drop_duplicates('time').sort_values('time')
    frame = frame[frame.time<boundary].reset_index(drop=True)
    if len(frame)<500 or int(frame.time.iloc[-1])!=boundary-step or not (frame.time.diff().dropna()==step).all():
        raise ValueError(f'Incomplete closed candle history: {symbol}, {len(frame)}')
    close = frame.close
    trend = close.ewm(span=200,adjust=False,min_periods=200).mean()
    mean = close.rolling(20).mean()
    distance = (close-mean)/close.rolling(20).std()
    crossed = ((distance>0)&(distance.shift()<=0))|((distance<0)&(distance.shift()>=0))
    direction = pd.Series(np.where((distance<-2)&(close>trend),1,np.where((distance>2)&(close<trend),-1,np.where((distance.abs()<.3)|crossed,0,np.nan)))).ffill().fillna(0)
    if not math.isfinite(distance.iloc[-1]):
        raise ValueError('Invalid signal')
    return dict(candle=int(frame.time.iloc[-1]),desired=int(direction.iloc[-1]),previous=int(direction.iloc[-2]),close=float(close.iloc[-1]),zscore=float(distance.iloc[-1]),ema200=float(trend.iloc[-1]),fundingReference=fundingReference)

def snapshot(exchange,asset):
    symbol = asset+'/USDT:USDT'
    market = exchange.market(symbol)
    if not market.get('linear') or not market.get('swap') or not market.get('active'):
        raise ValueError(f'Market unavailable: {symbol}')
    contractSize = float(market['contractSize'])
    taker = market.get('taker')
    if not contractSize>0 or taker is None or not 0<=taker<.01:
        raise ValueError(f'Invalid contract size or fee: {symbol}')
    result = signal(exchange,symbol)
    currentFunding = exchange.fetch_funding_rate(symbol)
    if currentFunding.get('fundingTimestamp') is None or currentFunding.get('fundingRate') is None:
        raise ValueError(f'Funding metadata unavailable: {symbol}')
    book = exchange.fetch_order_book(symbol,limit=50)
    observed = exchange.milliseconds()
    if not book['bids'] or not book['asks'] or book['bids'][0][0]>book['asks'][0][0]:
        raise ValueError(f'Invalid order book: {symbol}')
    if book.get('timestamp') is not None and abs(book['timestamp']-observed)>30000:
        raise ValueError(f'Stale order book: {symbol}')
    return dict(asset=asset,symbol=symbol,contractSize=contractSize,taker=float(taker),book=book,observed=observed,nextFunding=int(currentFunding['fundingTimestamp']),fundingRate=float(currentFunding['fundingRate']),**result)

def priceForContracts(snapshot,side,contracts):
    levels = snapshot['book']['asks' if side>0 else 'bids']
    remaining = contracts
    notional = 0.0
    for level in levels:
        price,available = level[:2]
        if price<=0 or available<=0:
            continue
        take = min(remaining,available)
        notional += take*price*snapshot['contractSize']
        remaining -= take
        if remaining<=1e-8:
            return dict(price=notional/(contracts*snapshot['contractSize']),notional=notional,fee=notional*snapshot['taker'])
    raise ValueError(f'Insufficient displayed depth: {snapshot["symbol"]} {contracts}')

def contractsForBudget(exchange,snapshot,side,budget):
    levels = snapshot['book']['asks' if side>0 else 'bids']
    remaining = budget
    contracts = 0.0
    for level in levels:
        price,available = level[:2]
        if price<=0 or available<=0:
            continue
        take = min(available,remaining/(price*snapshot['contractSize']))
        contracts += take
        remaining -= take*price*snapshot['contractSize']
        if remaining<=1e-8:
            break
    if remaining>1e-7:
        raise ValueError(f'Insufficient displayed depth for budget: {snapshot["symbol"]}')
    try:
        contracts = float(exchange.amount_to_precision(snapshot['symbol'],contracts))
    except ccxt.InvalidOrder:
        return 0.0
    minimum = exchange.market(snapshot['symbol']).get('limits',{}).get('amount',{}).get('min') or 0
    return contracts if contracts>=minimum and contracts>0 else 0.0

def stateFromFile(path):
    if path.exists():
        state = json.loads(path.read_text())
        if state.get('version')!=stateVersion or state.get('venue')!='gate' or state.get('initialCapital')!=capital or state.get('strategy')!=strategy:
            raise RuntimeError('Unexpected stored state')
        return state
    return dict(version=stateVersion,strategy=strategy,venue='gate',initialCapital=capital,cash=capital,positions={},fees=0.0,funding=0.0,realizedPnl=0.0,closedTrades=0,wins=0,peakEquity=capital,maxDrawdown=0.0,blocked={},lastObservation=None)

def settleFunding(exchange,state,asset,snapshot,events):
    position = state['positions'][asset]
    observed = snapshot['observed']
    due = position['nextFunding']
    if due>observed:
        if observed<snapshot['nextFunding']<due:
            position['nextFunding'] = snapshot['nextFunding']
        return
    since = position['fundingCursor']+1
    history = exchange.fetch_funding_rate_history(snapshot['symbol'],since=since,limit=100)
    confirmed = sorted([item for item in history if item.get('timestamp') is not None and since<=item['timestamp']<=observed and item.get('fundingRate') is not None],key=lambda item:item['timestamp'])
    if len(confirmed)>=100 or not any(abs(item['timestamp']-due)<=60000 for item in confirmed):
        raise RuntimeError(f'Funding settlement not yet confirmed: {asset} {due}')
    for item in confirmed:
        eventTime = int(item['timestamp'])
        if eventTime<=position['fundingCursor']:
            continue
        price = None
        priceSource = None
        for timeframe,interval in (('1m',60000),('15m',900000),('4h',14400000)):
            boundary = eventTime//interval*interval
            if abs(boundary-eventTime)>1000:
                continue
            for mark in (True,False):
                try:
                    if mark and not exchange.has.get('fetchMarkOHLCV'):
                        continue
                    operation = exchange.fetch_mark_ohlcv if mark else exchange.fetch_ohlcv
                    rows = operation(snapshot['symbol'],timeframe,since=boundary-2*interval,limit=8)
                    match = next((row for row in rows if row[0]==boundary and row[1]>0),None)
                    if match:
                        price = float(match[1])
                        priceSource = ('mark' if mark else 'tradedOpenProxy')+'-'+timeframe
                        break
                except (ccxt.BaseError,NotImplementedError):
                    continue
            if price is not None:
                break
        if price is None and eventTime in snapshot['fundingReference']:
            price = snapshot['fundingReference'][eventTime]
            priceSource = 'tradedOpenProxy-4h'
        if price is None:
            raise RuntimeError(f'Missing funding reference price: {asset} {eventTime}')
        rate = float(item['fundingRate'])
        payment = -position['side']*position['contracts']*snapshot['contractSize']*price*rate
        state['cash'] += payment
        state['funding'] += payment
        position['funding'] += payment
        position['fundingCursor'] = eventTime
        events.append(dict(type='funding',asset=asset,timestamp=eventTime,rate=rate,referencePrice=price,priceSource=priceSource,paperPayment=payment))
    if snapshot['nextFunding']<=observed:
        raise RuntimeError(f'Next funding timestamp not refreshed: {asset}')
    position['nextFunding'] = snapshot['nextFunding']

def valuation(state,snapshots):
    equity = state['cash']
    gross = 0.0
    details = {}
    for asset,position in state['positions'].items():
        snapshot = snapshots[asset]
        if snapshot['contractSize']!=position['contractSize']:
            raise RuntimeError(f'Contract size changed: {asset}')
        quote = priceForContracts(snapshot,-position['side'],position['contracts'])
        pnl = position['side']*position['contracts']*position['contractSize']*(quote['price']-position['entryPrice'])
        equity += pnl-quote['fee']
        gross += quote['notional']
        details[asset] = dict(exitQuote=quote['price'],estimatedExitFee=quote['fee'],unrealizedPnl=pnl,notional=quote['notional'])
    return equity,gross,details

def closePosition(state,asset,snapshot,reason,events):
    position = state['positions'][asset]
    quote = priceForContracts(snapshot,-position['side'],position['contracts'])
    pnl = position['side']*position['contracts']*position['contractSize']*(quote['price']-position['entryPrice'])
    net = pnl-quote['fee']-position['entryFee']+position['funding']
    state['cash'] += pnl-quote['fee']
    state['fees'] += quote['fee']
    state['realizedPnl'] += net
    state['closedTrades'] += 1
    state['wins'] += int(net>0)
    events.append(dict(type='paperClose',asset=asset,side=position['side'],reason=reason,quote=quote,contracts=position['contracts'],netPnl=net,observed=snapshot['observed']))
    del state['positions'][asset]
    if reason=='exposureRisk':
        state['blocked'][asset] = snapshot['candle']

def run(directory):
    directory.mkdir(parents=True,exist_ok=True)
    statePath = directory/'pullbackGrowthState.json'
    journalPath = directory/'pullbackGrowthJournal.jsonl'
    state = stateFromFile(statePath)
    exchange = ccxt.gate({'enableRateLimit':True,'timeout':20000})
    exchange.load_markets()
    snapshots = {}
    for asset in rankedAssets:
        snapshots[asset] = snapshot(exchange,asset)
    events = []
    if state['lastObservation']:
        elapsed = (datetime.now(timezone.utc)-datetime.fromisoformat(state['lastObservation'])).total_seconds()
        if elapsed>1800:
            state['observationGaps'] = state.get('observationGaps',0)+1
            events.append(dict(type='observationGap',seconds=round(elapsed),previous=state['lastObservation'],missedSignalsNotReconstructed=True))
    for asset in list(state['positions']):
        settleFunding(exchange,state,asset,snapshots[asset],events)
    for asset in list(state['positions']):
        position = state['positions'][asset]
        if position['side']!=snapshots[asset]['desired']:
            closePosition(state,asset,snapshots[asset],'signalChanged',events)
    equity,gross,details = valuation(state,snapshots)
    while state['positions'] and equity<=0:
        largest = max(details,key=lambda asset:details[asset]['notional'])
        closePosition(state,largest,snapshots[largest],'insolvency',events)
        state['halted'] = True
        equity,gross,details = valuation(state,snapshots)
    if equity<=0:
        state['halted'] = True
    for asset in rankedAssets:
        current = snapshots[asset]
        if state.get('halted') or len(state['positions'])>=maxPositions:
            break
        if not current['desired'] or asset in state['positions'] or state['blocked'].get(asset)==current['candle']:
            continue
        equity,gross,details = valuation(state,snapshots)
        budget = min(targetWeight*equity,entryLimit*equity-gross)
        if budget<10:
            continue
        contracts = contractsForBudget(exchange,current,current['desired'],budget)
        if not contracts:
            continue
        quote = priceForContracts(current,current['desired'],contracts)
        if quote['notional']>budget+1e-6:
            raise RuntimeError(f'Position budget exceeded: {asset}')
        if current['nextFunding']<=current['observed']:
            continue
        state['cash'] -= quote['fee']
        state['fees'] += quote['fee']
        state['positions'][asset] = dict(side=current['desired'],contracts=contracts,contractSize=current['contractSize'],entryPrice=quote['price'],entryFee=quote['fee'],openedAt=current['observed'],fundingCursor=current['observed'],nextFunding=current['nextFunding'],funding=0.0)
        events.append(dict(type='paperOpen',asset=asset,side=current['desired'],quote=quote,contracts=contracts,signalCandle=current['candle'],observed=current['observed']))
    equity,gross,details = valuation(state,snapshots)
    state['peakEquity'] = max(state['peakEquity'],equity)
    state['maxDrawdown'] = max(state['maxDrawdown'],1-equity/state['peakEquity'])
    state['lastObservation'] = datetime.now(timezone.utc).isoformat()
    state['equity'] = equity
    state['grossExposure'] = gross
    state['grossExposureRatio'] = gross/equity if equity>0 else None
    if equity>0:
        state['maxGrossExposureRatio'] = max(state.get('maxGrossExposureRatio',0.0),gross/equity)
    if equity>0 and gross>equity:
        events.append(dict(type='grossExposureAboveCapital',gross=gross,equity=equity,observationOnly=True))
    row = dict(observedAt=state['lastObservation'],venue='gate',mode='publicQuotesOnly',strategy=strategy,positionWeight=targetWeight,grossEntryLimit=entryLimit,initialCapital=capital,equity=equity,cash=state['cash'],grossExposure=gross,grossExposureRatio=state['grossExposureRatio'],maxGrossExposureRatio=state.get('maxGrossExposureRatio',0.0),drawdown=state['maxDrawdown'],closedTrades=state['closedTrades'],wins=state['wins'],fees=state['fees'],funding=state['funding'],positions=state['positions'],positionValuation=details,events=events,signals={asset:{'direction':item['desired'],'candle':item['candle'],'close':item['close'],'zscore':item['zscore'],'bid':item['book']['bids'][0][0],'ask':item['book']['asks'][0][0],'fundingRate':item['fundingRate'],'taker':item['taker'],'observed':item['observed']} for asset,item in snapshots.items()})
    line = json.dumps(row,allow_nan=False)
    temporary = statePath.with_suffix('.tmp')
    temporary.write_text(json.dumps(state,indent=2,allow_nan=False)+'\n')
    os.replace(temporary,statePath)
    with journalPath.open('a') as output:
        output.write(line+'\n')
    print(line,flush=True)

if __name__=='__main__':
    run(Path(sys.argv[1]) if len(sys.argv)>1 else Path('growthData'))
