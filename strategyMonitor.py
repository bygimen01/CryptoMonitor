import asyncio
import ccxt.async_support as ccxt
import aiohttp
import json
import time
import argparse

capital = 1000
venues = ['okx','gate','mexc','bitget','kucoin','htx','bingx','hyperliquid','krakenfutures','bybit','binance']
assets = ['BTC','ETH','SOL','XRP','DOGE','LINK','AVAX','BNB']
def record(strategy, **data):
    row = dict(time=time.time(),strategy=strategy,**data)
    with open('strategyEvents.jsonl','a') as output:
        output.write(json.dumps(row,default=str)+'\n')
    print(json.dumps(row,default=str),flush=True)

async def request(session,url,body=None):
    async with session.request('POST' if body else 'GET',url,json=body) as response:
        response.raise_for_status()
        return await response.json()

def bookValue(levels, amount, contractSize=1):
    remaining = amount
    value = 0
    for price, quantity, *extra in levels:
        filled = min(remaining, quantity*contractSize)
        value += filled*price
        remaining -= filled
        if remaining <= amount*1e-9:
            return value
    return None

async def fundingCheck(exchange, symbol, rate):
    future = exchange.markets[symbol]
    spotSymbol = future['base']+'/USDT'
    spot = exchange.markets.get(spotSymbol,{})
    if not spot.get('spot') or future.get('settle')!='USDT':
        return
    fees = [spot.get('taker'),future.get('taker')]
    if any(fee is None for fee in fees):
        return
    spotBook, futureBook = await asyncio.gather(exchange.fetch_order_book(spotSymbol),exchange.fetch_order_book(symbol))
    if not all(book.get(side) for book in (spotBook,futureBook) for side in ('bids','asks')):
        return
    amount = 400/max(spotBook['asks'][0][0],futureBook['asks'][0][0])
    size = future.get('contractSize') or 1
    contracts = float(exchange.amount_to_precision(symbol,amount/size))
    amount = contracts*size
    if amount <= 0:
        return
    spotAmount = float(exchange.amount_to_precision(spotSymbol,amount))
    if abs(spotAmount-amount)>amount*0.001:
        return
    values = [bookValue(spotBook['asks'],spotAmount),bookValue(spotBook['bids'],spotAmount),bookValue(futureBook['bids'],amount,size),bookValue(futureBook['asks'],amount,size)]
    if any(value is None for value in values):
        return
    buy,sell,short,cover = values
    if buy+short>capital:
        return
    for market,quantity,cost in ((spot,spotAmount,buy),(future,contracts,short)):
        for key,value in (('amount',quantity),('cost',cost)):
            minimum = ((market.get('limits') or {}).get(key) or {}).get('min')
            if minimum is not None and value<minimum:
                return
    friction = buy-sell+cover-short+(buy+sell)*fees[0]+(short+cover)*fees[1]
    payment = short*rate['fundingRate']
    history = []
    if exchange.has.get('fetchFundingRateHistory'):
        try:
            history = await exchange.fetch_funding_rate_history(symbol,limit=24)
        except Exception as error:
            record('fundingHistoryError',exchange=exchange.id,symbol=symbol,error=str(error)[:150])
    historicalRates = [item['fundingRate'] for item in history if item.get('fundingRate') is not None]
    record('fundingDepth',exchange=exchange.id,symbol=symbol,spotCost=buy,shortNotional=short,capital=capital,roundTripCost=friction,grossNextPayment=payment,netOnePayment=payment-friction,breakEvenPayments=friction/payment if payment>0 else None,history=history,positiveHistoryFraction=sum(value>0 for value in historicalRates)/len(historicalRates) if historicalRates else None,bookTimestamps=[spotBook.get('timestamp'),futureBook.get('timestamp')],status='snapshotNotExecution')

