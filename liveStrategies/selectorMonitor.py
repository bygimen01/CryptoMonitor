import argparse
import concurrent.futures
import datetime
import json
import os
import pathlib
import subprocess
import time

import monitor as live

accountName='Quarterly Selector'
policyRules={'Dip Rebound 14':(.04,48,False),'Tail Bounce 12':(.02,96,False),'Tail Bounce 12 priceCap':(.02,96,True)}
configuration={'initialCapital':1000.,'positionBudget':300.,'maxPositions':3,'feePerSide':live.fee,
               'extraSlippagePerSide':live.slippage,'maxSignalAgeSeconds':live.maxSignalAgeMs/1000,'market':'Binance Spot USDT',
               'selection':'two previous 90-day windows, quarterly, five-minute delay and 0.15 percent slippage in training'}


def initialState():
    return {'schemaVersion':1,'mode':'paper','configuration':configuration,'startedAt':None,'policy':None,
            'accounts':{accountName:live.account()},'indicators':{},'events':[],'lastSnapshot':None}


def parseTime(value):
    return int(datetime.datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()*1000)


def readPolicy(path,timestamp):
    try:
        if not path.exists():
            return {'status':'missing','selected':'CASH'}
        policy=json.loads(path.read_text())
        if policy['schemaVersion']!=1 or policy['status']!='validated' or policy['positionBudget']!=300:
            raise ValueError('Unexpected policy schema')
        if policy['selected'] not in [*policyRules,'CASH']:
            raise ValueError('Unknown strategy')
        start=parseTime(policy['quarterStart'])
        end=parseTime(policy['validUntil'])
        trainedThrough=parseTime(policy['trainedThrough'])
        if trainedThrough!=start or parseTime(policy['trainedFrom'])!=start-180*86400000:
            raise ValueError('Training window does not precede the selection period')
        if not start<=timestamp<end:
            return dict(status='expired',selected='CASH',previousQuarter=policy.get('quarterStart'),previousSelection=policy.get('selected'))
        return policy
    except Exception as error:
        return {'status':'invalid','selected':'CASH','error':str(error)}


def updatePolicy(state,policy,timestamp):
    if state['policy']!=policy:
        state['policy']=policy
        live.event(state,'POLICY',timestamp,policy=policy)


def markExit(state,asset,candle):
    timestamp,opening,high,low,close,volume=candle
    position=state['accounts'][accountName]['positions'].get(asset)
    if not position or position['pendingExit'] or timestamp<=position['entryBoundary']:
        return
    target,hold,cap=policyRules[position['strategy']]
    reason='target' if close>=position['referencePrice']*(1+target) else 'timeout' if timestamp>=position['entryBoundary']+hold*live.barMs else None
    if reason:
        position['pendingExit']={'reason':reason,'signalTime':timestamp,'signalClose':close}


def processCandles(state,boundary):
    signals={name:[] for name in ('Dip Rebound 14','Tail Bounce 12')}
    errors={}
    needed=[asset for asset in live.assets if state['indicators'].get(asset,{}).get('lastClose')!=boundary]
    with concurrent.futures.ThreadPoolExecutor(max_workers=9) as executor:
        futures={executor.submit(live.candleRows,asset,boundary,state['indicators'].get(asset)):asset for asset in needed}
        for future in concurrent.futures.as_completed(futures):
            asset=futures[future]
            try:
                candles=future.result()
                initializing=asset not in state['indicators']
                indicator=state['indicators'].get(asset,live.emptyIndicator())
                for candle in candles:
                    found=live.updateIndicator(indicator,candle)
                    if initializing:
                        continue
                    markExit(state,asset,candle)
                    for name,depth in found.items():
                        timestamp,opening,high,low,close,volume=candle
                        signals[name].append((depth,asset,timestamp,close))
                state['indicators'][asset]=indicator
            except Exception as error:
                errors[asset]=str(error)
    return signals,errors


def closePositions(state,getBook,serverTime):
    ledger=state['accounts'][accountName]
    exited=set()
    for asset,position in list(ledger['positions'].items()):
        target,hold,cap=policyRules[position['strategy']]
        expiry=position['entryBoundary']+hold*live.barMs
        if not position['pendingExit'] and serverTime>=expiry:
            position['pendingExit']={'reason':'timeout','signalTime':expiry,'signalClose':None}
        pending=position['pendingExit']
        if not pending:
            continue
        try:
            book,timestamp=getBook(asset)
            fill=live.sellFill(book,position['quantity'])
            profit=fill['proceeds']-position['cashSpent']
            ledger['cash']+=fill['proceeds']
            ledger['realizedPnl']+=profit
            ledger['feesPaid']+=fill['fee']
            ledger['closedTrades']+=1
            ledger['winningTrades']+=profit>0
            del ledger['positions'][asset]
            exited.add(asset)
            live.event(state,'SELL',timestamp,strategy=position['strategy'],asset=asset,
                       entryTime=position['entryAt'],signalTime=live.utc(pending['signalTime']),
                       reason=pending['reason'],signalClose=pending['signalClose'],entryFee=position['fee'],
                       pnl=profit,cash=ledger['cash'],bookUpdateId=book['lastUpdateId'],
                       delayedBySeconds=max(0,(timestamp-pending['signalTime'])/1000),**fill)
        except Exception as error:
            live.event(state,'EXIT_RETRY',live.nowMs(),asset=asset,strategy=position['strategy'],reason=str(error))
    return exited


