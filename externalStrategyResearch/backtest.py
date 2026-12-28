import argparse
import csv
import datetime
import json
import pathlib

import numpy as np
import pandas as pd

assetNames = 'AAVE ADA APT ARB ATOM AVAX BCH BNB BTC DOGE DOT ETC ETH FIL HBAR INJ LINK LTC NEAR OP PEPE SOL SUI TRX UNI WIF XRP'.split()
initialCapital = 1000.
positionSize = 300.
commission = .002
periods = {'2025': ('2025-01-01', '2026-01-01'), '2026': ('2026-01-01', '2026-12-27')}
strategyNames = ['Donchian20/10', 'SMA20Trend', 'WeeklyMomentum7', 'LiquidDailyMomentum', 'AltDailyReversal']


def loadData(directory, cache):
    frames = {}
    for asset in assetNames:
        if cache:
            folder = directory / 'spot' / '5m' / asset
            paths = []
            for month in pd.date_range('2024-12-01', '2026-12-01', freq='MS'):
                key = month.strftime('%Y-%m')
                full = folder / (key + '.npz')
                paths.extend([full] if full.exists() else sorted(folder.glob(key+'-??.npz')))
            batches = []
            for path in paths:
                with np.load(path,allow_pickle=False) as archive:
                    batches.append(archive['rows'])
            if not batches:
                raise ValueError(f'No cached data for {asset}')
            rows = np.concatenate(batches)
            frame = pd.DataFrame(rows,columns=['time','open','high','low','close','volume'])
            frame.index = pd.to_datetime(frame.pop('time'),unit='s',utc=True)
            frame = frame[(frame.index < '2026-12-27') & (frame.index >= '2024-12-01')]
            if not frame.index.equals(pd.date_range('2024-12-01','2026-12-27',freq='5min',inclusive='left',tz='UTC')):
                raise ValueError(f'Incomplete five-minute data for {asset}')
            frame = frame.resample('1D').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'})
        else:
            rows = json.loads((directory / (asset+'.json')).read_text())
            frame = pd.DataFrame(rows,columns=['time','open','high','low','close','volume'])
            frame.index = pd.to_datetime(frame.pop('time'),unit='s',utc=True)
        if frame.index.has_duplicates or not np.isfinite(frame.to_numpy()).all() or (frame[['open','high','low','close']] <= 0).any().any():
            raise ValueError(f'Invalid daily data for {asset}')
        if not frame.index.equals(pd.date_range(frame.index[0],frame.index[-1],freq='D',tz='UTC')):
            raise ValueError(f'Daily gap for {asset}')
        frames[asset] = frame
    base = frames[assetNames[0]].index
    if any(not frame.index.equals(base) for frame in frames.values()):
        raise ValueError('Asset calendars differ')
    return {field: pd.DataFrame({asset:frame[field] for asset,frame in frames.items()},index=base) for field in ['open','high','low','close','volume']}


def prepare(data):
    openPrices, highPrices, lowPrices, closes, volumes = [data[field] for field in ['open','high','low','close','volume']]
    previousHigh = highPrices.rolling(20).max().shift()
    previousLow = lowPrices.rolling(10).min().shift()
    average = closes.rolling(20).mean()
    return dict(openPrices=openPrices,closes=closes,highBreak=closes/previousHigh-1,lowBreak=closes<previousLow,
                trend=closes/average-1,rising=average>average.shift(5),weekly=closes.pct_change(7),
                daily=closes.pct_change(),turnover=volumes.rolling(20).mean())


def decide(strategy, prepared, date, positions):
    turnover = prepared['turnover'].loc[date].dropna()
    liquid = turnover[turnover >= 2e6]
    eligible = set(liquid.index)
    sold = set()
    ranked = []
    if strategy == 'Donchian20/10':
        depths = prepared['highBreak'].loc[date]
        sold = {asset for asset in positions if prepared['lowBreak'].at[date,asset]}
        ranked = sorted([(depths[asset],asset) for asset in eligible if depths[asset] > 0 and asset not in positions],key=lambda item:(-item[0],item[1]))
    elif strategy == 'SMA20Trend':
        trend = prepared['trend'].loc[date]
        previous = prepared['trend'].shift().loc[date]
        rising = prepared['rising'].loc[date]
        sold = {asset for asset in positions if trend[asset] < 0}
        ranked = sorted([(trend[asset],asset) for asset in eligible if trend[asset] > 0 and previous[asset] <= 0 and rising[asset] and asset not in positions],key=lambda item:(-item[0],item[1]))
    else:
        if strategy == 'WeeklyMomentum7':
            if date.weekday() != 6:
                return [],[]
            scores = prepared['weekly'].loc[date]
            ranked = sorted([(scores[asset],asset) for asset in eligible if scores[asset]>0],key=lambda item:(-item[0],item[1]))[:3]
        elif strategy == 'LiquidDailyMomentum':
            scores = prepared['daily'].loc[date]
            topLiquid = liquid.sort_values(ascending=False).head(10).index
            ranked = sorted([(scores[asset],asset) for asset in topLiquid if scores[asset]>0],key=lambda item:(-item[0],item[1]))[:3]
        elif strategy == 'AltDailyReversal':
            scores = prepared['daily'].loc[date]
            lowerLiquid = liquid.sort_values(ascending=False).iloc[10:].index
            ranked = sorted([(-scores[asset],asset) for asset in lowerLiquid if scores[asset]<=-.03],key=lambda item:(-item[0],item[1]))[:3]
        selected = {asset for score,asset in ranked}
        sold = set(positions)-selected
    return sorted(sold),[asset for score,asset in ranked if asset not in positions]


