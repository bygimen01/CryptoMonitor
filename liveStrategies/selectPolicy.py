import argparse
import datetime
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'walkForwardResearch'))
import legacyReplay as legacy
from monitor import assets, atomicWrite, request, utc, nowMs


def quarterStart(timestamp=None):
    value=datetime.datetime.now(datetime.timezone.utc) if timestamp is None else timestamp
    return pd.Timestamp(datetime.datetime(value.year,1+3*((value.month-1)//3),1,tzinfo=datetime.timezone.utc))


def quarterEnd(begin):
    return begin+pd.DateOffset(months=3)


def fillRecent(asset,expected):
    rows=[]
    for offset in range(0,len(expected),1000):
        batch=expected[offset:offset+1000]
        if len(batch)==0:
            continue
        records=request('/api/v3/klines',symbol=asset+'USDT',interval='5m',startTime=int(batch[0])*1000,
                        endTime=int(batch[-1]+300)*1000-1,limit=len(batch))
        if not isinstance(records,list) or [int(row[0])//1000 for row in records]!=batch.tolist():
            raise ValueError(f'Incomplete public REST history for {asset}')
        rows.extend([[int(row[0])//1000,*map(float,[row[1],row[2],row[3],row[4],row[7]])] for row in records])
    return np.asarray(rows,dtype=float)


def loadForQuarter(directory,begin):
    origin=pd.Timestamp('2024-12-01',tz='UTC')
    cutoff=int(begin.timestamp())
    expected=np.arange(int(origin.timestamp()),cutoff,300,dtype=np.int64)
    if len(expected)<180*288:
        raise ValueError('Training history too short')
    names=sorted(assets)
    columns=np.empty((len(expected),len(names),5),dtype=float)
    fallback={}
    for position,asset in enumerate(names):
        folder=directory/'spot'/'5m'/asset
        paths=[]
        for month in pd.date_range(origin,begin,freq='MS',inclusive='left'):
            key=month.strftime('%Y-%m')
            archive=folder/(key+'.npz')
            paths.extend([archive] if archive.exists() else sorted(folder.glob(key+'-??.npz')))
        arrays=[]
        for path in paths:
            with np.load(path,allow_pickle=False) as archive:
                values=archive['rows']
                arrays.append(values[(values[:,0]>=expected[0])&(values[:,0]<cutoff)])
        if not arrays:
            raise ValueError(f'Missing archived history for {asset}')
        records=np.concatenate(arrays)
        if not len(records) or not np.array_equal(records[:,0],expected[:len(records)]):
            raise ValueError(f'Internal archive gap or duplicate for {asset}')
        missing=expected[len(records):]
        if len(missing)>7*288:
            raise ValueError(f'Archive is more than seven days behind for {asset}; refusing partial selection')
        if len(missing):
            recent=fillRecent(asset,missing)
            records=np.concatenate([records,recent])
            fallback[asset]=len(missing)
        if not np.array_equal(records[:,0],expected) or not np.isfinite(records).all() or (records[:,1:5]<=0).any() or (records[:,5]<0).any():
            raise ValueError(f'Invalid historical data for {asset}')
        if np.any(records[:,2]<np.maximum(records[:,1],records[:,4])) or np.any(records[:,3]>np.minimum(records[:,1],records[:,4])):
            raise ValueError(f'Invalid OHLC for {asset}')
        columns[:,position]=records[:,1:]
    raw=legacy.SimpleNamespace(names=names,time=pd.to_datetime(expected,unit='s',utc=True),minutes=5,
                               **dict(zip(['opens','highs','lows','closes','volume'],columns.transpose(2,0,1).copy(),strict=True)))
    return raw,fallback


def select(raw,begin):
    bars=legacy.aggregate(raw,15)
    groups=legacy.buildSignals(bars)
    left,middle,right=bars.time.searchsorted([begin-pd.Timedelta(days=180),begin-pd.Timedelta(days=90),begin])
    if right!=len(bars.time):
        raise ValueError('Training input includes future observations or ends early')
    if bars.time[-1]+pd.Timedelta(minutes=15)!=begin:
        raise ValueError('Quarter boundary is not fully covered')
    legacy.size=300.
    diagnostics=[]
    for name in legacy.policies:
        halves=[legacy.stats(legacy.episode(raw,bars,groups,lambda current:name,start,stop,1,.0015))
                for start,stop in ((left,middle),(middle,right))]
        eligible=all(half['net']>0 and half['trades']>=3 and half['maxDrawdownPct']<=20 for half in halves)
        diagnostics.append(dict(candidate=name,eligible=eligible,score=min(half['net'] for half in halves),halves=halves))
    passing=sorted([item for item in diagnostics if item['eligible']],key=lambda item:(-item['score'],item['candidate']))
    return passing[0]['candidate'] if passing else 'CASH',diagnostics


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',type=pathlib.Path,required=True)
    parser.add_argument('--output',type=pathlib.Path,required=True)
    parser.add_argument('--quarterStart')
    options=parser.parse_args()
    begin=quarterStart() if not options.quarterStart else pd.Timestamp(options.quarterStart,tz='UTC')
    if begin>pd.Timestamp.now(tz='UTC') or begin!=quarterStart(begin.to_pydatetime()):
        raise ValueError('Invalid quarter boundary')
    raw,fallback=loadForQuarter(options.history,begin)
    selected,diagnostics=select(raw,begin)
    policy=dict(schemaVersion=1,status='validated',quarterStart=begin.isoformat(),validUntil=quarterEnd(begin).isoformat(),
                trainedFrom=(begin-pd.Timedelta(days=180)).isoformat(),trainedThrough=begin.isoformat(),
                validatedAt=utc(nowMs()),selected=selected,positionBudget=300,trainingDelayMinutes=5,
                trainingSlippage=.0015,minimumTradesPerHalf=3,maximumDrawdownPct=20,
                source='market-data-cache with public REST gap fill ending before quarter',restFilledCandles=fallback,
                diagnostics=diagnostics)
    atomicWrite(options.output,policy)
    print(policy,flush=True)


if __name__=='__main__':
    main()
