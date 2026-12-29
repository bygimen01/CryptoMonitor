import itertools

import numpy as np
import pandas as pd

assets = 'AAVE ADA APT ARB ATOM AVAX BCH BNB BTC DOGE DOT ETC ETH FIL HBAR INJ LINK LTC NEAR OP PEPE SOL SUI TRX UNI WIF XRP'.split()
accountName = 'Intraday Pulse 5m'
capital = 1000.
positionBudget = 200.
maxPositions = 4
fee = .002
slippage = .0005
normalHalfSpread = .0005
stressHalfSpread = .002
maxSpread = .0015
entryCap = .003
cooldownBars = 6
barMs = 300000
maxSignalAgeMs = 120000
warmupBars = 360
columns = ['time', 'open', 'high', 'low', 'close', 'volume']


def parameterGrid():
    return [
        dict(family=family, sensitivity=sensitivity, target=target, stop=stop, holdBars=holdBars)
        for family, sensitivity, (target, stop, holdBars) in itertools.product(
            ('pullback', 'reclaim', 'breakout'), (2.5, 3.5), ((.014, .009, 24), (.022, .014, 36), (.032, .020, 60)))
    ]


def features(frame):
    close = frame.close
    previousClose = close.shift()
    previousHigh = frame.high.shift()
    trueRange = pd.concat([frame.high - frame.low, (frame.high - previousClose).abs(), (frame.low - previousClose).abs()], axis=1).max(axis=1)
    atr = trueRange.rolling(24, min_periods=24).mean() / close
    fast = close.rolling(12).mean()
    slow = close.rolling(48).mean()
    trend = close.rolling(144).mean()
    recentHigh = frame.high.shift().rolling(24).max()
    recentLow = frame.low.rolling(3).min()
    priorLow = frame.low.shift().rolling(24).min()
    volumeRatio = frame.volume / frame.volume.shift().rolling(48).mean().replace(0, np.nan)
    dailyVolume = frame.volume.rolling(288).sum()
    location = (close - frame.low) / (frame.high - frame.low).replace(0, np.nan)
    depth = 1 - recentLow / recentHigh
    impulse = (close / previousClose - 1) / atr
    trendStrength = (fast / slow - 1) / atr
    common = (dailyVolume >= 2e6) & (atr >= .0014) & (atr <= .025) & (frame.volume > 0) & (close > frame.open)
    return dict(close=close, previousClose=previousClose, previousHigh=previousHigh, atr=atr,
                fast=fast, slow=slow, trend=trend, slowPrevious=slow.shift(12), recentHigh=recentHigh,
                recentLow=recentLow, priorLow=priorLow, volumeRatio=volumeRatio, location=location,
                depth=depth, impulse=impulse, trendStrength=trendStrength, common=common)


def signalScores(frameFeatures, parameters):
    values = frameFeatures
    close = values['close']
    atr = values['atr']
    sensitivity = parameters['sensitivity']
    depth = values['depth']
    volumeRatio = values['volumeRatio']
    family = parameters['family']
    if family == 'pullback':
        mask = (
            (values['fast'] > values['slow']) & (values['slow'] > values['slowPrevious']) &
            (close > values['slow']) & (close > values['previousHigh']) &
            (depth >= np.maximum(.004, sensitivity * atr)) & (depth <= 9 * atr) &
            (close <= values['recentHigh'] * 1.002) & (volumeRatio >= .8) & (values['location'] >= .60)
        )
        score = depth / atr + values['trendStrength'] + .25 * volumeRatio.clip(upper=4)
    elif family == 'reclaim':
        mask = (
            (depth >= np.maximum(.007, sensitivity * atr)) & (depth <= .09) &
            (values['recentLow'] <= values['priorLow'] * 1.002) &
            (close > values['previousClose']) & (values['location'] >= .72) &
            (values['impulse'] >= .35) & (volumeRatio >= 1.2) & (close >= values['trend'] * .94)
        )
        score = depth / atr + values['impulse'] + .25 * volumeRatio.clip(upper=4)
    elif family == 'breakout':
        mask = (
            (close > values['recentHigh']) & (values['fast'] > values['slow']) &
            (values['slow'] > values['trend']) & (values['slow'] > values['slowPrevious']) &
            (volumeRatio >= sensitivity / 2) & (values['location'] >= .65) &
            (close <= values['recentHigh'] * 1.012)
        )
        score = values['trendStrength'] + values['impulse'] + .5 * volumeRatio.clip(upper=4)
    else:
        raise ValueError('Unknown signal family')
    mask = mask & values['common']
    return score.where(mask & ~mask.shift(fill_value=False))


def validateParameters(parameters):
    if parameters not in parameterGrid():
        raise ValueError('Unknown pulse policy parameters')


def exitReason(close, referencePrice, elapsedBars, parameters):
    if close <= referencePrice * (1 - parameters['stop']):
        return 'stop'
    if close >= referencePrice * (1 + parameters['target']):
        return 'target'
    if elapsedBars >= parameters['holdBars']:
        return 'timeout'
    return None
