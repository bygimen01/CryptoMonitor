import ccxt
import numpy as np
import pandas as pd
import json
from walkForwardResearch import load, funding, evaluate, jsonValue, retry

assets = ['BTC','ETH','SOL','XRP','DOGE','LINK','AVAX','ADA','LTC','BCH','DOT','UNI','AAVE','NEAR','ATOM','ETC','FIL','TRX','SUI','APT']
def run():
    exchange = ccxt.gate({'enableRateLimit':True,'timeout':20000})
    retry(exchange.load_markets)
    successful = 0
    with open('breakoutResearch.jsonl','w') as output:
        for asset in assets:
            symbol = asset+'/USDT:USDT'
            try:
                market = exchange.markets.get(symbol,{})
                if not market.get('linear') or not market.get('swap'):
                    raise ValueError('Market unavailable')
                frame,step = load(exchange,symbol,'15m',100)
                rates = funding(exchange,symbol,frame,step)
                data = (*[frame[key].to_numpy() for key in ('open','high','low','close')],rates)
                atr = pd.concat([frame.high-frame.low,(frame.high-frame.close.shift()).abs(),(frame.low-frame.close.shift()).abs()],axis=1).max(axis=1).ewm(alpha=1/14,adjust=False).mean().shift().fillna(0).to_numpy()
                cost = max(.001,float(market.get('taker') or .0005)+.0005)
                results = []
                for window in (72,96,120):
                    upper = frame.high.rolling(window).max().shift()
                    lower = frame.low.rolling(window).min().shift()
                    middle = frame.close.rolling(window//2).mean()
                    close = frame.close
                    direction = pd.Series(np.where(close>upper,1,np.where(close<lower,-1,np.where(((close<middle)&(close.shift()>=middle.shift()))|((close>middle)&(close.shift()<=middle.shift())),0,np.nan)))).ffill().fillna(0).shift().fillna(0).to_numpy()
                    for stop,target in ((0,0),(2,4),(3,6)):
                        config = (direction,atr,stop,target)
                        boundaries = np.linspace(200,len(frame),13,dtype=int)
                        folds = []
                        for start,end in zip(boundaries[:-1],boundaries[1:]):
                            folds.append(dict(test=evaluate(data,config,start,end,cost,step),stress=evaluate(data,config,start,end,cost*2,step)))
                        results.append(dict(window=window,stop=stop,target=target,folds=folds,profit=1000*(np.prod([1+fold['test']['profit']/1000 for fold in folds])-1),stressProfit=1000*(np.prod([1+fold['stress']['profit']/1000 for fold in folds])-1),positiveFolds=sum(fold['test']['profit']>0 for fold in folds)))
                successful += 1
                row = dict(symbol=symbol,days=100,candles=len(frame),fundingEvents=int(np.count_nonzero(rates)),cost=cost,results=results)
            except Exception as error:
                row = dict(symbol=symbol,error=str(error))
            output.write(json.dumps(row,default=jsonValue)+'\n')
            output.flush()
            print(json.dumps(row,default=jsonValue),flush=True)

    if not successful:
        raise RuntimeError('No markets successfully tested')

if __name__=='__main__':
    run()
