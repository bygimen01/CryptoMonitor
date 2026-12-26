import argparse
import asyncio
import gzip
import json
import math
import os
import statistics
import time
import urllib.parse
import urllib.request
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path

import websockets

assets = ('BTC','ETH')
leverages = (10,50,75,100,150,200)
capital = 1000.
marginWeight = .05
executionDelay = .25
extraSlip = .0001
maxHold = 30.
maxNotional = 40000.
interval = .25
api = 'https://api.gateio.ws/api/v4/futures/usdt'


def utcNow():
    return datetime.now(timezone.utc).isoformat()


def requestJson(path,params=None):
    url = api+path+('?' + urllib.parse.urlencode(params) if params else '')
    request = urllib.request.Request(url,headers={'User-Agent':'PublicQuoteResearch/1.0'})
    with urllib.request.urlopen(request,timeout=10) as response:
        return json.load(response)


def assetFrom(symbol):
    return str(symbol).replace('_','').replace('USDT','')


def atomicJson(path,data):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data,indent=2,allow_nan=False)+'\n')
    os.replace(temporary,path)


def levelsFrom(values):
    result = {}
    for value in values:
        price,size = (value['p'],value['s']) if isinstance(value,dict) else value[:2]
        price,size = float(price),float(size)
        if math.isfinite(price) and math.isfinite(size) and price>0 and size>=0:
            result[price] = size
    return result


def sortedLevels(values,reverse=False,limit=100):
    return sorted(((price,size) for price,size in values.items() if size>0),reverse=reverse)[:limit]


def bookView(bids,asks,stamp,received):
    if not bids or not asks or bids[0][0]>=asks[0][0]:
        return None
    return dict(bids=bids,asks=asks,stamp=int(stamp),received=received,mid=(bids[0][0]+asks[0][0])/2)


class GateBook:
    def __init__(self):
        self.bids = {}
        self.asks = {}
        self.sequence = None
        self.pending = deque(maxlen=4000)
        self.book = None
        self.snapshotTask = None

    def invalidate(self):
        self.sequence = None
        self.book = None
        self.pending.clear()

    def apply(self,message,received):
        first,last = int(message['U']),int(message['u'])
        if self.sequence is None:
            self.pending.append((message,received))
            return False
        if last<=self.sequence:
            return True
        if first>self.sequence+1:
            self.invalidate()
            self.pending.append((message,received))
            return False
        for target,side in ((self.bids,message.get('b',[])),(self.asks,message.get('a',[]))):
            for price,size in levelsFrom(side).items():
                if size:
                    target[price] = size
                else:
                    target.pop(price,None)
        self.sequence = last
        bids,asks = sortedLevels(self.bids,True),sortedLevels(self.asks)
        self.bids,self.asks = dict(bids),dict(asks)
        self.book = bookView(bids,asks,message['t'],received)
        return True

    def setup(self,snapshot):
        self.bids = levelsFrom(snapshot['bids'])
        self.asks = levelsFrom(snapshot['asks'])
        self.sequence = int(snapshot['id'])
        self.book = None
        pending = list(self.pending)
        self.pending.clear()
        for message,received in pending:
            if not self.apply(message,received):
                return False
        return True


def newPortfolio(leverage):
    return dict(leverage=leverage,cash=capital,equity=capital,position=None,closedTrades=0,wins=0,liquidations=0,uncertainClosures=0,fees=0.,realizedPnl=0.,maxDrawdown=0.,peakEquity=capital,entrySignals=0,skippedEntries=0)


def newMarkouts():
    return {str(horizon):dict(count=0,positive=0,sumNetBps=0.,missing=0) for horizon in (1,3,10,30)}


def newDiagnostics():
    return dict(validFrames=0,rawSignals=0,flowConfirmed=0,costEligible=0,maxLeadGapBps=0.,maxCostEligibleGapBps=0.,markouts=newMarkouts(),confirmedMarkouts=newMarkouts(),eligibleMarkouts=newMarkouts())


def loadState(path):
    if path.exists():
        state = json.loads(path.read_text())
        if state['version']!=1 or set(state['portfolios'])!=set(map(str,leverages)):
            raise ValueError('Incompatible monitor state')
        return state
    return dict(version=1,mode='publicQuotesPaperOnly',initialCapital=capital,marginFraction=marginWeight,delayMs=round(executionDelay*1000),extraSlippageBps=extraSlip*10000,lastObservation=None,portfolios={str(leverage):newPortfolio(leverage) for leverage in leverages},diagnostics={asset:newDiagnostics() for asset in assets},runs=0)


