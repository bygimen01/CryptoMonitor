import concurrent.futures
import pathlib
import time
import urllib.request
import zipfile

import pandas as pd

extraAssets=('BNB','XRP','ADA','DOGE','LINK')
months=pd.date_range('2025-01-01','2026-11-01',freq='MS').strftime('%Y-%m')

def download(job):
    asset,month=job
    path=pathlib.Path('carryData')/asset/'spot'/(month+'.zip')
    if path.exists():
        return None
    path.parent.mkdir(parents=True,exist_ok=True)
    symbol=asset+'USDT'
    url=f'https://data.binance.vision/data/spot/monthly/klines/{symbol}/1h/{symbol}-1h-{month}.zip'
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url,timeout=30) as response:
                payload=response.read()
            temporary=path.with_suffix('.tmp')
            temporary.write_bytes(payload)
            with zipfile.ZipFile(temporary) as archive:
                if archive.testzip() is not None:
                    raise ValueError('Invalid ZIP')
            temporary.replace(path)
            return None
        except Exception as error:
            if attempt==2:
                return f'{asset} {month}: {error}'
            time.sleep(attempt+1)

if __name__=='__main__':
    jobs=[(asset,month) for asset in extraAssets for month in months]
    failures=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as executor:
        for index,result in enumerate(executor.map(download,jobs),1):
            if result:
                failures.append(result)
                print(result,flush=True)
            if index%20==0 or index==len(jobs):
                print(f'{index}/{len(jobs)}',flush=True)
    if failures:
        raise RuntimeError(f'{len(failures)} archive downloads failed')
