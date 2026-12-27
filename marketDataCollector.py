import argparse
import csv
import io
import json
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd

assets = ['LINK','AVAX','ETH','DOGE','FIL','AAVE','ETC','BTC','SOL','XRP','BNB','ADA','LTC','BCH','DOT','UNI','NEAR','ATOM','TRX','SUI','APT','HBAR','TON','INJ','ARB','OP','PEPE','WIF']
step=300
baseUrl='https://data.binance.vision/data'

def dateTimestamp(date):
    return int(pd.Timestamp(date,tz='UTC').timestamp())

def writeJson(path,value):
    temporary=path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value,indent=2,allow_nan=False))
    temporary.replace(path)

def fetch(directory,market,asset,period,date,missing):
    symbol='1000PEPEUSDT' if market=='futures' and asset=='PEPE' else asset+'USDT'
    kind='spot' if market=='spot' else 'futures/um'
    path=directory/market/'5m'/asset/(date+'.npz')
    key=f'{market}/{asset}/{date}'
    if path.exists(): return key,'cached',None
    if key in missing and missing[key].get('symbol')==symbol and time.time()-missing[key].get('checkedAt',0)<7*86400: return key,'previousMissing',missing[key]
    url=f'{baseUrl}/{kind}/{period}/klines/{symbol}/5m/{symbol}-5m-{date}.zip'
    start=pd.Timestamp(date+('-01' if period=='monthly' else ''),tz='UTC')
    end=start+(pd.offsets.MonthBegin(1) if period=='monthly' else pd.Timedelta(days=1))
    expected=np.arange(int(start.timestamp()),int(end.timestamp()),step,dtype=np.int64)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'MarketDataCache/1.0'}),timeout=20) as response:
                payload=response.read()
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                with archive.open(archive.namelist()[0]) as source:
                    rows=[[int(row[0]),*[float(value) for value in row[1:5]],float(row[7])] for row in csv.reader(io.TextIOWrapper(source)) if row and row[0].isdigit()]
            values=np.asarray(rows,dtype=float)
            if not len(values): raise ValueError('Empty archive')
            timestamps=values[:,0]
            values[:,0]=np.where(timestamps>1e14,timestamps/1000000,timestamps/1000)
            if not np.array_equal(values[:,0],expected) or not np.isfinite(values).all() or (values[:,1:5]<=0).any() or (values[:,5]<0).any(): raise ValueError(f'Incomplete or invalid candles {len(values)}/{len(expected)}')
            if ((values[:,2]<np.max(values[:,[1,3,4]],axis=1))|(values[:,3]>np.min(values[:,[1,2,4]],axis=1))).any(): raise ValueError('Invalid candle bounds')
            path.parent.mkdir(parents=True,exist_ok=True)
            temporary=path.with_suffix('.tmp.npz')
            np.savez_compressed(temporary,rows=values)
            temporary.replace(path)
            return key,'downloaded',dict(rows=len(values),size=path.stat().st_size)
        except urllib.error.HTTPError as error:
            if error.code==404:
                return key,'missing',dict(reason='HTTP 404',symbol=symbol,checkedAt=time.time())
            if attempt==2: return key,'error',dict(reason=str(error),symbol=symbol,checkedAt=time.time())
        except Exception as error:
            if isinstance(error,ValueError) or attempt==2: return key,'error',dict(reason=str(error),symbol=symbol,checkedAt=time.time())
        time.sleep(2**attempt)

def main(directory,markets,start,through,workers):
    directory.mkdir(parents=True,exist_ok=True)
    manifestPath=directory/'manifest.json'
    old=json.loads(manifestPath.read_text()) if manifestPath.exists() else {}
    missing=old.get('unavailable',{})
    last=pd.Timestamp(through,tz='UTC') if through else pd.Timestamp.now(tz='UTC').normalize()-pd.Timedelta(days=1)
    first=pd.Timestamp(start,tz='UTC')
    if first.day!=1 or first>=last: raise ValueError('Invalid date range')
    monthBoundary=last.normalize().replace(day=1)
    months=pd.date_range(first,monthBoundary,freq='MS',inclusive='left').strftime('%Y-%m').tolist()
    days=pd.date_range(monthBoundary,last,freq='D').strftime('%Y-%m-%d').tolist()
    jobs=[(market,asset,'monthly',date) for market in markets for asset in assets for date in months]
    jobs.extend((market,asset,'daily',date) for market in markets for asset in assets for date in days)
    stats={}
    failures={}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures=[executor.submit(fetch,directory,market,asset,period,date,missing) for market,asset,period,date in jobs]
        for index,future in enumerate(as_completed(futures),1):
            key,status,details=future.result()
            stats[status]=stats.get(status,0)+1
            if status in ('missing','previousMissing','error'): failures[key]=details
            if index%50==0 or index==len(jobs): print(json.dumps(dict(progress=index,total=len(jobs),stats=stats)),flush=True)
    for market in markets:
        for asset in assets:
            folder=directory/market/'5m'/asset
            if not folder.exists(): continue
            for path in folder.glob('????-??-??.npz'):
                if (folder/(path.stem[:7]+'.npz')).exists(): path.unlink()
    files=list(directory.rglob('*.npz'))
    manifest=dict(version=1,provider='Binance public historical archives',markets=markets,assets=assets,baseIntervalSeconds=step,symbolOverrides={'futures':{'PEPE':'1000PEPEUSDT'}},columns=['unixSecondsUTC','open','high','low','close','quoteVolume'],start=start,through=str(last.date()),lastRun=datetime.now(timezone.utc).isoformat(),files=len(files),bytes=sum(path.stat().st_size for path in files),stats=stats,unavailable=failures)
    writeJson(manifestPath,manifest)
    print(json.dumps({key:value for key,value in manifest.items() if key!='unavailable'}),flush=True)
    if not files: raise RuntimeError('No market data available')

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',default='cachedMarketData')
    parser.add_argument('--markets',nargs='+',choices=['spot','futures'],default=['spot'])
    parser.add_argument('--start',default='2024-12-01')
    parser.add_argument('--through',default=None)
    parser.add_argument('--workers',type=int,default=16)
    arguments=parser.parse_args()
    main(Path(arguments.directory),arguments.markets,arguments.start,arguments.through,min(24,max(1,arguments.workers)))
