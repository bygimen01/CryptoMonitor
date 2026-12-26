import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import ccxt

from pullbackLiveMonitor import rankedAssets, snapshot, priceForContracts, contractsForBudget, capital

leverages = (5, 10, 20)
marginWeight = .20
maxPositions = 2
minute = 60000
version = 1


def newPortfolio(leverage):
    return dict(leverage=leverage, cash=capital, equity=capital, positions={}, blocked={}, fees=0., funding=0., realizedPnl=0., closedTrades=0, wins=0, liquidations=0, peakEquity=capital, maxDrawdown=0., grossExposure=0., lockedMargin=0.)


def readState(path):
    if not path.exists():
        return dict(version=version, mode='paperIsolatedMargin', initialCapital=capital, lastObservation=None, observationGaps=0, portfolios={str(leverage):newPortfolio(leverage) for leverage in leverages})
    state = json.loads(path.read_text())
    if state['version']!=version or state['initialCapital']!=capital or set(state['portfolios'])!=set(map(str,leverages)):
        raise ValueError('Unexpected stored state')
    return state


def tiersFor(exchange, symbol):
    tiers = []
    for item in exchange.fetch_market_leverage_tiers(symbol):
        if item.get('maxNotional') is None or item.get('maxLeverage') is None or item.get('maintenanceMarginRate') is None:
            raise ValueError(f'Incomplete risk tier: {symbol}')
        tier = dict(maxNotional=float(item['maxNotional']),maxLeverage=float(item['maxLeverage']),rate=float(item['maintenanceMarginRate']),deduction=float(item.get('info',{}).get('deduction') or 0))
        if not (tier['maxNotional']>0 and tier['maxLeverage']>=1 and 0<tier['rate']<1 and tier['deduction']>=0):
            raise ValueError(f'Invalid risk tier: {symbol}')
        tiers.append(tier)
    if not tiers:
        raise ValueError(f'No risk tiers: {symbol}')
    return sorted(tiers,key=lambda tier:tier['maxNotional'])


def tierFor(tiers, notional):
    return next((tier for tier in tiers if notional<=tier['maxNotional']),None)


def quantity(position):
    return position['contracts']*position['contractSize']


def collateral(position):
    return max(0.,position['margin']+min(0.,position['funding']))


def liquidationHit(position, price, tiers, taker):
    notional = quantity(position)*price
    tier = tierFor(tiers,notional)
    if tier is None:
        return True
    pnl = position['side']*quantity(position)*(price-position['entryPrice'])
    maintenance = max(0.,notional*tier['rate']-tier['deduction'])+notional*taker
    return collateral(position)+pnl<=maintenance


