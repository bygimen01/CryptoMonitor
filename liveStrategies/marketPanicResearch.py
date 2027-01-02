import argparse
import json
import pathlib

import numpy as np
import pandas as pd

import tailStaggerResearch as stagger

periods=stagger.base.periods


def policies():
    return [dict(name=f'fixed-{budget}',normalBudget=budget,panicBudget=budget,threshold=.02,lookbackHours=4) for budget in (100,150,200,300,400)]+[
        dict(name=f'{direction}-{lookback}-{threshold}-{normalBudget}-{panicBudget}',normalBudget=normalBudget,panicBudget=panicBudget,threshold=threshold,lookbackHours=lookback)
        for lookback,threshold in ((4,.01),(4,.02),(4,.03),(24,.05))
        for direction,normalBudget,panicBudget in (('panicBoost',150,300),('panicReduce',300,150),('lowRiskBoost',100,200))]


def budgetFor(raw,policy,decision,btcIndex):
    if policy['normalBudget']==policy['panicBudget']:
        return policy['normalBudget']
    current=decision-1
    previous=current-policy['lookbackHours']*12
    if previous<0:
        raise ValueError('Insufficient BTC warmup')
    change=float(raw.closes[current,btcIndex]/raw.closes[previous,btcIndex]-1)
    return policy['panicBudget'] if change<=-policy['threshold'] else policy['normalBudget']


def evaluate(raw,events,policy,period):
    left,right=map(int,raw.time.searchsorted([pd.Timestamp(value,tz='UTC') for value in period]))
    btcIndex=raw.names.index('BTC')
    return {scenario:stagger.replay(raw,events,left,right,delay,cost,maxPositions=3 if max(policy['panicBudget'],policy['normalBudget'])<=300 else 2,budgetFor=lambda decision,coin:budgetFor(raw,policy,decision,btcIndex)) for scenario,(delay,cost) in stagger.base.scenarios.items()}


def qualifies(metrics,minimumTrades):
    return metrics['trades']>=minimumTrades and metrics['netPnl']>0 and metrics['maxDrawdownPct']<=10 and metrics['netWithoutBestEntryDay']>0 and (metrics['profitFactor'] is None or metrics['profitFactor']>=1.15)


def run(raw):
    rows=[]
    for depth in (12,14):
        signals=stagger.signalList(raw,depth)
        events=stagger.selectEvents(signals,dict(method='anchor',cooldown=0))
        for policy in policies():
            metrics={section:evaluate(raw,events,policy,period) for section,period in periods.items()}
            selection=[value for section in ('train','validation') for value in metrics[section].values()]
            passed=all(qualifies(value,10) for value in selection)
            score=min(value['netWithoutBestEntryDay'] for value in selection)-2*max(value['maxDrawdownPct'] for value in selection)
            row=dict(depth=depth,policy=policy,metrics=metrics,selectionQualified=passed,score=round(score,6))
            rows.append(row)
            print(json.dumps(row,allow_nan=False),flush=True)
    selected=max(rows,key=lambda row:(row['selectionQualified'],row['score']))
    eligible=selected['selectionQualified'] and all(qualifies(value,20) for value in selected['metrics']['retrospective2026'].values())
    baseline=next(row for row in rows if row['depth']==12 and row['policy']['name']=='fixed-300')
    livePanic=next(row for row in rows if row['depth']==12 and row['policy']['name']=='panicBoost-4-0.02-150-300')
    return dict(method='Full event-driven portfolio replay of every causal anchored Tail Bounce 12/14 signal, including skipped signals, cash and concurrency, contemporaneous BTC 4h/24h impulse, execution price caps, spread/slippage and fees. Five-minute marked liquidation equity, forced close at period end, 2025-only ranking using both halves and both cost scenarios. 2026 retrospective contains already researched market data. Historical order book not available; no leverage. Frequency requirement here is exploratory low-frequency risk study, not 20 trades/month.',assets=list(raw.names),periods=periods,baseline=baseline,livePanic=livePanic,selected=selected,qualifiedCount=sum(row['selectionQualified'] for row in rows),eligibleForPaperReview=eligible,rows=rows)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    options=parser.parse_args()
    report=run(stagger.base.readHistory(options.history))
    options.output.parent.mkdir(exist_ok=True,parents=True)
    options.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:value for key,value in report.items() if key!='rows'},indent=2),flush=True)


if __name__=='__main__':
    main()
