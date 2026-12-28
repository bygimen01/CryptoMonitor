import concurrent.futures
import datetime
import json
import pathlib
import time
import urllib.parse
import urllib.request

assets = 'AAVE ADA APT ARB ATOM AVAX BCH BNB BTC DOGE DOT ETC ETH FIL HBAR INJ LINK LTC NEAR OP PEPE SOL SUI TRX UNI WIF XRP'.split()
start = int(datetime.datetime(2024, 9, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)
end = int(datetime.datetime(2026, 12, 27, tzinfo=datetime.timezone.utc).timestamp() * 1000)
directory = pathlib.Path(__file__).parent / 'dailyInput'
directory.mkdir(exist_ok=True)

def download(asset):
    path = directory / (asset + '.json')
    if path.exists():
        return asset, len(json.loads(path.read_text()))
    query = urllib.parse.urlencode(dict(symbol=asset+'USDT', interval='1d', startTime=start, endTime=end-1, limit=1000))
    errors = []
    for endpoint in ['https://data-api.binance.vision', 'https://api.binance.com']:
        for attempt in range(2):
            try:
                with urllib.request.urlopen(endpoint+'/api/v3/klines?'+query, timeout=15) as response:
                    rows = json.load(response)
                if [int(row[0]) for row in rows] != list(range(start,end,86400000)):
                    raise ValueError('Missing or duplicated daily candles')
                values = [[int(row[0])//1000, *map(float,[row[1],row[2],row[3],row[4],row[7]])] for row in rows]
                path.write_text(json.dumps(values,separators=(',',':')))
                return asset,len(values)
            except Exception as error:
                errors.append(str(error))
                time.sleep(1)
    return asset,errors

if __name__ == '__main__':
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        for future in concurrent.futures.as_completed([executor.submit(download,asset) for asset in assets]):
            print(future.result(),flush=True)
