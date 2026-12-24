import ccxt
import pandas as pd
import numpy as np
import json
import time
from concurrent.futures import ThreadPoolExecutor

capital = 1000

def jsonValue(value):
    if isinstance(value,np.generic):
        return value.item()
    raise TypeError(type(value).__name__)

def retry(operation,*args,**kwargs):
    for attempt in range(7):
        try:
            time.sleep(.45)
            return operation(*args,**kwargs)
        except (ccxt.RateLimitExceeded,ccxt.DDoSProtection,ccxt.NetworkError) as error:
            if attempt==6:
                raise
            time.sleep(min(60,2**(attempt+1)))
def load(exchange,symbol,timeframe,days):
    step = exchange.parse_timeframe(timeframe)*1000
    end = int(time.time()*1000)//step*step
    since = end-days*86400000
    rows = []
    while since<end:
        batch = retry(exchange.fetch_ohlcv,symbol,timeframe,since,limit=300)
        if not batch:
            break
        rows.extend(batch)
        nextSince = batch[-1][0]+step
        if nextSince<=since:
            break
        since = nextSince
    frame = pd.DataFrame(rows,columns=['time','open','high','low','close','volume']).drop_duplicates('time').sort_values('time')
    frame = frame[(frame.time<end)&(frame.time>=end-days*86400000)].reset_index(drop=True)
    if len(frame)<days*86400000/step*0.98 or not (frame.time.diff().dropna()==step).all():
        raise ValueError(f'Incomplete history: {len(frame)}')
    return frame,step

def funding(exchange,symbol,frame,step):
    since = int(frame.time.iloc[0])
    end = int(frame.time.iloc[-1])+step
    rows = []
    while since<end:
        batch = retry(exchange.fetch_funding_rate_history,symbol,since=since,limit=100)
        if not batch:
            break
        rows.extend(batch)
        nextSince = max(item['timestamp'] for item in batch)+1
        if nextSince<=since:
            break
        since = nextSince
    rates = {item['timestamp']:item['fundingRate'] for item in rows if item.get('fundingRate') is not None and frame.time.iloc[0]<=item['timestamp']<end}
    timestamps = sorted(rates)
    if not timestamps or timestamps[0]-frame.time.iloc[0]>8*3600000 or end-timestamps[-1]>8*3600000 or any(right-left>8*3600000 for left,right in zip(timestamps,timestamps[1:])):
        raise ValueError('Incomplete funding history')
    result = np.zeros(len(frame))
    for timestamp,rate in rates.items():
        index = int(np.searchsorted(frame.time.to_numpy(),timestamp,side='right')-1)
        if index>=0:
            result[index]+=rate
    return result

