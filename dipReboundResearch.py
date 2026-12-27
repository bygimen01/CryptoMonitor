import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from dipEvents import frames,events

def stamp(value):
    return int(pd.Timestamp(value,tz='UTC').timestamp())

origin=stamp('2024-12-01')
def bar(value):
    return (stamp(value)-origin)//900

periods=[(bar('2025-01-01'),bar('2025-07-01')),(bar('2025-07-01'),bar('2026-01-01')),(bar('2026-01-01'),bar('2026-12-01'))]
buyFactor=1.0005*1.002
sellFactor=.9995*.998
stressRatio=.9985*.998/(1.0015*1.002)
orderSize=300.
capital=1000.

def priorCycles(closes):
    prices=closes.to_numpy()
    highest=prices[0].copy()
    lowest=highest.copy()
    falling=np.zeros(prices.shape[1],dtype=bool)
    completed=np.zeros_like(prices,dtype=bool)
    for index,price in enumerate(prices):
        reversal=falling&(price>=lowest*1.02)
        downturn=(~falling)&(price<=highest*.98)
        completed[index]=reversal
        highest=np.where(reversal,price,np.maximum(highest,price))
        lowest=np.where(downturn,price,np.minimum(lowest,price))
        falling=(falling|downturn)&(~reversal)
    return pd.DataFrame(completed).rolling(192).sum().shift().fillna(0).to_numpy()

def candidates(closes,liquidity,window,drop,bounce):
    peak=closes.rolling(window).max().shift()
    depth=1-closes/peak
    index,symbol=np.where(((depth>=drop)&(depth.shift()<drop)&liquidity).to_numpy())
    valid=index+9<len(closes)
    index,symbol=index[valid],symbol[valid]
    prices=closes.to_numpy()
    if bounce:
        future=prices[index[:,None]+np.arange(9),symbol[:,None]]
        hit=future>=np.minimum.accumulate(future,axis=1)*(1+bounce)
        confirmed=hit.any(axis=1)
        index=index[confirmed]+hit.argmax(axis=1)[confirmed]
        symbol=symbol[confirmed]
    severity=depth.to_numpy()[index,symbol]
    valid=liquidity.to_numpy()[index,symbol] & (severity>=drop*.5)
    index,symbol,severity=index[valid],symbol[valid],severity[valid]
    order=np.lexsort((symbol,-severity,index))
    return index[order]+1,symbol[order]

def exits(prices,closes,entries,symbols,hold,target,stop):
    sequence=prices[entries[:,None]+np.arange(hold+1),symbols[:,None]]
    gains=closes[entries[:,None]+np.arange(hold),symbols[:,None]]/sequence[:,0,None]-1
    trigger=gains<=-stop if stop else np.zeros_like(gains,dtype=bool)
    if target=='trail':
        highs=np.maximum.accumulate(gains,axis=1)
        trigger|=(highs>=.02)&(gains<=highs-.01)
    elif target:
        trigger|=gains>=target
    trigger[:,-1]=True
    offsets=trigger.argmax(axis=1)+1
    return entries+offsets,sequence[np.arange(len(offsets)),offsets]/sequence[:,0]

def simulate(entries,ends,symbols,ratios,period,details=False,prices=None,names=None):
    left,right=period
    start=np.searchsorted(entries,left)
    finish=np.searchsorted(entries,right)
    occupied={}
    cash=capital
    trades=[]
    skipped=0
    for index in range(start,finish):
        opening=int(entries[index])
        asset=int(symbols[index])
        for held,(closing,proceeds) in list(occupied.items()):
            if closing<=opening:
                cash+=proceeds
                del occupied[held]
        if len(occupied)>=3 or asset in occupied or cash<orderSize:
            skipped+=1
            continue
        closing=int(ends[index])
        if closing>=right: continue
        ratio=ratios[index]
        cash-=orderSize
        proceeds=orderSize*ratio*sellFactor/buyFactor
        occupied[asset]=(closing,proceeds)
        trades.append((opening,closing,asset,ratio))
    return metrics(trades,skipped,period,details,prices,names)

