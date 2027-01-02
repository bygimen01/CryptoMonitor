import argparse
import itertools
import json
import pathlib

import numpy as np

from multiRegimeResearch import capital,loadSpot,periods,scenarios,passes,interval
from multiRegimeSwing import prepareSwing,profilesList,replay

def rolling(values,window):
    cumulative=np.r_[0,np.cumsum(values)]
    ends=np.arange(len(values))
    starts=np.maximum(0,ends-window)
    return cumulative[ends]-cumulative[starts]

def scoresFor(shadows,days,strict):
    window=days*24
    scores=[]
    for shadow in shadows:
        equity=shadow['equity']
        available=np.isfinite(equity)
        filled=np.where(available,equity,capital)
        delta=np.r_[0,np.diff(filled)]
        total=rolling(delta,window)
        recent=rolling(delta,window//2)
        counts=rolling(shadow['counts'],window)
        recentCounts=rolling(shadow['counts'],window//2)
        history=rolling(available.astype(int),window)
        if strict:
            score=np.where((history==window)&(recent>0)&(total-recent>0)&(counts>=4)&(recentCounts>=1)&(counts-recentCounts>=1),np.minimum(recent,total-recent),-np.inf)
        else:
            score=np.where((history==window)&(total>0)&(recent>-.005*capital)&(counts>=3),total-.5*np.maximum(0,-recent),-np.inf)
        if shadow['liquidations']:
            score[shadow['failedHour']+1:]=-np.inf
        scores.append(score)
    return np.stack(scores,axis=1)

def decisions(index,profiles,scores,configuration):
    hours=len(index)
    choices=np.full(hours,-1,dtype=int)
    current=-1
    selectedMask=np.array([configuration['derivatives'] or (not profile['shorts'] and profile['rangeMode']!='carry') for profile in profiles])
    cadence=configuration['cadenceDays']*24
    for hour in range(hours):
        if hour%cadence==1:
            row=np.where(selectedMask,scores[hour],-np.inf)
            choice=int(np.argmax(row))
            current=choice if np.isfinite(row[choice]) else -1
        choices[hour]=current
    return choices

def run(directory):
    index,history=loadSpot(directory)
    features=prepareSwing(history)
    profiles=profilesList()
    shadows=[]
    for counter,profile in enumerate(profiles,1):
        shadows.append(replay(index,history,features,'2025-02-01','2026-12-01',profile,scenarios['stress'],trace=True))
        if counter%12==0:
            print(f'Shadow {counter}/{len(profiles)}',flush=True)
    configurations=[dict(days=days,strict=strict,cadenceDays=cadence,derivatives=derivatives) for days,strict,cadence,derivatives in itertools.product((30,60,90),(False,True),(7,30),(False,True))]
    scoreCache={(days,strict):scoresFor(shadows,days,strict) for days,strict in itertools.product((30,60,90),(False,True))}
    rows=[]
    def evaluate(config,period):
        chosen=decisions(index,profiles,scoreCache[config['days'],config['strict']],config)
        selector=lambda hour:profiles[chosen[hour]] if chosen[hour]>=0 else None
        first,last=interval(index,*periods[period])
        distinct=set(chosen[first:last].tolist())
        result={scenario:replay(index,history,features,*periods[period],selector,friction) for scenario,friction in scenarios.items()}
        return result,dict(activePct=float((chosen[first:last]>=0).mean()*100),distinctProfiles=len(distinct-{-1}),switches=int(np.count_nonzero(np.diff(chosen[first:last]))))
    for config in configurations:
        results,selection=evaluate(config,'calibration')
        rows.append(dict(policy=config,calibration=results,calibrationSelection=selection))
    eligible=[row for row in rows if all(passes(result,'calibration') for result in row['calibration'].values())]
    selected=max(eligible or rows,key=lambda row:row['calibration']['stress']['returnPct'] if row['calibration']['stress']['returnPct'] is not None else -1e9)
    for period in ('validation','retrospective'):
        selected[period],selected[period+'Selection']=evaluate(selected['policy'],period)
    selected['qualified']=bool(eligible) and all(passes(result,period) for period in periods for result in selected[period].values())
    report=dict(method='Each of 72 stressed swing shadow accounts runs independently. Selector uses trailing realized/marked shadow equity changes and completed trades only, with strict two-half or positive-window gates; cash if no profile. Weekly or 30-day cadence; open positions retain their entry profile. No lookahead: rolling score excludes current hour. Outer selector parameters chosen on March-June 2025.',shadowProfiles=len(profiles),policyCount=len(rows),eligibleCalibration=len(eligible),periods=periods,candidate=selected,calibrationRows=rows)
    pathlib.Path('multiRegimeAdaptiveSwingResults.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    print(json.dumps(selected,indent=2),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,default=pathlib.Path('carryData'))
    run(parser.parse_args().directory)
