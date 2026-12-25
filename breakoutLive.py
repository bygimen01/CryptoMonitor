import ccxt
import json
import time
from datetime import datetime, timezone
import numpy as np
import pandas as pd

assets = ('AAVE','SOL')
step = 900000
capital = 1000.0

def bookPrice(levels,notional,contractSize):
    remaining = notional
    quantity = 0.0
    spent = 0.0
    for level in levels:
        price,contracts = level[:2]
        if price<=0 or contracts<=0:
            continue
        take = min(remaining,price*contracts*contractSize)
        quantity += take/price
        spent += take
        remaining -= take
        if remaining<=1e-8:
            break
    return dict(vwap=spent/quantity if quantity else None,filledNotional=spent,complete=remaining<=1e-8)

def snapshot(exchange,asset):
    symbol = asset+'/USDT:USDT'
    market = exchange.market(symbol)
    if not market.get('linear') or not market.get('swap'):
        raise ValueError('Linear swap unavailable')
    now = exchange.milliseconds()
    boundary = now//step*step
    rows = exchange.fetch_ohlcv(symbol,'15m',since=boundary-300*step,limit=300)
    frame = pd.DataFrame(rows,columns=['time','open','high','low','close','volume']).drop_duplicates('time').sort_values('time')
    frame = frame[frame.time<boundary].reset_index(drop=True)
    if len(frame)<200 or int(frame.time.iloc[-1])!=boundary-step or not (frame.time.diff().dropna()==step).all():
        raise ValueError('Missing closed candles')
    close = frame.close
    upper = frame.high.rolling(96).max().shift()
    lower = frame.low.rolling(96).min().shift()
    middle = close.rolling(48).mean()
    crossed = ((close<middle)&(close.shift()>=middle.shift()))|((close>middle)&(close.shift()<=middle.shift()))
    direction = pd.Series(np.where(close>upper,1,np.where(close<lower,-1,np.where(crossed,0,np.nan)))).ffill().fillna(0)
    trueRange = pd.concat([frame.high-frame.low,(frame.high-close.shift()).abs(),(frame.low-close.shift()).abs()],axis=1).max(axis=1)
    atr = float(trueRange.ewm(alpha=1/14,adjust=False).mean().iloc[-1])
    orderBook = exchange.fetch_order_book(symbol,limit=20)
    if not orderBook['bids'] or not orderBook['asks']:
        raise ValueError('Empty book')
    bid = orderBook['bids'][0][0]
    ask = orderBook['asks'][0][0]
    if ask<bid or bid<=0:
        raise ValueError('Invalid book')
    funding = exchange.fetch_funding_rate(symbol)
    longQuote = bookPrice(orderBook['asks'],capital*.9,market['contractSize'])
    shortQuote = bookPrice(orderBook['bids'],capital*.9,market['contractSize'])
    return dict(asset=asset,venue=exchange.id,observedAt=datetime.now(timezone.utc).isoformat(),signalCandle=int(frame.time.iloc[-1]),desiredDirection=int(direction.iloc[-1]),previousDirection=int(direction.iloc[-2]),close=float(close.iloc[-1]),atr=atr,bid=bid,ask=ask,spreadBps=10000*(ask-bid)/((ask+bid)/2),longQuote=longQuote,shortQuote=shortQuote,fundingRate=funding.get('fundingRate'),fundingTimestamp=funding.get('fundingTimestamp'),takerFee=market.get('taker'),bookTimestamp=orderBook.get('timestamp'),observationOnly=True)

if __name__=='__main__':
    exchange = ccxt.gate({'enableRateLimit':True,'timeout':20000})
    exchange.load_markets()
    end = time.monotonic()+60
    successful = 0
    with open('breakoutLive.jsonl','w') as output:
        while time.monotonic()<end:
            for asset in assets:
                try:
                    row = snapshot(exchange,asset)
                    successful += 1
                except Exception as error:
                    row = dict(asset=asset,error=str(error))
                line = json.dumps(row,allow_nan=False)
                output.write(line+'\n')
                output.flush()
                print(line,flush=True)
            time.sleep(max(0,min(15,end-time.monotonic())))
    if not successful:
        raise RuntimeError('No live observations')
