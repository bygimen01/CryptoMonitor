import argparse
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

assetNames = 'AAVE ADA APT ARB ATOM AVAX BCH BNB BTC DOGE DOT ETC ETH FIL HBAR INJ LINK LTC NEAR OP PEPE SOL SUI TRX UNI WIF XRP'.split()
origin = pd.Timestamp('2024-12-01', tz='UTC')
cutoff = '2026-12-27'
periods = {
    'first2025': ('2025-01-01', '2025-07-01'),
    'second2025': ('2025-07-01', '2026-01-01'),
    'year2025': ('2025-01-01', '2026-01-01'),
    'janNov2026': ('2026-01-01', '2026-12-01'),
    'dec2026': ('2026-12-01', cutoff),
    'year2026': ('2026-01-01', cutoff)
}
capital = 1000.
size = 300.
fee = .002
slip = .0005
stressSlip = .0015


def costFactor(slippage=slip, commission=fee):
    return (1 - commission) * (1 - slippage) / ((1 + commission) * (1 + slippage))


def timeIndex(date, minutes=5):
    return int((pd.Timestamp(date, tz='UTC') - origin).total_seconds() // (60 * minutes))


def bounds(period, minutes=5):
    return tuple(timeIndex(date, minutes) for date in periods[period])


def readHistory(directory, end=cutoff, includeTon=False, start=origin):
    names = sorted(assetNames + (['TON'] if includeTon else []))
    expected = np.arange(int(start.timestamp()), int(pd.Timestamp(end, tz='UTC').timestamp()), 300, dtype='int64')
    columns = np.empty((len(expected), len(names), 5))
    for position, name in enumerate(names):
        folder = Path(directory) / 'spot' / '5m' / name
        paths = []
        for month in pd.date_range(start, pd.Timestamp(end, tz='UTC'), freq='MS', inclusive='left'):
            key = month.strftime('%Y-%m')
            archive = folder / (key + '.npz')
            paths.extend([archive] if archive.exists() else sorted(folder.glob(key + '-??.npz')))
        if not paths:
            raise ValueError(f'No cache for {name} in {folder}')
        batches = []
        for path in paths:
            with np.load(path, allow_pickle=False) as archive:
                batches.append(archive['rows'])
        rows = np.concatenate(batches)
        rows = rows[(rows[:, 0] >= expected[0]) & (rows[:, 0] <= expected[-1])]
        if not np.array_equal(rows[:, 0], expected) or not np.isfinite(rows).all():
            raise ValueError(f'Non-finite data, duplicate or missing timestamp for {name}')
        if np.any(rows[:, 1:5] <= 0) or np.any(rows[:, 5] < 0):
            raise ValueError(f'Invalid price or turnover for {name}')
        if np.any(rows[:, 2] < rows[:, [1, 4]].max(axis=1)) or np.any(rows[:, 3] > rows[:, [1, 4]].min(axis=1)):
            raise ValueError(f'Inconsistent high or low for {name}')
        columns[:, position] = rows[:, 1:]
    return SimpleNamespace(names=names, time=pd.to_datetime(expected, unit='s', utc=True), minutes=5,
                           **dict(zip(['opens', 'highs', 'lows', 'closes', 'volume'], columns.transpose(2, 0, 1).copy(), strict=True)))


def aggregate(raw, minutes):
    if minutes == 5:
        return raw
    width = minutes // 5
    if minutes % 5 or len(raw.time) % width:
        raise ValueError('Incomplete time buckets')
    def blocks(values):
        return values.reshape(-1, width, len(raw.names))
    return SimpleNamespace(names=raw.names, time=raw.time[::width], minutes=minutes,
                           opens=raw.opens[::width], highs=blocks(raw.highs).max(axis=1),
                           lows=blocks(raw.lows).min(axis=1), closes=raw.closes[width - 1::width],
                           volume=blocks(raw.volume).sum(axis=1))


def lag(values, distance=1):
    previous = np.empty_like(values)
    previous[:distance] = np.nan if values.dtype.kind == 'f' else 0
    previous[distance:] = values[:-distance]
    return previous


def change(prices, distance=1):
    return prices / lag(prices, distance) - 1


def arguments():
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', type=Path, default=Path('../history/cachedMarketData'))
    parser.add_argument('--output', type=Path, default=Path('crossMarketResults'))
    options = parser.parse_args()
    options.output.mkdir(exist_ok=True, parents=True)
    return options
