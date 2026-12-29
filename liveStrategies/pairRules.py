import itertools

import numpy as np
import pandas as pd

assets = ['BNB', 'BTC', 'DOGE', 'ETH', 'SOL', 'XRP']
accountName = 'Neutral Pair Spread'
capital = 1000.
legBudget = 200.
maxPairs = 2
fee = .0005
slippage = .0005
normalHalfSpread = .0005
stressHalfSpread = .002
barsPerHour = 12
warmupHours = 192
minimumQuarterTrades = 22
maximumQuarterDrawdown = 20.
cooldownHours = 4
maintenance = .005


def parameterGrid():
    return [
        dict(family=family, window=window, threshold=threshold, minimumCorrelation=correlation,
             maxHoldHours=hold, target=target, stop=stop)
        for family, window, threshold, correlation, (hold, target, stop) in itertools.product(
            ('reversion', 'momentum'), (48, 96, 168), (2., 2.8), (.55, .75), ((24, .014, .02), (48, .025, .03)))
    ]


def pairFeatures(hourlyClose, names):
    frame = pd.DataFrame(np.log(hourlyClose), columns=names)
    returns = frame.diff()
    pairs = list(itertools.combinations(range(len(names)), 2))
    features = {}
    for first, second in pairs:
        ratio = frame.iloc[:, first] - frame.iloc[:, second]
        for window in (48, 96, 168):
            mean = ratio.rolling(window).mean()
            deviation = ratio.rolling(window).std().replace(0, np.nan)
            z = (ratio - mean) / deviation
            correlation = returns.iloc[:, first].rolling(window).corr(returns.iloc[:, second])
            features[(first, second, window)] = dict(z=z.to_numpy(), gap=(ratio - mean).to_numpy(),
                                                     correlation=correlation.to_numpy(), drift=ratio.diff(6).to_numpy())
    return pairs, features


def pairSignals(pairs, features, parameters):
    candidates = []
    for first, second in pairs:
        feature = features[(first, second, parameters['window'])]
        z = feature['z']
        gap = feature['gap']
        correlation = feature['correlation']
        crossed = (np.abs(z) >= parameters['threshold']) & np.r_[False, np.abs(z[:-1]) < parameters['threshold']]
        mask = crossed & (correlation >= parameters['minimumCorrelation']) & (np.abs(gap) >= .015)
        if parameters['family'] == 'momentum':
            mask &= np.sign(feature['drift']) == np.sign(z)
        sign = np.where(z > 0, -1, 1) if parameters['family'] == 'reversion' else np.where(z > 0, 1, -1)
        candidates.append(dict(first=first, second=second, z=z, score=np.where(mask, np.abs(gap) * correlation, -np.inf), sign=sign))
    return candidates
