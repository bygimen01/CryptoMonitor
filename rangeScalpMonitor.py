import argparse
import json
import math
import os
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd

assets = ['LINK','AVAX','ETH','DOGE','FIL','AAVE','ETC','BTC','SOL','XRP','BNB','ADA','LTC','BCH','DOT','UNI','NEAR','ATOM','TRX','SUI','APT','HBAR','TON','INJ','ARB','OP','PEPE','WIF']
step = 900
initialCapital = 1000.
positionWeight = .30
maxPositions = 3
feeFloor = .002
extraSlippage = .0005
minVolume = 2000000.
maxSpread = .0015
baseUrl = 'https://api.gateio.ws/api/v4/spot/'
defaultParameters = dict(window=24,target=.012,stop=.008,maxBars=8)

def nowText():
    return datetime.now(timezone.utc).isoformat()

def get(path,params=None):
    url = baseUrl+path+('?' + urllib.parse.urlencode(params) if params else '')
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'RangeScalpResearch/1.0'}),timeout=10) as response:
        return json.load(response)

def frameFeatures(frame,window):
    close = frame.close
    lower = frame.low.rolling(window).min().shift()
    upper = frame.high.rolling(window).max().shift()
    width = (upper-lower)/close
    location = (close-lower)/(upper-lower)
    average = close.ewm(span=20,adjust=False,min_periods=20).mean()
    slope = (average/average.shift(8)-1).abs()
    volume = frame.volume.rolling(96,min_periods=96).sum()
    recentLow = frame.low.rolling(3).min()
    touched = recentLow<=lower*(1+.003)
    bounce = (close>frame.open)&(close>close.shift())
    candidate = (location>=0)&(location<=.35)&(slope<=.012)&(width<=.12)&touched&bounce&(volume>=minVolume)
    return pd.DataFrame(dict(lower=lower,upper=upper,width=width,location=location,slope=slope,volume=volume,candidate=candidate,close=close),index=frame.index)

def signalMask(features,parameters):
    return (features.candidate & (features.width>=parameters['target']*1.8) & ((features.upper/features.close-1)>=parameters['target']*1.25)).fillna(False)

def readBook(asset):
    book = get('order_book',dict(currency_pair=asset+'_USDT',limit=30))
    timestamp = float(book.get('current',0))/1000
    if abs(time.time()-timestamp)>20: raise ValueError('Stale order book')
    bids = [(float(price),float(size)) for price,size in book['bids'] if float(price)>0 and float(size)>0]
    asks = [(float(price),float(size)) for price,size in book['asks'] if float(price)>0 and float(size)>0]
    if not bids or not asks or bids[0][0]>asks[0][0]: raise ValueError('Invalid order book')
    return bids,asks

def buyQuote(asks,budget,fee,precision):
    remaining = budget/(1+fee)/(1+extraSlippage)
    quantity = 0.
    for price,size in asks:
        used = min(size,remaining/price)
        quantity += used
        remaining -= used*price
        if remaining<=1e-8: break
    if remaining>1e-6: return None
    factor = 10**precision
    quantity = math.floor(quantity*factor)/factor
    remaining = quantity
    total = 0.
    for price,size in asks:
        used = min(size,remaining)
        total += used*price
        remaining -= used
        if remaining<=1e-10: break
    if not quantity or remaining>1e-8: return None
    cost = total*(1+extraSlippage)
    return dict(quantity=quantity,price=cost/quantity,notional=cost,fee=cost*fee,total=cost*(1+fee))

def sellQuote(bids,quantity,fee):
    remaining = quantity
    total = 0.
    for price,size in bids:
        used = min(size,remaining)
        total += used*price
        remaining -= used
        if remaining<=1e-10: break
    if remaining>max(1e-9,quantity*1e-10) or not quantity: return None
    notional = total*(1-extraSlippage)
    return dict(quantity=quantity,price=notional/quantity,notional=notional,fee=notional*fee,total=notional*(1-fee))

