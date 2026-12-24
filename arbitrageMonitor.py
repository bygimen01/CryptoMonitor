import asyncio
import ccxt.async_support as ccxt
import time
import json
import csv
import argparse
from collections import defaultdict

exchangeNames = ['binance','bybit','okx','kraken','kucoin','gate','mexc','bitget','coinbase','htx']
capitalValues = [100,500,1000,5000]
delayValues = [0.1,0.25,0.5,1.0]
anchorAssets = {'USDT','USDC','USD','EUR'}
latestQuotes = {}
statistics = defaultdict(int)

def buildRoutes(markets):
    graph = defaultdict(list)
    for symbol, market in markets.items():
        if market.get('spot') and market.get('active') is not False:
            base, quote = market['base'], market['quote']
            graph[base].append((quote,symbol,False))
            graph[quote].append((base,symbol,True))
    routes = []
    for anchor in anchorAssets:
        for first in graph[anchor]:
            for second in graph[first[0]]:
                if second[0] in (anchor,first[0]):
                    continue
                for third in graph[second[0]]:
                    if third[0] == anchor:
                        routes.append((anchor,(first,second,third)))
    return routes

def estimate(route,tickers,markets):
    multiplier = 1.0
    for target,symbol,buy in route:
        ticker = tickers.get(symbol,{})
        price = ticker.get('ask' if buy else 'bid')
        if not price or price <= 0:
            return 0
        fee = markets[symbol].get('taker')
        fee = max(0.0,float(fee)) if fee is not None else 0.002
        multiplier *= (1/price if buy else price)*(1-fee)
    return multiplier

async def executeLeg(exchange,leg,amount,delay):
    target,symbol,buy = leg
    await asyncio.sleep(delay)
    book = await exchange.fetch_order_book(symbol,20)
    market = exchange.markets[symbol]
    fee = market.get('taker')
    fee = max(0.0,float(fee)) if fee is not None else 0.002
    remaining = amount
    received = 0.0
    tradedBase = 0.0
    tradedQuote = 0.0
    for price,quantity,*extra in book['asks' if buy else 'bids']:
        baseAmount = min(quantity,remaining/price if buy else remaining)
        tradedBase += baseAmount
        tradedQuote += baseAmount*price
        remaining -= baseAmount*price if buy else baseAmount
        received += baseAmount if buy else baseAmount*price
        if remaining <= amount*1e-8:
            break
    if remaining > amount*1e-8:
        return None
    limits = market.get('limits') or {}
    for key,value in [('amount',tradedBase),('cost',tradedQuote)]:
        minimum = (limits.get(key) or {}).get('min')
        if minimum is not None and value < minimum:
            return None
    roundedBase = float(exchange.amount_to_precision(symbol,tradedBase))
    if roundedBase <= 0:
        return None
    return received*min(1,roundedBase/tradedBase)*(1-fee)

def record(row):
    with open('arbitrageEvents.jsonl','a',encoding='utf-8') as output:
        output.write(json.dumps(row)+'\n')
    print(json.dumps(row),flush=True)

async def simulate(exchange,anchor,route,capital,delay,estimated):
    amount = capital
    try:
        for leg in route:
            amount = await executeLeg(exchange,leg,amount,delay)
            if amount is None:
                break
        record(dict(kind='triangle',time=time.time(),exchange=exchange.id,anchor=anchor,route=route,capital=capital,delay=delay,estimated=estimated,profit=None if amount is None else amount-capital,status='insufficientDepth' if amount is None else 'simulated'))
    except Exception as error:
        record(dict(kind='simulationError',exchange=exchange.id,error=str(error)[:250]))

async def monitor(name,deadline):
    exchange = getattr(ccxt,name)({'enableRateLimit':True,'timeout':15000,'options':{'defaultType':'spot'}})
    try:
        await exchange.load_markets()
        routes = buildRoutes(exchange.markets)
        print(name,'markets',len(exchange.markets),'routes',len(routes),flush=True)
        if not exchange.has.get('fetchTickers'):
            record(dict(kind='unsupported',exchange=name))
            return
        while time.monotonic()<deadline:
            try:
                tickers = await exchange.fetch_tickers()
                timestamp = time.time()
                latestQuotes[name] = (timestamp,{symbol:(ticker.get('bid'),ticker.get('ask')) for symbol,ticker in tickers.items() if symbol in exchange.markets and exchange.markets[symbol].get('spot')})
                candidates = []
                for anchor,route in routes:
                    multiplier = estimate(route,tickers,exchange.markets)
                    if multiplier > 1:
                        candidates.append((multiplier,anchor,route))
                statistics[name]+=1
                print(name,'tickers',len(tickers),'positive',len(candidates),flush=True)
                for multiplier,anchor,route in sorted(candidates,reverse=True)[:2]:
                    record(dict(kind='signal',exchange=name,time=timestamp,anchor=anchor,route=route,estimated=multiplier-1))
                    for capital in capitalValues:
                        for delay in delayValues:
                            if time.monotonic() >= deadline:
                                break
                            await simulate(exchange,anchor,route,capital,delay,multiplier-1)
                    if time.monotonic()>=deadline:
                        break
                await asyncio.sleep(10)
            except Exception as error:
                record(dict(kind='exchangeError',exchange=name,error=str(error)[:250]))
                await asyncio.sleep(20)
    except Exception as error:
        record(dict(kind='startupError',exchange=name,error=str(error)[:250]))
    finally:
        await exchange.close()

async def compare(deadline):
    while time.monotonic()<deadline:
        markets = defaultdict(list)
        for name,(timestamp,quotes) in list(latestQuotes.items()):
            if time.time()-timestamp>30:
                continue
            for symbol,(bid,ask) in quotes.items():
                if bid and ask and bid>0 and ask>0:
                    markets[symbol].append((name,bid,ask))
        for symbol,quotes in markets.items():
            if len(quotes)<2:
                continue
            buyer=min(quotes,key=lambda quote:quote[2])
            seller=max(quotes,key=lambda quote:quote[1])
            spread=seller[1]/buyer[2]*0.998**2-1
            if buyer[0]!=seller[0] and spread>0.003:
                record(dict(kind='crossUnverified',time=time.time(),symbol=symbol,buy=buyer[0],sell=seller[0],spread=spread))
        await asyncio.sleep(15)

async def main(minutes):
    deadline=time.monotonic()+minutes*60
    await asyncio.gather(*(monitor(name,deadline) for name in exchangeNames),compare(deadline))
    print('Completed scans',dict(statistics),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--minutes',type=float,default=5)
    arguments=parser.parse_args()
    asyncio.run(main(arguments.minutes))