def candidates(frame,shortAllowed):
    close = frame.close
    previous = close.shift()
    atr = pd.concat([frame.high-frame.low,(frame.high-previous).abs(),(frame.low-previous).abs()],axis=1).max(axis=1).ewm(alpha=1/14,adjust=False).mean()
    volumeFilter = frame.volume>frame.volume.rolling(30).median()
    volatility = atr/close
    volatilityFilter = volatility<volatility.rolling(100).quantile(.85)
    result = {}
    for family in ('ema','breakout'):
        for window in (24,48,96):
            if family=='ema':
                fast = close.ewm(span=window//4,adjust=False).mean()
                slow = close.ewm(span=window,adjust=False).mean()
                direction = np.where(fast>slow,1,-1 if shortAllowed else 0)
            else:
                upper = frame.high.rolling(window).max().shift()
                lower = frame.low.rolling(window).min().shift()
                middle = close.rolling(window//2).mean()
                direction = pd.Series(np.where(close>upper,1,np.where(close<lower,-1 if shortAllowed else 0,np.where((close<middle)&(close.shift()>=middle.shift()),0,np.where((close>middle)&(close.shift()<=middle.shift()),0,np.nan))))).ffill().fillna(0).to_numpy()
            for filtered in (False,True):
                signal = np.where(volumeFilter&volatilityFilter,direction,0) if filtered else direction
                for stop,target in ((0,0),(2,4),(3,6)):
                    name = f'{family}-{window}-filter{int(filtered)}-atr{stop}-{target}'
                    result[name]=(np.roll(signal,1),atr.shift().fillna(0).to_numpy(),stop,target)
    return result

def evaluate(data,configuration,start,end,cost,step):
    opens,highs,lows,closes,rates = data
    signal,atr,stopMultiple,targetMultiple = configuration
    cash = capital
    quantity = 0
    entry = 0
    stop = target = 0
    peak = capital
    drawdown = 0
    trades = 0
    returns = []
    previousEquity = capital
    blocked = 0
    for index in range(start,end):
        price = opens[index]
        direction = int(np.sign(quantity))
        desired = int(signal[index])
        if desired!=blocked:
            blocked=0
        if direction and direction!=desired:
            cash += quantity*(price-entry)-abs(quantity)*price*cost
            quantity=0
            trades+=1
        if not quantity and desired and desired!=blocked:
            entry=price
            quantity=desired*cash*.9/price
            cash-=abs(quantity)*price*cost
            stop=entry-desired*atr[index]*stopMultiple
            target=entry+desired*atr[index]*targetMultiple
            trades+=1
        direction=int(np.sign(quantity))
        if quantity:
            cash-=quantity*price*rates[index]
            exitPrice=None
            if stopMultiple and ((direction>0 and lows[index]<=stop) or (direction<0 and highs[index]>=stop)):
                exitPrice=min(price,stop) if direction>0 else max(price,stop)
            elif targetMultiple and ((direction>0 and highs[index]>=target) or (direction<0 and lows[index]<=target)):
                exitPrice=target
            adverse=lows[index] if direction>0 else highs[index]
            if exitPrice is not None and stopMultiple and ((direction>0 and lows[index]<=stop) or (direction<0 and highs[index]>=stop)):
                adverse=exitPrice
            drawdown=max(drawdown,1-(cash+quantity*(adverse-entry))/peak)
            if exitPrice is not None:
                cash+=quantity*(exitPrice-entry)-abs(quantity)*exitPrice*cost
                blocked=direction
                quantity=0
                trades+=1
        equity=cash+quantity*(closes[index]-entry)
        if index==end-1 and quantity:
            equity-=abs(quantity)*closes[index]*cost
            trades+=1
        peak=max(peak,equity)
        drawdown=max(drawdown,1-equity/peak)
        returns.append(equity/previousEquity-1)
        previousEquity=equity
        if equity<=0:
            break
    deviation=np.std(returns)
    return dict(profit=round(previousEquity-capital,2),drawdown=round(drawdown*100,2),trades=trades,sharpe=round(float(np.mean(returns)/deviation*np.sqrt(365*86400000/step)),3) if deviation else 0)

def run(task):
    asset,timeframe,market=task
    exchange=ccxt.okx({'enableRateLimit':True,'timeout':20000})
    symbol=asset+'/USDT'+(':USDT' if market=='swap' else '')
    try:
        days=60 if market=='swap' else (180 if timeframe=='5m' else 365)
        frame,step=load(exchange,symbol,timeframe,days)
        rates=funding(exchange,symbol,frame,step) if market=='swap' else np.zeros(len(frame))
        data=(*[frame[key].to_numpy() for key in ('open','high','low','close')],rates)
        options=candidates(frame,market=='swap')
        cost=.0015 if market=='spot' else .001
        warmup=200
        width=(len(frame)-warmup)//8
        folds=[]
        for fold in range(4,8):
            start=warmup+(fold-4)*width
            split=warmup+fold*width
            end=min(split+width,len(frame))
            training={name:evaluate(data,configuration,start,split,cost,step) for name,configuration in options.items()}
            eligible=[name for name,metrics in training.items() if metrics['trades']>=12 and metrics['profit']>0]
            selected=max(eligible,key=lambda name:training[name]['sharpe']) if eligible else None
            test=evaluate(data,options[selected],split,end,cost,step) if selected else dict(profit=0,drawdown=0,trades=0,sharpe=0)
            stress=evaluate(data,options[selected],split,end,cost*2,step) if selected else test
            folds.append(dict(selected=selected,training=training.get(selected),bestRejected=max(training.items(),key=lambda item:item[1]['sharpe']) if not selected else None,test=test,stress=stress,start=int(frame.time.iloc[split]),end=int(frame.time.iloc[end-1])))
        row=dict(symbol=symbol,timeframe=timeframe,market=market,candles=len(frame),fundingEvents=int(np.count_nonzero(rates)),folds=folds,profit=round(capital*(np.prod([1+fold['test']['profit']/capital for fold in folds])-1),2),stressProfit=round(capital*(np.prod([1+fold['stress']['profit']/capital for fold in folds])-1),2),positiveFolds=sum(fold['test']['profit']>0 for fold in folds))
    except Exception as error:
        row=dict(symbol=symbol,timeframe=timeframe,market=market,error=str(error))
    print(json.dumps(row,default=jsonValue),flush=True)
    return row

if __name__=='__main__':
    tasks=[(asset,timeframe,market) for asset in ('BTC','SOL') for timeframe in ('5m','15m','30m','1h','4h') for market in ('spot','swap')]
    with ThreadPoolExecutor(max_workers=1) as executor:
        with open('walkForwardResearch.jsonl','w') as output:
            for row in executor.map(run,tasks):
                output.write(json.dumps(row,default=jsonValue)+'\n')
                output.flush()
