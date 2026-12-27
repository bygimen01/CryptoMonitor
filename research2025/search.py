import pandas as pd

from priceHistory import aggregate, arguments, costFactor, readHistory, stressSlip
from signals import signals
from simulator import baselineExit, book, exits, exitTimes, summarize


def search(raw, bars):
    records = []
    for signal in signals(bars):
        for rule in ([baselineExit] if signal.family == 'dip14' else exits):
            record = dict(family=signal.family, key=signal.key, window=signal.hours, threshold=signal.threshold,
                          hold=rule.hours, target=rule.target, stop=rule.stop)
            for lagBars, label in [(0, 'stress'), (1, 'delayed')]:
                times = exitTimes(bars, signal, rule, lagBars, raw)
                for period, suffix in [('first2025', 'First'), ('second2025', 'Second')]:
                    trades = book(raw, times, rule, period, costFactor(stressSlip), lagBars)
                    metrics = summarize(trades)
                    if lagBars == 0:
                        record['trades' + suffix] = metrics['trades']
                        record['days' + suffix] = metrics['days']
                        normal = book(raw, times, rule, period, costFactor())
                        record['normal' + suffix] = summarize(normal)['net']
                    record[label + suffix] = metrics['net']
                    record[label + 'Trimmed' + suffix] = metrics['lessBestDay']
            records.append(record)
    table = pd.DataFrame(records)
    table['score'] = table[['stressTrimmedFirst', 'stressTrimmedSecond', 'delayedTrimmedFirst', 'delayedTrimmedSecond']].min(axis=1)
    table['enough'] = (table[['tradesFirst','tradesSecond']].min(axis=1) >= 25) & (table[['daysFirst','daysSecond']].min(axis=1) >= 12)
    table['qualified'] = table.enough & (table.score > 0)
    table['worst'] = table[['stressFirst', 'stressSecond', 'delayedFirst', 'delayedSecond']].min(axis=1)
    return table.sort_values(['qualified', 'enough', 'score', 'worst'], ascending=False, kind='stable')


if __name__ == '__main__':
    options = arguments()
    raw = readHistory(options.directory, '2026-01-01')
    table = search(raw, aggregate(raw, 15))
    table.to_csv(options.output / 'search2025.csv', index=False)
    print(len(table) - 1, 'new variants;', table.qualified.sum(), 'qualified')
    print(table.drop_duplicates('family').round(2).to_string(index=False))
