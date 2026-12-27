from types import SimpleNamespace

import numpy as np
import pandas as pd

from priceHistory import change, lag


def cycleCount(closes):
    high = closes[0].copy()
    low = high.copy()
    falling = np.zeros(len(high), dtype=bool)
    completed = np.zeros_like(closes, dtype=bool)
    for position, price in enumerate(closes):
        turn = falling & (price >= low * 1.02)
        drop = ~falling & (price <= high * .98)
        completed[position] = turn
        high = np.where(turn, price, np.maximum(high, price))
        low = np.where(drop, price, np.minimum(low, price))
        falling = (falling | drop) & ~turn
    return pd.DataFrame(completed).rolling(192).sum().shift().fillna(0).to_numpy()


def closestPeers(closes):
    hourly = np.log(closes[3::4])
    hourly = np.clip(np.diff(hourly, axis=0), -.03, .03)
    peers = np.zeros_like(closes, dtype=np.int16)
    for start in range(96 * 15, len(closes), 96):
        returns = hourly[start // 4 - 1 - 14 * 24:start // 4 - 1]
        correlation = np.corrcoef(returns.T)
        np.fill_diagonal(correlation, -np.inf)
        peers[start:start + 96] = correlation.argmax(axis=1)
    return peers


def ordered(name, hours, threshold, mask, rank, liquid, repeat=False):
    if not repeat:
        mask = mask & ~lag(mask)
    times, symbols = np.where(mask & liquid)
    scores = rank[times, symbols]
    order = np.lexsort((symbols, -scores, times))
    return SimpleNamespace(family=name, hours=hours, threshold=threshold, entries=times[order] + 1,
                           coins=symbols[order], key=f'{name}_{hours}_{threshold}')


def tailConditions(bars, draw, priorMean, level, volume=3, location=65, rebound=1):
    recovery = (bars.closes - bars.lows) / np.maximum(bars.highs - bars.lows, 1e-14)
    return ((draw >= level) & (recovery >= location / 100) &
            (bars.closes > bars.lows * (1 + rebound / 100)) & (bars.volume > priorMean * volume))


def tailBounce(bars, hours=12, depth=12, volume=3, location=65, rebound=1):
    if bars.minutes != 15:
        raise ValueError('Expected closed 15 minute candles')
    turnover = pd.DataFrame(bars.volume).rolling(96).sum()
    priorMean = turnover.shift().to_numpy() / 96
    liquid = (turnover.to_numpy() >= 2e6) & (bars.volume > 0)
    peak = pd.DataFrame(bars.closes).rolling(hours * 4).max().shift().to_numpy()
    draw = 1 - bars.lows / peak
    mask = tailConditions(bars, draw, priorMean, depth / 100, volume, location, rebound)
    return ordered('tailBounce', hours, depth, mask, draw, liquid)


def signals(bars, families=None):
    if bars.minutes != 15:
        raise ValueError('These rules require 15 minute candles')
    def want(name):
        return families is None or name in families
    closes = bars.closes
    frame = pd.DataFrame(closes)
    turnover = pd.DataFrame(bars.volume).rolling(96).sum().to_numpy()
    liquid = (turnover >= 2e6) & (bars.volume > 0)
    if want('dip14'):
        depth = 1 - closes / frame.rolling(48).max().shift().to_numpy()
        crossed = (depth >= .14) & (lag(depth) < .14) & (cycleCount(closes) >= 3)
        yield ordered('dip14', 12, 14, crossed, depth, liquid, True)
    if families == {'dip14'}:
        return
    altcoins = ~np.isin(bars.names, ['BTC', 'ETH'])
    bitcoin = bars.names.index('BTC')
    ethereum = bars.names.index('ETH')
    peers = closestPeers(closes) if want('peerGap') else None
    quarter = change(closes)
    oneHour = change(closes, 4)
    medianQuarter = np.median(quarter, axis=1, keepdims=True)
    daily = change(closes, 96)
    priorMean = lag(turnover) / 96
    volumeBurst = bars.volume > priorMean * 3
    for hours in [1, 4, 12, 24]:
        width = hours * 4
        returns = change(closes, width)
        market = np.median(returns, axis=1, keepdims=True)
        excess = returns - market
        peak = frame.rolling(width).max().shift().to_numpy()
        depth = 1 - closes / peak
        draw = 1 - bars.lows / peak
        lows = pd.DataFrame(depth).rolling(5).max().to_numpy()
        if want('peerGap'):
            leader = np.take_along_axis(returns, peers, axis=1)
            gap = leader - returns
        for threshold in [3, 5, 8, 12]:
            level = threshold / 100
            if want('isolatedDip'):
                mask = (excess <= -level) & (market >= -.01) & (returns < 0)
                yield ordered('isolatedDip', hours, threshold, mask, -excess, liquid)
            if want('peerGap'):
                mask = (gap >= level) & (leader >= -.01) & (returns < 0)
                yield ordered('peerGap', hours, threshold, mask, gap, liquid)
            if want('tailBounce'):
                mask = tailConditions(bars, draw, priorMean, level)
                yield ordered('tailBounce', hours, threshold, mask, draw, liquid)
            if want('powerDip'):
                mask = (depth >= level) & (lag(daily, width) > .05) & (market >= -.02)
                yield ordered('powerDip', hours, threshold, mask, depth, liquid)
            if want('marketTurns'):
                mask = (lows >= level) & (depth >= level / 2) & (medianQuarter >= .005) & (quarter > 0)
                yield ordered('marketTurns', hours, threshold, mask, depth, liquid)
            if want('delayedTurn'):
                mask = (lows >= level) & (depth >= level / 2) & (medianQuarter >= .005) & (quarter <= 0)
                yield ordered('delayedTurn', hours, threshold, mask, depth, liquid)
            if want('strongBreak'):
                mask = (excess >= level) & (closes > peak) & volumeBurst & (market > 0)
                yield ordered('strongBreak', hours, threshold, mask, excess, liquid)
            if want('panic'):
                mask = (depth >= level) & (market <= -level / 2) & (returns < market)
                yield ordered('panic', hours, threshold, mask, depth, liquid)
            if want('btcHolds'):
                mask = (depth >= level) & (returns[:, bitcoin:bitcoin + 1] >= 0) & altcoins
                yield ordered('btcHolds', hours, threshold, mask, depth, liquid)
            if want('liquidation'):
                mask = (returns <= -level) & volumeBurst & (quarter <= -.01)
                yield ordered('liquidation', hours, threshold, mask, -returns, liquid)
        for threshold in [1.5, 2.5, 4]:
            level = threshold / 100
            for source, name in [(bitcoin, 'btcLag'), (ethereum, 'ethLag')]:
                if want(name):
                    shift = returns[:, source:source + 1]
                    mask = (shift >= level) & (returns < level / 3) & (returns >= -.01) & altcoins
                    yield ordered(name, hours, threshold, mask, shift - returns, liquid)
            if want('broadTurn'):
                previous = lag(market)
                mask = (previous <= -level) & (medianQuarter >= .005) & (returns < 0)
                yield ordered('broadTurn', hours, threshold, mask, -returns, liquid)
            if want('breadthBreak'):
                broad = (returns >= level).mean(axis=1, keepdims=True) >= .7
                mask = broad & (returns > market) & (oneHour > 0)
                yield ordered('breadthBreak', hours, threshold, mask, returns, liquid)
