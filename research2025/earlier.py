import pandas as pd

from execution import runFills
from priceHistory import aggregate, arguments, costFactor, readHistory, slip, stressSlip
from signals import signals, tailBounce
from simulator import baselineExit, book, exitTimes, overview


def earlierCheck(raw, output):
    bars = aggregate(raw, 15)
    signal = tailBounce(bars)
    baseline = next(signals(bars, {'dip14'}))
    results = []
    trades = []
    window = (30 * 288, len(raw.time))
    def lookup(index, coin, delay):
        return raw.opens[index + delay // 5, coin]
    for delay in (0, 5):
        times = exitTimes(bars, baseline, baselineExit, delay // 5, raw)
        for slippage in (slip, stressSlip):
            factor = costFactor(slippage)
            oldTrades = book(raw, times, baselineExit, window, factor, delay // 5)
            info = overview(raw, oldTrades, window, factor)
            results.append(dict(period='mayDec2024', variant='dip14', delayMinutes=delay, slippage=slippage,
                                trades=info['trades'], days=info['days'], net=round(info['net'], 2),
                                lessBestDay=round(info['lessBestDay'], 2), worstTrade=info['worstTrade'],
                                drawdownPct=info['maxDrawdownPct']))
            for variant in ['base', 'priceCap', 'halfCap', 'fixedTarget', 'marketDrop']:
                metrics, entries = runFills(raw, bars, signal, 'mayDec2024', lookup, delay, slippage, variant)
                results.append(metrics)
                trades.extend(dict(variant=variant, delayMinutes=delay, slippage=slippage) | entry for entry in entries)
    pd.DataFrame(results).to_csv(output / 'earlier.csv', index=False)
    pd.DataFrame(trades).to_csv(output / 'earlierTrades.csv', index=False, float_format='%.12g')
    print(pd.DataFrame(results).to_string(index=False))


if __name__ == '__main__':
    options = arguments()
    earlierCheck(readHistory(options.directory, end='2025-01-01', start=pd.Timestamp('2024-04-01', tz='UTC')), options.output)
