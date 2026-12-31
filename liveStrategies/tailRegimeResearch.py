import argparse
import json
from types import SimpleNamespace
import pathlib

import numpy as np
import pandas as pd

import tailExitResearch as research
from priceHistory import change, lag
from signals import ordered, tailConditions


def features(bars):
    frame=pd.DataFrame(bars.closes)
    peak=frame.rolling(48).max().shift().to_numpy()
    draw=1-bars.lows/peak
    hourly=change(bars.closes,4)
    quarter=change(bars.closes)
    market=np.median(hourly,axis=1,keepdims=True)
    breadth=(quarter>0).mean(axis=1,keepdims=True)
    bitcoin=hourly[:,bars.names.index('BTC'):bars.names.index('BTC')+1]
    turnover=pd.DataFrame(bars.volume).rolling(96).sum().to_numpy()
    priorMean=lag(turnover)/96
    liquid=(turnover>=2e6)&(bars.volume>0)
    usualDraw=pd.DataFrame(draw).rolling(96*14,min_periods=96*7).quantile(.95).shift().to_numpy()
    return dict(draw=draw,hourly=hourly,market=market,breadth=breadth,bitcoin=bitcoin,priorMean=priorMean,liquid=liquid,usualDraw=usualDraw)


def policies():
    return [dict(name=f'{family}-{depth}',family=family,depth=depth)
            for family,depths in (('baseline',(12,14)),('stableMarket',(8,10,12,14)),('isolatedShock',(8,10,12,14)),
                                  ('broadRecovery',(8,10,12,14)),('extremeRelative',(8,10,12,14)),
                                  ('hybrid',(8,10,12)),('confirmedWick',(8,10,12,14))) for depth in depths]


def eventsFor(bars,values,policy):
    draw=values['draw']
    depth=policy['depth']/100
    base=tailConditions(bars,draw,values['priorMean'],depth)
    family=policy['family']
    stable=(values['market']>=-.01)&(values['bitcoin']>=-.015)
    isolated=(values['hourly']-values['market']<=-.025)&stable
    recovering=(values['breadth']>=.55)&(values['market']>=lag(values['market']))
    relative=draw>=np.maximum(depth,1.8*values['usualDraw'])
    if family=='baseline':
        mask=base
    elif family=='stableMarket':
        mask=base&stable
    elif family=='isolatedShock':
        mask=base&isolated
    elif family=='broadRecovery':
        mask=base&recovering
    elif family=='extremeRelative':
        mask=base&relative
    elif family=='hybrid':
        mask=tailConditions(bars,draw,values['priorMean'],.12)|(base&relative&recovering)
    elif family=='confirmedWick':
        mask=tailConditions(bars,draw,values['priorMean'],depth,volume=3,location=78,rebound=2)&(bars.closes>bars.opens)
    else:
        raise ValueError(f'Unknown family: {family}')
    signal=ordered(family,12,policy['depth'],mask,draw,values['liquid'])
    events={}
    for entry,coin in zip(signal.entries,signal.coins,strict=True):
        events.setdefault(int(entry),[]).append(int(coin))
    return events


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    options=parser.parse_args()
    raw=research.readHistory(options.history)
    bars=research.aggregate(raw,15)
    values=features(bars)
    configurations=policies()
    rows=[]
    cutoff=int(bars.time.searchsorted(pd.Timestamp('2026-01-01',tz='UTC')))
    cropped=SimpleNamespace(names=bars.names,minutes=15,time=bars.time[:cutoff],**{field:getattr(bars,field)[:cutoff] for field in ('opens','highs','lows','closes','volume')})
    croppedValues=features(cropped)
    for policy in configurations:
        events=eventsFor(bars,values,policy)
        if eventsFor(cropped,croppedValues,policy)!={entry:coins for entry,coins in events.items() if entry<=cutoff}:
            raise AssertionError(f'Future dependence: {policy}')
        parameters=research.profile(policy['name'],depth=policy['depth'])
        train=research.evaluate(raw,bars,events,parameters,research.periods['train'])
        validation=research.evaluate(raw,bars,events,parameters,research.periods['validation'])
        row=dict(policy=policy,train=train,validation=validation,rank=research.rank(train,validation))
        rows.append(row)
        print(json.dumps(row),flush=True)
    selected=max(rows[2:],key=lambda row:(row['rank']['qualified'],row['rank']['score']))
    for row in rows:
        policy=row['policy']
        row['retrospective2026']=research.evaluate(raw,bars,eventsFor(bars,values,policy),research.profile(policy['name'],depth=policy['depth']),research.periods['retrospective2026'])
    retrospective=selected['retrospective2026']
    baseline=rows[1]['retrospective2026']['stress']
    stress=retrospective['stress']
    eligible=selected['rank']['qualified'] and all(metrics['trades']>=10 and metrics['maxDrawdownPct']<=20 and metrics['netWithoutBestEntryDay']>0 and (metrics['profitFactor'] is None or metrics['profitFactor']>=1.1) for metrics in retrospective.values()) and stress['netPnl']>baseline['netPnl'] and stress['maxDrawdownPct']<=baseline['maxDrawdownPct'] and stress['trades']>=baseline['trades']
    report=dict(method='2025 chronological selection, reused 2026 retrospective, closed 15m candles, original capped next-open replay, fixed 400 USDT allocation and exits, 14-day prior draw quantile',assets=raw.names,periods=research.periods,selected=selected,baseline12=rows[0],baseline14=rows[1],eligibleForPaperReview=eligible,qualifiedCount=sum(row['rank']['qualified'] for row in rows[2:]),rows=rows)
    options.output.parent.mkdir(exist_ok=True,parents=True)
    options.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:value for key,value in report.items() if key!='rows'}),flush=True)


if __name__=='__main__':
    main()
