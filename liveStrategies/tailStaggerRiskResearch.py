import argparse
import json
import pathlib

import pandas as pd

import tailStaggerResearch as stagger


def policies():
    return [dict(name=f'{method}-{depth}-{anchorBudget}-{shiftBudget}-{maxPositions}',method=method,depth=depth,cooldown=cooldown,anchorBudget=anchorBudget,shiftBudget=shiftBudget,maxPositions=maxPositions)
            for method,depth,cooldown in (('earliest',14,36),('anchorRescue',14,36),('earliest',12,12))
            for anchorBudget,shiftBudget,maxPositions in ((400,100,3),(400,200,3),(400,300,2),(350,250,3),(300,300,3),(400,400,2))]


def evaluate(raw,events,policy,period):
    left,right=map(int,raw.time.searchsorted([pd.Timestamp(value,tz='UTC') for value in period]))
    def allocation(decision,coin):
        return policy['shiftBudget'] if decision%3 else policy['anchorBudget']
    return {name:stagger.replay(raw,events,left,right,delay,cost,maxPositions=policy['maxPositions'],budgetFor=allocation)
            for name,(delay,cost) in stagger.base.scenarios.items()}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    options=parser.parse_args()
    raw=stagger.base.readHistory(options.history)
    configurations=policies()
    signals={depth:stagger.signalList(raw,depth) for depth in {policy['depth'] for policy in configurations}}
    original=stagger.selectEvents(signals[14],dict(method='anchor',cooldown=0))
    baseline=dict(name='Tail Bounce 14',method='anchor',depth=14,cooldown=0,anchorBudget=400,shiftBudget=400,maxPositions=2)
    baseline2026=evaluate(raw,original,baseline,stagger.base.periods['retrospective2026'])
    rows=[]
    for policy in configurations:
        events=stagger.selectEvents(signals[policy['depth']],policy)
        training=evaluate(raw,events,policy,stagger.base.periods['train'])
        validation=evaluate(raw,events,policy,stagger.base.periods['validation'])
        rank=stagger.base.rank(training,validation)
        riskScore=round(rank['weakestNetWithoutBestEntryDay']-2*rank['maximumDrawdownPct'],6)
        row=dict(policy=policy,train=training,validation=validation,rank=rank,riskScore=riskScore)
        rows.append(row)
        print(json.dumps(row),flush=True)
    selected=max(rows,key=lambda row:(row['rank']['qualified'],row['riskScore']))
    for row in rows:
        policy=row['policy']
        row['retrospective2026']=evaluate(raw,stagger.selectEvents(signals[policy['depth']],policy),policy,stagger.base.periods['retrospective2026'])
    reference=baseline2026['stress']
    stress=selected['retrospective2026']['stress']
    eligible=selected['rank']['qualified'] and all(metrics['trades']>=10 and metrics['maxDrawdownPct']<=20 and metrics['netWithoutBestEntryDay']>0 and (metrics['profitFactor'] is None or metrics['profitFactor']>=1.1) for metrics in selected['retrospective2026'].values()) and stress['netPnl']>reference['netPnl'] and stress['maxDrawdownPct']<=reference['maxDrawdownPct'] and stress['trades']>=reference['trades']
    report=dict(method='Separate allocation for anchor and shifted signals; rank on 2025 only by worst profit excluding best day minus twice max marked drawdown; prior retrospective informed research design',assets=raw.names,periods=stagger.base.periods,baseline14=baseline2026,selected=selected,eligibleForPaperReview=eligible,qualifiedCount=sum(row['rank']['qualified'] for row in rows),rows=rows)
    options.output.parent.mkdir(exist_ok=True,parents=True)
    options.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:value for key,value in report.items() if key!='rows'}),flush=True)


if __name__=='__main__':
    main()
