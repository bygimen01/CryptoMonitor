import itertools
import json
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'fundingResearch'))
from fundingCarryResearch import load

periods = {'train': ('2025-03-01', '2025-07-01'), 'validation': ('2025-07-01', '2026-01-01'), 'retrospective': ('2026-01-01', '2026-12-01')}
capital = 1000.
fee = .0005
frictions = {'normal': .001, 'stress': .003}

def prepare(history):
    pairs = list(itertools.combinations(history, 2))
    features = {}
    for first, second in pairs:
        firstLog = pd.Series(np.log(history[first]['perp'][:, 3]))
        secondLog = pd.Series(np.log(history[second]['perp'][:, 3]))
        firstReturn, secondReturn = firstLog.diff(), secondLog.diff()
        for window in (168, 336):
            hedge = (firstReturn.rolling(window).cov(secondReturn) / secondReturn.rolling(window).var()).shift(1)
            correlation = firstReturn.rolling(window).corr(secondReturn).shift(1)
            for horizon in (24, 72):
                gap = firstLog.diff(horizon) - hedge * secondLog.diff(horizon)
                deviation = gap.shift(1).rolling(window).std().clip(lower=.003)
                score = gap / deviation
                features[first, second, window, horizon] = np.column_stack([hedge, correlation, gap, score])
    return pairs, features

def signals(pairs, features, policy):
    candidates = []
    for first, second in pairs:
        hedge, correlation, gap, score = features[first, second, policy['window'], policy['horizon']].T
        valid = (hedge >= .35) & (hedge <= 2.5) & (correlation >= .65) & (np.abs(gap) >= .02) & (np.abs(score) >= policy['threshold'])
        direction = np.sign(gap) * (-1 if policy['family'] == 'reversion' else 1)
        candidates.append((first, second, hedge, direction, np.where(valid, np.abs(score), -np.inf)))
    return candidates

def replay(index, history, candidates, policy, period, friction):
    first, last = map(lambda value: int(index.searchsorted(pd.Timestamp(value, tz='UTC'))), period)
    balance = peak = capital
    drawdown = fees = funding = 0.
    profits = []
    position = None
    marginStress = 0
    for hour in range(first, last):
        exited = False
        if position is not None:
            legs, opened, entryFee, received = position
            payment = sum(-quantity * history[asset]['mark'][hour, 0] * history[asset]['funding'][hour] for asset, quantity, entry in legs)
            funding += payment
            balance += payment
            received += payment
            position = (legs, opened, entryFee, received)
            openPnl = sum(quantity * (history[asset]['perp'][hour, 0] - entry) for asset, quantity, entry in legs)
            if hour - opened >= policy['hold'] or openPnl <= -20 or openPnl >= 20 or hour == last - 1:
                exitFee = 0.
                realized = 0.
                for asset, quantity, entry in legs:
                    price = history[asset]['perp'][hour, 0] * (1 - np.sign(quantity) * friction)
                    realized += quantity * (price - entry)
                    exitFee += abs(quantity) * price * fee
                balance += realized - exitFee
                fees += exitFee
                profits.append(realized + received - entryFee - exitFee)
                position = None
                exited = True
        if position is None and not exited and hour % 12 == 0 and hour < last - 1 and balance > 500:
            selected = max(candidates, key=lambda candidate: candidate[4][hour-1])
            firstAsset, secondAsset, hedge, direction, score = selected
            if np.isfinite(score[hour-1]):
                ratio = hedge[hour-1]
                side = direction[hour-1]
                gross = min(400., balance * .4)
                budgets = (gross / (1 + ratio), gross * ratio / (1 + ratio))
                legs = []
                entryFee = 0.
                for asset, sign, budget in zip((firstAsset, secondAsset), (side, -side), budgets):
                    price = history[asset]['perp'][hour, 0] * (1 + sign * friction)
                    quantity = sign * budget / price
                    legs.append((asset, quantity, price))
                    entryFee += budget * fee
                balance -= entryFee
                fees += entryFee
                position = (legs, hour, entryFee, 0.)
        equity = balance
        worst = balance
        if position is not None:
            for asset, quantity, entry in position[0]:
                close = history[asset]['perp'][hour, 3] * (1 - np.sign(quantity) * friction)
                adverse = history[asset]['mark'][hour, 2 if quantity > 0 else 1]
                equity += quantity * (close - entry) - abs(quantity) * close * fee
                worst += quantity * (adverse - entry) - abs(quantity) * adverse * fee
            grossMark = sum(abs(quantity) * history[asset]['mark'][hour, 3] for asset, quantity, entry in position[0])
            if worst <= .02 * grossMark:
                marginStress += 1
                break
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak * 100)
    return dict(returnPct=round((balance / capital - 1) * 100, 4), maxDrawdownPct=round(drawdown, 4), trades=len(profits), wins=sum(value > 0 for value in profits).item() if profits else 0, fees=round(fees, 4), funding=round(funding, 4), withoutBest=round(sum(profits) - max(profits, default=0), 4), marginStress=marginStress)

def qualifies(result, minimumReturn, minimumTrades):
    return bool(result['returnPct'] >= minimumReturn and result['maxDrawdownPct'] <= 15 and result['trades'] >= minimumTrades and result['withoutBest'] > 0 and result['marginStress'] == 0)

def main():
    directory = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path('carryData')
    index, history = load(directory)
    pairs, features = prepare(history)
    policies = [dict(family=family, window=window, horizon=horizon, threshold=threshold, hold=hold) for family, window, horizon, threshold, hold in itertools.product(('reversion', 'momentum'), (168, 336), (24, 72), (1.5, 2.5), (48, 96, 168))]
    results = []
    for policy in policies:
        candidates = signals(pairs, features, policy)
        scores = {scenario: {name: replay(index, history, candidates, policy, period, friction) for name, period in periods.items()} for scenario, friction in frictions.items()}
        results.append(dict(policy=policy, scores=scores))
    selected = {}
    for family in ('reversion', 'momentum'):
        group = [result for result in results if result['policy']['family'] == family]
        training = [result for result in group if qualifies(result['scores']['stress']['train'], 1, 12)]
        best = max(training or group, key=lambda result: result['scores']['stress']['train']['returnPct'])
        selected[family] = dict(result=best, passed=bool(training) and qualifies(best['scores']['stress']['validation'], 1, 12) and qualifies(best['scores']['stress']['retrospective'], 3, 24), trainingPassed=len(training))
    output = dict(configurations=len(policies), periods=periods, selected=selected, results=results)
    outputPath = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else pathlib.Path('betaSpreadResults.json')
    outputPath.write_text(json.dumps(output, indent=2, default=float))
    print(json.dumps(selected, indent=2, default=float))

if __name__ == '__main__':
    main()
