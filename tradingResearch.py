import ccxt
import pandas as pd
import numpy as np
import json
import time

capital = 1000
fee = 0.001
slippage = 0.0005
symbols = ['BTC/USDT','ETH/USDT','SOL/USDT','XRP/USDT','LINK/USDT','AVAX/USDT']
exchange = ccxt.okx({'enableRateLimit':True})
def load(symbol):
    end = int(time.time()*1000)
    since = end-3*365*86400000
    rows = []
    while since<end:
        batch = exchange.fetch_ohlcv(symbol,'4h',since,limit=300)
        if not batch:
            break
        rows.extend(batch)
        nextSince = batch[-1][0]+14400000
        if nextSince<=since:
            break
        since = nextSince
    frame = pd.DataFrame(rows,columns=['time','open','high','low','close','volume']).drop_duplicates('time').sort_values('time')
    return frame[frame.time+14400000<=end].reset_index(drop=True)

def signals(frame):
    close = frame.close
    slow = close.ewm(span=200,adjust=False).mean()
    change = close.diff()
    gain = change.clip(lower=0).ewm(alpha=1/14,adjust=False).mean()
    loss = (-change.clip(upper=0)).ewm(alpha=1/14,adjust=False).mean()
    rsi = 100-100/(1+gain/loss.replace(0,np.nan))
    result = {}
    for fast in (12,24,48):
        for long in (96,144,200):
            result[f'momentum-{fast}-{long}'] = (close.ewm(span=fast,adjust=False).mean()>close.ewm(span=long,adjust=False).mean()).astype(int)
    for window in (24,48,96):
        upper = frame.high.rolling(window).max().shift(1)
        lower = frame.low.rolling(window//2).min().shift(1)
        result[f'breakout-{window}'] = pd.Series(np.where(close>upper,1,np.where(close<lower,0,np.nan))).ffill().fillna(0)
    for threshold in (25,30,35):
        result[f'reversion-{threshold}'] = pd.Series(np.where((rsi<threshold)&(close>slow),1,np.where((rsi>55)|(close<slow),0,np.nan))).ffill().fillna(0)
    result['hold'] = pd.Series(1,index=frame.index)
    return result

def evaluate(frame,signal,start,end):
    prices = frame.open.iloc[start:end].to_numpy()
    positions = signal.shift(1).fillna(0).iloc[start:end].to_numpy()
    equity = capital
    peak = capital
    drawdown = 0
    trades = 0
    previous = 0
    returns = []
    for index in range(len(prices)-1):
        before = equity
        position = positions[index]
        if position!=previous:
            equity *= 1-fee-slippage
            trades += 1
        equity *= 1+position*(prices[index+1]/prices[index]-1)
        peak = max(peak,equity)
        drawdown = max(drawdown,1-equity/peak)
        returns.append(equity/before-1)
        previous = position
    if previous:
        equity *= 1-fee-slippage
        trades += 1
    drawdown = max(drawdown,1-equity/peak)
    deviation = np.std(returns)
    return dict(profit=round(equity-capital,2),drawdown=round(drawdown*100,2),trades=trades,sharpe=round(float(np.mean(returns)/deviation*np.sqrt(365*6)),3) if deviation else 0)

for symbol in symbols:
    try:
        frame = load(symbol)
        if len(frame)<2000:
            raise ValueError(f'Insufficient candles: {len(frame)}')
        if not (frame.time.diff().dropna()==14400000).all():
            raise ValueError('Missing candles')
        candidates = signals(frame)
        first = int(len(frame)*0.6)
        second = int(len(frame)*0.8)
        training = {name:evaluate(frame,signal,200,first) for name,signal in candidates.items()}
        selected = max((name for name in candidates if name!='hold'),key=lambda name:training[name]['sharpe'])
        validation = evaluate(frame,candidates[selected],first,second)
        test = evaluate(frame,candidates[selected],second,len(frame))
        row = dict(symbol=symbol,candles=len(frame),start=int(frame.time.iloc[0]),end=int(frame.time.iloc[-1]),selected=selected,training=training[selected],validation=validation,test=test,hold=evaluate(frame,candidates['hold'],second,len(frame)),allTraining=training)
        print(json.dumps(row),flush=True)
        with open('tradingResearch.jsonl','a') as output:
            output.write(json.dumps(row)+'\n')
    except Exception as error:
        print(json.dumps(dict(symbol=symbol,error=str(error))),flush=True)
