import argparse
import json
import pathlib

import pandas as pd

import adaptiveReboundResearch as adaptive
import coinAdaptiveResearch as replay
import pulseRules as rules


thresholds=(.004,.006,.009)
lookbacks=(3,6)
periods=dict(selection=('2025-07-01','2026-01-01'),retrospective=('2026-01-01','2026-12-29'))


def monthlyPeriods():
    start=pd.Timestamp('2025-06-01')
    cutoff=pd.Timestamp(periods['retrospective'][1])
    while start<cutoff:
        end=min(start+pd.DateOffset(months=1),cutoff)
        yield start.strftime('%Y-%m-%d'),end.strftime('%Y-%m-%d')
        start=end


def trainingPeriod(month,lookback):
    start=pd.Timestamp(month[0])-pd.DateOffset(months=lookback)
    return start.strftime('%Y-%m-%d'),month[0]


def evaluateEvents(history,events,period,scenario):
    first,last=replay.indexes(*period)
    spread=rules.normalHalfSpread if scenario=='normal' else rules.stressHalfSpread
    oldBudget,oldPositions=replay.rules.positionBudget,replay.rules.maxPositions
    try:
        replay.rules.positionBudget=adaptive.positionBudget
        replay.rules.maxPositions=adaptive.maxPositions
        return replay.replay(history,events,first,last,spread)
    finally:
        replay.rules.positionBudget=oldBudget
        replay.rules.maxPositions=oldPositions


def policies():
    return [dict(lookbackMonths=lookback,model=model,threshold=threshold,veto=veto) for lookback in lookbacks for model in ('linear','tree') for threshold in thresholds for veto in (False,True)]


def keyFor(policy):
    return policy['lookbackMonths'],policy['model'],policy['threshold'],policy['veto']


def acceptedMonth(previous):
    return previous is not None and previous['trades']>=5 and previous['netPnl']>0 and replay.profitFactorEnough(previous,1.05)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    options=parser.parse_args()
    history,candidates=adaptive.loadData(options.history)
    profile=adaptive.profiles[1]
    configurations=policies()
    collected={keyFor(policy):{period:{'normal':[],'stress':[]} for period in periods} for policy in configurations}
    monthDetails={keyFor(policy):[] for policy in configurations}
    prior={}
    for month in monthlyPeriods():
        section='selection' if periods['selection'][0]<=month[0]<periods['selection'][1] else 'retrospective' if month[0]>=periods['retrospective'][0] else None
        testRows={scenario:[adaptive.eventRows(asset,history[asset],features,profile,month,scenario) for asset,features in candidates.items()] for scenario in ('normal','stress')}
        for lookback in lookbacks:
            training=trainingPeriod(month,lookback)
            trainRows=[adaptive.eventRows(asset,history[asset],features,profile,training,'stress') for asset,features in candidates.items()]
            models,observations=adaptive.fitModels(trainRows)
            for modelName,model in models.items():
                for threshold in thresholds:
                    events={scenario:adaptive.eventsFrom(records,model,threshold) for scenario,records in testRows.items()}
                    stressMetrics=evaluateEvents(history,events['stress'],month,'stress')
                    identity=(lookback,modelName,threshold)
                    allowed=acceptedMonth(prior.get(identity))
                    for veto in (False,True):
                        key=(*identity,veto)
                        active=not veto or allowed
                        if section is not None and active:
                            for scenario in events:
                                collected[key][section][scenario].extend(events[scenario])
                        monthDetails[key].append(dict(period=month,training=training,observations=observations,active=active,shadowStressPnl=stressMetrics['netPnl'],shadowStressTrades=stressMetrics['trades']))
                    prior[identity]=stressMetrics
        print(f'Completed {month[0]} through {month[1]}',flush=True)
    rows=[]
    for policy in configurations:
        key=keyFor(policy)
        metrics={section:{scenario:evaluateEvents(history,events,periods[section],scenario) for scenario,events in scenarios.items()} for section,scenarios in collected[key].items()}
        qualified=all(adaptive.passes(value,6) for value in metrics['selection'].values())
        score=min(value['netPnl'] for value in metrics['selection'].values())-3*max(value['maxDrawdownPct'] for value in metrics['selection'].values())
        rows.append(dict(policy=policy,selection=metrics['selection'],retrospective=metrics['retrospective'],selectionQualified=qualified,score=round(score,6),months=monthDetails[key]))
    selected=max(rows,key=lambda row:(row['selectionQualified'],min(value['trades'] for value in row['selection'].values())>=120,row['score']))
    eligible=selected['selectionQualified'] and all(adaptive.passes(value,12) for value in selected['retrospective'].values())
    report=dict(method='Monthly model refit using only previous 3 or 6 months with matured labels. Fixed patient ATR exit profile. Optional previous month out-of-sample shadow PnL veto. Continuous portfolio replay without monthly equity resets; entries near monthly end excluded to ensure exits remain within interval. Research design informed by prior 2025/2026 experiments; retrospective, not independent holdout.',periods=periods,assets=sorted(history),startingCapital=1000,positionBudget=adaptive.positionBudget,selected=selected,qualifiedCount=sum(row['selectionQualified'] for row in rows),eligibleForPaperReview=eligible,rows=rows)
    options.output.parent.mkdir(exist_ok=True,parents=True)
    options.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:value for key,value in report.items() if key!='rows'},indent=2),flush=True)


if __name__=='__main__':
    main()
