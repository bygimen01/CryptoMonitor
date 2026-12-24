import asyncio
import ccxt.pro as ccxt
import sqlite3
import time
import json
import argparse
from collections import defaultdict

exchangeNames = ['binance','bybit','okx','kraken','kucoin','gate','mexc','bitget','coinbase','htx','bitfinex','bitstamp','cryptocom','whitebit','bingx','coinex','bitmart','ascendex','poloniex','lbank','phemex','bitvavo','woo','gemini','upbit']
anchorAssets = {'USDT'}
capital = 1000.0
activeSignals = {}
summary = defaultdict(lambda: dict(observations=0,episodes=0,maxProfit=0.0,maxObservedSeconds=0.0))
database = sqlite3.connect('arbitrageResearch.db')
database.execute('CREATE TABLE IF NOT EXISTS events (time REAL, kind TEXT, exchange TEXT, payload TEXT)')
latestQuotes = {}
currencyData = {}
def networkIdentity(network):
    if not isinstance(network,dict):
        return '',None
    info = network.get('info') or {}
    if not isinstance(info,dict):
        info = {}
    address = network.get('contract') or network.get('contractAddress') or info.get('contractAddress') or info.get('contract_address') or info.get('contract')
    chain = str(network.get('network') or network.get('id') or '').upper()
    aliases = {'ERC20':'ETH','ETHEREUM':'ETH','TRC20':'TRX','TRON':'TRX','BEP20':'BSC','SOLANA':'SOL','ARBITRUM ONE':'ARBITRUM'}
    return aliases.get(chain,chain),str(address).strip().lower() if address else None

def transferDetails(buyer,seller,asset,ask,bid,buyFee,sellFee):
    source = currencyData.get(buyer,{}).get(asset,{})
    destination = currencyData.get(seller,{}).get(asset,{})
    if source.get('withdraw') is False or destination.get('deposit') is False:
        return dict(status='transferDisabled')
    matches = []
    for sourceNetwork in (source.get('networks') or {}).values():
        chain,address = networkIdentity(sourceNetwork)
        for destinationNetwork in (destination.get('networks') or {}).values():
            otherChain,otherAddress = networkIdentity(destinationNetwork)
            if not chain or chain != otherChain or not address or address != otherAddress:
                continue
            if sourceNetwork.get('withdraw') is not True or destinationNetwork.get('deposit') is not True:
                continue
            fee = sourceNetwork.get('fee')
            if fee is None or sourceNetwork.get('percentage') is True or buyFee is None or sellFee is None:
                continue
            amount = capital/ask*(1-buyFee)
            minimum = ((sourceNetwork.get('limits') or {}).get('withdraw') or {}).get('min')
            if amount <= float(fee) or (minimum is not None and amount < minimum):
                continue
            received = (amount-float(fee))*bid*(1-sellFee)
            matches.append(dict(network=chain,contract=address,withdrawalFee=float(fee),quotedProfitUSDT=received-capital))
    return dict(status='networkMatched',networks=matches) if matches else dict(status='networkOrContractUnverified')

marketFees = {}

statistics = defaultdict(int)

def buildRoutes(markets):
    graph = defaultdict(list)
    for symbol, market in markets.items():
        if market.get('spot') and market.get('active') is not False:
            base, quote = market['base'], market['quote']
            graph[base].append((quote,symbol,False))
            graph[quote].append((base,symbol,True))
    routes = []
    def walk(anchor,current,path,visited):
        for leg in graph[current]:
            target = leg[0]
            if target == anchor:
                if 3 <= len(path)+1 <= 5:
                    routes.append((anchor,tuple(path+[leg])))
                continue
            if len(path)>=4 or target in visited:
                continue
            if len(path)>=2 and target not in {'BTC','ETH','USDC','USDT','EUR','USD','SOL','BNB','BRL','FDUSD','USD1'}:
                continue
            walk(anchor,target,path+[leg],visited|{target})
    for anchor in anchorAssets:
        walk(anchor,anchor,[],{anchor})
    return routes

def estimate(route,tickers,markets):
    multiplier = 1.0
    for target,symbol,buy in route:
        ticker = tickers.get(symbol,{})
        price = ticker.get('ask' if buy else 'bid')
        if not price or price <= 0:
            return 0
        fee = markets[symbol].get('taker')
        if fee is None:
            return 0
        fee = max(0.0,float(fee))
        multiplier *= (1/price if buy else price)*(1-fee)
    return multiplier

def record(row):
    with open('arbitrageEvents.jsonl','a',encoding='utf-8') as output:
        output.write(json.dumps(row)+'\n')
    database.execute('INSERT INTO events VALUES (?,?,?,?)',(row.get('time',time.time()),row.get('kind'),row.get('exchange'),json.dumps(row)))
    database.commit()
    if row.get('kind') != 'crossUnverified':
        print(json.dumps(row),flush=True)

