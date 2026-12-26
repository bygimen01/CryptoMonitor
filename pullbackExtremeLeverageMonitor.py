import math
import sys
from pathlib import Path

import pullbackLeverageMonitor as monitor

leverages = (50, 75, 100, 150, 200)
originalOpenPositions = monitor.openPositions


def openPositions(exchange, portfolio, snapshots, tiers, marks, events):
    leverage = portfolio['leverage']
    portfolio['signalRiskLimits'] = {}
    for asset, current in snapshots.items():
        if not current['desired'] or asset not in tiers:
            continue
        eligible = [tier['maxNotional'] for tier in tiers[asset] if tier['maxLeverage']>=leverage]
        maximum = max((tier['maxLeverage'] for tier in tiers[asset]), default=0.)
        limit = max(eligible, default=0.)
        portfolio['signalRiskLimits'][asset] = dict(maxLeverage=maximum,requestedLeverage=leverage,maxNotionalAtRequestedLeverage=limit,eligible=bool(eligible))
        if not eligible and asset not in portfolio['positions']:
            events.append(dict(type='entrySkipped',asset=asset,reason='Exchange leverage limit',requestedLeverage=leverage,maximumLeverage=maximum))
    originalOpenPositions(exchange,portfolio,snapshots,tiers,marks,events)


def selfTest():
    monitor.selfTest()
    class Exchange:
        def amount_to_precision(self,symbol,amount):
            return str(math.floor(amount*100)/100)
        def market(self,symbol):
            return {'limits':{'amount':{'min':.01}}}
    exchange = Exchange()
    timestamp = monitor.minute
    current = dict(symbol='ETH/USDT:USDT',contractSize=1.,taker=.0005,book=dict(asks=[[100.,1000.]],bids=[[99.99,1000.]]),desired=1,candle=0,observed=timestamp,nextFunding=2*timestamp)
    snapshots = {asset:dict(current,desired=int(asset=='ETH')) for asset in monitor.rankedAssets}
    marks = {'ETH':{timestamp:[timestamp,100.,100.,100.,100.,None]}}
    tiers = {'ETH':[dict(maxNotional=1800.,maxLeverage=200.,rate=.003,deduction=0.),dict(maxNotional=100000.,maxLeverage=75.,rate=.005,deduction=0.)]}
    for leverage in leverages:
        portfolio = monitor.newPortfolio(leverage)
        events = []
        openPositions(exchange,portfolio,snapshots,tiers,marks,events)
        position = portfolio['positions']['ETH']
        notional = monitor.quantity(position)*position['entryPrice']
        assert math.isclose(notional, min(leverage*monitor.capital*monitor.marginWeight,100000. if leverage<=75 else 1800.))
        assert math.isclose(position['margin'],notional/leverage)
        assert portfolio['signalRiskLimits']['ETH']['eligible']
    portfolio = monitor.newPortfolio(150)
    events = []
    smaller = {'ETH':[dict(maxNotional=100000.,maxLeverage=75.,rate=.005,deduction=0.)]}
    openPositions(exchange,portfolio,snapshots,smaller,marks,events)
    assert not portfolio['positions'] and events[0]['reason']=='Exchange leverage limit'
    assert not portfolio['signalRiskLimits']['ETH']['eligible']
    position = dict(side=1,contracts=1.,contractSize=1.,entryPrice=100.,margin=.5,funding=0.)
    tier = dict(maxNotional=100000.,maxLeverage=200.,rate=.003,deduction=0.)
    assert not monitor.liquidationHit(position,99.9,[tier],.0005)
    assert monitor.liquidationHit(position,99.8,[tier],.0005)
    print('Extreme leverage, exchange limits and liquidation checks passed')


if __name__=='__main__':
    if '--selfTest' in sys.argv:
        selfTest()
    else:
        monitor.leverages = leverages
        monitor.openPositions = openPositions
        monitor.run(Path(sys.argv[1]) if len(sys.argv)>1 else Path('extremeData'))
