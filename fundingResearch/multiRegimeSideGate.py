import argparse
import itertools
import json
import pathlib

import numpy as np

from multiRegimeResearch import loadSpot,periods,scenarios,passes
from multiRegimeSwing import prepareSwing,profilesList,replay

sideIndex={'long':0,'short':1,'pair':2}

def rolling(values,window):
    cumulative=np.vstack((np.zeros((1,values.shape[1])),np.cumsum(values,axis=0)))
    ends=np.arange(len(values))
    starts=np.maximum(0,ends-window)
    return cumulative[ends]-cumulative[starts]

def gateFor(shadow,days,mode):
    window=days*24
    pnl=rolling(shadow['sidePnl'],window)
    recent=rolling(shadow['sidePnl'],window//2)
    counts=rolling(shadow['sideCounts'],window)
    if mode=='confirm':
        allowed=(counts>=2)&(pnl>0)&(recent>=0)
    else:
        allowed=(counts<2)|((pnl>=-5)&(recent>=-10))
    if shadow['liquidations']:
        allowed[shadow['failedHour']+1:]=False
    return lambda hour,direction:bool(allowed[hour,sideIndex[direction]])

def run(directory):
    index,history=loadSpot(directory)
    features=prepareSwing(history)
    profiles=profilesList()
    chosenProfiles=[profile for profile in profiles if profile['rangeMode']=='cash' and (profile['fastHours'],profile['slowHours']) in ((72,336),(168,720))]
    rows=[]
    for profile in chosenProfiles:
        shadow=replay(index,history,features,'2025-02-01','2026-12-01',profile,scenarios['stress'],trace=True)
        for days,mode in itertools.product((30,60,90),('confirm','brake')):
            gate=gateFor(shadow,days,mode)
            scores={scenario:replay(index,history,features,*periods['calibration'],profile,friction,entryGate=gate) for scenario,friction in scenarios.items()}
            rows.append(dict(profile=profile,days=days,mode=mode,calibration=scores))
        if len(rows)%24==0:
            print(f'Calibration {len(rows)}/{len(chosenProfiles)*6}',flush=True)
    eligible=[row for row in rows if all(passes(result,'calibration') for result in row['calibration'].values())]
    selected=max(eligible or rows,key=lambda row:row['calibration']['stress']['returnPct'] if row['calibration']['stress']['returnPct'] is not None else -1e9)
    shadow=replay(index,history,features,'2025-02-01','2026-12-01',selected['profile'],scenarios['stress'],trace=True)
    gate=gateFor(shadow,selected['days'],selected['mode'])
    for period in ('validation','retrospective'):
        selected[period]={scenario:replay(index,history,features,*periods[period],selected['profile'],friction,entryGate=gate) for scenario,friction in scenarios.items()}
    selected['qualified']=bool(eligible) and all(passes(result,period) for period in periods for result in selected[period].values())
    report=dict(method='Independent direction-specific loss brake or positive confirmation using only previously closed trades from a stressed shadow swing account; never veto exits. Cash in range. Outer selection on calibration only.',policyCount=len(rows),eligibleCalibration=len(eligible),periods=periods,candidate=selected,calibrationRows=rows)
    pathlib.Path('multiRegimeSideGateResults.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    print(json.dumps(selected,indent=2),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,default=pathlib.Path('carryData'))
    run(parser.parse_args().directory)
