import concurrent.futures
import datetime
import json
import pathlib
import time
import urllib.parse
import urllib.request

assets = ['BTC','ETH','SOL','BNB','XRP','DOGE']
start = int(datetime.datetime(2024,12,1,tzinfo=datetime.timezone.utc).timestamp()*1000)
end = int(datetime.datetime(2026,12,27,tzinfo=datetime.timezone.utc).timestamp()*1000)
barMs = 14400000
endpoint = 'https://fapi.binance.com'
directory = pathlib.Path(__file__).parent/'carryInput'


def request(path,parameters):
    url=endpoint+path+'?'+urllib.parse.urlencode(parameters)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'CryptoMonitorResearch/1.0'}),timeout=20) as response:
                return json.load(response)
        except Exception:
            if attempt==2:
                raise
            time.sleep(2**attempt)


def readBars(asset,path):
    rows=[]
    for pageStart in range(start,end,barMs*1000):
        pageEnd=min(pageStart+barMs*1000,end)
        batch=request(path,dict(symbol=asset+'USDT',interval='4h',startTime=pageStart,endTime=pageEnd-1,limit=1000))
        if [int(row[0]) for row in batch]!=list(range(pageStart,pageEnd,barMs)):
            raise ValueError(f'Incomplete bars for {asset} on {path}')
        rows.extend([[int(row[0])//1000,*map(float,row[1:5])] for row in batch])
    return rows


def readFunding(asset):
    results=[]
    cursor=start
    while cursor<end:
        batch=request('/fapi/v1/fundingRate',dict(symbol=asset+'USDT',startTime=cursor,endTime=end-1,limit=1000))
        if not batch:
            break
        for row in batch:
            timestamp=int(row['fundingTime'])
            if timestamp<cursor or timestamp>=end or (results and timestamp<=results[-1][0]):
                raise ValueError(f'Invalid funding timestamp for {asset}')
            results.append([timestamp,float(row['fundingRate']),float(row['markPrice'])])
        cursor=results[-1][0]+1
        if len(batch)<1000:
            break
    if not results or results[0][0]-start>12*3600000 or end-results[-1][0]>12*3600000:
        raise ValueError(f'Incomplete funding coverage for {asset}')
    if any(right[0]-left[0]>12*3600000 for left,right in zip(results,results[1:])):
        raise ValueError(f'Funding gap for {asset}')
    return results


def collect(asset):
    directory.mkdir(exist_ok=True,parents=True)
    path=directory/(asset+'.json')
    if path.exists():
        content=json.loads(path.read_text())
        return asset,len(content['futures']),len(content['funding'])
    content={'futures':readBars(asset,'/fapi/v1/klines'),'mark':readBars(asset,'/fapi/v1/markPriceKlines'),'funding':readFunding(asset)}
    temporary=path.with_suffix('.tmp')
    temporary.write_text(json.dumps(content,separators=(',',':'),allow_nan=False))
    temporary.replace(path)
    return asset,len(content['futures']),len(content['funding'])


if __name__=='__main__':
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
        for future in concurrent.futures.as_completed([executor.submit(collect,asset) for asset in assets]):
            print(future.result(),flush=True)
