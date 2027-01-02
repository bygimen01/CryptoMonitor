import concurrent.futures
import pathlib
import time
import urllib.request
import zipfile

import pandas as pd

baseUrl = 'https://data.binance.vision/data'
assets = ('BTC', 'ETH', 'SOL')
months = pd.date_range('2025-01-01', '2026-11-01', freq='MS').strftime('%Y-%m')
categories = {'spot': ('spot/monthly/klines', '1h'), 'perp': ('futures/um/monthly/klines', '1h'), 'mark': ('futures/um/monthly/markPriceKlines', '1h'), 'funding': ('futures/um/monthly/fundingRate', 'fundingRate')}

def download(job):
    asset, month, category = job
    symbol = asset + 'USDT'
    prefix, interval = categories[category]
    if len(month) == 10:
        prefix = prefix.replace('/monthly/', '/daily/')
    segment = '' if category == 'funding' else '/1h'
    path = pathlib.Path('carryData') / asset / category / (month + '.zip')
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    url = f'{baseUrl}/{prefix}/{symbol}{segment}/{symbol}-{interval}-{month}.zip'
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                payload = response.read()
            temporary = path.with_suffix('.tmp')
            temporary.write_bytes(payload)
            with zipfile.ZipFile(temporary) as archive:
                if archive.testzip() is not None:
                    raise ValueError('Invalid ZIP')
            temporary.replace(path)
            return
        except Exception as error:
            if attempt == 2:
                return f'{asset} {month} {category}: {error}'
            time.sleep(attempt + 1)

if __name__ == '__main__':
    jobs = [(asset, month, category) for asset in assets for month in months for category in categories]
    jobs.extend((asset, '2026-06-29', 'mark') for asset in assets)
    failures = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as executor:
        for index, result in enumerate(executor.map(download, jobs), 1):
            if result:
                failures.append(result)
                print(result, flush=True)
            if index % 20 == 0:
                print(f'{index}/{len(jobs)}', flush=True)

    if failures:
        raise RuntimeError(f'{len(failures)} archive downloads failed')