def openPositions(state,signals,getBook,exited):
    policy=state['policy']
    choice=policy['selected']
    if choice=='CASH':
        return
    source='Dip Rebound 14' if choice=='Dip Rebound 14' else 'Tail Bounce 12'
    target,hold,cap=policyRules[choice]
    policyStart=policy.get('quarterStart',policy.get('effectiveFrom'))
    start=parseTime(policyStart)
    end=parseTime(policy['validUntil']) if policy.get('validUntil') else None
    ledger=state['accounts'][accountName]
    for depth,asset,timestamp,signalClose in sorted(signals[source],key=lambda item:(-item[0],item[1])):
        information=dict(strategy=choice,asset=asset,signalTime=live.utc(timestamp),signalClose=signalClose,depthPct=depth*100,
                         policyQuarter=policyStart)
        reason=None
        if timestamp<start or (end is not None and timestamp>=end):
            reason='signal outside policy window'
        elif end is not None and live.nowMs()>=end:
            reason='policy expired'
        elif live.nowMs()-timestamp>live.maxSignalAgeMs:
            reason='stale signal; no historical fill'
        elif asset in ledger['positions'] or asset in exited:
            reason='already open or exited this scan'
        elif len(ledger['positions'])>=configuration['maxPositions']:
            reason='position limit'
        elif ledger['cash']<live.size:
            reason='insufficient cash'
        if reason:
            live.event(state,'SKIP',live.nowMs(),reason=reason,**information)
            continue
        try:
            book,observedAt=getBook(asset)
            if observedAt-timestamp>live.maxSignalAgeMs or (end is not None and observedAt>=end):
                raise ValueError('Order book arrived after signal or policy deadline')
            fill=live.buyFill(book)
            if cap and fill['fillPrice']>signalClose*1.005:
                raise ValueError('Price cap exceeded')
            ledger['cash']-=live.size
            ledger['feesPaid']+=fill['fee']
            ledger['positions'][asset]={**fill,'strategy':choice,'entryAt':live.utc(observedAt),'entryBoundary':timestamp,
                                         'signalClose':signalClose,'pendingExit':None,'policyQuarter':policyStart}
            live.event(state,'BUY',observedAt,**information,cash=ledger['cash'],bookUpdateId=book['lastUpdateId'],
                       delayedBySeconds=max(0,(observedAt-timestamp)/1000),**fill)
        except Exception as error:
            live.event(state,'SKIP',live.nowMs(),reason=str(error),**information)


