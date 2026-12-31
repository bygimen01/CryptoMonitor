import argparse
import heapq
import json
import pathlib
from types import SimpleNamespace

import numpy as np
import pandas as pd

import tailExitResearch as base
from signals import tailBounce


def shiftedBars(raw,offset):
    length=(len(raw.time)-offset)//3*3
    cropped=SimpleNamespace(names=raw.names,minutes=5,time=raw.time[offset:offset+length],**{field:getattr(raw,field)[offset:offset+length] for field in ('opens','highs','lows','closes','volume')})
    return base.aggregate(cropped,15)


def signalList(raw,depth):
    signals=[]
    for offset in range(3):
        bars=shiftedBars(raw,offset)
        signal=tailBounce(bars,depth=depth)
        peaks=pd.DataFrame(bars.closes).rolling(48).max().shift().to_numpy()
        for entry,coin in zip(signal.entries,signal.coins,strict=True):
            decision=int(entry)*3+offset
            draw=1-bars.lows[entry-1,coin]/peaks[entry-1,coin]
            signals.append((decision,-float(draw),int(coin),offset))
    return sorted(signals)


def policies():
    return [dict(name=f'{method}-{depth}-{cooldown}',method=method,depth=depth,cooldown=cooldown) for method,depths,cooldowns in (
        ('anchor',(12,14),(0,)),('offset1',(12,14),(0,)),('offset2',(12,14),(0,)),
        ('earliest',(10,12,14,16),(12,36)),('double',(10,12,14),(12,36)),
        ('anchorRescue',(10,12,14),(12,36))) for depth in depths for cooldown in cooldowns]


def selectEvents(signals,policy):
    selected={}
    last={}
    previous={}
    method=policy['method']
    for decision,score,coin,offset in signals:
        if method in ('anchor','offset1','offset2'):
            if offset!=dict(anchor=0,offset1=1,offset2=2)[method]:
                continue
        elif method=='double':
            prior=previous.get(coin)
            previous[coin]=(decision,offset)
            if prior is None or decision-prior[0]>2 or offset==prior[1]:
                continue
        elif method=='anchorRescue':
            prior=previous.get(coin)
            previous[coin]=(decision,offset)
            if offset and (prior is None or decision-prior[0]>2 or offset==prior[1]):
                continue
        if decision<last.get(coin,-10000)+policy['cooldown']:
            continue
        selected.setdefault(decision,[]).append(coin)
        last[coin]=decision
    return selected


def exitFor(raw,decision,coin,reference,right,delay,holdBars=96,target=.02):
    for observed in range(decision+3,min(decision+holdBars*3+1,right),3):
        if observed+delay>=right:
            break
        if raw.closes[observed-1,coin]>=reference*(1+target):
            return observed+delay,'target'
        if observed==decision+holdBars*3:
            return observed+delay,'timeout'
    return right-1,'periodEnd'


def replay(raw,events,left,right,delay,executionCost,budget=400.,maxPositions=2,budgetFor=None):
    cash=base.capital
    cashDeltas=np.zeros(right-left)
    marks=np.zeros_like(cashDeltas)
    active={}
    queue=[]
    trades=[]
    fees=0.
    skipped=0

    def closePosition(coin):
        nonlocal cash,fees
        entryIndex,exitIndex,quantity,reason,allocation=active.pop(coin)
        price=float(raw.closes[exitIndex,coin] if reason=='periodEnd' else raw.opens[exitIndex,coin])
        gross=quantity*price*(1-executionCost)
        exitFee=gross*base.fee
        proceeds=gross-exitFee
        cash+=proceeds
        fees+=exitFee
        cashDeltas[exitIndex-left]+=proceeds
        marks[entryIndex-left:exitIndex-left]+=quantity*raw.closes[entryIndex:exitIndex,coin]*(1-executionCost)*(1-base.fee)
        trades.append((raw.time[entryIndex].date().isoformat(),proceeds-allocation,reason))

    for decision,coins in events.items():
        if decision<left or decision>=right:
            continue
        entryIndex=decision+delay
        if entryIndex>=right-1:
            continue
        exited=set()
        while queue and queue[0][0]<=entryIndex:
            exitIndex,coin=heapq.heappop(queue)
            if exitIndex==entryIndex:
                exited.add(coin)
            closePosition(coin)
        for coin in coins:
            allocation=budget if budgetFor is None else float(budgetFor(decision,coin))
            if not np.isfinite(allocation) or allocation<=0:
                raise ValueError("Invalid position allocation")
            if len(active)>=maxPositions or cash+1e-9<allocation or coin in active or coin in exited:
                skipped+=1
                continue
            reference=float(raw.opens[entryIndex,coin])
            if reference*(1+executionCost)>raw.closes[decision-1,coin]*1.005:
                skipped+=1
                continue
            notional=allocation/(1+base.fee)
            quantity=notional/(reference*(1+executionCost))
            exitIndex,reason=exitFor(raw,decision,coin,reference,right,delay)
            cash-=allocation
            fees+=notional*base.fee
            cashDeltas[entryIndex-left]-=allocation
            active[coin]=(entryIndex,exitIndex,quantity,reason,allocation)
            heapq.heappush(queue,(exitIndex,coin))
    while queue:
        exitIndex,coin=heapq.heappop(queue)
        closePosition(coin)
    equity=np.r_[base.capital,base.capital+np.cumsum(cashDeltas)+marks]
    net=cash-base.capital
    if not np.isclose(equity[-1],cash) or not np.isclose(sum(profit for day,profit,reason in trades),net):
        raise ArithmeticError('Ledger mismatch')
    grossProfit=sum(max(profit,0.) for day,profit,reason in trades)
    grossLoss=-sum(min(profit,0.) for day,profit,reason in trades)
    daily={}
    reasons={}
    for day,profit,reason in trades:
        daily[day]=daily.get(day,0.)+profit
        reasons[reason]=reasons.get(reason,0)+1
    bestDay=max([0.,*daily.values()])
    winners=sum(profit>0 for day,profit,reason in trades)
    return dict(endingEquity=round(cash,6),netPnl=round(net,6),returnPct=round(net/base.capital*100,6),
                maxDrawdownPct=round(float((1-equity/np.maximum.accumulate(equity)).max()*100),6),trades=len(trades),wins=winners,
                profitFactor=round(grossProfit/grossLoss,6) if grossLoss else None,feesPaid=round(fees,6),
                netWithoutBestEntryDay=round(net-bestDay,6),bestEntryDayPnl=round(bestDay,6),entryDays=len(daily),skipped=skipped,reasons=reasons)


