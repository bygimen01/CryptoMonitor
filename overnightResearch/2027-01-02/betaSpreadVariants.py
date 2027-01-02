import itertools
import json
import pathlib
import sys

import numpy as np
import pandas as pd

from betaSpreadResearch import load, prepare, periods, capital, fee, frictions, qualifies


def enriched(history, pairs, features):
    result = {}
    for first, second in pairs:
        for window, horizon in itertools.product((168, 336), (24, 72)):
            hedge, correlation, gap, score = features[first, second, window, horizon].T
            firstReturn = pd.Series(np.log(history[first]['perp'][:, 3])).diff()
            secondReturn = pd.Series(np.log(history[second]['perp'][:, 3])).diff()
            residual = firstReturn - pd.Series(hedge) * secondReturn
            volatility = residual.rolling(72).std().to_numpy() * np.sqrt(24)
            result[first, second, window, horizon] = dict(hedge=hedge, correlation=correlation, gap=gap, score=score, volatility=volatility, drift=pd.Series(gap).diff(6).to_numpy(), stability=pd.Series(hedge).pct_change(48).abs().to_numpy())
    return result


def makeCandidates(pairs, features, policy):
    result = []
    for first, second in pairs:
        values = features[first, second, policy['window'], policy['horizon']]
        hedge, correlation, gap, score, drift, stability = (values[key] for key in ('hedge', 'correlation', 'gap', 'score', 'drift', 'stability'))
        direction = np.sign(gap) * (-1 if policy['family'] == 'reversion' else 1)
        valid = (hedge >= .35) & (hedge <= 2.5) & (correlation >= .65) & (np.abs(gap) >= .02) & (np.abs(score) >= policy['threshold'])
        if policy['stage'] in ('entryConfirmation', 'combinedAdaptive'):
            valid &= (direction * drift > 0) & (stability <= policy['stability'])
        if policy['stage'] == 'combinedAdaptive':
            valid &= (correlation >= .75) & (np.abs(gap) / (1 + hedge) >= .012)
        result.append(dict(first=first, second=second, hedge=hedge, direction=direction, score=np.where(valid, np.abs(score), -np.inf), values=values))
    return result


def replay(index, history, candidates, policy, period, friction, delay):
    first, last = (int(index.searchsorted(pd.Timestamp(value, tz='UTC'))) for value in period)
    balance = peak = capital
    drawdown = fees = funding = 0.
    profits = []
    position = None
    marginStress = 0
    for hour in range(first, last):
        exited = False
        if position is not None:
            candidate, legs, opened, entryFee, received, initialGap, initialDirection, gross = position
            payment = sum(-quantity * history[asset]['mark'][hour, 0] * history[asset]['funding'][hour] for asset, quantity, entry in legs)
            funding += payment
            balance += payment
            received += payment
            position = (candidate, legs, opened, entryFee, received, initialGap, initialDirection, gross)
            openPnl = sum(quantity * (history[asset]['perp'][hour, 0] - entry) for asset, quantity, entry in legs)
            observed = hour - 1 - delay
            values = candidate['values']
            age = hour - opened
            signalExit = False
            if policy['stage'] in ('adaptiveExit', 'combinedAdaptive') and age >= 12:
                currentGap = values['gap'][observed]
                convergence = np.sign(initialGap) * currentGap <= np.abs(initialGap) * policy['exitFraction']
                momentumFade = initialDirection * values['drift'][observed] < 0 and np.abs(values['score'][observed]) < policy['threshold'] * policy['exitFraction']
                signalExit = bool(convergence if policy['family'] == 'reversion' else momentumFade) or values['correlation'][observed] < .50
            if age >= policy['hold'] or openPnl <= -.05 * gross or openPnl >= .05 * gross or signalExit or hour == last - 1:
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
        if position is None and not exited and hour % 12 == delay and hour < last - 1 and balance > 500:
            observed = hour - 1 - delay
            candidate = max(candidates, key=lambda value: value['score'][observed])
            if np.isfinite(candidate['score'][observed]):
                ratio = candidate['hedge'][observed]
                side = candidate['direction'][observed]
                gross = min(400., balance * .4)
                if policy['stage'] == 'combinedAdaptive':
                    volatility = candidate['values']['volatility'][observed]
                    if not np.isfinite(volatility):
                        continue
                    gross *= float(np.clip(.02 / max(.002, volatility), .35, 1.))
                budgets = (gross / (1 + ratio), gross * ratio / (1 + ratio))
                legs = []
                entryFee = 0.
                for asset, sign, budget in zip((candidate['first'], candidate['second']), (side, -side), budgets):
                    price = history[asset]['perp'][hour, 0] * (1 + sign * friction)
                    quantity = sign * budget / price
                    legs.append((asset, quantity, price))
                    entryFee += budget * fee
                balance -= entryFee
                fees += entryFee
                position = (candidate, legs, hour, entryFee, 0., candidate['values']['gap'][observed], side, gross)
        equity = worst = balance
        if position is not None:
            for asset, quantity, entry in position[1]:
                close = history[asset]['perp'][hour, 3] * (1 - np.sign(quantity) * friction)
                adverse = history[asset]['mark'][hour, 2 if quantity > 0 else 1]
                equity += quantity * (close - entry) - abs(quantity) * close * fee
                worst += quantity * (adverse - entry) - abs(quantity) * adverse * fee
            grossMark = sum(abs(quantity) * history[asset]['mark'][hour, 3] for asset, quantity, entry in position[1])
            if worst <= .02 * grossMark:
                marginStress += 1
                break
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak * 100)
    gains = sum(value for value in profits if value > 0)
    losses = -sum(value for value in profits if value < 0)
    return dict(returnPct=round((balance / capital - 1) * 100, 4), maxDrawdownPct=round(drawdown, 4), trades=len(profits), wins=int(sum(value > 0 for value in profits)), profitFactor=round(gains / losses, 4) if losses else None, fees=round(fees, 4), funding=round(funding, 4), withoutBest=round(sum(profits) - max(profits, default=0), 4), marginStress=marginStress)


