import argparse
import json
import pathlib

import selectorMonitor as selector
import tail14Monitor as tail14

strategy='Tail Bounce 14 priceCap'
accountName='Tail Bounce 14 Market Panic 100-200'
branch='live-tail14-panic-data'
stateFile='tail14PanicState.json'
balanceFolder='tail14PanicBalances'
policyFile='tail14PanicPolicy.json'
effectiveFrom='2027-01-02T00:00:00+00:00'
originalOpenPositions=selector.openPositions
policy=dict(schemaVersion=1,mode='paper',status='exploratoryLowFrequency',selected=strategy,effectiveFrom=effectiveFrom,tailDepthPct=14,normalPositionBudget=100.,panicPositionBudget=200.,marketPanicThreshold=-.02,marketLookbackHours=4,maxPositions=3,target=.02,holdBars=96,entryCap=.005)


def budgetForSignal(indicator,timestamp):
    closes=indicator.get('recentCloses',[])
    if indicator.get('lastClose')!=timestamp or len(closes)<17 or min(closes[-17:])<=0:
        return None
    return policy['panicPositionBudget'] if closes[-1]/closes[-17]-1<=policy['marketPanicThreshold'] else policy['normalPositionBudget']


def readPolicy(path,timestamp):
    try:
        if not path.exists():
            return dict(status='missing',selected='CASH')
        current=json.loads(path.read_text())
        if any(current.get(key)!=value for key,value in policy.items()):
            raise ValueError('Unexpected frozen policy')
        if timestamp<selector.parseTime(effectiveFrom):
            return dict(status='notStarted',selected='CASH')
        return current
    except Exception as error:
        return dict(status='invalid',selected='CASH',error=str(error))


def openPositions(state,signals,getBook,exited):
    if state['policy']['selected']!=strategy:
        return
    indicator=state['indicators'].get('BTC',{})
    for candidate in sorted(signals.get('Tail Bounce 12',[]),key=lambda item:(-item[0],item[1])):
        depth,asset,timestamp,signalClose=candidate
        budget=budgetForSignal(indicator,timestamp)
        if budget is None:
            selector.live.event(state,'SKIP',selector.live.nowMs(),asset=asset,strategy=strategy,signalTime=selector.live.utc(timestamp),reason='Missing synchronized BTC history')
            continue
        previousSize=selector.live.size
        try:
            selector.live.size=budget
            originalOpenPositions(state,{'Tail Bounce 12':[candidate]},getBook,exited)
        finally:
            selector.live.size=previousSize


def configure():
    tail14.configure()
    selector.accountName=accountName
    selector.live.size=policy['panicPositionBudget']
    selector.configuration=dict(selector.configuration,positionBudget=policy['panicPositionBudget'],normalPositionBudget=policy['normalPositionBudget'],marketPanicThreshold=policy['marketPanicThreshold'],marketLookbackHours=policy['marketLookbackHours'],maxPositions=policy['maxPositions'],selection='Exploratory low-frequency Tail Bounce 14 price cap, dynamic BTC panic allocation')
    selector.openPositions=openPositions


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,required=True)
    parser.add_argument('--minutes',type=int,default=0)
    parser.add_argument('--interval',type=int,default=60)
    parser.add_argument('--persistGit',action='store_true')
    options=parser.parse_args()
    if options.minutes<0 or options.interval<10:
        parser.error('Invalid duration or interval')
    configure()
    selector.run(options.directory,options.minutes,options.interval,options.persistGit,stateFile,balanceFolder,policyFile,branch,readPolicy)


if __name__=='__main__':
    main()
