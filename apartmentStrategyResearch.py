import argparse
import json
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

assets = ('BTC', 'ETH', 'SOL')
initialCapital = 1000.0
fee = 0.002


def loadHistory(directory):
    matrices = []
    referenceTime = None
    for asset in assets:
        folder = Path(directory) / 'spot' / '5m' / asset
        rows = np.concatenate([np.load(path, allow_pickle=False)['rows'] for path in sorted(folder.glob('????-??.npz'))])
        timestamps = rows[:, 0].astype('int64')
        start = int(pd.Timestamp('2024-12-01', tz='UTC').timestamp())
        end = int(pd.Timestamp('2026-12-01', tz='UTC').timestamp())
        selected = (timestamps >= start) & (timestamps < end)
        rows = rows[selected]
        timestamps = timestamps[selected]
        if not np.array_equal(timestamps, np.arange(start, end, 300)):
            raise ValueError(f'Incomplete history for {asset}')
        if referenceTime is None:
            referenceTime = timestamps
        if not np.array_equal(referenceTime, timestamps) or not np.isfinite(rows).all() or (rows[:, 1:5] <= 0).any():
            raise ValueError(f'Invalid historical prices for {asset}')
        matrices.append(rows[:, 1:5])
    prices = np.stack(matrices, axis=-1).reshape(-1, 288, 4, len(assets))
    dates = pd.to_datetime(referenceTime[::288], unit='s', utc=True)
    dailyClose = pd.DataFrame(prices[:, -1, 3, :], index=dates, columns=assets)
    return prices, dailyClose


def candidates():
    for style, lookback, volatilityTarget, marketFilter in product(('trend', 'channel', 'pullback'), (14, 30), (0.25, 0.50), (False, True)):
        yield dict(style=style, lookback=lookback, volatilityTarget=volatilityTarget, marketFilter=marketFilter)


