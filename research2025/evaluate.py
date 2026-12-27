import numpy as np
import pandas as pd

from priceHistory import aggregate, arguments, bounds, costFactor, fee, periods, readHistory, size, slip, stressSlip
from signals import signals
from simulator import Exit, book, exitTimes, overview, summarize


def eventLog(raw, trades, factor):
    rows = []
    for opening, closing, symbol, gross, profit in trades:
        start, end, coin = int(opening), int(closing), int(symbol)
        startPrice = raw.opens[start, coin]
        if raw.volume[start, coin] <= 0 or raw.volume[end, coin] <= 0:
            raise ValueError(f'Zero volume at execution for {raw.names[coin]} at {raw.time[start]} or {raw.time[end]}')
        excursion = raw.lows[start:end, coin].min() / startPrice * factor - 1
        rows.append(dict(asset=raw.names[coin], entryTime=raw.time[start], exitTime=raw.time[end],
                         entryOpen=startPrice, exitOpen=raw.opens[end, coin], minutes=(end - start) * 5,
                         gross=(gross - 1) * size, net=profit, lowNetPct=excursion * 100))
    return rows


def uncertainty(trades, period):
    left, right = bounds(period)
    days = (trades[:, 0].astype(int) - left) // 288
    profits = np.bincount(days, weights=trades[:, 4], minlength=(right - left) // 288)
    generator = np.random.default_rng(2025)
    starts = generator.integers(len(profits), size=(10000, (len(profits) + 6) // 7))
    indices = ((starts[:, :, None] + np.arange(7)) % len(profits)).reshape(10000, -1)[:, :len(profits)]
    simulated = profits[indices].sum(axis=1)
    lower, upper = np.quantile(simulated, [.025, .975])
    return dict(blockLow=round(float(lower), 2), blockHigh=round(float(upper), 2))


def scenarioSet(raw, bars, signal, rule, period):
    cases = [('normal', 0, slip, fee), ('stress', 0, stressSlip, fee),
             ('delay', 1, slip, fee), ('delayStress', 1, stressSlip, fee),
             ('standardFee', 0, slip, .001), ('highSlippage', 0, .003, fee)]
    result = {}
    schedules = {}
    for case, delay, slippage, commission in cases:
        factor = costFactor(slippage, commission)
        if delay not in schedules:
            schedules[delay] = exitTimes(bars, signal, rule, delay, raw)
        trades = book(raw, schedules[delay], rule, period, factor, delay)
        if case == 'normal':
            result.update(overview(raw, trades, period, factor))
            result.update(uncertainty(trades, period))
            log = eventLog(raw, trades, factor)
        else:
            result[case] = summarize(trades)['net']
    return result, log


def evaluation(raw, output, periodNames, suffix=''):
    bars = aggregate(raw, 15)
    ranking = pd.read_csv(output / 'search2025.csv').drop_duplicates('family')
    selected = {row.key: row for row in ranking.itertuples()}
    results = []
    logs = []
    for signal in signals(bars):
        if signal.key not in selected:
            continue
        row = selected[signal.key]
        rule = Exit(row.hold, row.target, row.stop)
        for period in periodNames:
            features = dict(strategy=signal.key, hours=rule.hours, target=rule.target, stop=rule.stop,
                            qualified=row.qualified, period=period)
            metrics, log = scenarioSet(raw, bars, signal, rule, period)
            results.append(features | metrics)
            logs.extend(features | trade for trade in log)
    results = pd.DataFrame(results)
    logs = pd.DataFrame(logs)
    results.to_csv(output / f'comparison{suffix}.csv', index=False)
    logs.to_csv(output / f'trades{suffix}.csv', index=False, float_format='%.12g')
    grouped = logs.groupby(['strategy', 'period', logs.entryTime.dt.strftime('%Y-%m').rename('month')])
    grouped.net.agg(['count', 'sum']).to_csv(output / f'months{suffix}.csv', float_format='%.5f')
    print(results.pivot(index='strategy', columns='period', values='net').round(2).to_string())


if __name__ == '__main__':
    options = arguments()
    evaluation(readHistory(options.directory), options.output, list(periods))
    evaluation(readHistory(options.directory, '2026-01-01', True), options.output, ['year2025'], 'WithTon')
