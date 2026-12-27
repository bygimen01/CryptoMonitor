from typing import NamedTuple

import numpy as np
import pandas as pd

from priceHistory import bounds, capital, costFactor, fee, size, slip, stressSlip


class Exit(NamedTuple):
    hours: int
    target: float
    stop: int


exits = [Exit(hours, target, stop) for hours in (2, 6, 12, 24)
         for target, stop in [(0, 0), (2, 0), (4, 0), (4, 4), (8, 5)]]
baselineExit = Exit(12, 4, 0)


def exitTimes(bars, signal, rule, lagBars=0, raw=None):
    entries = signal.entries
    symbols = signal.coins
    valid = (entries + rule.hours * 4) < len(bars.time)
    entries, symbols = entries[valid], symbols[valid]
    if not rule.target and not rule.stop:
        return entries * 3 + lagBars, (entries + rule.hours * 4) * 3 + lagBars, symbols
    opening = raw.opens[entries * 3 + lagBars, symbols] if lagBars else bars.opens[entries, symbols]
    offsets = np.full(len(entries), rule.hours * 4, dtype=int)
    for start in range(0, len(entries), 5000):
        batch = slice(start, start + 5000)
        profile = bars.closes[entries[batch, None] + np.arange(rule.hours * 4), symbols[batch, None]]
        moves = profile / opening[batch, None] - 1
        trigger = moves >= rule.target / 100 if rule.target else np.zeros_like(moves, dtype=bool)
        if rule.stop:
            trigger |= moves <= -rule.stop / 100
        trigger[:, -1] = True
        offsets[batch] = trigger.argmax(axis=1) + 1
    return entries * 3 + lagBars, (entries + offsets) * 3 + lagBars, symbols


def book(raw, times, rule, period, factor, lagBars=0):
    left, right = bounds(period) if isinstance(period, str) else period
    starts, ends, symbols = times
    first = np.searchsorted(starts, left + lagBars)
    last = np.searchsorted(starts, right - rule.hours * 12)
    cash = capital
    active = {}
    trades = []
    for position in range(first, last):
        opening = int(starts[position])
        symbol = int(symbols[position])
        for asset, (expiry, proceeds) in tuple(active.items()):
            if expiry <= opening:
                cash += proceeds
                del active[asset]
        if len(active) >= 3 or symbol in active or cash < size:
            continue
        closing = int(ends[position])
        gross = raw.opens[closing, symbol] / raw.opens[opening, symbol]
        proceeds = size * factor * gross
        active[symbol] = closing, proceeds
        cash -= size
        trades.append((opening, closing, symbol, gross, proceeds - size))
    if not trades:
        return np.empty((0, 5))
    return np.array(trades)


def performance(raw, trades, period, factor):
    left, right = bounds(period) if isinstance(period, str) else period
    changes = np.zeros(right - left)
    for opening, closing, symbol, gross, pnl in trades:
        start, end, coin = int(opening), int(closing), int(symbol)
        marks = raw.opens[start:end + 1, coin] / raw.opens[start, coin]
        increments = np.diff(size * (marks * factor - 1), prepend=0.)
        changes[start - left:end + 1 - left] += increments
    equity = capital + changes.cumsum()
    if abs(equity[-1] - capital - trades[:, 4].sum()) > .00001:
        raise ArithmeticError('Equity mismatch')
    peaks = np.maximum.accumulate(np.r_[capital, equity])[1:]
    return float((1 - equity / peaks).max() * 100), equity


def summarize(trades):
    profits = trades[:, 4]
    days = trades[:, 0].astype(int) // 288
    byDay = np.bincount(days, weights=profits)
    net = profits.sum()
    return dict(trades=len(profits), days=len(np.unique(days)), net=round(float(net), 4),
                lessBestDay=round(float(net - byDay.max(initial=0.)), 4))


def overview(raw, trades, period, factor):
    info = summarize(trades)
    profits = trades[:, 4]
    drawdown, _ = performance(raw, trades, period, factor)
    monthly = pd.Series(profits).groupby(raw.time[trades[:, 0].astype(int)].strftime('%Y-%m')).sum()
    times = (trades[:, 1] - trades[:, 0]) * 5
    info.update(gross=round(float((trades[:, 3] - 1).sum() * size), 2),
                winPct=round(float((profits > 0).mean() * 100), 2) if len(profits) else None,
                bestTrade=round(float(max(profits, default=0.)), 2),
                worstTrade=round(float(min(profits, default=0.)), 2),
                lessBestMonth=round(float(profits.sum() - max(monthly, default=0.)), 2),
                winningMonths=int((monthly > 0).sum()), activeMonths=len(monthly),
                medianMinutes=float(np.median(times)) if len(times) else None,
                maxDrawdownPct=round(drawdown, 3))
    return info


def replay(raw, bars, signal, rule, period, lagBars=0, slippage=slip, commission=fee):
    factor = costFactor(slippage, commission)
    times = exitTimes(bars, signal, rule, lagBars, raw)
    trades = book(raw, times, rule, period, factor, lagBars)
    return overview(raw, trades, period, factor), trades