def fetchSignal(asset,parameters):
    boundary = int(time.time())//step*step
    rows = get('candlesticks',dict(currency_pair=asset+'_USDT',interval='15m',limit=145))
    candles = [[int(row[0]),float(row[5]),float(row[3]),float(row[4]),float(row[2]),float(row[1])] for row in rows if int(row[0])<boundary and (len(row)<8 or row[7]=='true' or row[7] is True)]
    frame = pd.DataFrame(candles,columns=['time','open','high','low','close','volume']).drop_duplicates('time').sort_values('time').reset_index(drop=True)
    if len(frame)<100 or int(frame.time.iloc[-1])!=boundary-step or not (frame.time.diff().dropna()==step).all(): raise ValueError('Incomplete closed candles')
    features = frameFeatures(frame,parameters['window'])
    last = features.iloc[-1]
    if not all(math.isfinite(float(last[field])) for field in ('lower','upper','width','location','slope','close','volume')): raise ValueError('Invalid signal features')
    return dict(candle=boundary-step,close=float(last.close),lower=float(last.lower),upper=float(last.upper),width=float(last.width),location=float(last.location),slope=float(last.slope),volume=float(last.volume),signal=bool(signalMask(features,parameters).iloc[-1]),score=float((1-last.location)*min(last.width,.06)/(1+last.slope*100)))

def newState(parameters):
    return dict(version=1,mode='paperSpotPublicQuotesResearchOnly',initialCapital=initialCapital,cash=initialCapital,equity=initialCapital,positions={},closedTrades=0,wins=0,realizedPnl=0.,totalFees=0.,peakEquity=initialCapital,maxDrawdown=0.,scans=0,signals=0,skipped=0,observationGaps=0,lastObservation=None,lastSignalCandles={},lastScanBoundary=0,errors={},assetStats={},parameters=parameters)

