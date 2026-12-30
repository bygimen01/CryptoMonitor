import itertools

import directionalFuturesRules as trend
from directionalFuturesRules import assets,capital,legBudget,fee,slippage,normalHalfSpread,stressHalfSpread,barsPerHour,cooldownHours,maintenance,maxPositions

accountName='Directional Futures Limit'
normalPenetration=.0008
stressPenetration=.003
orderLifetime=24


def parameterGrid():
    return [dict(family='breakout',window=window,regime=regime,entryOffset=offset,holdHours=hold,target=target,stop=stop,
                 protect=protect)
            for window,regime,offset,(hold,target,stop),protect in itertools.product(
                (24,48),('coin','btc'),(.002,.005,.01),((48,.03,.02),(72,.05,.035)),(0.,.02))]


def features(history):
    return trend.features(history)


def signals(values,parameters):
    return trend.signals(values,parameters)