def metrics(trades,skipped,period,details=False,prices=None,names=None):
    left,right=period
    gross=sum((ratio-1)*orderSize for opening,closing,asset,ratio in trades)
    net=sum((ratio*sellFactor/buyFactor-1)*orderSize for opening,closing,asset,ratio in trades)
    stress=sum((ratio*stressRatio-1)*orderSize for opening,closing,asset,ratio in trades)
    count=len(trades)
    result=dict(trades=count,net=round(float(net),2),stress=round(float(stress),2))
    if not details: return result
    changes=np.zeros(right-left+1)
    log=[]
    for opening,closing,asset,ratio in trades:
        pnl=orderSize*(ratio*sellFactor/buyFactor-1)
        values=orderSize*(prices[opening:closing+1,asset]/prices[opening,asset]*sellFactor/buyFactor-1)
        changes[opening-left:closing-left+1]+=np.diff(values,prepend=0.)
        log.append(dict(time=pd.Timestamp(origin+opening*900,unit='s',tz='UTC').isoformat(),asset=names[asset],entry=float(prices[opening,asset]),exit=float(prices[closing,asset]),minutes=(closing-opening)*15,pnl=round(float(pnl),5)))
    equity=capital+changes.cumsum()
    assert abs(equity[-1]-capital-net)<1e-6
    peak=np.maximum.accumulate(np.r_[capital,equity])[1:]
    byMonth={}
    for trade in log:
        month=trade['time'][:7]
        byMonth[month]=round(byMonth.get(month,0)+trade['pnl'],5)
    result.update(gross=round(float(gross),2),skipped=skipped,medianMinutes=float(np.median([trade['minutes'] for trade in log])) if log else None,wins=sum(trade['pnl']>0 for trade in log),drawdownPct=round(float(np.max(1-equity/peak))*100,2),monthlyNet=byMonth,bestTrade=max((trade['pnl'] for trade in log),default=None),worstTrade=min((trade['pnl'] for trade in log),default=None),log=log)
    return result

def score(first,second):
    return min(first['stress'],second['stress']),first['net']+second['net']

