import argparse
import json
import pathlib

from fundingAdaptiveResearch import carryProfiles, carryReplay, sentimentProfiles, sentimentReplay, sentimentSignals, prepare
from fundingCarryResearch import load, periods, scenarios

def sweep(index,history,profiles,replay,minimumTrades,maximumDrawdown,costs):
    calibration = []
    for profileIndex,profile in enumerate(profiles):
        extra={'signals':sentimentSignals(history,profile)} if replay is sentimentReplay else {}
        results={scenario:replay(index,history,*periods['calibration'],profile,friction,**extra) for scenario,friction in costs.items()}
        calibration.append(dict(policy=profile,results=results))
        if (profileIndex+1)%36==0:
            print(f'{replay.__name__} {profileIndex+1}/{len(profiles)}',flush=True)
    def passes(result, minReturn, minTrades):
        return result['returnPct'] is not None and result['returnPct']>=minReturn and result['trades']>=minTrades and result['maxDrawdownPct']<=maximumDrawdown and result['liquidations']==0
    eligible=[row for row in calibration if all(passes(result,.5,minimumTrades) for result in row['results'].values())]
    rank=lambda row:row['results']['stress']['netPnl'] if row['results']['stress']['netPnl'] is not None else -1e9
    selected=max(eligible or calibration,key=rank)
    policy=selected['policy']
    result=dict(policy=policy,calibration=selected['results'])
    for period in ('validation','retrospective'):
        result[period]={scenario:replay(index,history,*periods[period],policy,friction) for scenario,friction in costs.items()}
    qualified=bool(eligible) and all(passes(value,1. if period=='retrospective' else .5,minimumTrades*2 if period=='retrospective' else minimumTrades) for period in periods for value in result[period].values())
    return dict(qualified=qualified,eligibleCalibration=len(eligible),profileCount=len(profiles),costs=costs,candidate=result,calibrationResults=calibration)

def main(directory):
    index,history=load(directory)
    prepare(history)
    report=dict(method='Frozen profile selected on the first half of 2025 only with stressed fees/friction; test second half and Jan-Nov 2026. Cheaper friction is hypothetical, not measured exchange liquidity. Same fees in both cases.',carry=sweep(index,history,carryProfiles,carryReplay,1,10.,scenarios),sentiment=sweep(index,history,sentimentProfiles,sentimentReplay,10,15.,scenarios),carryLowerFriction=sweep(index,history,carryProfiles,carryReplay,1,10.,dict(normal=.0003,stress=.0015)))
    pathlib.Path('fundingFixedTuningResults.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    for name,value in report.items():
        if isinstance(value,dict):
            print(name,json.dumps({key:item for key,item in value.items() if key!='calibrationResults'},indent=2),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,default=pathlib.Path('carryData'))
    main(parser.parse_args().directory)
