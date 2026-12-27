import argparse
from pathlib import Path

import pandas as pd

from earlier import earlierCheck
from evaluate import evaluation
from execution import executionStudy
from priceHistory import aggregate, periods, readHistory
from relationships import research
from search import search
from validation import validate


def compactResults(output):
    folder = output / 'summary'
    folder.mkdir(exist_ok=True)
    table = pd.read_csv(output / 'comparison.csv')
    years = table[table.period.isin(['year2025', 'year2026'])]
    years.to_csv(folder / 'strategies.csv', index=False)
    grid = pd.read_csv(output / 'search2025.csv')
    grid.drop_duplicates('family').to_csv(folder / 'selection.csv', index=False)
    months = pd.read_csv(output / 'months.csv')
    selected = ['tailBounce_12_12', 'dip14_12_14']
    months[months.strategy.isin(selected) & months.period.isin(['year2025', 'year2026'])].to_csv(folder / 'monthly.csv', index=False)
    trades = pd.read_csv(output / 'executionTrades.csv')
    trades[(trades.variant == 'priceCap') & trades.delayMinutes.isin([0, 5])].to_csv(folder / 'trades.csv', index=False)
    events = pd.read_csv(output / 'events.csv')
    events[(events.hours == 6) & events.period.isin(['year2025', 'year2026'])].to_csv(folder / 'events.csv', index=False)
    pairs = pd.read_csv(output / 'pairs.csv')
    selectedPairs = ['ARB-OP', 'OP-ARB', 'BTC-ETH', 'ETH-BTC', 'BTC-SOL', 'SUI-AVAX', 'FIL-DOT', 'ETH-TRX']
    pairs[(pairs.leader + '-' + pairs.follower).isin(selectedPairs)].to_csv(folder / 'examples.csv', index=False)
    pairTable = pairs[(pairs.minutes == 15) & pairs.period.isin(['year2025', 'year2026'])]
    measures = ['same', 'nextBar', 'nextBarClipped']
    matrix = pairTable.pivot(index=['leader', 'follower'], columns='period', values=measures)
    matrix.columns = [label + period[-4:] for label, period in matrix.columns]
    matrix.sort_values('same2025', ascending=False).to_csv(folder / 'pairs15m.csv')
    primary = trades[(trades.variant == 'priceCap') & (trades.delayMinutes == 0)]
    byAsset = primary.groupby(['asset', 'period']).net.agg(['size', 'sum', 'min', 'max'])
    byAsset.to_csv(folder / 'assets.csv', float_format='%.4f')
    for name in ['portfolios', 'execution', 'sensitivity', 'correlations', 'filters']:
        (folder / f'{name}.csv').write_bytes((output / f'{name}.csv').read_bytes())


def study(directory, output, earlierDirectory=None):
    output.mkdir(exist_ok=True, parents=True)
    print('Selecting on 2025 only', flush=True)
    train = readHistory(directory, end='2026-01-01')
    ranking = search(train, aggregate(train, 15))
    ranking.to_csv(output / 'search2025.csv', index=False)
    print('Qualified variants', int(ranking.qualified.sum()), flush=True)
    del train
    raw = readHistory(directory)
    evaluation(raw, output, list(periods))
    research(raw, ['first2025', 'second2025', 'year2025', 'year2026'], output)
    executionStudy(raw, output, Path(__file__).with_name('minutePrices.csv'))
    allMarkets = readHistory(directory, '2026-01-01', True)
    evaluation(allMarkets, output, ['year2025'], 'WithTon')
    research(allMarkets, ['year2025'], output, 'WithTon')
    earlier = None
    if earlierDirectory:
        earlier = readHistory(earlierDirectory, end='2025-01-01', start=pd.Timestamp('2024-04-01', tz='UTC'))
        earlierCheck(earlier, output)
    validate(raw, output, earlier)
    compactResults(output)
    print('Research completed', output, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--earlierDirectory', type=Path)
    parser.add_argument('--output', type=Path, default=Path('crossMarketResults'))
    options = parser.parse_args()
    study(options.directory, options.output, options.earlierDirectory)
