import argparse
import json
import pathlib

import selectorMonitor as selector

strategy = 'Tail Bounce 14 priceCap'
accountName = 'Tail Bounce 14 priceCap 400'
positionBudget = 400.
stateFile = 'tail14State.json'
balanceFolder = 'tail14Balances'
policyFile = 'tail14Policy.json'
branch = 'live-tail14-data'
originalUpdateIndicator = selector.live.updateIndicator


def updateIndicator(indicator, candle):
    timestamp, opening, high, low, close, volume = candle
    closes = indicator['recentCloses']
    volumes = indicator['recentVolumes']
    depth = 1 - low / max(closes[-48:]) if len(closes) >= 48 else None
    mask = bool(depth is not None and len(volumes) >= 96 and depth >= .14 and
                (close - low) / max(high - low, 1e-14) >= .65 and close > low * 1.01 and
                volume > sum(volumes[-96:]) / 96 * 3)
    liquid = len(volumes) >= 95 and sum(volumes[-95:]) + volume >= 2e6 and volume > 0
    triggered = liquid and mask and not indicator.get('previousTail14', False)
    originalUpdateIndicator(indicator, candle)
    indicator['previousTail14'] = mask
    return {'Tail Bounce 12': depth} if triggered else {}


def configure():
    selector.accountName = accountName
    selector.live.size = positionBudget
    selector.live.updateIndicator = updateIndicator
    selector.policyRules = dict(selector.policyRules, **{strategy: (.02, 96, True)})
    selector.configuration = dict(selector.configuration, positionBudget=positionBudget, maxPositions=2,
                                  selection='fixed Tail Bounce 14 priceCap research candidate', tailDepthPct=14)


def readPolicy(path, timestamp):
    try:
        if not path.exists():
            return dict(status='missing', selected='CASH')
        policy = json.loads(path.read_text())
        expected = dict(schemaVersion=1, mode='paper', status='fixed', selected=strategy, positionBudget=positionBudget,
                        maxPositions=2, tailDepthPct=14, target=.02, holdBars=96, entryCap=.005)
        if any(policy.get(key) != value for key, value in expected.items()):
            raise ValueError('Invalid fixed strategy configuration')
        if selector.parseTime(policy['effectiveFrom']) > timestamp:
            return dict(status='notStarted', selected='CASH')
        return policy
    except Exception as error:
        return dict(status='invalid', selected='CASH', error=str(error))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', type=pathlib.Path, required=True)
    parser.add_argument('--minutes', type=int, default=0)
    parser.add_argument('--interval', type=int, default=60)
    parser.add_argument('--persistGit', action='store_true')
    options = parser.parse_args()
    if options.minutes < 0 or options.interval < 10:
        parser.error('Invalid duration or interval')
    configure()
    selector.run(options.directory, options.minutes, options.interval, options.persistGit,
                 stateFile, balanceFolder, policyFile, branch, readPolicy)


if __name__ == '__main__':
    main()