def snapshot(state,timestamp,quotes,errors,marketError=None):
    ledger=state['accounts'][accountName]
    positions={}
    complete=marketError is None
    total=0.
    for asset,position in ledger['positions'].items():
        quote=quotes.get(asset)
        mark=None
        if quote and quote['bidQuantity']>=position['quantity']:
            mark=position['quantity']*quote['bid']*(1-live.slippage)*(1-live.fee)
            total+=mark
        else:
            complete=False
        target,hold,cap=policyRules[position['strategy']]
        positions[asset]=dict(strategy=position['strategy'],quantity=position['quantity'],entryTime=position['entryAt'],
                              entryPrice=position['fillPrice'],targetClose=position['referencePrice']*(1+target),
                              expiration=live.utc(position['entryBoundary']+hold*live.barMs),entryCost=position['cashSpent'],
                              estimatedProceeds=mark,unrealizedPnl=None if mark is None else mark-position['cashSpent'],
                              pendingExit=position['pendingExit'])
    equity=ledger['cash']+total if complete else None
    if equity is not None:
        ledger['peakEquity']=max(ledger['peakEquity'],equity)
        ledger['maxDrawdownPct']=max(ledger['maxDrawdownPct'],(1-equity/ledger['peakEquity'])*100)
    balance=dict(cash=ledger['cash'],equity=equity,netPnl=None if equity is None else equity-live.capital,
                 realizedPnl=ledger['realizedPnl'],feesPaid=ledger['feesPaid'],closedTrades=ledger['closedTrades'],
                 winningTrades=ledger['winningTrades'],maxDrawdownPct=ledger['maxDrawdownPct'],positions=positions)
    return dict(timestamp=live.utc(timestamp),mode='paper',policyStatus=state['policy']['status'] if state['policy'] else 'missing',
                selected=state['policy']['selected'] if state['policy'] else 'CASH',
                activeAssets=sum(indicator['lastClose']==timestamp//live.barMs*live.barMs for indicator in state['indicators'].values()),
                marketError=marketError,candleErrors=errors,quotes=quotes,balances={accountName:balance})


def tick(state,policyPath,policyReader=readPolicy):
    try:
        serverTime=int(live.request('/api/v3/time')['serverTime'])
        if abs(serverTime-live.nowMs())>30000:
            raise ValueError('Exchange and local time differ by more than 30 seconds')
    except Exception as error:
        return snapshot(state,live.nowMs(),{}, {},str(error))
    if state['startedAt'] is None:
        state['startedAt']=live.utc(serverTime)
        live.event(state,'START',serverTime,note='Independent paper account; historical candles only warm indicators')
    updatePolicy(state,policyReader(policyPath,serverTime),serverTime)
    signals,errors=processCandles(state,serverTime//live.barMs*live.barMs)
    books={}
    def getBook(asset):
        if asset not in books or live.nowMs()-books[asset][1]>5000:
            books[asset]=live.quoteBook(asset)
        return books[asset]
    exited=closePositions(state,getBook,serverTime)
    openPositions(state,signals,getBook,exited)
    try:
        quotes=live.bookTickers()
        marketError=None
    except Exception as error:
        quotes={}
        marketError=str(error)
    return snapshot(state,live.nowMs(),quotes,errors,marketError)


def storeSnapshot(directory,value,balanceFolder='selectorBalances'):
    path=directory/balanceFolder/(value['timestamp'][:10]+'.jsonl')
    path.parent.mkdir(parents=True,exist_ok=True)
    line=json.dumps(value,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    if path.exists() and path.stat().st_size:
        with path.open('rb') as previous:
            previous.seek(max(0,path.stat().st_size-100000))
            lastLine=previous.read().splitlines()[-1:]
        if lastLine and lastLine[0].decode('utf-8')==line:
            return
    with path.open('a',encoding='utf-8') as output:
        output.write(line+'\n')
        output.flush()
        os.fsync(output.fileno())


def persistGit(directory,stateFile='selectorState.json',balanceFolder='selectorBalances',policyFile='selectorPolicy.json',branch='live-selector-data'):
    def git(*arguments):
        return subprocess.run(['git','-C',str(directory),*arguments],check=True,capture_output=True,text=True)
    staged=[stateFile,balanceFolder]
    if (directory/policyFile).exists():
        staged.append(policyFile)
    git('add',*staged)
    update=subprocess.run(['git','-C',str(directory),'diff','--cached','--quiet'],capture_output=True)
    if update.returncode==1:
        git('commit','-m','Record paper trading state')
    elif update.returncode!=0:
        raise RuntimeError(update.stderr.decode())
    for attempt in range(3):
        try:
            git('push','origin','HEAD:'+branch)
            return
        except subprocess.CalledProcessError:
            if attempt==2:
                raise
            time.sleep(10)


def run(directory,minutes,interval,gitEnabled,stateFile='selectorState.json',balanceFolder='selectorBalances',
        policyFile='selectorPolicy.json',branch='live-selector-data',policyReader=readPolicy):
    statePath=directory/stateFile
    policyPath=directory/policyFile
    if statePath.exists():
        state=json.loads(statePath.read_text())
        if state['schemaVersion']!=1 or state['configuration']!=configuration:
            raise ValueError('Persisted account configuration differs')
        if state['lastSnapshot']:
            storeSnapshot(directory,state['lastSnapshot'],balanceFolder)
    else:
        state=initialState()
    deadline=time.monotonic()+minutes*60
    lastPublish=None
    while True:
        iteration=time.monotonic()
        oldEvents=len(state['events'])
        value=tick(state,policyPath,policyReader)
        state['lastSnapshot']=value
        live.atomicWrite(statePath,state)
        storeSnapshot(directory,value,balanceFolder)
        print(json.dumps({key:item for key,item in value.items() if key!='quotes'},ensure_ascii=False),flush=True)
        if gitEnabled and (lastPublish is None or iteration-lastPublish>=300 or len(state['events'])!=oldEvents):
            persistGit(directory,stateFile,balanceFolder,policyFile,branch)
            lastPublish=iteration
        if minutes==0 or time.monotonic()>=deadline:
            break
        time.sleep(max(0,min(interval-(time.monotonic()-iteration),deadline-time.monotonic())))
    if gitEnabled:
        persistGit(directory,stateFile,balanceFolder,policyFile,branch)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,required=True)
    parser.add_argument('--minutes',type=int,default=0)
    parser.add_argument('--interval',type=int,default=60)
    parser.add_argument('--persistGit',action='store_true')
    options=parser.parse_args()
    if options.minutes<0 or options.interval<10:
        parser.error('Invalid duration or interval')
    run(options.directory,options.minutes,options.interval,options.persistGit)


if __name__=='__main__':
    main()
