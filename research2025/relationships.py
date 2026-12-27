import numpy as np
import pandas as pd

from priceHistory import aggregate, arguments, bounds, change, costFactor, lag, readHistory


def correlations(signals, responses):
    def normalize(values):
        centered = values - values.mean(axis=0)
        return centered / np.sqrt((centered * centered).sum(axis=0))
    return normalize(signals).T @ normalize(responses)


def relations(raw, periods):
    pairs = []
    summaries = []
    count = len(raw.names)
    leaders, followers = np.where(~np.eye(count, dtype=bool))
    for minutes in (5, 15, 60, 240):
        bars = aggregate(raw, minutes)
        changes = np.log(bars.closes[1:] / bars.closes[:-1])
        for period in periods:
            left, right = bounds(period, minutes)
            returns = changes[left - 1:right - 1]
            current = correlations(returns, returns)
            following = correlations(returns[:-1], returns[1:])
            relative = returns - np.median(returns, axis=1, keepdims=True)
            relativeLag = correlations(relative[:-1], relative[1:])
            clipped = np.clip(returns, -.03, .03)
            clippedLag = correlations(clipped[:-1], clipped[1:])
            same = current[leaders, followers]
            later = following[leaders, followers]
            best = np.argmax(abs(later))
            summaries.append(dict(period=period, minutes=minutes, medianSame=np.median(same),
                                  medianNext=np.median(later), medianAbsoluteNext=np.median(abs(later)),
                                  strongestNext=f'{raw.names[leaders[best]]} > {raw.names[followers[best]]}',
                                  nextCoefficient=later[best], medianAbsoluteResidualNext=np.median(abs(relativeLag[leaders, followers]))))
            for leader, follower in zip(leaders, followers, strict=True):
                pairs.append(dict(period=period, minutes=minutes, leader=raw.names[leader],
                                  follower=raw.names[follower], same=current[leader, follower],
                                  nextBar=following[leader, follower], nextBarClipped=clippedLag[leader, follower],
                                  nextBarRelative=relativeLag[leader, follower]))
    return pd.DataFrame(pairs), pd.DataFrame(summaries)


def eventStudy(raw, periods):
    bars = aggregate(raw, 15)
    closes = pd.DataFrame(bars.closes)
    liquid = (pd.DataFrame(bars.volume).rolling(96).sum().to_numpy() >= 2e6) & (bars.volume > 0)
    altcoins = ~np.isin(raw.names, ['BTC', 'ETH'])
    relativeHour = change(bars.closes, 4)
    breadth = (relativeHour <= -.02).mean(axis=1)
    breadthRise = (relativeHour >= .02).mean(axis=1)
    signals = {}
    for leader in ['BTC', 'ETH']:
        movement = relativeHour[:, raw.names.index(leader)]
        for direction, title in [(1, 'Up'), (-1, 'Down')]:
            trigger = direction * movement >= .015
            signals[leader + title] = trigger[:, None] & altcoins
            signals[leader + title + 'FlatAlts'] = signals[leader + title] & (abs(relativeHour) < .005)
    signals['broadFall'] = (breadth >= .6)[:, None] & altcoins
    signals['broadRise'] = (breadthRise >= .6)[:, None] & altcoins
    peak = closes.rolling(16).max().shift().to_numpy()
    depth = 1 - bars.closes / peak
    distance = change(bars.closes, 16)
    market = np.median(distance, axis=1)
    for threshold in (3, 5, 8, 12):
        event = (depth >= threshold / 100) & (lag(depth) < threshold / 100)
        signals[f'dip{threshold}'] = event
        signals[f'dip{threshold}MarketDown'] = event
        signals[f'dip{threshold}MarketStable'] = event
    output = []
    for period in periods:
        left, right = bounds(period, 15)
        for label, signal in signals.items():
            first = (signal & ~lag(signal) & liquid)
            first = first.copy()
            first[:left - 1] = False
            first[right - 49:] = False
            times, assets = np.where(first)
            blocked = np.zeros(len(raw.names), dtype=int)
            selected = []
            for position, (moment, asset) in enumerate(zip(times, assets, strict=True)):
                if moment + 1 >= blocked[asset]:
                    selected.append(position)
                    blocked[asset] = moment + 1 + 48
            entries, symbols = times[selected] + 1, assets[selected]
            if label.endswith(('MarketDown', 'MarketStable')):
                down = market[entries - 1] < -.02
                keep = down if label.endswith('MarketDown') else ~down
                entries, symbols = entries[keep], symbols[keep]
            if not len(entries):
                continue
            for hours in (1, 4, 6, 12):
                ratio = bars.opens[entries + hours * 4, symbols] / bars.opens[entries, symbols]
                net = 100 * (ratio * costFactor() - 1)
                daily = pd.Series(net).groupby(entries // 96).mean()
                output.append(dict(period=period, signal=label, hours=hours, events=len(entries),
                                   entryDays=len(daily), grossMeanPct=np.mean(ratio - 1) * 100,
                                   netMeanPct=np.mean(net), netMedianPct=np.median(net),
                                   winPct=100 * np.mean(net > 0), equalDayMeanPct=daily.mean(),
                                   worstPct=net.min(), bestPct=net.max()))
    return pd.DataFrame(output)


def research(raw, periodNames, output, suffix=''):
    pairs, summaries = relations(raw, periodNames)
    events = eventStudy(raw, periodNames)
    for name, table in [('pairs', pairs), ('correlations', summaries), ('events', events)]:
        table.to_csv(output / f'{name}{suffix}.csv', index=False, float_format='%.7f')
    print(summaries.round(4).to_string(index=False), flush=True)


if __name__ == '__main__':
    options = arguments()
    common = readHistory(options.directory)
    research(common, ['first2025', 'second2025', 'year2025', 'year2026'], options.output)
    allMarkets = readHistory(options.directory, '2026-01-01', True)
    research(allMarkets, ['year2025'], options.output, 'WithTon')
