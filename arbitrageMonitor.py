import asyncio
import ccxt.async_support as ccxt
import time
import json
import argparse
from collections import defaultdict

exchangeNames = ['binance','bybit','okx','kraken','kucoin','gate','mexc','bitget','coinbase','htx']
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

def record(row):
    with open('arbitrageEvents.jsonl','a',encoding='utf-8') as output:
        output.write(json.dumps(row)+'\n')
    print(json.dumps(row),flush=True)

async def inspectDepth(exchange,anchor,route):
    books = await asyncio.gather(*(exchange.fetch_order_book(leg[1],20) for leg in route))
    levels = []
    for leg,book in zip(route,books):
        target,symbol,buy = leg
        market = exchange.markets[symbol]
        fee = market.get('taker')
        if fee is None:
            return dict(status='unknownFee')
        entries = book['asks' if buy else 'bids']
        levels.append((symbol,buy,max(0,float(fee)),entries))
    def convert(amount):
        for symbol,buy,fee,entries in levels:
            remaining = amount
            received = 0.0
            baseTotal = 0.0
            quoteTotal = 0.0
            for price,quantity,*extra in entries:
                if price <= 0 or quantity <= 0:
                    continue
                traded = min(quantity,remaining/price if buy else remaining)
                baseTotal += traded
                quoteTotal += traded*price
                remaining -= traded*price if buy else traded
                received += traded if buy else traded*price
                if remaining <= amount*1e-9:
                    break
            if remaining > amount*1e-9 or baseTotal <= 0:
                return None
            market = exchange.markets[symbol]
            rounded = float(exchange.amount_to_precision(symbol,baseTotal))
            if rounded <= 0:
                return None
            limits = market.get('limits') or {}
            for key,value in [('amount',rounded),('cost',quoteTotal*rounded/baseTotal)]:
                minimum = (limits.get(key) or {}).get('min')
                if minimum is not None and value < minimum:
                    return None
            amount = received*rounded/baseTotal*(1-fee)
        return amount
    firstSymbol,firstBuy,firstFee,firstEntries = levels[0]
    upper = sum(price*quantity if firstBuy else quantity for price,quantity,*extra in firstEntries)
    if upper <= 0:
        return dict(status='emptyBook')
    amounts = sorted(set([upper*10**(-index/8) for index in range(81)]+[value for value in (1,10,50,100,500,1000,5000) if value<=upper]))
    profitable = []
    for amount in amounts:
        result = convert(amount)
        if result is not None and result>amount:
            profitable.append((amount,result-amount))
    best = max(profitable,default=None)
    return dict(status='positiveDepth' if best else 'noPositiveDepth',maxCheckedProfitableCapital=best[0] if best else None,profitAtThatCapital=best[1] if best else None,anchor=anchor,bookTimestamps=[book.get('timestamp') for book in books],books=[dict(symbol=leg[1],side='buy' if leg[2] else 'sell',levels=book['asks' if leg[2] else 'bids']) for leg,book in zip(route,books)])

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
                record(dict(kind='scan',exchange=name,time=timestamp,tickers=len(tickers),routes=len(routes),positive=len(candidates)))
                for multiplier,anchor,route in sorted(candidates,reverse=True):
                    record(dict(kind='triangleQuote',exchange=name,time=timestamp,anchor=anchor,route=route,netQuotedReturn=multiplier-1,legs=[dict(symbol=symbol,side='buy' if buy else 'sell',bid=tickers[symbol].get('bid'),ask=tickers[symbol].get('ask'),bidVolume=tickers[symbol].get('bidVolume'),askVolume=tickers[symbol].get('askVolume'),takerFee=exchange.markets[symbol].get('taker'),quoteTimestamp=tickers[symbol].get('timestamp')) for target,symbol,buy in route]))
                checked = set()
                for multiplier,anchor,route in sorted(candidates,reverse=True):
                    identity = tuple(sorted((leg[1],leg[2]) for leg in route))
                    if identity in checked or len(checked)>=5:
                        continue
                    checked.add(identity)
                    try:
                        depth = await inspectDepth(exchange,anchor,route)
                        record(dict(kind='depthCheck',exchange=name,time=time.time(),route=route,**depth))
                    except Exception as error:
                        record(dict(kind='depthError',exchange=name,route=route,error=str(error)[:250]))
                with open('marketQuotes.jsonl','a',encoding='utf-8') as output:
                    output.write(json.dumps(dict(exchange=name,time=timestamp,quotes=latestQuotes[name][1]))+'\n')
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
            spread=seller[1]/buyer[2]-1
            if buyer[0]!=seller[0] and 0.003<spread<=0.2:
                record(dict(kind='crossUnverified',time=time.time(),symbol=symbol,buy=buyer[0],sell=seller[0],buyAsk=buyer[2],sellBid=seller[1],grossSpread=spread))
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