def evaluate(raw,events,period):
    left,right=map(int,raw.time.searchsorted([pd.Timestamp(value,tz='UTC') for value in period]))
    return {name:replay(raw,events,left,right,delay,cost) for name,(delay,cost) in base.scenarios.items()}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    options=parser.parse_args()
    raw=base.readHistory(options.history)
    configurations=policies()
    signals={depth:signalList(raw,depth) for depth in sorted({policy['depth'] for policy in configurations})}
    cutoff=int(raw.time.searchsorted(pd.Timestamp('2026-01-01',tz='UTC')))
    cropped=SimpleNamespace(names=raw.names,minutes=5,time=raw.time[:cutoff],**{field:getattr(raw,field)[:cutoff] for field in ('opens','highs','lows','closes','volume')})
    croppedSignals={depth:signalList(cropped,depth) for depth in signals}
    rows=[]
    for policy in configurations:
        events=selectEvents(signals[policy['depth']],policy)
        prior=selectEvents(croppedSignals[policy['depth']],policy)
        if prior!={decision:coins for decision,coins in events.items() if decision<=cutoff}:
            raise AssertionError(f'Prefix mismatch: {policy}')
        training=evaluate(raw,events,base.periods['train'])
        validation=evaluate(raw,events,base.periods['validation'])
        row=dict(policy=policy,train=training,validation=validation,rank=base.rank(training,validation))
        rows.append(row)
        print(json.dumps(row),flush=True)
    for row in rows:
        policy=row['policy']
        row['retrospective2026']=evaluate(raw,selectEvents(signals[policy['depth']],policy),base.periods['retrospective2026'])
    originalBars=shiftedBars(raw,0)
    for row in rows[:2]:
        policy=row['policy']
        original=base.evaluate(raw,originalBars,base.groupSignals(originalBars,policy['depth']),base.profile(policy['name'],depth=policy['depth']),base.periods['retrospective2026'])
        for scenario in original:
            for key in ('netPnl','trades','maxDrawdownPct','feesPaid'):
                if not np.isclose(original[scenario][key],row['retrospective2026'][scenario][key]):
                    raise AssertionError(f'Baseline mismatch: {policy} {scenario} {key}')
    selected=max(rows[2:],key=lambda row:(row['rank']['qualified'],row['rank']['score']))
    reference=rows[1]['retrospective2026']['stress']
    stress=selected['retrospective2026']['stress']
    eligible=selected['rank']['qualified'] and all(metrics['trades']>=10 and metrics['maxDrawdownPct']<=20 and metrics['netWithoutBestEntryDay']>0 and (metrics['profitFactor'] is None or metrics['profitFactor']>=1.1) for metrics in selected['retrospective2026'].values()) and stress['netPnl']>reference['netPnl'] and stress['maxDrawdownPct']<=reference['maxDrawdownPct'] and stress['trades']>=reference['trades']
    report=dict(method='Three staggered closed 15m grids, next 5m open, causal suppression or double confirmation, 2025 selection, reused 2026 retrospective, original cost and risk model',assets=raw.names,periods=base.periods,selected=selected,baseline12=rows[0],baseline14=rows[1],eligibleForPaperReview=eligible,qualifiedCount=sum(row['rank']['qualified'] for row in rows[2:]),rows=rows)
    options.output.parent.mkdir(exist_ok=True,parents=True)
    options.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:value for key,value in report.items() if key!='rows'}),flush=True)


if __name__=='__main__':
    main()