def markHistory(exchange, symbol, start, observed):
    start = start//minute*minute
    end = observed//minute*minute
    if end-start>7*24*60*minute:
        raise ValueError(f'Unrecoverable mark history gap: {symbol}')
    rows = {}
    cursor = start
    while cursor<=end:
        endBatch = min(end,cursor+899*minute)
        fetched = exchange.fetch_mark_ohlcv(symbol,'1m',since=cursor,limit=(endBatch-cursor)//minute+2)
        for row in fetched:
            if cursor<=row[0]<=endBatch and all(value is not None and math.isfinite(value) and value>0 for value in row[1:5]):
                rows[int(row[0])] = row
        cursor = endBatch+minute
    missing = [timestamp for timestamp in range(start,end,minute) if timestamp not in rows]
    if missing:
        raise ValueError(f'Missing closed mark minute: {symbol} {missing[0]}')
    if end not in rows:
        latest = exchange.fetch_mark_ohlcv(symbol,'1m',limit=3)
        for row in latest:
            if row[0]==end and all(value is not None and math.isfinite(value) and value>0 for value in row[1:5]):
                rows[end] = row
    if end not in rows:
        raise ValueError(f'Current mark minute unavailable: {symbol}')
    return rows


def fundingHistory(exchange, position, current):
    if position['nextFunding']>current['observed']:
        return []
    since = position['fundingCursor']+1
    history = exchange.fetch_funding_rate_history(current['symbol'],since=since,limit=100)
    payments = sorted({int(item['timestamp']):float(item['fundingRate']) for item in history if item.get('timestamp') is not None and item.get('fundingRate') is not None and since<=item['timestamp']<=current['observed']}.items())
    if len(payments)>=100 or not any(abs(timestamp-position['nextFunding'])<=1000 for timestamp,rate in payments) or current['nextFunding']<=current['observed']:
        raise ValueError(f'Unconfirmed funding: {current["symbol"]}')
    if any(timestamp%minute!=0 for timestamp,rate in payments):
        raise ValueError(f'Funding timestamp is not minute-aligned: {current["symbol"]}')
    return payments


def liquidate(portfolio, asset, position, mark, timestamp, events):
    loss = collateral(position)
    net = -loss-position['entryFee']+position['funding']
    portfolio['cash'] -= loss
    portfolio['realizedPnl'] += net
    portfolio['closedTrades'] += 1
    portfolio['wins'] += int(net>0)
    portfolio['liquidations'] += 1
    portfolio['blocked'][asset] = timestamp
    del portfolio['positions'][asset]
    events.append(dict(type='paperLiquidation',asset=asset,markExtreme=mark,timestamp=timestamp,marginLoss=loss,netPnl=net,model='fullRemainingIsolatedCollateralLoss',minuteResolution=True))


def reviewPosition(exchange, portfolio, asset, current, tiers, marks, events):
    position = portfolio['positions'][asset]
    if position['contractSize']!=current['contractSize']:
        raise ValueError(f'Changed contract size: {asset}')
    payments = dict(fundingHistory(exchange,position,current))
    start = position['markCursor']
    end = current['observed']//minute*minute
    for timestamp in range(start,end+minute,minute):
        row = marks[timestamp]
        if timestamp in payments:
            rate = payments.pop(timestamp)
            payment = -position['side']*quantity(position)*row[1]*rate
            portfolio['cash'] += payment
            portfolio['funding'] += payment
            position['funding'] += payment
            position['fundingCursor'] = timestamp
            events.append(dict(type='paperFunding',asset=asset,timestamp=timestamp,rate=rate,referencePrice=row[1],payment=payment))
        extreme = min(row[1:5]) if position['side']>0 else max(row[1:5])
        if liquidationHit(position,extreme,tiers,current['taker']):
            liquidate(portfolio,asset,position,extreme,timestamp,events)
            return
    if payments:
        raise ValueError(f'Funding outside checked history: {asset}')
    position['markCursor'] = end
    if current['nextFunding']>current['observed']:
        position['nextFunding'] = current['nextFunding']


def valuation(portfolio, snapshots):
    equity = portfolio['cash']
    exposure = 0.
    margin = 0.
    details = {}
    for asset,position in portfolio['positions'].items():
        quote = priceForContracts(snapshots[asset],-position['side'],position['contracts'])
        pnl = position['side']*quantity(position)*(quote['price']-position['entryPrice'])
        equity += pnl-quote['fee']
        exposure += quote['notional']
        margin += collateral(position)
        details[asset] = dict(exitQuote=quote['price'],estimatedExitFee=quote['fee'],unrealizedPnl=pnl,notional=quote['notional'],isolatedCollateral=collateral(position))
    return equity,exposure,margin,details


def closePosition(portfolio,asset,current,events):
    position = portfolio['positions'][asset]
    quote = priceForContracts(current,-position['side'],position['contracts'])
    pnl = position['side']*quantity(position)*(quote['price']-position['entryPrice'])
    net = pnl-quote['fee']-position['entryFee']+position['funding']
    portfolio['cash'] += pnl-quote['fee']
    portfolio['fees'] += quote['fee']
    portfolio['realizedPnl'] += net
    portfolio['closedTrades'] += 1
    portfolio['wins'] += int(net>0)
    events.append(dict(type='paperClose',asset=asset,side=position['side'],reason='signalChanged',quote=quote,netPnl=net,observed=current['observed']))
    del portfolio['positions'][asset]


def openPositions(exchange,portfolio,snapshots,tiers,marks,events):
    leverage = portfolio['leverage']
    for asset in rankedAssets:
        current = snapshots[asset]
        if len(portfolio['positions'])>=maxPositions:
            break
        if not current['desired'] or asset in portfolio['positions'] or portfolio['blocked'].get(asset,0)>=current['candle']+14400000 or current['nextFunding']<=current['observed']:
            continue
        equity,exposure,locked,details = valuation(portfolio,snapshots)
        free = min(portfolio['cash'],equity)-locked
        margin = min(marginWeight*equity,free/(1+leverage*current['taker']))
        limits = [tier['maxNotional'] for tier in tiers[asset] if tier['maxLeverage']>=leverage]
        if margin<=0 or not limits:
            continue
        budget = min(margin*leverage,max(limits))
        if budget<10:
            continue
        try:
            contracts = contractsForBudget(exchange,current,current['desired'],budget)
            if not contracts:
                continue
            quote = priceForContracts(current,current['desired'],contracts)
        except ValueError as error:
            events.append(dict(type='entrySkipped',asset=asset,reason=str(error)))
            continue
        tier = tierFor(tiers[asset],quote['notional'])
        if tier is None or tier['maxLeverage']<leverage or quote['notional']>budget+1e-6:
            continue
        allocated = quote['notional']/leverage
        if allocated+quote['fee']>free+1e-8:
            continue
        opened = current['observed']
        position = dict(side=current['desired'],contracts=contracts,contractSize=current['contractSize'],entryPrice=quote['price'],entryFee=quote['fee'],margin=allocated,openedAt=opened,markCursor=opened//minute*minute,fundingCursor=opened,nextFunding=current['nextFunding'],funding=0.)
        latestMark = marks[asset][opened//minute*minute][4]
        if liquidationHit(position,latestMark,tiers[asset],current['taker']):
            events.append(dict(type='entrySkipped',asset=asset,reason='Immediate liquidation risk'))
            continue
        portfolio['cash'] -= quote['fee']
        portfolio['fees'] += quote['fee']
        portfolio['positions'][asset] = position
        events.append(dict(type='paperOpen',asset=asset,leverage=leverage,side=current['desired'],quote=quote,contracts=contracts,margin=allocated,mark=latestMark,signalCandle=current['candle'],observed=opened))


def run(directory):
    directory.mkdir(parents=True,exist_ok=True)
    path = directory/'pullbackLeverageState.json'
    journal = directory/'pullbackLeverageJournal.jsonl'
    state = readState(path)
    exchange = ccxt.gate({'enableRateLimit':True,'timeout':20000})
    exchange.load_markets()
    snapshots = {asset:snapshot(exchange,asset) for asset in rankedAssets}
    active = {asset for portfolio in state['portfolios'].values() for asset in portfolio['positions']}
    relevant = active|{asset for asset,current in snapshots.items() if current['desired']}
    tiers = {asset:tiersFor(exchange,snapshots[asset]['symbol']) for asset in relevant}
    marks = {}
    for asset in relevant:
        current = snapshots[asset]
        starts = [portfolio['positions'][asset]['markCursor'] for portfolio in state['portfolios'].values() if asset in portfolio['positions']]
        starts.append(current['observed']//minute*minute)
        marks[asset] = markHistory(exchange,current['symbol'],min(starts),current['observed'])
    observedAt = datetime.now(timezone.utc)
    if state['lastObservation'] and (observedAt-datetime.fromisoformat(state['lastObservation'])).total_seconds()>1800:
        state['observationGaps'] += 1
    eventsByLeverage = {}
    for label,portfolio in state['portfolios'].items():
        events = []
        for asset in list(portfolio['positions']):
            reviewPosition(exchange,portfolio,asset,snapshots[asset],tiers[asset],marks[asset],events)
        for asset in list(portfolio['positions']):
            if portfolio['positions'][asset]['side']!=snapshots[asset]['desired']:
                closePosition(portfolio,asset,snapshots[asset],events)
        openPositions(exchange,portfolio,snapshots,tiers,marks,events)
        equity,exposure,locked,details = valuation(portfolio,snapshots)
        portfolio['equity'] = equity
        portfolio['grossExposure'] = exposure
        portfolio['lockedMargin'] = locked
        portfolio['peakEquity'] = max(portfolio['peakEquity'],equity)
        portfolio['maxDrawdown'] = max(portfolio['maxDrawdown'],1-equity/portfolio['peakEquity'])
        portfolio['positionValuation'] = details
        eventsByLeverage[label] = events
    state['lastObservation'] = observedAt.isoformat()
    row = dict(**state,events=eventsByLeverage,signals={asset:dict(direction=current['desired'],candle=current['candle'],bid=current['book']['bids'][0][0],ask=current['book']['asks'][0][0]) for asset,current in snapshots.items()})
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(state,indent=2,allow_nan=False)+'\n')
    os.replace(temporary,path)
    with journal.open('a') as output:
        output.write(json.dumps(row,allow_nan=False)+'\n')
    print(json.dumps(row,allow_nan=False),flush=True)


def selfTest():
    tier = dict(maxNotional=100000.,maxLeverage=100.,rate=.005,deduction=0.)
    position = dict(side=1,contracts=10.,contractSize=1.,entryPrice=100.,entryFee=.5,margin=100.,funding=0.)
    assert not liquidationHit(position,92.,[tier],.0005)
    assert liquidationHit(position,90.,[tier],.0005)
    short = dict(position,side=-1)
    assert not liquidationHit(short,108.,[tier],.0005)
    assert liquidationHit(short,110.,[tier],.0005)
    portfolio = newPortfolio(10)
    portfolio['cash'] -= .5
    portfolio['positions']['ETH'] = position
    liquidate(portfolio,'ETH',position,90.,minute,[])
    assert portfolio['cash']==899.5 and portfolio['realizedPnl']==-100.5 and portfolio['liquidations']==1 and not portfolio['positions']
    position = dict(position,funding=-5.)
    portfolio = newPortfolio(10)
    portfolio['cash'] -= 5.5
    portfolio['positions']['ETH'] = position
    liquidate(portfolio,'ETH',position,90.,minute,[])
    assert portfolio['cash']==899.5 and portfolio['realizedPnl']==-100.5
    class Exchange:
        def amount_to_precision(self,symbol,amount):
            return str(math.floor(amount*100)/100)
        def market(self,symbol):
            return {'limits':{'amount':{'min':.01}}}
        def fetch_funding_rate_history(self,symbol,since,limit):
            return [{'timestamp':2*minute,'fundingRate':.001}]
        def fetch_mark_ohlcv(self,symbol,timeframe,since=None,limit=None):
            return [[timestamp,100.,101.,99.,100.,None] for timestamp in range(minute,4*minute,minute)]
    exchange = Exchange()
    current = dict(symbol='ETH/USDT:USDT',contractSize=1.,taker=.0005,book=dict(asks=[[100.,1000.]],bids=[[99.9,1000.]]),desired=1,candle=0,observed=minute,nextFunding=2*minute)
    snapshots = {asset:dict(current,desired=int(asset=='ETH')) for asset in rankedAssets}
    for leverage in leverages:
        portfolio = newPortfolio(leverage)
        openPositions(exchange,portfolio,snapshots,{'ETH':[tier]},{'ETH':{minute:[minute,100.,100.,100.,100.,None]}},[])
        opened = portfolio['positions']['ETH']
        assert math.isclose(opened['margin'],200.) and math.isclose(quantity(opened)*opened['entryPrice'],200.*leverage)
        assert math.isclose(portfolio['cash'],capital-200.*leverage*.0005)
        assert math.isclose(valuation(portfolio,snapshots)[2],200.)
    history = markHistory(exchange,'ETH/USDT:USDT',minute,3*minute)
    assert len(history)==3
    portfolio = newPortfolio(10)
    portfolio['positions']['ETH'] = dict(position,margin=100.,funding=0.,nextFunding=2*minute,fundingCursor=minute,markCursor=minute)
    portfolio['cash'] -= .5
    current = dict(current,observed=3*minute,nextFunding=4*minute)
    history[minute] = [minute,100.,100.,89.,90.,None]
    reviewPosition(exchange,portfolio,'ETH',current,[tier],history,[])
    assert portfolio['liquidations']==1 and portfolio['funding']==0.
    print('Leverage accounting checks passed')


if __name__=='__main__':
    if '--selfTest' in sys.argv:
        selfTest()
    else:
        run(Path(sys.argv[1]) if len(sys.argv)>1 else Path('leverageData'))
