import argparse
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from priceHistory import aggregate, capital, costFactor, readHistory, size
from signals import signals, tailBounce
from simulator import Exit, baselineExit, book, exitTimes, replay


def expect(condition, message):
    if not condition:
        raise AssertionError(message)


def verifySignal():
    matrix = np.full((125, 3), 100.)
    bars = SimpleNamespace(minutes=15, closes=matrix.copy(), lows=matrix.copy(),
                           highs=matrix.copy(), volume=np.full_like(matrix, 50000.))
    bars.highs[100:102] = 92
    bars.lows[100:102] = [86, 85, 84]
    bars.closes[100:102] = [91, 91, 85]
    bars.volume[100:102] = 200000
    chosen = tailBounce(bars)
    expect(chosen.entries.tolist() == [101, 101], 'Signal must trigger once and execute after close')
    expect(chosen.coins.tolist() == [1, 0], 'Deeper low must take priority')
    bars.volume[100, 1] = 150000
    first = tailBounce(bars)
    expect(first.entries.tolist() == [101, 102] and first.coins.tolist() == [0, 1], 'Volume filter must be strict')
    bars.closes[103:] = 9999.
    again = tailBounce(bars)
    expect(np.array_equal(first.entries, again.entries) and np.array_equal(first.coins, again.coins), 'Future leak')


def verifyBook():
    raw = SimpleNamespace(opens=np.full((220, 4), 100.))
    starts = np.array([3, 3, 3, 3, 3, 6, 9, 12, 210])
    ends = np.array([9, 9, 9, 9, 9, 12, 15, 18, 213])
    coins = np.array([0, 0, 1, 2, 3, 3, 3, 3, 2])
    trades = book(raw, (starts, ends, coins), Exit(2, 0, 0), (0, 220), costFactor())
    expect(trades[:, 2].tolist() == [0, 1, 2, 3], 'Capacity, duplicate or boundary breach')
    expect(np.allclose(trades[:, 4], size * (costFactor() - 1)), 'Wrong round-trip costs')
    bars = SimpleNamespace(time=np.arange(100), opens=np.full((100, 1), 100.), closes=np.full((100, 1), 100.))
    bars.closes[4, 0] = 105.
    signal = SimpleNamespace(entries=np.array([3]), coins=np.array([0]))
    starts, ends, coins = exitTimes(bars, signal, Exit(2, 4, 0))
    expect(starts[0] == 9 and ends[0] == 15, 'Target must execute at the next open')


def verifyJournal(path):
    records = pd.read_csv(path / 'executionTrades.csv')
    for (period, variant, delay), trades in records.groupby(['period', 'variant', 'delayMinutes']):
        budget = 150. if variant in ('halfSize', 'halfCap') else size
        active = {}
        cash = capital
        for trade in trades.itertuples():
            for asset, (expiry, proceeds) in tuple(active.items()):
                if expiry <= trade.signalTime:
                    cash += proceeds
                    del active[asset]
            expect(cash >= budget - 1e-6 and trade.asset not in active and len(active) < 3, 'Cash or position mismatch')
            expect(trade.exitSignal > trade.signalTime, 'Backdated sale')
            expected = budget * (costFactor() * trade.exitReference / trade.entryReference - 1)
            expect(abs(expected - trade.net) < .00001, 'Journal mismatch')
            cash -= budget
            active[trade.asset] = trade.exitSignal, budget + trade.net
    table = pd.read_csv(path / 'search2025.csv')
    expect(len(table) == 4161, 'Search grid changed')
    expect(table.loc[table.qualified, 'key'].tolist() == ['tailBounce_12_12'], 'Selection changed')
    comparison = pd.read_csv(path / 'comparison.csv').set_index(['strategy', 'period'])
    for period, net in [('year2025', 336.06), ('year2026', 161.56)]:
        row = comparison.loc[('tailBounce_12_12', period)]
        expect(round(row.net, 2) == net, 'Candidate replay changed')
        base = records[(records.period == period) & (records.variant == 'base') & (records.delayMinutes == 0)]
        expect(len(base) == row.trades and abs(base.net.sum() - row.net) < .001, 'Engines disagree')


def verifyHistory(directory):
    raw = readHistory(directory)
    bars = aggregate(raw, 15)
    baseline = next(signals(bars, {'dip14'}))
    for period, expected in [('first2025', (54, 282.25)), ('second2025', (18, 54.29)), ('janNov2026', (33, 108.00))]:
        metrics, _ = replay(raw, bars, baseline, baselineExit, period)
        expect((metrics['trades'], round(metrics['net'], 2)) == expected, 'Original Dip Rebound 14 result changed')
    chosen = tailBounce(bars)
    for position in np.linspace(0, len(chosen.entries) - 1, 20, dtype=int):
        entry = chosen.entries[position]
        window = SimpleNamespace(minutes=15, **{key: getattr(bars, key)[entry - 98:entry]
                                                for key in ['highs', 'lows', 'closes', 'volume']})
        snapshot = tailBounce(window)
        expect(np.array_equal(snapshot.coins[snapshot.entries == 98], chosen.coins[chosen.entries == entry]),
               'Historical signal differs from the last 98 closed candles')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', type=Path)
    parser.add_argument('--output', type=Path)
    options = parser.parse_args()
    verifySignal()
    verifyBook()
    if options.output:
        verifyJournal(options.output)
    if options.directory:
        verifyHistory(options.directory)
    print('All requested checks passed')
