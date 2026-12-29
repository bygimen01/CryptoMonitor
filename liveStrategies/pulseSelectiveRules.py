import itertools

import numpy as np

import pulseRules as base
from pulseRules import assets, capital, positionBudget, maxPositions, fee, slippage, normalHalfSpread, stressHalfSpread, entryCap, cooldownBars, columns

accountName = 'Intraday Selective Sweep 5m'


def parameterGrid():
    return [
        dict(family=family, sensitivity=depth, target=target, stop=stop, holdBars=hold)
        for family, depth, (target, stop, hold) in itertools.product(
            ('sweep', 'dropReversal'), (.025, .04, .06, .08),
            ((.02, .025, 72), (.035, .04, 144), (.05, .06, 288), (.02, .10, 288)))
    ]


def features(frame):
    values = base.features(frame)
    values['sweepDepth'] = 1 - frame.low / frame.high.shift().rolling(72).max()
    values['recovery'] = frame.close / frame.low - 1
    values['drawdown'] = 1 - frame.low.rolling(6).min() / frame.high.shift().rolling(48).max()
    values['newLow'] = frame.low.rolling(6).min() <= frame.low.shift(6).rolling(24).min() * 1.002
    values['liquid'] = frame.volume.rolling(288).sum() >= 2e6
    return values


def signalScores(values, parameters):
    depth = parameters['sensitivity']
    if parameters['family'] == 'sweep':
        mask = (values['sweepDepth'] >= depth) & (values['recovery'] >= .006) & (values['location'] >= .65) & (
            values['volumeRatio'] >= 2.)
        score = values['sweepDepth'] + values['recovery'] + .002 * values['volumeRatio'].clip(upper=8)
    elif parameters['family'] == 'dropReversal':
        mask = (values['drawdown'] >= depth) & values['newLow'] & (values['close'] > values['previousHigh']) & (
            values['location'] >= .60) & (values['volumeRatio'] >= 1.3) & (values['impulse'] >= .3)
        score = values['drawdown'] + .005 * values['impulse'] + .002 * values['volumeRatio'].clip(upper=8)
    else:
        raise ValueError('Unknown selective family')
    mask = mask & values['liquid'] & (values['atr'] >= .0014)
    return score.where(mask & ~mask.shift(fill_value=False))
