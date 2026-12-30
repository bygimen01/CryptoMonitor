import itertools

import tailFrequencyRules as tail
from pulseRules import assets, capital, maxPositions, fee, slippage, normalHalfSpread, stressHalfSpread, cooldownBars, columns

accountName='Tail Limit Recovery'
orderLifetime=12
normalPenetration=.0008
stressPenetration=.003


def parameterGrid():
    return [dict(family='tailLimit',sensitivity=depth,volumeRatio=3.,entryOffset=offset,positionBudget=budget,
                 target=target,stop=stop,holdBars=hold,protect=protect)
            for depth,offset,budget,(target,stop,hold,protect) in itertools.product(
                (.06,.08,.10,.12),(.004,.01,.018),(100.,200.),((.025,.06,288,0.),(.025,.12,288,.018),(.035,.06,144,.02)))]


def features(frame):
    return tail.features(frame)


def signalScores(values,parameters):
    return tail.signalScores(values,parameters)