def tierFor(metadata,notional):
    return next((tier for tier in metadata['tiers'] if notional<=tier['limit']),None)


def quoteFor(book,side,contracts,multiplier,slip=extraSlip):
    remaining = contracts
    total = 0.
    for price,size in book['asks' if side>0 else 'bids']:
        available = min(remaining,size)
        total += available*multiplier*price
        remaining -= available
        if remaining<=1e-8:
            quantity = contracts*multiplier
            return total/quantity*(1+side*slip)
    return None


def sizeFor(book,side,notional,metadata):
    remaining = notional
    amount = 0.
    multiplier = metadata['multiplier']
    for price,size in book['asks' if side>0 else 'bids']:
        take = min(size,remaining/(multiplier*price*(1+side*extraSlip)))
        amount += take
        remaining -= take*multiplier*price*(1+side*extraSlip)
        if remaining<=1e-6:
            break
    if remaining>1e-5:
        return 0
    amount = min(math.floor(amount),metadata['maxContracts'])
    return amount if amount>=max(1,metadata['minContracts']) else 0


def flowImbalance(records,now,window=2.):
    while records and records[0][0]<now-window:
        records.popleft()
    total = sum(abs(record[1]) for record in records)
    return (sum(record[1] for record in records)/total if total>0 else 0.),total,len(records)


def bookImbalance(book):
    bid = sum(price*size for price,size in book['bids'][:5])
    ask = sum(price*size for price,size in book['asks'][:5])
    return (bid-ask)/(bid+ask) if bid+ask else 0.


def costFor(book,side,contracts,metadata):
    entry = quoteFor(book,side,contracts,metadata['multiplier'])
    exitPrice = quoteFor(book,-side,contracts,metadata['multiplier'])
    if entry is None or exitPrice is None:
        return None
    return (directionalLoss(side,entry,exitPrice)+metadata['fee']*(1+exitPrice/entry))*10000


def directionalLoss(side,entry,exitPrice):
    return -side*(exitPrice-entry)/entry


def liquidationHit(position,mark,metadata):
    quantity = position['contracts']*metadata['multiplier']
    notional = quantity*mark
    tier = tierFor(metadata,notional)
    if tier is None:
        return True
    equity = position['margin']+position['side']*quantity*(mark-position['entry'])
    requirement = max(0.,notional*tier['maintenance']-tier['deduction'])+notional*position['fee']
    return equity<=requirement


