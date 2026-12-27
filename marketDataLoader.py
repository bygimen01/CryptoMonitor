import argparse
from pathlib import Path
import numpy as np
import pandas as pd

columns=['time','open','high','low','close','volume']

def loadMarketData(directory,asset,minutes,market='spot',start=None,end=None):
    if minutes<5 or minutes%5: raise ValueError('Timeframe must be a multiple of 5 minutes')
    folder=Path(directory)/market/'5m'/asset
    monthly=sorted(folder.glob('????-??.npz'))
    known={path.stem for path in monthly}
    daily=[path for path in sorted(folder.glob('????-??-??.npz')) if path.stem[:7] not in known]
    paths=sorted(monthly+daily)
    if not paths: raise ValueError(f'No cached market history for {asset}')
    rows=np.concatenate([np.load(path,allow_pickle=False)['rows'] for path in paths])
    frame=pd.DataFrame(rows,columns=columns)
    frame['time']=frame.time.astype('int64')
    frame=frame.sort_values('time').drop_duplicates('time')
    if start: frame=frame[frame.time>=int(pd.Timestamp(start,tz='UTC').timestamp())]
    if end: frame=frame[frame.time<int(pd.Timestamp(end,tz='UTC').timestamp())]
    if frame.empty or not (frame.time.diff().dropna()==300).all(): raise ValueError(f'Missing 5-minute candles for {asset}; no gap filling')
    if start and int(frame.time.iloc[0])!=int(pd.Timestamp(start,tz='UTC').timestamp()): raise ValueError(f'Incomplete start for {asset}')
    if end and int(frame.time.iloc[-1])!=int(pd.Timestamp(end,tz='UTC').timestamp())-300: raise ValueError(f'Incomplete end for {asset}')
    if minutes==5: return frame.reset_index(drop=True)
    frame['bucket']=frame.time//(minutes*60)*(minutes*60)
    grouped=frame.groupby('bucket',sort=True).agg(open=('open','first'),high=('high','max'),low=('low','min'),close=('close','last'),volume=('volume','sum'),count=('time','size')).reset_index(names='time')
    grouped=grouped[grouped['count']==minutes//5].drop(columns='count').reset_index(drop=True)
    if not (grouped.time.diff().dropna()==minutes*60).all(): raise ValueError('Incomplete aggregate history')
    return grouped

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',default='cachedMarketData')
    parser.add_argument('--asset',default='BTC')
    parser.add_argument('--minutes',type=int,default=15)
    arguments=parser.parse_args()
    frame=loadMarketData(arguments.directory,arguments.asset,arguments.minutes)
    print(frame.tail().to_string(index=False))
    print('Candles:',len(frame))