async def exchangeScan(name):
    exchange = getattr(ccxt,name)({'enableRateLimit':True,'timeout':12000})
    try:
        await exchange.load_markets()
        if exchange.has.get('fetchFundingRates'):
            try:
                rates = await exchange.fetch_funding_rates()
                for symbol,rate in rates.items():
                    market = exchange.markets.get(symbol,{})
                    if not market.get('linear') or market.get('settle') not in ('USDT','USDC'):
                        continue
                    value = rate.get('fundingRate')
                    if value is None:
                        continue
                    record('funding',exchange=name,symbol=symbol,rate=value,interval=rate.get('interval'),nextFunding=rate.get('fundingTimestamp'),grossPerPayment=capital/2*value,status='unhedgedQuote')
                candidates = [(symbol,rate) for symbol,rate in rates.items() if (rate.get('fundingRate') or 0)>0 and exchange.markets.get(symbol,{}).get('linear') and exchange.markets.get(symbol,{}).get('settle')=='USDT' and exchange.markets.get(exchange.markets[symbol]['base']+'/USDT',{}).get('spot')]
                for symbol,rate in sorted(candidates,key=lambda item:item[1]['fundingRate'],reverse=True)[:8]:
                    try:
                        await fundingCheck(exchange,symbol,rate)
                    except Exception as error:
                        record('fundingDepthError',exchange=name,symbol=symbol,error=str(error)[:200])
            except Exception as error:
                record('funding',exchange=name,error=str(error)[:200])
        for asset in assets:
            spotSymbol = asset+'/USDT'
            if spotSymbol not in exchange.markets:
                continue
            try:
                book = await exchange.fetch_order_book(spotSymbol)
                if not book['bids'] or not book['asks']:
                    continue
                bid,bidSize = book['bids'][0][:2]
                ask,askSize = book['asks'][0][:2]
                market = exchange.markets[spotSymbol]
                fee = market.get('maker')
                record('marketMaking',exchange=name,symbol=spotSymbol,bid=bid,ask=ask,bidSize=bidSize,askSize=askSize,makerFee=fee,quotedSpread=ask/bid-1,netSpread=(ask/bid)*(1-fee)**2-1 if fee is not None else None,status='fillNotVerified')
                if fee is not None and (ask/bid)*(1-fee)**2>1:
                    capacity = min(capital/2,bid*bidSize,ask*askSize)
                    record('makerDepth',exchange=name,symbol=spotSymbol,visibleCapacity=capacity,spreadValue=capacity*((ask/bid)*(1-fee)**2-1),status='queueAndFillsUnknown')
                if exchange.has.get('fetchTrades'):
                    trades = await exchange.fetch_trades(spotSymbol,limit=20)
                    record('marketMakingTrades',exchange=name,symbol=spotSymbol,trades=[{key:trade.get(key) for key in ('timestamp','price','amount','side','id')} for trade in trades])
                futures = [item for item in exchange.markets.values() if item.get('base')==asset and item.get('future') and item.get('linear') and item.get('settle')=='USDT' and item.get('expiry') and item['expiry']>time.time()*1000]
                for future in sorted(futures,key=lambda item:item['expiry'])[:2]:
                    futureBook = await exchange.fetch_order_book(future['symbol'])
                    if not futureBook['bids']:
                        continue
                    futureBid = futureBook['bids'][0][0]
                    spotFee,futureFee = market.get('taker'),future.get('taker')
                    notional = capital/2
                    gross = notional*(futureBid/ask-1)
                    record('basis',exchange=name,symbol=future['symbol'],spotAsk=ask,futureBid=futureBid,expiry=future['expiry'],gross=gross,estimatedAfterTradingFees=gross-notional*2*(spotFee+futureFee) if spotFee is not None and futureFee is not None else None,status='depthAndSettlementUnverified')
            except Exception as error:
                record('marketError',exchange=name,symbol=spotSymbol,error=str(error)[:200])
    except Exception as error:
        record('exchangeError',exchange=name,error=str(error)[:200])
    finally:
        await exchange.close()

async def externalScan():
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        try:
            data = await request(session,'https://yields.llama.fi/pools')
            pools = [pool for pool in data['data'] if pool.get('project') in ('aave-v3','compound-v3','morpho-blue') and pool.get('stablecoin') and pool.get('tvlUsd',0)>100000]
            for pool in pools:
                record('lending',pool=pool,annualGross=capital*(pool.get('apy') or 0)/100,status='variableRateGasNotIncluded')
        except Exception as error:
            record('lending',error=str(error))
        for chain in ('ethereum','solana','arbitrum','base','bsc'):
            try:
                data = await request(session,'https://api.geckoterminal.com/api/v2/networks/'+('eth' if chain=='ethereum' else chain)+'/pools')
                for pool in data.get('data',[]):
                    record('dexPool',chain=chain,pool=pool,status='indicativePriceNotExecutableQuote')
            except Exception as error:
                record('dexPool',chain=chain,error=str(error))
        p2pOffers = {}
        for side in ('BUY','SELL'):
            try:
                data = await request(session,'https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search',dict(asset='USDT',fiat='PLN',tradeType=side,page=1,rows=10,payTypes=[]))
                p2pOffers[side] = [item.get('adv') for item in data.get('data',[]) if item.get('adv')]
                record('p2p',exchange='binance',side=side,fiat='PLN',offers=[item.get('adv') for item in data.get('data',[])],status='paymentAndEligibilityUnverified')
            except Exception as error:
                record('p2p',exchange='binance',side=side,error=str(error))

        for buy in p2pOffers.get('BUY',[]):
            for sell in p2pOffers.get('SELL',[]):
                try:
                    buyPrice,sellPrice = float(buy['price']),float(sell['price'])
                    fiat = capital*buyPrice
                    if not all(float(offer['minSingleTransAmount'])<=fiat<=float(offer['maxSingleTransAmount']) and float(offer['surplusAmount'])>=capital for offer in (buy,sell)):
                        continue
                    buyMethods = {method.get('identifier') for method in buy.get('tradeMethods',[]) if method.get('identifier')}
                    sellMethods = {method.get('identifier') for method in sell.get('tradeMethods',[]) if method.get('identifier')}
                    if not buyMethods & sellMethods:
                        continue
                    record('p2pSpread',buyPrice=buyPrice,sellPrice=sellPrice,grossPLN=capital*(sellPrice-buyPrice),grossUSDT=capital*(sellPrice/buyPrice-1),methods=list(buyMethods & sellMethods),status='feesAndEligibilityUnverified')
                except (KeyError,ValueError,TypeError):
                    continue

async def main(minutes):
    deadline = time.monotonic()+minutes*60
    while time.monotonic()<deadline:
        await asyncio.gather(externalScan(),*(exchangeScan(name) for name in venues),return_exceptions=True)
        if time.monotonic()<deadline:
            await asyncio.sleep(min(60,max(0,deadline-time.monotonic())))

if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--minutes',type=float,default=1)
    asyncio.run(main(parser.parse_args().minutes))