def replay(strategy, data, prepared, period, slip):
    start,end=periods[period]
    calendar=data['open'].loc[pd.Timestamp(start,tz='UTC'):pd.Timestamp(end,tz='UTC')-pd.Timedelta(days=1)].index
    positions={}
    cash=initialCapital
    transactions=[]
    history=[]
    buys=0
    fees=0.
    positionsDays=0
    signals=0
    wins=0
    def liquidate(asset, price, date, reason):
        nonlocal cash,fees,wins
        position=positions.pop(asset)
        saleGross=position['quantity']*price*(1-slip)
        saleFee=saleGross*commission
        proceeds=saleGross-saleFee
        cash+=proceeds
        fees+=saleFee
        pnl=proceeds-position['cost']
        wins+=pnl>0
        transactions.append(dict(strategy=strategy,period=period,slippage=slip,asset=asset,entry=position['date'].isoformat(),exit=date.isoformat(),entryReference=position['price'],exitReference=float(price),cost=position['cost'],proceeds=proceeds,net=pnl,reason=reason))
    for date in calendar:
        signalDate=date-pd.Timedelta(days=1)
        if signalDate not in prepared['closes'].index:
            raise ValueError('Missing prior signal day')
        sold,ranked=decide(strategy,prepared,signalDate,positions)
        signals+=len(ranked)
        for asset in sold:
            liquidate(asset,data['open'].at[date,asset],date,'signal')
        for asset in ranked:
            if len(positions)>=3 or cash<positionSize:
                break
            if asset in positions:
                continue
            price=float(data['open'].at[date,asset])
            notional=positionSize/(1+commission)
            quantity=notional/(price*(1+slip))
            fees+=notional*commission
            cash-=positionSize
            buys+=1
            positions[asset]=dict(quantity=quantity,cost=positionSize,date=date,price=price)
        equity=cash+sum(position['quantity']*data['close'].at[date,asset]*(1-slip)*(1-commission) for asset,position in positions.items())
        positionsDays+=len(positions)
        history.append(float(equity))
    for asset in list(positions):
        liquidate(asset,data['close'].at[calendar[-1],asset],calendar[-1],'endOfSample')
    history[-1]=cash
    equity=np.array([initialCapital,*history])
    drawdown=float((1-equity/np.maximum.accumulate(equity)).max()*100)
    if abs(cash-initialCapital-sum(row['net'] for row in transactions))>1e-6:
        raise ArithmeticError('Ledger mismatch')
    result=dict(strategy=strategy,period=period,slippage=slip,trades=buys,winningTrades=wins,net=round(cash-initialCapital,2),returnPct=round((cash/initialCapital-1)*100,2),maxDrawdownPct=round(drawdown,2),fees=round(fees,2),averagePositions=round(positionsDays/len(calendar),2),signals=signals)
    return result,transactions


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,required=True)
    parser.add_argument('--fromCache',action='store_true')
    parser.add_argument('--output',type=pathlib.Path,default=pathlib.Path(__file__).parent/'results')
    options=parser.parse_args()
    data=loadData(options.directory,options.fromCache)
    prepared=prepare(data)
    summary=[]
    trades=[]
    for strategy in strategyNames:
        for period in periods:
            for slip in (.0005,.0015):
                result,transactions=replay(strategy,data,prepared,period,slip)
                summary.append(result)
                trades.extend(transactions)
    options.output.mkdir(parents=True,exist_ok=True)
    pd.DataFrame(summary).to_csv(options.output/'summary.csv',index=False)
    pd.DataFrame(trades).to_csv(options.output/'trades.csv',index=False)
    for period,(start,end) in periods.items():
        opening=data['open'].loc[start,'BTC']
        ending=data['close'].loc[:end].iloc[-2 if end in data['close'].index.strftime('%Y-%m-%d') else -1]['BTC']
        print(period,'BTC buy and hold (100% allocation)',round((ending/opening*(1-.0005)*(1-commission)/((1+.0005)*(1+commission))-1)*100,2))
    print(pd.DataFrame(summary).to_string(index=False))


if __name__=='__main__':
    main()