def main():
    directory = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path('carryData')
    index, history = load(directory)
    pairs, features = prepare(history)
    features = enriched(history, pairs, features)
    policies = []
    for family, stage, threshold, hold, setting in itertools.product(('reversion', 'momentum'), ('entryConfirmation', 'adaptiveExit', 'combinedAdaptive'), (1.5, 2.5), (48, 96, 168), (.25, .50)):
        policies.append(dict(family=family, stage=stage, threshold=threshold, hold=hold, stability=setting, exitFraction=setting, window=168 if family == 'reversion' else 336, horizon=24 if family == 'reversion' else 72))
    results = []
    for policy in policies:
        candidates = makeCandidates(pairs, features, policy)
        scores = {scenario: {name: replay(index, history, candidates, policy, period, friction, int(scenario == 'stress')) for name, period in periods.items()} for scenario, friction in frictions.items()}
        results.append(dict(policy=policy, scores=scores))
    selected = {}
    for family, stage in itertools.product(('reversion', 'momentum'), ('entryConfirmation', 'adaptiveExit', 'combinedAdaptive')):
        group = [result for result in results if result['policy']['family'] == family and result['policy']['stage'] == stage]
        training = [result for result in group if qualifies(result['scores']['stress']['train'], 1, 12)]
        best = max(training or group, key=lambda result: result['scores']['stress']['train']['returnPct'])
        selected[family + '-' + stage] = dict(result=best, passed=bool(training) and qualifies(best['scores']['stress']['validation'], 1, 12) and qualifies(best['scores']['stress']['retrospective'], 3, 24), trainingPassed=len(training))
    baseline = {}
    for family in ('reversion', 'momentum'):
        policy = dict(stage='baseline', family=family, window=168 if family == 'reversion' else 336, horizon=24 if family == 'reversion' else 72, threshold=2.5 if family == 'reversion' else 1.5, hold=168 if family == 'reversion' else 96)
        candidates = makeCandidates(pairs, features, policy)
        baseline[family] = {scenario: {name: replay(index, history, candidates, policy, period, friction, int(scenario == 'stress')) for name, period in periods.items()} for scenario, friction in frictions.items()}
    output = dict(configurations=len(policies), comparisonBaselines=baseline, periods=periods, selected=selected, results=results)
    outputPath = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else pathlib.Path('betaSpreadVariantsResults.json')
    outputPath.write_text(json.dumps(output, indent=2, default=float))
    for name, value in selected.items():
        print(name, value['passed'], value['trainingPassed'], [value['result']['scores']['stress'][period]['returnPct'] for period in periods], value['result']['scores']['stress']['retrospective']['maxDrawdownPct'], value['result']['scores']['stress']['retrospective']['trades'])
    print('baseline', {name: [scores['stress'][period]['returnPct'] for period in periods] for name, scores in baseline.items()})


if __name__ == '__main__':
    main()