class Monitor:
    def __init__(self,directory,parameters):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True,exist_ok=True)
        self.path = self.directory/'rangeScalpState.json'
        self.journal = self.directory/'rangeScalpJournal.jsonl'
        self.journal.touch(exist_ok=True)
        self.parameters = parameters
        self.state = json.loads(self.path.read_text()) if self.path.exists() else newState(parameters)
        if self.state['version']!=1 or self.state['parameters']!=parameters: raise ValueError('Incompatible strategy state; use a new directory')
        self.state['errors']={}
        self.metadata = {}
        self.lastMetadata = 0.
        self.lastSignal = {}
        self.events = []
        self.started = time.monotonic()
        self.currentQuotes = 0
        self.currentScans = 0
        self.currentEntries = 0
        self.currentExits = 0
        self.lastHeartbeat = time.time()
        previous = self.state.get('lastObservation')
        if previous:
            gap = time.time()-datetime.fromisoformat(previous).timestamp()
            if gap>120:
                self.state['observationGaps']+=1
                self.events.append(dict(type='observationGap',seconds=round(gap),previous=previous,noReconstructedFills=True))

    def refreshMetadata(self):
        pairs = get('currency_pairs')
        self.metadata = {item['base']:dict(fee=max(feeFloor,float(item['fee'])/100),precision=int(item['amount_precision']),minBase=float(item['min_base_amount'] or 0),minQuote=float(item['min_quote_amount'] or 0)) for item in pairs if item['quote']=='USDT' and item['base'] in self.parameters and item['trade_status']=='tradable' and not item.get('st_tag') and item.get('type','normal')=='normal'}
        self.lastMetadata=time.monotonic()
        if not self.metadata: raise RuntimeError('No tradable spot pairs')

    def markPosition(self,asset,force=False):
        position = self.state['positions'][asset]
        fee = max(position['feeRate'],self.metadata.get(asset,{}).get('fee',position['feeRate']))
        bids,asks = readBook(asset)
        quote = sellQuote(bids,position['quantity'],fee)
        if quote is None: raise ValueError('Insufficient exit depth')
        self.currentQuotes+=1
        position['lastQuote']=quote['total']
        position['lastExitPrice']=quote['price']
        position['lastQuoteAt']=nowText()
        age = time.time()-position['openedAt']
        reason = None
        if quote['price']<=position['stopPrice']: reason='stop'
        elif quote['price']>=position['targetPrice']: reason='target'
        elif age>=position['maxSeconds']: reason='maxHold'
        if reason:
            self.state['cash']+=quote['total']
            pnl=quote['total']-position['entryTotal']
            self.state['realizedPnl']+=pnl
            self.state['totalFees']+=quote['fee']
            self.state['closedTrades']+=1
            self.state['wins']+=int(pnl>0)
            self.currentExits+=1
            stats=self.state['assetStats'].setdefault(asset,dict(trades=0,wins=0,pnl=0.))
            stats['trades']+=1
            stats['wins']+=int(pnl>0)
            stats['pnl']+=pnl
            self.events.append(dict(type='paperClose',asset=asset,reason=reason,quote=quote,netPnl=pnl,holdSeconds=round(age)))
            del self.state['positions'][asset]
            self.state.setdefault('lastExitCandles',{})[asset]=int(time.time())//step*step-step

    def valuation(self):
        equity=self.state['cash']+sum(position['lastQuote'] for position in self.state['positions'].values())
        self.state['equity']=equity
        self.state['peakEquity']=max(self.state['peakEquity'],equity)
        self.state['maxDrawdown']=max(self.state['maxDrawdown'],1-equity/self.state['peakEquity'])
        self.state['staleValuations']=[asset for asset,position in self.state['positions'].items() if time.time()-datetime.fromisoformat(position['lastQuoteAt']).timestamp()>120]
        return equity

    def openPosition(self,asset,signal):
        metadata=self.metadata[asset]
        parameters=self.parameters[asset]
        bids,asks=readBook(asset)
        self.currentQuotes+=1
        mid=(bids[0][0]+asks[0][0])/2
        if (asks[0][0]-bids[0][0])/mid>maxSpread: return False
        if mid<signal['lower']*(1-.001) or mid>signal['close']*(1+.0025): return False
        budget=min(self.state['cash'],positionWeight*self.valuation())
        if budget<max(20,metadata['minQuote']): return False
        quote=buyQuote(asks,budget,metadata['fee'],metadata['precision'])
        if not quote or quote['quantity']<metadata['minBase'] or quote['notional']<metadata['minQuote'] or quote['total']>self.state['cash']+1e-8: return False
        if quote['price']*(1+parameters['target'])>signal['upper']: return False
        exitQuote=sellQuote(bids,quote['quantity'],metadata['fee'])
        if exitQuote is None: return False
        self.state['cash']-=quote['total']
        self.state['totalFees']+=quote['fee']
        self.state['positions'][asset]=dict(quantity=quote['quantity'],entryPrice=quote['price'],entryTotal=quote['total'],feeRate=metadata['fee'],openedAt=time.time(),signalCandle=signal['candle'],targetPrice=quote['price']*(1+parameters['target']),stopPrice=quote['price']*(1-parameters['stop']),maxSeconds=parameters['maxBars']*step,lastQuote=exitQuote['total'],lastExitPrice=exitQuote['price'],lastQuoteAt=nowText())
        self.currentEntries+=1
        self.events.append(dict(type='paperOpen',asset=asset,quote=quote,signal=signal,parameters=parameters))
        return True

    def scan(self):
        boundary=int(time.time())//step*step
        if self.state['lastScanBoundary']==boundary: return
        scansBefore=self.currentScans
        self.state['lastScanBoundary']=boundary
        tickers=get('tickers')
        liquid={item['currency_pair'].removesuffix('_USDT') for item in tickers if item['currency_pair'].endswith('_USDT') and float(item.get('quote_volume') or 0)>=minVolume}
        selected=[asset for asset in self.metadata if asset in liquid]
        self.state['liquidAssets']=selected
        candidates=[]
        with ThreadPoolExecutor(max_workers=8) as executor:
            futures={executor.submit(fetchSignal,asset,self.parameters[asset]):asset for asset in selected}
            for future in as_completed(futures):
                asset=futures[future]
                try:
                    signal=future.result()
                    self.lastSignal[asset]=signal
                    self.state['scans']+=1
                    self.currentScans+=1
                    self.state['errors'].pop(asset,None)
                    if not signal['signal'] or signal['candle']==self.state['lastSignalCandles'].get(asset): continue
                    self.state['lastSignalCandles'][asset]=signal['candle']
                    self.state['signals']+=1
                    if asset not in self.state['positions'] and self.state.get('lastExitCandles',{}).get(asset)!=signal['candle']: candidates.append((signal['score'],asset,signal))
                except Exception as error:
                    self.state['errors'][asset]=str(error)
        for score,asset,signal in sorted(candidates,reverse=True):
            if time.time()-boundary>120 or len(self.state['positions'])>=maxPositions or self.state.get('staleValuations'):
                self.state['skipped']+=1
                continue
            try:
                if not self.openPosition(asset,signal): self.state['skipped']+=1
            except Exception as error:
                self.state['errors'][asset]=str(error)
                self.state['skipped']+=1
        self.state['lastSignals']=self.lastSignal
        if self.currentScans>scansBefore:
            self.state['lastSuccessfulScan']=nowText()
        else:
            self.state['lastScanBoundary']=0

    def save(self):
        self.valuation()
        self.state['lastObservation']=nowText()
        self.state['currentRun']=dict(seconds=round(time.monotonic()-self.started,1),quotes=self.currentQuotes,scans=self.currentScans,entries=self.currentEntries,exits=self.currentExits)
        temporary=self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.state,indent=2,allow_nan=False))
        os.replace(temporary,self.path)
        if self.events:
            with self.journal.open('a') as target:
                for event in self.events: target.write(json.dumps(dict(observedAt=self.state['lastObservation'],equity=self.state['equity'],**event),allow_nan=False)+'\n')
            self.events.clear()
        print(json.dumps(dict(time=self.state['lastObservation'],equity=round(self.state['equity'],4),positions=list(self.state['positions']),trades=self.state['closedTrades'],signals=self.state['signals'],currentRun=self.state['currentRun'],errors=self.state['errors']),allow_nan=False),flush=True)

    def run(self,minutes,interval):
        deadline=time.monotonic()+minutes*60
        while time.monotonic()<deadline:
            try:
                if not self.metadata or time.monotonic()-self.lastMetadata>1800: self.refreshMetadata()
                for asset in list(self.state['positions']):
                    try:
                        self.markPosition(asset)
                        self.state['errors'].pop(asset,None)
                    except Exception as error: self.state['errors'][asset]=str(error)
                self.valuation()
                self.scan()
                self.state['errors'].pop('main',None)
            except Exception as error:
                self.state['errors']['main']=str(error)
                self.state['lastScanBoundary']=0
            self.save()
            remaining=deadline-time.monotonic()
            if remaining>0: time.sleep(min(interval,remaining))
        if not self.currentScans and not self.currentQuotes: raise RuntimeError('No live observations in this run')


def selfTest():
    buy=buyQuote([(10.,100.)],300.,.002,4)
    assert buy and buy['total']<=300 and buy['price']>10
    sell=sellQuote([(10.15,100.)],buy['quantity'],.002)
    assert sell and sell['total']>buy['total']
    assert sellQuote([(10.,1.)],2.,.002) is None
    assert buyQuote([(10.,1.)],300.,.002,4) is None
    print('Public quote, trade fees, slippage and finite depth checks passed',flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--minutes',type=float,default=325)
    parser.add_argument('--interval',type=float,default=60)
    parser.add_argument('--directory',default='rangeScalpData')
    parser.add_argument('--config',default='rangeScalpParameters.json')
    parser.add_argument('--selfTest',action='store_true')
    options=parser.parse_args()
    selfTest()
    if not options.selfTest:
        path=Path(options.config)
        parameters=json.loads(path.read_text())['parameters'] if path.exists() else {asset:defaultParameters for asset in assets}
        Monitor(options.directory,parameters).run(options.minutes,options.interval)
