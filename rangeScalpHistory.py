import csv
import io
import time
import zipfile
import urllib.request
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import numpy as np
import pandas as pd

assets = ['LINK','AVAX','ETH','DOGE','FIL','AAVE','ETC','BTC','SOL','XRP','BNB','ADA','LTC','BCH','DOT','UNI','NEAR','ATOM','TRX','SUI','APT','HBAR','TON','INJ','ARB','OP','PEPE','WIF']
months = pd.date_range('2024-12-01','2026-12-01',freq='MS',inclusive='left').strftime('%Y-%m').tolist()
cache = Path('rangeScalpCache')
cache.mkdir(exist_ok=True)

def fetch(asset,month):
    path = cache / f'{asset}-{month}.npz'
    if path.exists(): return asset,month,True
    symbol = asset+'USDT'
    url = f'https://data.binance.vision/data/spot/monthly/klines/{symbol}/15m/{symbol}-15m-{month}.zip'
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'CryptoResearch/1.0'}),timeout=15) as response:
                payload = response.read()
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                with archive.open(archive.namelist()[0]) as source:
                    rows = [[int(row[0]),*[float(value) for value in row[1:5]],float(row[7])] for row in csv.reader(io.TextIOWrapper(source)) if row and row[0].isdigit()]
            values = np.asarray(rows,dtype=float)
            if not len(values): raise ValueError('Empty data')
            timestamps = values[:,0]
            values[:,0] = np.where(timestamps>1e14,timestamps/1000000,timestamps/1000)
            start = pd.Timestamp(month+'-01',tz='UTC')
            end = start+pd.offsets.MonthBegin(1)
            expected = np.arange(int(start.timestamp()),int(end.timestamp()),900)
            if not np.array_equal(values[:,0],expected) or not np.isfinite(values).all() or (values[:,1:5]<=0).any(): raise ValueError(f'Incomplete data {len(values)}/{len(expected)}')
            np.savez_compressed(path,rows=values)
            return asset,month,True
        except Exception as error:
            if attempt==2: return asset,month,str(error)
            time.sleep(attempt+1)

if __name__=='__main__':
    counts = {}
    with ThreadPoolExecutor(max_workers=24) as executor:
        futures = [executor.submit(fetch,asset,month) for asset in assets for month in months]
        for future in as_completed(futures):
            asset,month,status = future.result()
            if status is not True: print('ERROR',asset,month,status,flush=True)
            counts[asset]=counts.get(asset,0)+1
            if counts[asset]==len(months): print('DONE',asset,flush=True)
