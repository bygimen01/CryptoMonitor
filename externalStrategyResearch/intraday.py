import argparse
import pathlib

import numpy as np
import pandas as pd

from backtest import assetNames, commission, initialCapital, periods, positionSize


def loadFourHour(directory, cache):
    frames={}
    for asset in assetNames:
        if cache:
            folder=directory/'spot'/'5m'/asset
            paths=[]
            for month in pd.date_range('2024-12-01','2026-12-01',freq='MS'):
                key=month.strftime('%Y-%m')
                full=folder/(key+'.npz')
                paths.extend([full] if full.exists() else sorted(folder.glob(key+'-??.npz')))
            batches=[]
            for path in paths:
                with np.load(path,allow_pickle=False) as archive:
                    batches.append(archive['rows'])
            if not batches:
                raise ValueError(f'No cache for {asset}')
            frame=pd.DataFrame(np.concatenate(batches),columns=['time','open','high','low','close','volume'])
            frame.index=pd.to_datetime(frame.pop('time'),unit='s',utc=True)
            frame=frame[(frame.index>='2024-12-01')&(frame.index<'2026-12-27')]
            if not frame.index.equals(pd.date_range('2024-12-01','2026-12-27',freq='5min',inclusive='left',tz='UTC')):
                raise ValueError(f'Invalid cache calendar for {asset}')
            frame=frame.resample('4h').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'})
        else:
            import json
            frame=pd.DataFrame(json.loads((directory/(asset+'.json')).read_text()),columns=['time','open','high','low','close','volume'])
            frame.index=pd.to_datetime(frame.pop('time'),unit='s',utc=True)
        if not frame.index.equals(pd.date_range('2024-12-01','2026-12-27',freq='4h',inclusive='left',tz='UTC')):
            raise ValueError(f'Invalid 4-hour calendar for {asset}')
        if not np.isfinite(frame.to_numpy()).all() or (frame[['open','high','low','close']]<=0).any().any():
            raise ValueError(f'Invalid prices for {asset}')
        frames[asset]=frame
    return {field:pd.DataFrame({asset:frame[field] for asset,frame in frames.items()}) for field in ['open','high','low','close','volume']}


def prepare(data):
    closes=data['close']
    volume=data['volume']
    returns=closes.pct_change()
    volatility=returns.rolling(30).std().shift()
    shock=-returns/volatility.replace(0,np.nan)
    liquid=volume.rolling(6).sum()>=2e6
    ema20=closes.ewm(span=20,adjust=False,min_periods=20).mean()
    ema50=closes.ewm(span=50,adjust=False,min_periods=50).mean()
    emaCross=(closes>ema20)&(closes.shift()<=ema20.shift())
    btcTrend=closes['BTC']>ema50['BTC']
    pullback=(emaCross & (closes>ema50) & (ema50>ema50.shift(6))).mul(btcTrend,axis=0).astype(bool)
    high20=data['high'].rolling(20).max().shift()
    low20=data['low'].rolling(20).min().shift()
    width=high20/low20-1
    squeezed=width<=width.rolling(120).quantile(.25).shift()
    breakout=closes/high20-1
    volumeBurst=volume>volume.rolling(20).mean().shift()*1.5
    masks={'ShockReversal4h':((returns<=-.03)&(shock>=2.5)&liquid,shock),
           'TrendPullback4h':(pullback&liquid,(closes/ema20-1)),
           'SqueezeBreakout4h':((breakout>0)&squeezed&volumeBurst&liquid,breakout)}
    return masks,ema50, data['low'].rolling(10).min().shift()


