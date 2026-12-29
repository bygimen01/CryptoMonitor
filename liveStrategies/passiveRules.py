import itertools

import numpy as np
import pandas as pd

from pulseRules import assets, capital, fee, slippage, normalHalfSpread, stressHalfSpread

accountName = 'Passive Range Capture'
positionBudget = 200.
maxPositions = 4
barsPerHour = 12
minimumQuarterTrades = 22
maximumQuarterDrawdown = 20.
normalPenetration = .0008
stressPenetration = .003


def parameterGrid():
    return [
        dict(regime=regime, entryOffset=offset, cadence=cadence, target=target, stop=stop, holdHours=hold)
        for regime, offset, cadence, (target, stop, hold) in itertools.product(
            ('range', 'uptrend'), (.006, .012, .022), (4, 8), ((.012, .018, 18), (.022, .03, 36), (.04, .045, 72)))
    ]


def featureMatrices(close, volume, names):
    frame = pd.DataFrame(close, columns=names)
    turnover = pd.DataFrame(volume, columns=names).rolling(24).sum()
    average24 = frame.rolling(24).mean()
    average72 = frame.rolling(72).mean()
    average168 = frame.rolling(168).mean()
    hourlyVolatility = frame.pct_change(fill_method=None).rolling(48).std()
    dailyChange = frame.pct_change(24, fill_method=None)
    btcDaily = dailyChange['BTC']
    breadth = (frame > average72).mean(axis=1)
    market = {'range': ((btcDaily.abs() <= .035) & (breadth >= .30) & (breadth <= .75)).to_numpy(),
              'uptrend': ((frame['BTC'] > average72['BTC']) & (breadth >= .50) & (btcDaily >= -.015)).to_numpy()}
    return dict(close=frame, average24=average24, average72=average72, average168=average168, turnover=turnover,
                volatility=hourlyVolatility, dailyChange=dailyChange, market=market)


def entryOrders(features, parameters):
    close = features['close']
    average24 = features['average24']
    average72 = features['average72']
    average168 = features['average168']
    volatility = features['volatility']
    common = (features['turnover'] >= 2e6) & (volatility >= .003) & (volatility <= .035) & (
        close >= average168 * .94) & (close >= average72 * .945) & (close <= average24 * 1.045) & (features['dailyChange'] >= -.065)
    if parameters['regime'] == 'uptrend':
        common &= (average24 >= average72) & (average72 >= average168 * .98)
    else:
        common &= (average24 / average72 - 1).abs() <= .035
    limits = np.minimum(close * (1 - parameters['entryOffset']), average24 * .997)
    room = average24 / limits - 1
    score = room + 2 * volatility - .25 * (close / average72 - 1).abs()
    eligible = common & (room >= parameters['target'] * .45)
    scores = score.where(eligible).to_numpy(dtype=float)
    scores[~np.isfinite(scores)] = -np.inf
    return limits.to_numpy(dtype=float), scores, features['market'][parameters['regime']]
