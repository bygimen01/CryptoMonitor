import itertools
import json
import pathlib
import sys

import numpy as np
import pandas as pd

from betaSpreadVariants import load, prepare, enriched, makeCandidates, replay, periods, frictions, qualifies


def shadowGate(history, candidates, window, minimum, hold):
    gated = []
    for candidate in candidates:
        length = len(candidate['score'])
        realized = np.zeros(length)
        counts = np.zeros(length)
        for observed in range(11, length - hold - 2, 12):
            if not np.isfinite(candidate['score'][observed]):
                continue
            opened = observed + 2
            closed = opened + hold
            ratio = candidate['hedge'][observed]
            direction = candidate['direction'][observed]
            profit = 0.
            for asset, side, budget in zip((candidate['first'], candidate['second']), (direction, -direction), (1 / (1 + ratio), ratio / (1 + ratio))):
                prices = history[asset]['perp']
                entry = prices[opened, 0] * (1 + side * .003)
                exitPrice = prices[closed, 0] * (1 - side * .003)
                quantity = side * budget / entry
                profit += quantity * (exitPrice - entry) - .0005 * (budget + abs(quantity) * exitPrice)
                profit -= quantity * np.dot(history[asset]['mark'][opened+1:closed+1, 0], history[asset]['funding'][opened+1:closed+1])
            realized[closed] = profit
            counts[closed] = 1.
        trailingProfit = pd.Series(realized).rolling(window * 24, min_periods=1).sum().to_numpy()
        trailingCount = pd.Series(counts).rolling(window * 24, min_periods=1).sum().to_numpy()
        eligible = (trailingCount >= minimum) & (trailingProfit > 0)
        gated.append(dict(candidate, score=np.where(eligible, candidate['score'], -np.inf)))
    return gated


def main():
    directory = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path('carryData')
    index, history = load(directory)
    pairs, features = prepare(history)
    features = enriched(history, pairs, features)
    results = []
    for family, threshold, hold, window, minimum in itertools.product(('reversion', 'momentum'), (1.5, 2.5), (48, 96), (60, 120), (3, 6)):
        policy = dict(stage='entryConfirmation', family=family, window=168 if family == 'reversion' else 336, horizon=24 if family == 'reversion' else 72, threshold=threshold, hold=hold, stability=.50, shadowWindow=window, shadowMinimum=minimum)
        candidates = shadowGate(history, makeCandidates(pairs, features, policy), window, minimum, hold)
        scores = {scenario: {name: replay(index, history, candidates, policy, period, friction, int(scenario == 'stress')) for name, period in periods.items()} for scenario, friction in frictions.items()}
        results.append(dict(policy=policy, scores=scores))
    selected = {}
    for family in ('reversion', 'momentum'):
        group = [result for result in results if result['policy']['family'] == family]
        training = [result for result in group if qualifies(result['scores']['stress']['train'], 1, 12)]
        best = max(training or group, key=lambda result: result['scores']['stress']['train']['returnPct'])
        selected[family] = dict(result=best, passed=bool(training) and qualifies(best['scores']['stress']['validation'], 1, 12) and qualifies(best['scores']['stress']['retrospective'], 3, 24), trainingPassed=len(training))
    output = dict(configurations=len(results), periods=periods, selected=selected, results=results)
    outputPath = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else pathlib.Path('betaSpreadShadowGateResults.json')
    outputPath.write_text(json.dumps(output, indent=2, default=float))
    for name, value in selected.items():
        print(name, value['passed'], value['trainingPassed'], [value['result']['scores']['stress'][period]['returnPct'] for period in periods], value['result']['scores']['stress']['retrospective']['maxDrawdownPct'], value['result']['scores']['stress']['retrospective']['trades'])


if __name__ == '__main__':
    main()
