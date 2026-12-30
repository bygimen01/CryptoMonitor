import itertools

import numpy as np
import pandas as pd

import pulseRules as base
from pulseRules import assets, capital, positionBudget, maxPositions, fee, slippage, normalHalfSpread, stressHalfSpread, maxSpread, entryCap, cooldownBars, barMs, maxSignalAgeMs, warmupBars, columns, exitReason

accountName = 'Coin Adaptive Recovery 5m'


def parameterGrid():
    return [
        dict(family=family, sensitivity=depth, target=target, stop=stop, holdBars=hold)
        for family, depths in (('trendReload', (.012, .024)), ('failedBreakdown', (.025, .04)), ('rangeBreak', (.025, .045)))
        for depth, (target, stop, hold) in itertools.product(depths, ((.025, .018, 72), (.035, .025, 144), (.05, .035, 216)))
    ]


def features(frame):
    values = base.features(frame)
    close = frame.close
    values['dailyAverage'] = close.rolling(288).mean()
    values['slowSlope'] = values['slow'] / values['slow'].shift(12) - 1
    values['fastSlope'] = values['fast'] / values['fast'].shift(3) - 1
    values['high48'] = frame.high.shift().rolling(48).max()
    values['high72'] = frame.high.shift().rolling(72).max()
    values['low48'] = frame.low.shift().rolling(48).min()
    values['high24'] = frame.high.shift().rolling(24).max()
    values['recentHigh3'] = frame.high.shift().rolling(3).max()
    values['recentLow6'] = frame.low.rolling(6).min()
    values['priorLow24'] = frame.low.shift(6).rolling(24).min()
    values['depth48'] = 1 - values['recentLow6'] / values['high48']
    values['depth72'] = 1 - values['recentLow6'] / values['high72']
    values['range48'] = values['high48'] / values['low48'] - 1
    return values


def signalScores(values, parameters):
    depth = parameters['sensitivity']
    family = parameters['family']
    close = values['close']
    atr = values['atr']
    volume = values['volumeRatio']
    trend = (values['slow'] >= values['dailyAverage'] * 1.003) & (values['slowSlope'] > 0)
    if family == 'trendReload':
        mask = trend & (values['depth48'] >= depth) & (values['depth48'] <= .07) & (
            close > values['recentHigh3']) & (close >= values['slow'] * .985) & (
            close <= values['high48'] * .999) & (volume >= 1.25) & (values['location'] >= .65)
        score = values['depth48'] / atr + values['impulse'] + values['slowSlope'] / atr
    elif family == 'failedBreakdown':
        mask = (values['depth72'] >= depth) & (values['depth72'] <= .12) & (
            values['recentLow6'] <= values['priorLow24'] * 1.001) & (
            close > values['recentHigh3']) & (values['fastSlope'] >= 0) & (
            close >= values['dailyAverage'] * .94) & (volume >= 1.5) & (values['location'] >= .70)
        score = values['depth72'] / atr + values['impulse'] + .25 * volume.clip(upper=4)
    elif family == 'rangeBreak':
        mask = trend & (values['range48'] <= depth) & (close > values['high24']) & (
            close <= values['high24'] * 1.008) & (values['fast'] > values['slow']) & (
            volume >= 1.6) & (values['location'] >= .65)
        score = values['trendStrength'] + values['impulse'] + volume.clip(upper=5)
    else:
        raise ValueError('Unknown adaptive signal family')
    mask &= values['common']
    return score.where(mask & ~mask.shift(fill_value=False))


def validateParameters(parameters):
    if parameters not in parameterGrid():
        raise ValueError('Unknown adaptive coin parameters')
