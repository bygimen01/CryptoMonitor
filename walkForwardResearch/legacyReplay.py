import argparse
import pathlib
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'research2025'))
from priceHistory import aggregate, readHistory
from signals import signals, tailBounce

capital=1000.
size=300.
fee=.002
policies={'Dip Rebound 14':(.04,48,False),'Tail Bounce 12':(.02,96,False),'Tail Bounce 12 priceCap':(.02,96,True)}
start=pd.Timestamp('2025-01-01',tz='UTC')
firstTest=pd.Timestamp('2025-07-01',tz='UTC')
end=pd.Timestamp('2026-12-27',tz='UTC')


def groupSignals(signal):
    grouped={}
    for entry,coin in zip(signal.entries,signal.coins,strict=True):
        grouped.setdefault(int(entry),[]).append(int(coin))
    return grouped


def buildSignals(bars):
    dip=groupSignals(next(signals(bars,{'dip14'})))
    tail=groupSignals(tailBounce(bars))
    return {'Dip Rebound 14':dip,'Tail Bounce 12':tail,'Tail Bounce 12 priceCap':tail}


def prefixAudit(bars,groups):
    limit=bars.time.get_loc(pd.Timestamp('2026-01-01',tz='UTC'))
    fields={field:getattr(bars,field)[:limit] for field in ('opens','highs','lows','closes','volume')}
    shortened=buildSignals(SimpleNamespace(names=bars.names,time=bars.time[:limit],minutes=15,**fields))
    for name in policies:
        if {entry:coins for entry,coins in groups[name].items() if entry<=limit}!=shortened[name]:
            raise AssertionError(f'Prefix mismatch for {name}')
    print('PASS: original 15-minute signal groups match historical prefixes.',flush=True)


def ledger():
    return dict(cash=capital,positions={},trades=[],equity=[],skipped=0,fees=0.)


def episode(raw,bars,groups,choose,left,right,delay,slippage,finish=True,account=None):
    account=ledger() if account is None else account
    positions=account['positions']
    def mark(rawIndex):
        balance=account['cash']+sum(position['qty']*raw.closes[rawIndex,coin]*(1-slippage)*(1-fee) for coin,position in positions.items())
        account['equity'].append((raw.time[rawIndex]+pd.Timedelta(minutes=5),float(balance),account['cash'],len(positions)))
    def sell(coin,price,when,reason):
        position=positions.pop(coin)
        gross=position['qty']*price*(1-slippage)
        exitFee=gross*fee
        proceeds=gross-exitFee
        account['cash']+=proceeds
        account['fees']+=exitFee
        account['trades'].append(dict(strategy=position['name'],asset=raw.names[coin],signalTime=position['signalTime'],entryTime=position['entryTime'],
                                      exitTime=when.isoformat(),entryReference=position['price'],exitReference=float(price),
                                      entryFee=position['fee'],exitFee=exitFee,pnl=proceeds-size,reason=reason))
    for decision in range(left,right):
        execution=decision*3+delay
        for rawIndex in range(decision*3,execution):
            mark(rawIndex)
        exited=set()
        for coin,position in list(positions.items()):
            target,hold,cap=policies[position['name']]
            move=bars.closes[decision-1,coin]/position['price']-1
            if move>=target or decision-position['entry']>=hold:
                salePrice=float(raw.opens[execution,coin])
                sell(coin,salePrice,raw.time[execution],'target' if move>=target else 'timeout')
                exited.add(coin)
        name=choose(decision)
        if name is not None:
            target,hold,cap=policies[name]
            for coin in groups[name].get(decision,[]):
                if len(positions)>=3 or account['cash']<size:
                    break
                if coin in positions or coin in exited:
                    continue
                price=float(raw.opens[execution,coin])
                if cap and price*(1+slippage)>bars.closes[decision-1,coin]*1.005:
                    account['skipped']+=1
                    continue
                notional=size/(1+fee)
                entryFee=notional*fee
                positions[coin]=dict(name=name,entry=decision,price=price,qty=notional/(price*(1+slippage)),fee=entryFee,
                                     signalTime=bars.time[decision].isoformat(),entryTime=raw.time[execution].isoformat())
                account['cash']-=size
                account['fees']+=entryFee
        for rawIndex in range(execution,decision*3+3):
            mark(rawIndex)
    if finish:
        finalIndex=right*3-1
        for coin in list(positions):
            sell(coin,raw.closes[finalIndex,coin],raw.time[finalIndex]+pd.Timedelta(minutes=5),'sampleEnd')
        account['equity'][-1]=(account['equity'][-1][0],account['cash'],account['cash'],0)
    return account