def replay(data, prepared, strategy, period, slip):
    start,end=periods[period]
    calendar=data['open'].index
    left=calendar.get_loc(pd.Timestamp(start,tz='UTC'))
    right=calendar.searchsorted(pd.Timestamp(end,tz='UTC'))
    opens=data['open'].to_numpy()
    closes=data['close'].to_numpy()
    masks,ema50,low10=prepared
    mask,score=masks[strategy]
    mask=mask.to_numpy()
    score=score.to_numpy()
    ema50=ema50.to_numpy()
    low10=low10.to_numpy()
    cash=initialCapital
    positions={}
    trades=[]
    peak=initialCapital
    drawdown=0.
    fees=0.
    signals=0
    positionBars=0
    def sell(coin,price,when,reason):
        nonlocal cash,fees
        details=positions.pop(coin)
        gross=details['quantity']*price*(1-slip)
        saleFee=gross*commission
        proceeds=gross-saleFee
        cash+=proceeds
        fees+=saleFee
        trades.append(dict(strategy=strategy,period=period,slippage=slip,asset=assetNames[coin],entry=calendar[details['entry']].isoformat(),exit=when.isoformat(),entryReference=details['price'],exitReference=float(price),proceeds=float(proceeds),net=float(proceeds-positionSize),reason=reason))
    for index in range(left,right):
        signalIndex=index-1
        for coin,details in list(positions.items()):
            movement=closes[signalIndex,coin]/details['price']-1
            hold=index-details['entry']
            exitReason=None
            if strategy=='ShockReversal4h':
                if movement>=.02: exitReason='target'
                elif movement<=-.04: exitReason='loss'
                elif hold>=3: exitReason='timeout'
            elif strategy=='TrendPullback4h':
                if movement>=.04: exitReason='target'
                elif movement<=-.03 or closes[signalIndex,coin]<ema50[signalIndex,coin]: exitReason='lossOrTrend'
                elif hold>=6: exitReason='timeout'
            elif strategy=='SqueezeBreakout4h':
                if movement<=-.04 or closes[signalIndex,coin]<low10[signalIndex,coin]: exitReason='lossOrChannel'
                elif hold>=18: exitReason='timeout'
            if exitReason:
                sell(coin,opens[index,coin],calendar[index],exitReason)
        candidates=np.flatnonzero(mask[signalIndex])
        order=sorted(candidates,key=lambda coin:(-score[signalIndex,coin],assetNames[coin]))
        signals+=len(order)
        for coin in order:
            if len(positions)>=3 or cash<positionSize:
                break
            if coin in positions:
                continue
            price=float(opens[index,coin])
            notional=positionSize/(1+commission)
            quantity=notional/(price*(1+slip))
            positions[coin]=dict(entry=index,price=price,quantity=quantity)
            cash-=positionSize
            fees+=notional*commission
        positionBars+=len(positions)
        equity=cash+sum(details['quantity']*closes[index,coin]*(1-slip)*(1-commission) for coin,details in positions.items())
        peak=max(peak,equity)
        drawdown=max(drawdown,1-equity/peak)
    for coin in list(positions):
        sell(coin,closes[right-1,coin],calendar[right-1]+pd.Timedelta(hours=4),'endOfSample')
    if abs(cash-initialCapital-sum(trade['net'] for trade in trades))>1e-6:
        raise ArithmeticError('Ledger mismatch')
    return dict(strategy=strategy,period=period,slippage=slip,trades=len(trades),winningTrades=sum(trade['net']>0 for trade in trades),
                net=round(cash-initialCapital,2),returnPct=round((cash/initialCapital-1)*100,2),maxDrawdownPct=round(drawdown*100,2),
                fees=round(fees,2),averagePositions=round(positionBars/(right-left),2),signals=signals),trades


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,required=True)
    parser.add_argument('--fromCache',action='store_true')
    parser.add_argument('--output',type=pathlib.Path,default=pathlib.Path(__file__).parent/'results')
    options=parser.parse_args()
    data=loadFourHour(options.directory,options.fromCache)
    prepared=prepare(data)
    summary=[]
    trades=[]
    for strategy in prepared[0]:
        for period in periods:
            for slip in (.0005,.0015):
                result,transactions=replay(data,prepared,strategy,period,slip)
                summary.append(result)
                trades.extend(transactions)
    options.output.mkdir(parents=True,exist_ok=True)
    pd.DataFrame(summary).to_csv(options.output/'intradaySummary.csv',index=False)
    pd.DataFrame(trades).to_csv(options.output/'intradayTrades.csv',index=False)
    print(pd.DataFrame(summary).to_string(index=False))


if __name__=='__main__':
    main()
