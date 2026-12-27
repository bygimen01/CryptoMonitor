import numpy as np
import pandas as pd

from execution import runFills
from priceHistory import aggregate, arguments, bounds, capital, costFactor, readHistory, slip, stressSlip
from signals import ordered, signals, tailBounce
from simulator import Exit, baselineExit, book, exitTimes, performance, replay


def portfolioCheck(raw, periods):
    bars = aggregate(raw, 15)
    strategy = tailBounce(bars)
    baseline = next(signals(bars, {'dip14'}))
    def lookup(index, coin, delay):
        return raw.opens[index + delay // 5, coin]
    rows = []
    for period in periods:
        window = (30 * 288, len(raw.time)) if period == 'mayDec2024' else bounds(period)
        for delay in (0, 5):
            lagBars = delay // 5
            oldTimes = exitTimes(bars, baseline, baselineExit, lagBars, raw)
            for slippage in (slip, stressSlip):
                factor = costFactor(slippage)
                old = book(raw, oldTimes, baselineExit, window, factor, lagBars)
                metrics, log = runFills(raw, bars, strategy, period, lookup, delay, slippage, 'priceCap')
                fresh = []
                for trade in log:
                    entry = raw.time.get_loc(trade['signalTime']) + lagBars
                    exitBar = raw.time.get_loc(trade['exitSignal']) + lagBars
                    coin = raw.names.index(trade['asset'])
                    ratio = trade['exitReference'] / trade['entryReference']
                    fresh.append((entry, exitBar, coin, ratio, trade['net']))
                fresh = np.array(fresh).reshape(-1, 5)
                oldDrawdown, oldEquity = performance(raw, old, window, factor)
                newDrawdown, newEquity = performance(raw, fresh, window, factor)
                if abs(newDrawdown - metrics['drawdownPct']) > .006:
                    raise ValueError('Drawdown mismatch')
                mixed = (oldEquity + newEquity) * .5
                peak = np.maximum.accumulate(np.r_[capital, mixed])[1:]
                oldDays = set(old[:, 0].astype(int) // 288)
                newDays = set(fresh[:, 0].astype(int) // 288)
                rows.append(dict(period=period, delayMinutes=delay, slippage=slippage, oldTrades=len(old), newTrades=len(fresh),
                                 oldNet=round(oldEquity[-1] - capital, 2), newNet=round(newEquity[-1] - capital, 2),
                                 mixedNet=round(mixed[-1] - capital, 2), oldDrawdown=round(oldDrawdown, 2),
                                 newDrawdown=round(newDrawdown, 2), mixedDrawdown=round(100 * np.max(1 - mixed / peak), 2),
                                 oldDays=len(oldDays), newDays=len(newDays), commonDays=len(oldDays & newDays)))
    return pd.DataFrame(rows)


def sensitivity(raw):
    bars = aggregate(raw, 15)
    base = dict(hours=12, depth=12, volume=3, location=65, rebound=1, target=2, hold=24)
    alternatives = dict(hours=[10, 14], depth=[11, 13], volume=[2.5, 3.5], location=[60, 70],
                        rebound=[.75, 1.25], target=[1.5, 2.5], hold=[18, 30])
    setups = [('reference', base)]
    setups.extend((key, base | {key: value}) for key, values in alternatives.items() for value in values)
    rows = []
    for key, parameters in setups:
        signal = tailBounce(bars, **{name: parameters[name] for name in ('hours', 'depth', 'volume', 'location', 'rebound')})
        rule = Exit(parameters['hold'], parameters['target'], 0)
        record = dict(changed=key, **parameters)
        for period in ['year2025', 'year2026']:
            normal, _ = replay(raw, bars, signal, rule, period)
            delayed, _ = replay(raw, bars, signal, rule, period, 1, stressSlip)
            record['net' + period[-4:]] = normal['net']
            record['delayStress' + period[-4:]] = delayed['net']
        rows.append(record)
    return pd.DataFrame(rows)


def filterCheck(raw, periods):
    bars = aggregate(raw, 15)
    turnover = pd.DataFrame(bars.volume).rolling(96).sum()
    liquid = (turnover.to_numpy() >= 2e6) & (bars.volume > 0)
    priorPeak = pd.DataFrame(bars.closes).rolling(48).max().shift().to_numpy()
    depth = 1 - bars.lows / priorPeak
    drop = depth >= .12
    active = bars.volume > turnover.shift().to_numpy() / 96 * 3
    location = (bars.closes - bars.lows) / np.maximum(bars.highs - bars.lows, 1e-14)
    recovered = (location >= .65) & (bars.closes > bars.lows * 1.01)
    rows = []
    for label, mask in [('drop', drop), ('volume', drop & active), ('recovery', drop & recovered),
                        ('both', drop & active & recovered)]:
        signal = ordered(label, 12, 12, mask, depth, liquid)
        for period in periods:
            window = (30 * 288, len(raw.time)) if period == 'mayDec2024' else period
            details, _ = replay(raw, bars, signal, Exit(24, 2, 0), window)
            rows.append(dict(period=period, filters=label, **details))
    return pd.DataFrame(rows)


def validate(raw, output, earlier=None):
    results = [portfolioCheck(raw, ['year2025', 'year2026'])]
    filters = [filterCheck(raw, ['year2025', 'year2026'])]
    if earlier is not None:
        filters.insert(0, filterCheck(earlier, ['mayDec2024']))
        results.insert(0, portfolioCheck(earlier, ['mayDec2024']))
    pd.concat(filters).to_csv(output / 'filters.csv', index=False)
    pd.concat(results).to_csv(output / 'portfolios.csv', index=False)
    sensitivity(raw).to_csv(output / 'sensitivity.csv', index=False)


if __name__ == '__main__':
    options = arguments()
    validate(readHistory(options.directory), options.output)
