from pathlib import Path

import numpy as np
import pandas as pd

from priceHistory import aggregate, arguments, bounds, capital, readHistory, costFactor, size, slip, stressSlip
from signals import tailBounce


def pricesFromFile(raw, path):
    table = pd.read_csv(path, float_precision='round_trip')
    opens = {}
    for row in table.itertuples():
        index = raw.time.get_loc(pd.Timestamp(row.time))
        coin = raw.names.index(row.asset)
        if raw.opens[index, coin] != row.baseOpen:
            raise ValueError(f'Cache mismatch for {row.asset} on {row.time}')
        opens[index, coin] = (row.baseOpen, row.minute1, row.minute2, row.minute3, row.minute4)
    return lambda index, coin, delay: opens[index, coin][delay]


def runFills(raw, bars, signal, period, lookup, delay=0, slippage=slip, variant='base'):
    if period == 'mayDec2024':
        left = raw.time.get_loc(pd.Timestamp('2024-05-01', tz='UTC'))
        right = len(raw.time)
    else:
        left, right = bounds(period)
    factor = costFactor(slippage)
    active = {}
    cash = capital
    trades = []
    skippedPrice = 0
    positionSize = 150. if variant in ('halfSize', 'halfCap') else size
    capacity = 1 if variant == 'single' else 3
    for entry, coin in zip(signal.entries, signal.coins, strict=True):
        opening = entry * 3
        if opening < left or opening + 288 >= right:
            continue
        for symbol, (expiry, proceeds) in tuple(active.items()):
            if expiry <= opening:
                cash += proceeds
                del active[symbol]
        if len(active) >= capacity or coin in active or cash < positionSize:
            continue
        if variant == 'marketDrop':
            market = np.median(bars.closes[entry - 1] / bars.closes[entry - 17] - 1)
            if market > -.02:
                continue
        anchor = bars.closes[entry - 1, coin]
        reference = lookup(opening, coin, delay)
        if variant in ('priceCap', 'halfCap') and reference * (1 + slippage) > anchor * 1.005:
            skippedPrice += 1
            continue
        basis = anchor if variant == 'fixedTarget' else reference
        closes = bars.closes[entry:entry + 96, coin]
        hit = closes / basis - 1 >= .02
        if variant == 'closeStop':
            hit |= closes / reference - 1 <= -.05
        hit[-1] = True
        closing = opening + (hit.argmax() + 1) * 3
        sale = lookup(closing, coin, delay)
        proceeds = positionSize * factor * sale / reference
        cash -= positionSize
        active[coin] = closing, proceeds
        trades.append((opening, closing, coin, reference, sale, proceeds - positionSize))
    increments = np.zeros(right - left + 1)
    approximate = delay not in (0, 5)
    entries = []
    for start, end, coin, buy, sale, profit in trades:
        firstMark = start + int(delay > 0)
        finalMark = end + int(delay > 0)
        path = np.r_[raw.opens[firstMark:finalMark, coin], sale]
        increments[firstMark - left:finalMark - left + 1] += np.diff(positionSize * (factor * path / buy - 1), prepend=0.)
        entries.append(dict(asset=raw.names[coin], signalTime=raw.time[start], exitSignal=raw.time[end],
                            entryReference=buy, exitReference=sale, net=profit))
    equity = capital + np.cumsum(increments)
    maximum = np.maximum.accumulate(np.r_[capital, equity])[1:]
    profits = np.array([trade[-1] for trade in trades])
    if abs(equity[-1] - capital - profits.sum()) > 1e-6:
        raise ArithmeticError('Equity mismatch')
    days = pd.Series(profits, dtype=float).groupby(np.array([trade[0] // 288 for trade in trades])).sum()
    return dict(period=period, variant=variant, delayMinutes=delay, slippage=slippage, trades=len(trades),
                days=len(days), skippedPrice=skippedPrice, net=round(float(profits.sum()), 2),
                lessBestDay=round(float(profits.sum() - max(days, default=0.)), 2),
                worstTrade=round(min(profits, default=0.), 2),
                drawdownPct=round(float((1 - equity / maximum).max() * 100), 2),
                approximateMarkTime=approximate), entries


def cases(raw, bars, signal, lookup, delays):
    for period in ['year2025', 'year2026']:
        for variant in ['base', 'priceCap', 'halfCap', 'fixedTarget', 'halfSize', 'single', 'marketDrop', 'closeStop']:
            for delay in delays:
                for slippage in [slip, stressSlip]:
                    yield runFills(raw, bars, signal, period, lookup, delay, slippage, variant)


def executionStudy(raw, output, minuteFile=None):
    bars = aggregate(raw, 15)
    signal = tailBounce(bars)
    minuteLookup = pricesFromFile(raw, minuteFile) if minuteFile else None
    def lookup(index, coin, delay):
        if delay in (0, 5):
            return raw.opens[index + delay // 5, coin]
        return minuteLookup(index, coin, delay)
    delays = [0, 1, 2, 3, 4, 5] if minuteFile else [0, 5]
    summary = []
    journal = []
    for metrics, entries in cases(raw, bars, signal, lookup, delays):
        summary.append(metrics)
        if metrics['slippage'] == slip:
            context = {key: metrics[key] for key in ['period', 'variant', 'delayMinutes']}
            journal.extend(context | entry for entry in entries)
    pd.DataFrame(summary).to_csv(output / 'execution.csv', index=False)
    pd.DataFrame(journal).to_csv(output / 'executionTrades.csv', index=False, float_format='%.12g')


if __name__ == '__main__':
    options = arguments()
    minuteFile = Path(__file__).with_name('minutePrices.csv')
    executionStudy(readHistory(options.directory), options.output, minuteFile if minuteFile.exists() else None)