def buildSignals(close, rules):
    lookback = rules['lookback']
    average = close.rolling(lookback).mean()
    momentum = close.pct_change(lookback)
    volatility = close.pct_change().rolling(14).std() * np.sqrt(365)
    if rules['style'] == 'trend':
        eligible = (close > average) & (momentum > 0) & (average > average.shift(3))
    elif rules['style'] == 'channel':
        high = close.rolling(lookback).max().shift(1)
        low = close.rolling(max(5, lookback // 2)).min().shift(1)
        active = pd.DataFrame(np.nan, index=close.index, columns=close.columns)
        active = active.mask(close > high, 1).mask(close < low, 0).ffill().fillna(0)
        eligible = (active == 1) & (close > average)
    else:
        pullback = (close.pct_change(3) < -0.025) & (close.pct_change() > 0)
        eligible = (pullback.rolling(3).max() > 0) & (close > average) & (momentum > 0)
    if rules['marketFilter']:
        eligible = eligible.mul((close['BTC'] > average['BTC']), axis=0).astype(bool)
    ranking = (momentum / volatility.replace(0, np.nan)).where(eligible)
    weights = (rules['volatilityTarget'] / volatility.replace(0, np.nan)).clip(0, 0.8)
    signals = []
    for day in range(len(close)):
        scores = ranking.iloc[day].to_numpy()
        if not np.isfinite(scores).any():
            signals.append((-1, 0.0))
            continue
        selected = int(np.nanargmax(scores))
        weight = float(weights.iloc[day, selected])
        signals.append((selected, weight) if np.isfinite(weight) and weight >= 0.1 else (-1, 0.0))
    return signals


def simulate(prices, signals, start, end, slippage, delay):
    cash = initialCapital
    quantity = 0.0
    asset = -1
    equityHistory = [cash]
    turnover = 0.0
    fees = 0.0
    changes = 0
    liquidationFactor = (1 - slippage) * (1 - fee)
    for day in range(start, end):
        selected, weight = signals[day - 1]
        opening = prices[day, delay, 0]
        if delay and asset >= 0:
            equityHistory.extend(cash + quantity * prices[day, :delay, 3, asset] * liquidationFactor)
        equity = cash + (quantity * opening[asset] * liquidationFactor if asset >= 0 else 0)
        currentWeight = (quantity * opening[asset] * liquidationFactor / equity) if asset >= 0 else 0
        if asset != selected or abs(currentWeight - weight) >= 0.15:
            if asset >= 0 and asset != selected:
                gross = quantity * opening[asset] * (1 - slippage)
                cash += gross * (1 - fee)
                turnover += gross
                fees += gross * fee
                quantity = 0
                asset = -1
                changes += 1
            if selected >= 0:
                asset = selected
                currentValue = quantity * opening[asset] * liquidationFactor
                targetValue = max(0, (cash + currentValue) * weight)
                difference = targetValue - currentValue
                if difference > 0:
                    budget = min(cash, difference)
                    gross = budget / (1 + fee)
                    quantity += gross / (opening[asset] * (1 + slippage))
                    cash -= budget
                    fees += gross * fee
                    turnover += gross
                    changes += 1
                elif difference < 0:
                    amount = min(quantity, -difference / (opening[asset] * liquidationFactor))
                    gross = amount * opening[asset] * (1 - slippage)
                    quantity -= amount
                    cash += gross * (1 - fee)
                    fees += gross * fee
                    turnover += gross
                    changes += 1
        if asset >= 0:
            equityHistory.extend(cash + quantity * prices[day, delay:, 3, asset] * liquidationFactor)
        else:
            equityHistory.append(cash)
        if cash < -1e-8 or quantity < -1e-8:
            raise ArithmeticError('Negative holdings')
    if asset >= 0:
        gross = quantity * prices[end - 1, -1, 3, asset] * (1 - slippage)
        cash += gross * (1 - fee)
        fees += gross * fee
        turnover += gross
        changes += 1
    equityHistory.append(cash)
    equity = np.asarray(equityHistory)
    return dict(balance=round(cash, 4), net=round(cash - initialCapital, 4), maxDrawdownPct=round(float((1 - equity / np.maximum.accumulate(equity)).max() * 100), 4), transactions=changes, fees=round(fees, 4), turnover=round(turnover, 4))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', default='cachedMarketData')
    parser.add_argument('--output', default='apartmentStrategyResults.json')
    options = parser.parse_args()
    prices, close = loadHistory(options.directory)
    boundaries = [close.index.searchsorted(pd.Timestamp(date, tz='UTC')) for date in ('2025-01-01', '2025-07-01', '2026-01-01', '2026-12-01')]
    first, middle, test, end = boundaries
    results = []
    eligible = []
    for rules in candidates():
        signals = buildSignals(close, rules)
        if signals[:test] != buildSignals(close.iloc[:test], rules):
            raise AssertionError('Future data changed historical signals')
        halves = [simulate(prices, signals, left, right, 0.0015, 1) for left, right in ((first, middle), (middle, test))]
        passes = all(half['net'] > 0 and half['maxDrawdownPct'] <= 15 and half['transactions'] >= 8 for half in halves)
        score = min(half['net'] for half in halves)
        row = dict(rules=rules, halves=halves, eligible=passes, score=score)
        results.append(row)
        if passes:
            eligible.append(row)
    ranked = sorted(eligible, key=lambda row: row['score'], reverse=True)
    selected = ranked[0] if ranked else None
    benchmarks = {}
    for name, signals in [('cash', [(-1, 0.0)] * len(close)), ('btcHold', [(0, 1.0)] * len(close))]:
        benchmarks[name] = simulate(prices, signals, test, end, 0.0015, 1)
    evaluation = {}
    if selected:
        signals = buildSignals(close, selected['rules'])
        for name, slippage, delay in [('base', 0.0005, 0), ('stress', 0.0015, 1), ('severe', 0.003, 2)]:
            evaluation[name] = simulate(prices, signals, test, end, slippage, delay)
    result = dict(assets=assets, selectionPeriod='2025-01-01 to 2026-01-01 exclusive', evaluationPeriod='2026-01-01 to 2026-12-01 exclusive', feePerSide=fee, selected=selected, evaluation=evaluation, benchmarks=benchmarks, candidates=results)
    Path(options.output).write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({key: value for key, value in result.items() if key != 'candidates'}, indent=2))


if __name__ == '__main__':
    main()
