import argparse
import pathlib

import numpy as np
import pandas as pd
from backtest import loadData, commission, initialCapital, periods, positionSize


def runBitcoin(data, period, name, slip):
    close=data['close']['BTC']
    opening=data['open']['BTC']
    if name.startswith('BTC-SMA'):
        length=int(name[7:])
        average=close.rolling(length).mean()
        enter=(close>average)&average.notna()
        leave=(close<average)&average.notna()
    else:
        enter=close>data['high']['BTC'].rolling(20).max().shift()
        leave=close<data['low']['BTC'].rolling(10).min().shift()
    start,end=periods[period]
    calendar=opening.loc[pd.Timestamp(start,tz='UTC'):pd.Timestamp(end,tz='UTC')-pd.Timedelta(days=1)].index
    cash=initialCapital
    quantity=0.
    trades=[]
    peak=initialCapital
    drawdown=0.
    cost=positionSize
    for date in calendar:
        signalDate=date-pd.Timedelta(days=1)
        if quantity>0 and leave.get(signalDate,False):
            proceeds=quantity*opening[date]*(1-slip)*(1-commission)
            cash+=proceeds
            trades.append(proceeds-cost)
            quantity=0.
        if quantity==0 and cash>=cost and enter.get(signalDate,False):
            quantity=cost/((1+commission)*(1+slip)*opening[date])
            cash-=cost
        equity=cash+quantity*close[date]*(1-slip)*(1-commission)
        peak=max(peak,equity)
        drawdown=max(drawdown,1-equity/peak)
    if quantity>0:
        proceeds=quantity*close[calendar[-1]]*(1-slip)*(1-commission)
        cash+=proceeds
        trades.append(proceeds-cost)
    return dict(strategy=name,period=period,slippage=slip,trades=len(trades),winningTrades=sum(profit>0 for profit in trades),net=round(cash-initialCapital,2),returnPct=round((cash/initialCapital-1)*100,2),maxDrawdownPct=round(drawdown*100,2))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,required=True)
    parser.add_argument('--fromCache',action='store_true')
    parser.add_argument('--output',type=pathlib.Path,default=pathlib.Path(__file__).parent/'results')
    options=parser.parse_args()
    data=loadData(options.directory,options.fromCache)
    results=[runBitcoin(data,period,name,slip) for name in ['BTC-SMA20','BTC-SMA50','BTC-Donchian20/10'] for period in periods for slip in (.0005,.0015)]
    options.output.mkdir(exist_ok=True,parents=True)
    pd.DataFrame(results).to_csv(options.output/'bitcoinSummary.csv',index=False)
    print(pd.DataFrame(results).to_string(index=False))


if __name__=='__main__':
    main()