def run(data):
    names=list(data)
    prices=np.column_stack([frame.open.to_numpy() for frame in data.values()])
    closes=pd.DataFrame({asset:frame.close for asset,frame in data.items()})
    liquidity=pd.DataFrame({asset:frame.volume.rolling(96).sum()>=2000000 for asset,frame in data.items()})
    report=dict(source='Binance spot USDT',assets=names,exclusions=['TON'],intervalMinutes=15,capital=capital,orderSize=orderSize,maxPositions=3,feePerSide=.002,slippagePerSide=.0005,stressSlippagePerSide=.0015,selection='Maximize the weaker 2025 half after stress costs, break ties by combined net. Minimum 25 portfolio trades per half and positive net and stress net in both halves. Individual screens require 5 trades per half.',test='2026-01-01 to 2026-11-30 UTC',events2026=events(data),configurations=0,eligible=0)
    pool=[]
    perAsset={asset:[] for asset in names}
    fastPool=[]
    direct={}
    oscillating={}
    cycles=priorCycles(closes)
    def completeWindow(entries,hold):
        valid=np.zeros(len(entries),dtype=bool)
        for left,right in periods: valid|=(entries>=left)&(entries+hold<right)
        return valid
    for window in (4,16,48):
        for drop in (.03,.05,.08,.12):
            for bounce in (0.,.006,.015):
                entries,symbols=candidates(closes,liquidity,window,drop,bounce)
                for minimumCycles in (0,3):
                    for hold in (8,24,48):
                        valid=completeWindow(entries,hold)&(cycles[entries-1,symbols]>=minimumCycles)
                        begin,coins=entries[valid],symbols[valid]
                        for target in (0.,.01,.02,.04,'trail'):
                            for stop in (0.,.05):
                                ends,ratios=exits(prices,closes.to_numpy(),begin,coins,hold,target,stop)
                                params=dict(minimumCycles=minimumCycles,lookbackHours=window/4,fallPct=drop*100,bouncePct=bounce*100,holdHours=hold/4,targetPct=target*100 if target!='trail' else 'trail',stopPct=stop*100)
                                report['configurations']+=1
                                first,second=[simulate(begin,ends,coins,ratios,period) for period in periods[:2]]
                                result=dict(params=params,first=first,second=second)
                                if hold==8 and min(first['trades'],second['trades'])>=25:
                                    fastPool.append(result.copy())
                                if min(first['trades'],second['trades'])>=25 and min(first['stress'],second['stress'])>0:
                                    pool.append(result)
                                    report['eligible']+=1
                                if window==16 and drop==.08 and bounce==0 and hold==24 and not stop:
                                    (oscillating if minimumCycles else direct)[str(target)]=dict(first=first,second=second,test=simulate(begin,ends,coins,ratios,periods[2],True,prices,names))
                                for assetIndex,asset in enumerate(names):
                                    chosen=coins==assetIndex
                                    if chosen.sum()<10: continue
                                    first,second=[simulate(begin[chosen],ends[chosen],coins[chosen],ratios[chosen],period) for period in periods[:2]]
                                    if min(first['trades'],second['trades'])>=5 and min(first['stress'],second['stress'])>0:
                                        perAsset[asset].append(dict(params=params,first=first,second=second))
        print('Window',window,'tested',report['configurations'],'qualified',len(pool),flush=True)
    def buildTrades(result,asset=None):
        params=result['params']
        hold=int(params['holdHours']*4)
        begin,coins=candidates(closes,liquidity,int(params['lookbackHours']*4),round(params['fallPct']/100,6),params['bouncePct']/100)
        valid=completeWindow(begin,hold)&(cycles[begin-1,coins]>=params['minimumCycles'])
        if asset: valid&=coins==names.index(asset)
        begin,coins=begin[valid],coins[valid]
        target=params['targetPct']
        ends,ratios=exits(prices,closes.to_numpy(),begin,coins,hold,target/100 if target!='trail' else target,params['stopPct']/100)
        return begin,ends,coins,ratios
    def replay(result,asset=None):
        return simulate(*buildTrades(result,asset),periods[2],True,prices,names)
    def rank(row): return score(row['first'],row['second'])
    report['individual']={}
    report['rules']='Entry and exit at next 15m open after close signals. Only enter when full holding window fits in period. Trailing exit after 2 percent gain and 1 percentage point retreat. At most three simultaneous holdings, largest drop first. No averaging. Minimum trailing daily quote volume 2M. Bounce confirmation expires after 2 hours and requires at least half the drop remaining.'
    for asset,rows in perAsset.items():
        if not rows: continue
        best=max(rows,key=rank)
        best['test']=replay(best,asset)
        best['test'].pop('log')
        report['individual'][asset]=best
    if report['individual']:
        combined=[buildTrades(row,asset) for asset,row in report['individual'].items()]
        begin,ends,coins,ratios=[np.concatenate(values) for values in zip(*combined)]
        order=np.lexsort((coins,begin))
        report['combinedTest']=simulate(begin[order],ends[order],coins[order],ratios[order],periods[2],True,prices,names)
    report['winner']=max(pool,key=rank) if pool else None
    if pool: report['winner']['test']=replay(report['winner'])
    report['qualifiedTests']=[]
    for row in sorted(pool,key=rank,reverse=True):
        test=replay(row)
        test.pop('log')
        report['qualifiedTests'].append(dict(params=row['params'],first=row['first'],second=row['second'],test=test))
    report['bestTwoHour']=max(fastPool,key=rank) if fastPool else None
    if fastPool: report['bestTwoHour']['test']=replay(report['bestTwoHour'])
    for row in list(direct.values())+list(oscillating.values()): row['test'].pop('log')
    report['direct8pct']=direct
    report['oscillating8pct']=oscillating
    report['cycleRule']='Count 2 percent rebounds after 2 percent declines over prior 48 hours. Individual strategy ties use alphabetical order.'
    return report

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',default=None)
    parser.add_argument('--output',default='dipReboundResults.json')
    options=parser.parse_args()
    result=run(frames(options.directory))
    Path(options.output).write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print('Finished',result['configurations'],result['eligible'],len(result['individual']),flush=True)