class Monitor:
    def __init__(self,directory):
        self.directory = directory
        directory.mkdir(parents=True,exist_ok=True)
        self.statePath = directory/'orderFlowState.json'
        self.state = loadState(self.statePath)
        self.state['runs'] += 1
        self.initialValid = {asset:stats['validFrames'] for asset,stats in self.state['diagnostics'].items()}
        self.depth = {asset:GateBook() for asset in assets}
        self.bbo = {}
        self.marks = {}
        self.references = defaultdict(dict)
        self.flows = defaultdict(lambda:deque(maxlen=20000))
        self.metadata = {}
        self.health = defaultdict(int)
        self.errors = {}
        self.history = {asset:deque(maxlen=300) for asset in assets}
        self.lastSignal = defaultdict(lambda:-1e9)
        self.lastDiagnostic = defaultdict(lambda:-1e9)
        self.lastMid = {}
        self.pending = {}
        self.exits = {}
        self.diagnosticPending = []
        self.events = []
        self.lastSample = defaultdict(lambda:-1e9)
        self.raw = gzip.open(directory/'orderFlowSamples.jsonl.gz','at',encoding='utf-8',compresslevel=3)
        self.journal = directory/'orderFlowTrades.jsonl'
        self.journal.touch(exist_ok=True)
        for stats in self.state['diagnostics'].values():
            stats.setdefault('confirmedMarkouts',newMarkouts())
            stats.setdefault('eligibleMarkouts',newMarkouts())
        self.stop = False
        self.started = time.monotonic()
        self.lastValid = None
        for portfolio in self.state['portfolios'].values():
            if portfolio['position']:
                self.uncertain(portfolio,'restartWithUnresolvedPosition')

    async def refreshMetadata(self):
        for asset in assets:
            symbol = asset+'_USDT'
            contract,tiers = await asyncio.gather(asyncio.to_thread(requestJson,'/contracts/'+symbol),asyncio.to_thread(requestJson,'/risk_limit_tiers',{'contract':symbol}))
            parsed = sorted([dict(limit=float(item['risk_limit']),leverage=float(item['leverage_max']),maintenance=float(item['maintenance_rate']),deduction=float(item.get('deduction') or 0)) for item in tiers],key=lambda item:item['limit'])
            feeRate = float(contract['taker_fee_rate'])
            multiplier = float(contract['quanto_multiplier'])
            if not parsed or not 0<=feeRate<.01 or multiplier<=0:
                raise ValueError(f'Invalid contract metadata {asset}')
            self.metadata[asset] = dict(multiplier=multiplier,fee=feeRate,tiers=parsed,minContracts=int(float(contract['order_size_min'])),maxContracts=int(float(contract['order_size_max'])),fundingNext=int(contract['funding_next_apply']))

    async def metadataLoop(self):
        while not self.stop:
            try:
                await self.refreshMetadata()
            except Exception as error:
                self.errors['metadata'] = str(error)[:250]
            await asyncio.sleep(120)

    def trade(self,venue,asset,side,price,amount,stamp,received):
        if asset not in assets or not self.freshTimestamp(stamp,2000) or not math.isfinite(price*amount) or price<=0 or amount<=0:
            return
        self.flows[(venue,asset)].append((received,side*price*amount))
        self.health[venue+'Trades'] += 1

    def freshTimestamp(self,stamp,age=1500):
        elapsed = time.time()*1000-int(stamp)
        return -1000<=elapsed<=age

    async def gateSnapshot(self,asset,generation):
        book = self.depth[asset]
        try:
            snapshot = await asyncio.to_thread(requestJson,'/order_book',{'contract':asset+'_USDT','limit':100,'with_id':'true'})
            if self.depth[asset] is book and generation==id(book):
                if not book.setup(snapshot):
                    self.health['gateResync'] += 1
        except Exception as error:
            self.errors['gateSnapshot'] = str(error)[:250]
            book.invalidate()
            await asyncio.sleep(1)

    async def gate(self):
        while not self.stop:
            try:
                self.depth = {asset:GateBook() for asset in assets}
                self.bbo.clear()
                self.marks.clear()
                for asset in assets:
                    self.flows[('gate',asset)].clear()
                async with websockets.connect('wss://fx-ws.gateio.ws/v4/ws/usdt',open_timeout=10,ping_interval=15,close_timeout=2,max_size=4000000) as socket:
                    for channel in ('futures.book_ticker','futures.trades','futures.tickers'):
                        await socket.send(json.dumps(dict(time=int(time.time()),channel=channel,event='subscribe',payload=[asset+'_USDT' for asset in assets])))
                    for asset in assets:
                        await socket.send(json.dumps(dict(time=int(time.time()),channel='futures.order_book_update',event='subscribe',payload=[asset+'_USDT','100ms','100'])))
                    async for raw in socket:
                        message = json.loads(raw)
                        received = time.monotonic()
                        if message.get('error'):
                            raise RuntimeError(str(message['error']))
                        channel,result = message.get('channel'),message.get('result')
                        if message.get('event')!='update' or not result:
                            continue
                        if channel=='futures.order_book_update':
                            asset = assetFrom(result['s'])
                            if asset not in assets:
                                continue
                            book = self.depth[asset]
                            if not book.apply(result,received) and (book.snapshotTask is None or book.snapshotTask.done()):
                                book.snapshotTask = asyncio.create_task(self.gateSnapshot(asset,id(book)))
                            self.health['gateDepth'] += 1
                        elif channel=='futures.book_ticker':
                            asset = assetFrom(result['s'])
                            self.bbo[asset] = dict(bid=float(result['b']),ask=float(result['a']),bidSize=float(result['B']),askSize=float(result['A']),stamp=int(result['t']),received=received)
                            self.health['gateBbo'] += 1
                        elif channel=='futures.tickers':
                            for item in result:
                                asset = assetFrom(item['contract'])
                                if asset in assets and item.get('mark_price'):
                                    self.marks[asset] = dict(price=float(item['mark_price']),stamp=int(message.get('time_ms',message['time']*1000)),received=received)
                                    self.health['gateMarks'] += 1
                        elif channel=='futures.trades':
                            for item in result:
                                asset = assetFrom(item['contract'])
                                if asset not in self.metadata or item.get('is_internal'):
                                    continue
                                size = float(item['size'])
                                self.trade('gate',asset,1 if size>0 else -1,float(item['price']),abs(size)*self.metadata[asset]['multiplier'],item.get('create_time_ms',item['create_time']*1000),received)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.errors['gate'] = str(error)[:250]
                self.health['gateReconnect'] += 1
                await asyncio.sleep(2)

    async def binance(self,mode):
        key = 'binance'+mode
        streams = '/'.join(asset.lower()+'usdt'+('@depth5@100ms' if mode=='Book' else '@aggTrade') for asset in assets)
        endpoint = 'public' if mode=='Book' else 'market'
        while not self.stop:
            try:
                if mode=='Book':
                    self.references['binance'].clear()
                else:
                    for asset in assets:
                        self.flows[('binance',asset)].clear()
                async with websockets.connect(f'wss://fstream.binance.com/{endpoint}/stream?streams={streams}',open_timeout=10,ping_interval=15,close_timeout=2) as socket:
                    async for raw in socket:
                        received = time.monotonic()
                        data = json.loads(raw).get('data',{})
                        if 's' not in data:
                            continue
                        asset = assetFrom(data['s'])
                        if asset not in assets:
                            continue
                        if mode=='Book':
                            book = bookView(sortedLevels(levelsFrom(data['b']),True),sortedLevels(levelsFrom(data['a'])),data.get('T',data['E']),received)
                            if book:
                                self.references['binance'][asset] = book
                                self.health['binanceBook'] += 1
                        else:
                            self.trade('binance',asset,-1 if data['m'] else 1,float(data['p']),float(data['q']),data['T'],received)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.errors[key] = str(error)[:250]
                self.health[key+'Reconnect'] += 1
                await asyncio.sleep(3)

    async def bybit(self):
        while not self.stop:
            try:
                self.references['bybit'].clear()
                for asset in assets:
                    self.flows[('bybit',asset)].clear()
                async with websockets.connect('wss://stream.bybit.com/v5/public/linear',open_timeout=10,ping_interval=15,close_timeout=2) as socket:
                    await socket.send(json.dumps(dict(op='subscribe',args=[topic+'.'+asset+'USDT' for asset in assets for topic in ('orderbook.1','publicTrade')])))
                    while not self.stop:
                        try:
                            raw = await asyncio.wait_for(socket.recv(),15)
                        except TimeoutError:
                            await socket.send(json.dumps(dict(op='ping')))
                            continue
                        received = time.monotonic()
                        message = json.loads(raw)
                        topic,data = message.get('topic',''),message.get('data')
                        if topic.startswith('orderbook.') and data:
                            asset = assetFrom(data['s'])
                            book = bookView(sortedLevels(levelsFrom(data['b']),True),sortedLevels(levelsFrom(data['a'])),message.get('cts',message['ts']),received)
                            if book:
                                self.references['bybit'][asset] = book
                                self.health['bybitBook'] += 1
                        elif topic.startswith('publicTrade.') and data:
                            for item in data:
                                self.trade('bybit',assetFrom(item['s']),1 if item['S']=='Buy' else -1,float(item['p']),float(item['v']),item['T'],received)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.errors['bybit'] = str(error)[:250]
                self.health['bybitReconnect'] += 1
                if '403' in str(error) or '451' in str(error):
                    self.errors['bybit'] = 'Public connection denied: '+str(error)[:180]
                    return
                await asyncio.sleep(5)

    def gateView(self,asset,now):
        book = self.depth[asset].book
        bbo = self.bbo.get(asset)
        if not book or not bbo or now-book['received']>1.0 or now-bbo['received']>1.0 or not self.freshTimestamp(book['stamp']) or not self.freshTimestamp(bbo['stamp']):
            self.health[asset+'StaleGateDepth'] += 1
            return None
        if book['bids'][0][0]!=bbo['bid'] or book['asks'][0][0]!=bbo['ask']:
            self.health[asset+'GateBboMismatch'] += 1
            return None
        self.health[asset+'SynchronizedDepth'] += 1
        bid = min(book['bids'][0][1],bbo['bidSize'])
        ask = min(book['asks'][0][1],bbo['askSize'])
        if bid<=0 or ask<=0:
            return None
        return dict(book,bids=[(bbo['bid'],bid)]+book['bids'][1:],asks=[(bbo['ask'],ask)]+book['asks'][1:])

    def markView(self,asset,now):
        mark = self.marks.get(asset)
        if mark and now-mark['received']<=3 and self.freshTimestamp(mark['stamp'],3500) and mark['price']>0:
            return mark['price']
        return None

    def features(self,asset,gate,now):
        references = {venue:books[asset] for venue,books in self.references.items() if asset in books and now-books[asset]['received']<=1.0 and self.freshTimestamp(books[asset]['stamp'])}
        if 'binance' not in references:
            self.health[asset+'StaleReference'] += 1
            return None
        mids = {venue:book['mid'] for venue,book in references.items()}
        history = self.history[asset]
        history.append((now,gate['mid'],mids))
        while history and history[0][0]<now-60:
            history.popleft()
        baseline = [row for row in history if now-40<=row[0]<=now-5 and 'binance' in row[2]]
        recent = next((row for row in reversed(history) if row[0]<=now-3),None)
        if not recent or now-recent[0]>4 or len(baseline)<25:
            return None
        leadReturns = {}
        residuals = {}
        flows = {}
        gateReturn = math.log(gate['mid']/recent[1])*10000
        for venue,mid in mids.items():
            if venue not in recent[2]:
                continue
            bases = [math.log(row[2][venue]/row[1]) for row in baseline if venue in row[2]]
            if len(bases)<25:
                continue
            leadReturns[venue] = math.log(mid/recent[2][venue])*10000
            residuals[venue] = (math.log(mid/gate['mid'])-statistics.median(bases))*10000
            flows[venue] = flowImbalance(self.flows[(venue,asset)],now)
        if 'binance' not in leadReturns:
            return None
        lead = statistics.median(leadReturns.values())
        residual = statistics.median(residuals.values())
        relative = lead-gateReturn
        side = 1 if relative>0 else -1
        agree = all(side*value>0 for value in leadReturns.values())
        gap = max(0.,min(side*relative,side*residual)) if agree and side*lead>0 else 0.
        gateFlow,gateVolume,gateTrades = flowImbalance(self.flows[('gate',asset)],now)
        leadFlow,leadVolume,leadTrades = flows['binance']
        bookFlow = bookImbalance(gate)
        confirmed = side*leadFlow>=.25 and leadVolume>=5000 and leadTrades>=3 and ((side*gateFlow>=.10 and gateVolume>=1000 and gateTrades>=3) or side*bookFlow>=.20)
        return dict(side=side,gapBps=gap,leadBps=lead,gateBps=gateReturn,basisResidualBps=residual,leadFlow=leadFlow,gateFlow=gateFlow,bookImbalance=bookFlow,flowConfirmed=confirmed,references=sorted(leadReturns))

    def event(self,portfolio,kind,**data):
        record = dict(time=utcNow(),leverage=portfolio['leverage'],type=kind,**data)
        self.events.append(record)
        with self.journal.open('a') as output:
            output.write(json.dumps(record,allow_nan=False)+'\n')

    def uncertain(self,portfolio,reason):
        position = portfolio['position']
        if not position:
            return
        portfolio['cash'] -= position['margin']
        net = -position['margin']-position['entryFee']
        portfolio['realizedPnl'] += net
        portfolio['closedTrades'] += 1
        portfolio['uncertainClosures'] += 1
        self.event(portfolio,'uncertainMarginLoss',asset=position['asset'],reason=reason,net=net)
        portfolio['position'] = None

    def close(self,portfolio,reason,price=None):
        position = portfolio['position']
        if not position:
            return
        if reason=='liquidation':
            pnl = -position['margin']
            fee = 0.
            portfolio['liquidations'] += 1
        else:
            pnl = position['side']*position['quantity']*(price-position['entry'])
            fee = position['quantity']*price*position['fee']
        portfolio['cash'] += pnl-fee
        net = pnl-fee-position['entryFee']
        portfolio['realizedPnl'] += net
        portfolio['fees'] += fee
        portfolio['closedTrades'] += 1
        portfolio['wins'] += int(net>0)
        self.event(portfolio,'paperClose',asset=position['asset'],reason=reason,entry=position['entry'],exit=price,net=net,fee=fee,margin=position['margin'])
        portfolio['position'] = None

    def entry(self,portfolio,asset,book,mark,features,now):
        if not features or not features['flowConfirmed'] or features['gapBps']<8 or mark is None:
            return False
        metadata = self.metadata[asset]
        if metadata['fundingNext']-time.time()<120:
            return False
        leverage = portfolio['leverage']
        limit = max((tier['limit'] for tier in metadata['tiers'] if tier['leverage']>=leverage),default=0.)
        notional = min(portfolio['cash']*marginWeight*leverage,maxNotional,limit)
        if notional<10:
            return False
        side = features['side']
        contracts = sizeFor(book,side,notional,metadata)
        if not contracts:
            return False
        entry = quoteFor(book,side,contracts,metadata['multiplier'])
        quantity = contracts*metadata['multiplier']
        exact = quantity*entry if entry is not None else 0.
        tier = tierFor(metadata,exact)
        cost = costFor(book,side,contracts,metadata)
        if entry is None or tier is None or tier['leverage']<leverage or cost is None or features['gapBps']<=cost+2:
            return False
        allocated = exact/leverage
        entryFee = exact*metadata['fee']
        if allocated+entryFee>portfolio['cash']:
            return False
        buffer = 1/leverage-tier['maintenance']-metadata['fee']
        if buffer<=0:
            return False
        position = dict(asset=asset,side=side,entry=entry,quantity=quantity,contracts=contracts,margin=allocated,entryFee=entryFee,fee=metadata['fee'],enteredAt=time.time(),stopDistance=min(.002,buffer*.5),targetDistance=max((cost+2)/10000,features['gapBps']*.65/10000),signal=features)
        if liquidationHit(position,mark,metadata):
            return False
        portfolio['cash'] -= entryFee
        portfolio['fees'] += entryFee
        portfolio['position'] = position
        self.event(portfolio,'paperOpen',asset=asset,side=side,entry=entry,contracts=contracts,notional=exact,margin=allocated,fee=entryFee,estimatedRoundTripBps=cost,signal=features)
        return True

    def review(self,portfolio,views,now,ending):
        label = str(portfolio['leverage'])
        position = portfolio['position']
        if not position:
            self.exits.pop(label,None)
            return
        asset = position['asset']
        book,mark,features = views.get(asset,(None,None,None))
        metadata = self.metadata[asset]
        age = time.time()-position['enteredAt']
        if mark is not None and liquidationHit(position,mark,metadata):
            self.close(portfolio,'liquidation')
            self.exits.pop(label,None)
            return
        if book is None or mark is None:
            if label not in self.exits:
                self.exits[label] = (now+executionDelay,'feedStale',now)
            if ending or now-self.exits[label][2]>3:
                self.uncertain(portfolio,'missingExecutableDepthOrMark')
                self.exits.pop(label,None)
            return
        exitPrice = quoteFor(book,-position['side'],position['contracts'],metadata['multiplier'])
        if exitPrice is None:
            if label not in self.exits:
                self.exits[label] = (now+executionDelay,'insufficientDepth',now)
            if ending or now-self.exits[label][2]>3:
                self.uncertain(portfolio,'insufficientExitDepth')
                self.exits.pop(label,None)
            return
        movement = position['side']*(exitPrice-position['entry'])/position['entry']
        if label not in self.exits:
            reason = None
            if movement<=-position['stopDistance']:
                reason = 'stop'
            elif movement>=position['targetDistance']:
                reason = 'target'
            elif age>=maxHold or ending:
                reason = 'timeout' if not ending else 'sessionEnd'
            elif metadata['fundingNext']-time.time()<60:
                reason = 'fundingBoundary'
            if reason:
                self.exits[label]=(now+executionDelay,reason,now)
        pending = self.exits.get(label)
        if pending and now>=pending[0]:
            self.close(portfolio,pending[1],exitPrice)
            self.exits.pop(label,None)
        else:
            portfolio['equity'] = portfolio['cash']+position['side']*position['quantity']*(exitPrice-position['entry'])-position['quantity']*exitPrice*position['fee']

    def diagnostics(self,asset,book,features,now):
        summary = self.state['diagnostics'][asset]
        summary['validFrames'] += 1
        summary['maxLeadGapBps'] = max(summary['maxLeadGapBps'],features['gapBps'])
        if features['gapBps']>=3 and now-self.lastDiagnostic[asset]>=3:
            self.lastDiagnostic[asset] = now
            summary['rawSignals'] += 1
            if features['flowConfirmed']:
                summary['flowConfirmed'] += 1
            metadata = self.metadata[asset]
            contracts = sizeFor(book,features['side'],1000.,metadata)
            cost = costFor(book,features['side'],contracts,metadata) if contracts else None
            eligible = cost is not None and features['gapBps']>cost+2 and features['flowConfirmed']
            if eligible:
                summary['costEligible'] += 1
                summary['maxCostEligibleGapBps'] = max(summary['maxCostEligibleGapBps'],features['gapBps'])
            if contracts:
                self.diagnosticPending.append(dict(asset=asset,side=features['side'],decision=now,entryAt=now+executionDelay,contracts=contracts,entry=None,horizons=[1,3,10,30],fee=metadata['fee'],confirmed=features['flowConfirmed'],eligible=eligible))
        if now-self.lastSample[asset]>=1:
            self.lastSample[asset] = now
            self.raw.write(json.dumps(dict(time=time.time(),asset=asset,gateMid=book['mid'],bid=book['bids'][0],ask=book['asks'][0],**features),allow_nan=False)+'\n')

    def updateDiagnostics(self,views,now):
        retained = []
        for pending in self.diagnosticPending:
            asset = pending['asset']
            book,mark,features = views.get(asset,(None,None,None))
            metadata = self.metadata[asset]
            stats = self.state['diagnostics'][asset]
            summaries = [stats['markouts']]
            if pending['confirmed']:
                summaries.append(stats['confirmedMarkouts'])
            if pending['eligible']:
                summaries.append(stats['eligibleMarkouts'])
            if pending['entry'] is None and now>=pending['entryAt']:
                if book is not None and now-pending['entryAt']<=1:
                    pending['entry'] = quoteFor(book,pending['side'],pending['contracts'],metadata['multiplier'])
                    if pending['entry'] is not None:
                        pending['filledAt'] = now
                if pending['entry'] is None and now-pending['entryAt']>1:
                    for horizon in pending['horizons']:
                        for summary in summaries:
                            summary[str(horizon)]['missing'] += 1
                    continue
            if pending['entry'] is not None:
                for horizon in list(pending['horizons']):
                    due = pending['filledAt']+horizon+executionDelay
                    if now<due:
                        continue
                    exitPrice = quoteFor(book,-pending['side'],pending['contracts'],metadata['multiplier']) if book is not None else None
                    if exitPrice is not None or now-due>1:
                        for summary in summaries:
                            item = summary[str(horizon)]
                            if exitPrice is None:
                                item['missing'] += 1
                            else:
                                net = (pending['side']*(exitPrice-pending['entry'])/pending['entry']-pending['fee']*(1+exitPrice/pending['entry']))*10000
                                item['count'] += 1
                                item['positive'] += int(net>0)
                                item['sumNetBps'] += net
                        pending['horizons'].remove(horizon)
            if pending['horizons']:
                retained.append(pending)
        self.diagnosticPending = retained

    def step(self,ending=False):
        now = time.monotonic()
        views = {}
        for asset in assets:
            book = self.gateView(asset,now)
            mark = self.markView(asset,now)
            features = self.features(asset,book,now) if book is not None else None
            views[asset]=(book,mark,features)
            if book is not None and mark is not None and features is not None:
                self.lastValid = now
                self.diagnostics(asset,book,features,now)
        self.updateDiagnostics(views,now)
        candidates = sorted(((features['gapBps'],asset,features) for asset,(book,mark,features) in views.items() if book and mark and features and features['flowConfirmed'] and features['gapBps']>=8),reverse=True)
        for label,portfolio in self.state['portfolios'].items():
            self.review(portfolio,views,now,ending)
            if portfolio['position'] is None:
                portfolio['equity'] = portfolio['cash']
                if not ending:
                    pending = self.pending.get(label)
                    if pending and now>=pending['due']:
                        asset = pending['asset']
                        book,mark,features = views[asset]
                        success = False
                        if now-pending['due']<=1 and book and features and features['side']==pending['side']:
                            success = self.entry(portfolio,asset,book,mark,features,now)
                        if not success:
                            portfolio['skippedEntries'] += 1
                        self.pending.pop(label,None)
                        self.lastSignal[label] = now
                    elif not pending and candidates and now-self.lastSignal[label]>=3:
                        gap,asset,features = candidates[0]
                        book,mark,_ = views[asset]
                        metadata = self.metadata[asset]
                        budget = min(portfolio['cash']*marginWeight*portfolio['leverage'],maxNotional)
                        contracts = sizeFor(book,features['side'],budget,metadata)
                        cost = costFor(book,features['side'],contracts,metadata) if contracts else None
                        if cost is not None and gap>cost+2:
                            self.pending[label]=dict(asset=asset,due=now+executionDelay,side=features['side'])
                            portfolio['entrySignals'] += 1
            portfolio['peakEquity'] = max(portfolio['peakEquity'],portfolio['equity'])
            portfolio['maxDrawdown'] = max(portfolio['maxDrawdown'],1-portfolio['equity']/portfolio['peakEquity'])

    def persist(self):
        self.state['lastObservation'] = utcNow()
        self.state['runSeconds'] = round(time.monotonic()-self.started,1)
        self.state['currentRunFeedMessages'] = dict(self.health)
        self.state['currentRunValidFrames'] = {asset:stats['validFrames']-self.initialValid[asset] for asset,stats in self.state['diagnostics'].items()}
        self.state['lastValidAgeSeconds'] = round(time.monotonic()-self.lastValid,2) if self.lastValid is not None else None
        self.state['currentRunErrors'] = dict(self.errors)
        self.state['contractMetadata'] = {asset:dict(takerFee=metadata['fee'],contractSize=metadata['multiplier'],maximumLeverage=max(tier['leverage'] for tier in metadata['tiers']),fundingNext=metadata['fundingNext']) for asset,metadata in self.metadata.items()}
        atomicJson(self.statePath,self.state)
        self.raw.flush()
        print(json.dumps(dict(time=self.state['lastObservation'],validFrames={asset:data['validFrames'] for asset,data in self.state['diagnostics'].items()},messages=dict(self.health),errors=dict(self.errors),portfolios={key:dict(equity=value['equity'],trades=value['closedTrades'],liquidations=value['liquidations']) for key,value in self.state['portfolios'].items()}),allow_nan=False),flush=True)

    async def run(self,seconds):
        await self.refreshMetadata()
        tasks = [asyncio.create_task(method) for method in (self.gate(),self.binance('Book'),self.binance('Trades'),self.bybit(),self.metadataLoop())]
        deadline = time.monotonic()+seconds
        nextSave = time.monotonic()+20
        initialFrames = sum(item['validFrames'] for item in self.state['diagnostics'].values())
        try:
            while time.monotonic()<deadline:
                self.step(ending=time.monotonic()>deadline-2)
                now = time.monotonic()
                if now>=nextSave:
                    self.persist()
                    nextSave = now+30
                if now-self.started>90 and self.lastValid is None:
                    raise RuntimeError('No synchronized Gate and Binance observations')
                await asyncio.sleep(interval)
            for portfolio in self.state['portfolios'].values():
                if portfolio['position']:
                    self.uncertain(portfolio,'sessionEndedBeforeExecutableClose')
                    portfolio['equity'] = portfolio['cash']
            if sum(item['validFrames'] for item in self.state['diagnostics'].values())==initialFrames:
                raise RuntimeError('No synchronized research frames in this run')
        finally:
            self.stop = True
            for pending in self.diagnosticPending:
                stats = self.state['diagnostics'][pending['asset']]
                for horizon in pending['horizons']:
                    stats['markouts'][str(horizon)]['missing'] += 1
                    if pending['confirmed']:
                        stats['confirmedMarkouts'][str(horizon)]['missing'] += 1
                    if pending['eligible']:
                        stats['eligibleMarkouts'][str(horizon)]['missing'] += 1
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            self.persist()
            self.raw.close()


