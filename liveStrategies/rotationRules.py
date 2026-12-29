import itertools

import numpy as np
import pandas as pd

from pulseRules import assets, capital, fee, slippage, normalHalfSpread, stressHalfSpread

accountName = 'Relative Rotation 1h'
positionBudget = 200.
maxPositions = 4
hourSeconds = 3600
barsPerHour = 12
entryCap = .005
stopLoss = .05
warmupHours = 192
minimumHoldHours = 8
cooldownHours = 4
minimumQuarterTrades = 22
maximumQuarterDrawdown = 20.


def parameterGrid():
    return [
        dict(family=family, horizon=horizon, regime=regime, cadence=cadence, rankBuffer=buffer)
        for family, horizon, regime, cadence, buffer in itertools.product(
            ('momentum', 'pullback', 'relativeReversal'), (24, 72), ('none', 'bitcoin', 'breadth'), (2, 4), (2, 5))
    ]


def featureMatrices(closes, volumes, names):
    frame = pd.DataFrame(closes, columns=names)
    volume = pd.DataFrame(volumes, columns=names)
    returns = frame.pct_change(fill_method=None)
    volatility = returns.rolling(48).std().clip(lower=.0015)
    returnsByHorizon = {horizon: frame.pct_change(horizon, fill_method=None) for horizon in (1, 4, 6, 12, 24, 72, 168)}
    average24 = frame.rolling(24).mean()
    average72 = frame.rolling(72).mean()
    average168 = frame.rolling(168).mean()
    liquid = volume.rolling(24).sum() >= 2e6
    broadTrend = (frame > average72).mean(axis=1)
    bitcoin = frame['BTC']
    bitcoinReturn = returnsByHorizon[24]['BTC']
    modes = {
        'none': np.ones(len(frame), dtype=bool),
        'bitcoin': ((bitcoin > average72['BTC']) & (bitcoinReturn >= -.015)).to_numpy(),
        'breadth': ((broadTrend >= .55) & (bitcoinReturn >= -.025)).to_numpy()
    }
    return dict(close=frame, returns=returnsByHorizon, volatility=volatility, average24=average24,
                average72=average72, average168=average168, liquid=liquid, marketModes=modes)


def rankScores(features, parameters):
    close = features['close']
    returns = features['returns']
    horizon = parameters['horizon']
    medium = returns[horizon]
    broad = returns[168]
    volatility = features['volatility']
    common = features['liquid'] & (volatility <= .035) & (close >= features['average168'] * .90)
    if parameters['family'] == 'momentum':
        score = medium / (volatility * np.sqrt(horizon))
        eligible = common & (medium > 0) & (close > features['average24']) & (broad > -.04)
    elif parameters['family'] == 'pullback':
        score = medium / (volatility * np.sqrt(horizon)) - .5 * returns[6] / (volatility * np.sqrt(6))
        eligible = common & (medium > .008) & (returns[6] < -.002) & (returns[6] >= -.065) & (returns[1] > 0)
    elif parameters['family'] == 'relativeReversal':
        relative = returns[12].sub(returns[12].median(axis=1), axis=0)
        score = -relative / (volatility * np.sqrt(12)) + .25 * medium / (volatility * np.sqrt(horizon))
        eligible = common & (relative < -.012) & (returns[1] > 0) & (medium > -.045) & (close > features['average168'] * .94)
    else:
        raise ValueError('Unknown rotation signal family')
    scores = score.where(eligible).to_numpy(dtype=float)
    scores[~np.isfinite(scores)] = -np.inf
    return scores, features['marketModes'][parameters['regime']]


def rankedAssets(scores):
    ordered = np.argsort(-scores, kind='stable')
    return [int(index) for index in ordered if np.isfinite(scores[index])]