async def inspectDepth(exchange,anchor,route):
    books = await asyncio.gather(*(exchange.fetch_order_book(leg[1]) for leg in route))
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
            try:
                rounded = float(exchange.amount_to_precision(symbol,baseTotal))
            except (ccxt.BaseError,ValueError):
                return None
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
    upper = min(capital,sum(price*quantity if firstBuy else quantity for price,quantity,*extra in firstEntries))
    if upper <= 0:
        return dict(status='emptyBook')
    amounts = sorted(set([upper*10**(-index/8) for index in range(81)]+[value for value in (1,10,50,100,500,1000,5000) if value<=upper]))
    profitable = []
    for amount in amounts:
        result = convert(amount)
        if result is not None and result>amount:
            profitable.append((amount,result-amount))
    best = max(profitable,default=None)
    fullResult = convert(capital)
    bestProfit = max(profitable,key=lambda item:item[1],default=None)
    return dict(status='positiveDepth' if best else 'noPositiveDepth',maxCheckedProfitableCapital=best[0] if best else None,profitAtThatCapital=best[1] if best else None,anchor=anchor,capital=capital,profitAt1000=fullResult-capital if fullResult is not None else None,bestProfit=bestProfit[1] if bestProfit else None,bestProfitCapital=bestProfit[0] if bestProfit else None,bookTimestamps=[book.get('timestamp') for book in books],books=[dict(symbol=leg[1],side='buy' if leg[2] else 'sell',levels=book['asks' if leg[2] else 'bids']) for leg,book in zip(route,books)])

async def monitor(name,deadline):
    if not hasattr(ccxt,name):
        return
    exchange = getattr(ccxt,name)({'enableRateLimit':True,'timeout':15000,'options':{'defaultType':'spot'}})
    try:
        await exchange.load_markets()
        currencyData[name] = exchange.currencies or {}
        marketFees[name] = {symbol:market.get('taker') for symbol,market in exchange.markets.items()}
        routes = buildRoutes(exchange.markets)
        print(name,'markets',len(exchange.markets),'routes',len(routes),flush=True)
        useStream = bool(exchange.has.get('watchTickers'))
        if not useStream and not exchange.has.get('fetchTickers'):
            record(dict(kind='unsupported',exchange=name))
            return
        cachedTickers = {}
        receivedTimes = {}
        while time.monotonic()<deadline:
            try:
                if useStream:
                    try:
                        updates = await asyncio.wait_for(exchange.watch_tickers(),timeout=8)
                    except Exception as error:
                        record(dict(kind='streamFallback',exchange=name,error=str(error)[:200]))
                        useStream = False
                        continue
                else:
                    updates = await exchange.fetch_tickers()
                now = time.time()
                cachedTickers.update(updates)
                receivedTimes.update({symbol:now for symbol in updates})
                tickers = {symbol:ticker for symbol,ticker in cachedTickers.items() if now-receivedTimes[symbol]<=3}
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
                current = set()
                for multiplier,anchor,route in sorted(candidates,reverse=True):
                    key = (name,tuple(route))
                    current.add(key)
                    previous = activeSignals.get(key)
                    if previous is None:
                        activeSignals[key] = (timestamp,timestamp)
                        summary[name]['episodes'] += 1
                    else:
                        activeSignals[key] = (previous[0],timestamp)
                    summary[name]['observations'] += 1
                    summary[name]['maxObservedSeconds'] = max(summary[name]['maxObservedSeconds'],timestamp-activeSignals[key][0])
                    record(dict(kind='triangleQuote',exchange=name,time=timestamp,anchor=anchor,route=route,netQuotedReturn=multiplier-1,legs=[dict(symbol=symbol,side='buy' if buy else 'sell',bid=tickers[symbol].get('bid'),ask=tickers[symbol].get('ask'),bidVolume=tickers[symbol].get('bidVolume'),askVolume=tickers[symbol].get('askVolume'),takerFee=exchange.markets[symbol].get('taker'),quoteTimestamp=tickers[symbol].get('timestamp')) for target,symbol,buy in route]))
                for key in list(activeSignals):
                    if key[0]==name and key not in current:
                        activeSignals.pop(key)
                checked = set()
                for multiplier,anchor,route in sorted(candidates,reverse=True):
                    identity = tuple(sorted((leg[1],leg[2]) for leg in route))
                    if identity in checked or len(checked)>=5:
                        continue
                    checked.add(identity)
                    try:
                        depth = await inspectDepth(exchange,anchor,route)
                        summary[name]['maxProfit'] = max(summary[name]['maxProfit'],depth.get('bestProfit') or 0)
                        record(dict(kind='depthCheck',exchange=name,time=time.time(),route=route,**depth))
                    except Exception as error:
                        record(dict(kind='depthError',exchange=name,route=route,error=str(error)[:250]))
                with open('marketQuotes.jsonl','a',encoding='utf-8') as output:
                    output.write(json.dumps(dict(exchange=name,time=timestamp,quotes=latestQuotes[name][1]))+'\n')
                await asyncio.sleep(0.2 if useStream else 3)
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
                record(dict(kind='crossUnverified',time=time.time(),symbol=symbol,buy=buyer[0],sell=seller[0],buyAsk=buyer[2],sellBid=seller[1],grossSpread=spread,transfer=transferDetails(buyer[0],seller[0],symbol.split('/')[0],buyer[2],seller[1],marketFees.get(buyer[0],{}).get(symbol),marketFees.get(seller[0],{}).get(symbol)) if symbol.endswith('/USDT') else dict(status='outsideUSDTBudget')))
        await asyncio.sleep(15)

async def main(minutes):
    deadline=time.monotonic()+minutes*60
    results = await asyncio.gather(*(monitor(name,deadline) for name in exchangeNames),compare(deadline),return_exceptions=True)
    for result in results:
        if isinstance(result,Exception):
            record(dict(kind='taskError',error=str(result)))
    report = dict(capitalUSDT=capital,scans=dict(statistics),exchanges=dict(summary))
    with open('arbitrageSummary.json','w',encoding='utf-8') as output:
        json.dump(report,output,indent=2)
    print('Completed scans',json.dumps(report),flush=True)
    database.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--minutes',type=float,default=5)
    arguments=parser.parse_args()
    asyncio.run(main(arguments.minutes))
