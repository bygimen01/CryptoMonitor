import argparse
import pathlib

import pandas as pd

import legacyReplay as legacy

positionBudgets=(300.,330.,350.,400.,450.)
scenarios=((0,.0005),(1,.0015))


def choosePlans(bars,raw,groups):
    plans=[]
    diagnostics=[]
    legacy.size=300.
    boundaries=list(pd.date_range(legacy.firstTest,legacy.end,freq='QS'))+[legacy.end]
    for begin,stop in zip(boundaries,boundaries[1:]):
        left,middle,right=bars.time.searchsorted([begin-pd.Timedelta(days=180),begin-pd.Timedelta(days=90),begin])
        eligible=[]
        for name in legacy.policies:
            halves=[legacy.stats(legacy.episode(raw,bars,groups,lambda current:name,beginIndex,endIndex,1,.0015))
                    for beginIndex,endIndex in ((left,middle),(middle,right))]
            passed=all(half['net']>0 and half['trades']>=3 and half['maxDrawdownPct']<=20 for half in halves)
            score=min(half['net'] for half in halves)
            diagnostics.append(dict(testStart=begin.isoformat(),candidate=name,eligible=passed,score=score,
                                    firstNet=halves[0]['net'],secondNet=halves[1]['net'],
                                    firstTrades=halves[0]['trades'],secondTrades=halves[1]['trades'],
                                    firstDrawdown=halves[0]['maxDrawdownPct'],secondDrawdown=halves[1]['maxDrawdownPct']))
            if passed:
                eligible.append((score,name))
        selected=sorted(eligible,key=lambda candidate:(-candidate[0],candidate[1]))[0][1] if eligible else None
        plans.append((right,bars.time.searchsorted(stop),selected))
    return plans,diagnostics


def runSelector(raw,bars,groups,plans,delay,slippage):
    account=None
    quarters=[]
    for number,(left,right,selected) in enumerate(plans):
        initial=legacy.capital if account is None else account['equity'][-1][1]
        account=legacy.episode(raw,bars,groups,lambda current:selected,left,right,delay,slippage,
                               number==len(plans)-1,account)
        quarters.append(dict(start=bars.time[left].isoformat(),end=(bars.time[right-1]+pd.Timedelta(minutes=15)).isoformat(),
                             selected=selected or 'CASH',startEquity=initial,endEquity=account['equity'][-1][1],net=account['equity'][-1][1]-initial))
    return account,quarters


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,required=True)
    parser.add_argument('--output',type=pathlib.Path,required=True)
    options=parser.parse_args()
    raw=legacy.readHistory(options.directory)
    bars=legacy.aggregate(raw,15)
    groups=legacy.buildSignals(bars)
    legacy.prefixAudit(bars,groups)
    plans,diagnostics=choosePlans(bars,raw,groups)
    options.output.mkdir(exist_ok=True,parents=True)
    results=[]
    quarters=[]
    trades=[]
    for budget in positionBudgets:
        legacy.size=budget
        for delay,slippage in scenarios:
            account,folds=runSelector(raw,bars,groups,plans,delay,slippage)
            result=dict(strategy='quarterlySelector',period='forwardWindow',positionBudget=budget,delayMinutes=delay*5,
                        slippage=slippage,**legacy.stats(account))
            results.append(result)
            quarters.extend(dict(positionBudget=budget,delayMinutes=delay*5,slippage=slippage,**fold) for fold in folds)
            trades.extend(dict(positionBudget=budget,delayMinutes=delay*5,slippage=slippage,**trade) for trade in account['trades'])
            print(result,flush=True)
            for name in legacy.policies:
                left,right=bars.time.searchsorted([legacy.firstTest,legacy.end])
                account=legacy.episode(raw,bars,groups,lambda current:name,left,right,delay,slippage)
                result=dict(strategy=name,period='forwardWindow',positionBudget=budget,delayMinutes=delay*5,
                            slippage=slippage,**legacy.stats(account))
                results.append(result)
                print(result,flush=True)
    pd.DataFrame(results).to_csv(options.output/'riskSummary.csv',index=False)
    pd.DataFrame(quarters).to_csv(options.output/'riskQuarters.csv',index=False)
    pd.DataFrame(trades).to_csv(options.output/'riskSelectorTrades.csv',index=False)
    pd.DataFrame(diagnostics).to_csv(options.output/'riskSelection.csv',index=False)


if __name__=='__main__':
    main()
