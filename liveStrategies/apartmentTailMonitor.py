import argparse
import pathlib

import selectorMonitor as selector

accountName = 'Tail Bounce 12 Market Panic'
strategy = 'Tail Bounce 12 priceCap'
branch = 'live-apartment-tail-data'
stateFile = 'apartmentTailState.json'
balanceFolder = 'apartmentTailBalances'
policyFile = 'apartmentTailPolicy.json'
effectiveFrom = '2027-01-01T00:00:00+00:00'
originalOpenPositions = selector.openPositions


def budgetForSignal(indicator, timestamp):
    closes = indicator.get('recentCloses', [])
    if indicator.get('lastClose') != timestamp or len(closes) < 17 or min(closes[-17:]) <= 0:
        return None
    change = closes[-1] / closes[-17] - 1
    return 300.0 if change <= -0.02 else 150.0


def readPolicy(path, timestamp):
    if timestamp < selector.parseTime(effectiveFrom):
        return dict(status='notStarted', selected='CASH')
    return dict(status='exploratoryPaper', selected=strategy, effectiveFrom=effectiveFrom)


def openPositions(state, signals, getBook, exited):
    if state['policy']['selected'] != strategy:
        return
    indicator = state['indicators'].get('BTC', {})
    for candidate in sorted(signals.get('Tail Bounce 12', []), key=lambda item: (-item[0], item[1])):
        depth, asset, timestamp, signalClose = candidate
        budget = budgetForSignal(indicator, timestamp)
        if budget is None:
            selector.live.event(state, 'SKIP', selector.live.nowMs(), strategy=strategy, asset=asset,
                                signalTime=selector.live.utc(timestamp), reason='Missing synchronized BTC history')
            continue
        previousSize = selector.live.size
        try:
            selector.live.size = budget
            originalOpenPositions(state, {'Tail Bounce 12': [candidate]}, getBook, exited)
        finally:
            selector.live.size = previousSize


def configure():
    selector.accountName = accountName
    selector.configuration = dict(selector.configuration, positionBudget=300.0, normalPositionBudget=150.0,
                                  maxPositions=3, marketPanicThreshold=-0.02, marketLookbackHours=4,
                                  selection='Exploratory Tail Bounce 12 with BTC panic allocation and price cap')
    selector.openPositions = openPositions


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