def selfTest():
    depth = GateBook()
    depth.apply(dict(U=11,u=12,t=1,b=[dict(p='99',s='4')],a=[]),1.)
    assert depth.setup(dict(id=10,bids=[dict(p='99',s=3)],asks=[dict(p='101',s=5)]))
    assert depth.sequence==12 and depth.book['bids'][0]==(99.,4.)
    assert not depth.apply(dict(U=14,u=14,t=2,b=[],a=[]),2.) and depth.book is None
    book = bookView([(100.,5.),(99.,20.)],[(101.,5.),(102.,20.)],1,1.)
    metadata = dict(multiplier=1.,fee=.00075,minContracts=1,maxContracts=10000,tiers=[dict(limit=1e6,leverage=200.,maintenance=.003,deduction=0.)])
    assert math.isclose(quoteFor(book,1,7,1.,0.),(5*101+2*102)/7)
    assert quoteFor(book,1,26,1.) is None
    assert costFor(book,1,5,metadata)>0
    position = dict(contracts=1,side=1,entry=100.,margin=.5,fee=.00075)
    assert not liquidationHit(position,100.,metadata) and liquidationHit(position,99.8,metadata)
    print('Depth sequence, delayed quote accounting and isolated margin checks passed')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--minutes',type=float,default=330)
    parser.add_argument('--directory',default='orderFlowData')
    parser.add_argument('--selfTest',action='store_true')
    arguments = parser.parse_args()
    selfTest()
    if not arguments.selfTest:
        asyncio.run(Monitor(Path(arguments.directory)).run(arguments.minutes*60))