def stats(account):
    equity=np.array([capital,*[row[1] for row in account['equity']]])
    net=float(equity[-1]-capital)
    if not account['positions'] and abs(net-sum(trade['pnl'] for trade in account['trades']))>1e-6:
        raise ArithmeticError('Ledger mismatch')
    return dict(net=round(net,4),returnPct=round(net/capital*100,4),
                maxDrawdownPct=round(float((1-equity/np.maximum.accumulate(equity)).max()*100),4),
                trades=len(account['trades']),winningTrades=sum(trade['pnl']>0 for trade in account['trades']),
                fees=round(account['fees'],4),skipped=account['skipped'])


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,required=True)
    parser.add_argument('--output',type=pathlib.Path,default=pathlib.Path(__file__).parent/'results')
    options=parser.parse_args()
    raw=readHistory(options.directory)
    bars=aggregate(raw,15)
    groups=buildSignals(bars)
    prefixAudit(bars,groups)
    options.output.mkdir(exist_ok=True,parents=True)
    results=[]
    for name in policies:
        for period,begin,stop in [('2025',start,pd.Timestamp('2026-01-01',tz='UTC')),('2026',pd.Timestamp('2026-01-01',tz='UTC'),end),('forwardWindow',firstTest,end)]:
            left,right=bars.time.searchsorted([begin,stop])
            for delay,slip in [(0,.0005),(1,.0015)]:
                account=episode(raw,bars,groups,lambda current:name,left,right,delay,slip)
                result=dict(strategy=name,method='fixedPreviouslyResearched',period=period,delayMinutes=delay*5,slippage=slip,**stats(account))
                results.append(result)
                print(result,flush=True)
    plans=[]
    diagnostics=[]
    boundaries=list(pd.date_range(firstTest,end,freq='QS'))+[end]
    for begin,stop in zip(boundaries,boundaries[1:]):
        left,middle,right=bars.time.searchsorted([begin-pd.Timedelta(days=180),begin-pd.Timedelta(days=90),begin])
        candidates=[]
        for name in policies:
            halves=[stats(episode(raw,bars,groups,lambda current:name,beginIndex,endIndex,1,.0015)) for beginIndex,endIndex in ((left,middle),(middle,right))]
            eligible=all(half['net']>0 and half['trades']>=3 and half['maxDrawdownPct']<=20 for half in halves)
            score=min(half['net'] for half in halves)
            diagnostics.append(dict(testStart=begin.isoformat(),candidate=name,eligible=eligible,score=score,firstNet=halves[0]['net'],secondNet=halves[1]['net'],
                                    firstTrades=halves[0]['trades'],secondTrades=halves[1]['trades']))
            if eligible:
                candidates.append((score,name))
        selected=sorted(candidates,key=lambda candidate:(-candidate[0],candidate[1]))[0][1] if candidates else None
        plans.append((right,bars.time.searchsorted(stop),selected))
        print(begin.isoformat(),selected or 'CASH',flush=True)
    trades=[]
    quarters=[]
    for delay,slip in [(0,.0005),(1,.0015)]:
        account=None
        for number,(left,right,selected) in enumerate(plans):
            initial=capital if account is None else account['equity'][-1][1]
            account=episode(raw,bars,groups,lambda current:selected,left,right,delay,slip,number==len(plans)-1,account)
            quarters.append(dict(delayMinutes=delay*5,slippage=slip,start=bars.time[left].isoformat(),end=(bars.time[right-1]+pd.Timedelta(minutes=15)).isoformat(),
                                 selected=selected or 'CASH',startEquity=initial,endEquity=account['equity'][-1][1],net=account['equity'][-1][1]-initial))
        result=dict(strategy='quarterlySelector',method='walkForward',period='forwardWindow',delayMinutes=delay*5,slippage=slip,**stats(account))
        results.append(result)
        trades.extend(dict(delayMinutes=delay*5,slippage=slip,**trade) for trade in account['trades'])
        print(result,flush=True)
    pd.DataFrame(results).to_csv(options.output/'legacySummary.csv',index=False)
    pd.DataFrame(diagnostics).to_csv(options.output/'legacySelection.csv',index=False)
    pd.DataFrame(quarters).to_csv(options.output/'legacyQuarters.csv',index=False)
    pd.DataFrame(trades).to_csv(options.output/'legacyTrades.csv',index=False)


if __name__=='__main__':
    main()
