import argparse
import json
import pathlib

import selectorMonitor as selector

strategy='Tail Bounce 12 priceCap'
accountName='Tail Bounce 12 priceCap 400'
positionBudget=400.
stateFile='bestRiskState.json'
balanceFolder='bestRiskBalances'
policyFile='bestRiskPolicy.json'
branch='live-best-risk-data'


def configure():
    selector.accountName=accountName
    selector.live.size=positionBudget
    selector.configuration=dict(selector.configuration,positionBudget=positionBudget,
                                selection='fixed Tail Bounce 12 priceCap; strongest stressed historical result with 400 USDT positions')


def readPolicy(path,timestamp):
    try:
        if not path.exists():
            return dict(status='missing',selected='CASH')
        policy=json.loads(path.read_text())
        if policy['schemaVersion']!=1 or policy['status']!='fixed' or policy['selected']!=strategy or policy['positionBudget']!=positionBudget:
            raise ValueError('Invalid fixed strategy configuration')
        if selector.parseTime(policy['effectiveFrom'])>timestamp:
            return dict(status='notStarted',selected='CASH')
        return policy
    except Exception as error:
        return dict(status='invalid',selected='CASH',error=str(error))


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
