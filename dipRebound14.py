import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from dipReboundResearch import candidates, exits, frames, periods, priorCycles, simulate

lookbackBars = 48
dropThreshold = 0.14
minimumCycles = 3
minimumDailyVolume = 2000000
targetReturn = 0.04
holdingBars = 48
periodNames = ('2025H1', '2025H2', '2026JanNov')


def evaluatePattern(data):
    names = sorted(asset for asset in data if asset != 'TON')
    if len(names) != 27:
        raise ValueError('Expected the original 27 spot markets')
    closes = pd.DataFrame({asset: data[asset].close for asset in names})
    prices = np.column_stack([data[asset].open.to_numpy() for asset in names])
    liquid = pd.DataFrame({
        asset: data[asset].volume.rolling(96).sum() >= minimumDailyVolume
        for asset in names
    })
    cycles = priorCycles(closes)
    entries, symbols = candidates(closes, liquid, lookbackBars, dropThreshold, 0.0)
    valid = (cycles[entries - 1, symbols] >= minimumCycles) & (entries + holdingBars < len(prices))
    entries, symbols = entries[valid], symbols[valid]
    ends, ratios = exits(prices, closes.to_numpy(), entries, symbols, holdingBars, targetReturn, 0.0)
    results = {}
    for name, period in zip(periodNames, periods, strict=True):
        left, right = period
        selected = (entries >= left) & (entries + holdingBars < right)
        results[name] = simulate(
            entries[selected], ends[selected], symbols[selected], ratios[selected],
            period, True, prices, names
        )
    return dict(strategy='Dip Rebound 14', status='researchCandidate', assets=names, periods=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', type=Path)
    parser.add_argument('--output', type=Path, default=Path('dipRebound14Results.json'))
    options = parser.parse_args()
    report = evaluatePattern(frames(options.directory))
    options.output.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    for periodName, result in report['periods'].items():
        print(periodName, 'Trades', result['trades'], 'Net USDT', result['net'], 'Drawdown %', result['drawdownPct'])
