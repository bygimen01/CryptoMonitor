import itertools

import numpy as np
import pandas as pd

from pulseRules import assets, capital, positionBudget, maxPositions, fee, slippage, normalHalfSpread, stressHalfSpread, maxSpread, entryCap, cooldownBars, barMs, maxSignalAgeMs, columns, exitReason

accountName='Tail Frequency Recovery'
warmupBars=360


def parameterGrid():
    return [dict(family='tailFrequency',sensitivity=depth,volumeRatio=volume,target=target,stop=stop,holdBars=hold)
            for depth,volume,(target,stop,hold) in itertools.product((.045,.06,.08,.10,.12),(2.,3.),
            ((.02,.08,288),(.03,.06,144),(.025,.12,288)))]


def features(frame):
    timestamps=frame.time.to_numpy(dtype=np.int64)
    barUnit=300000 if timestamps[-1]>100000000000 else 300
    closing=timestamps if barUnit==300000 else timestamps+barUnit
    origin=(closing-1)//(barUnit*3)
    groups=frame.assign(group=origin).groupby('group',sort=True).agg(open=('open','first'),high=('high','max'),
        low=('low','min'),close=('close','last'),volume=('volume','sum'),count=('time','size'))
    groups=groups[groups['count']==3]
    peak=groups.close.shift().rolling(48).max()
    volumeRatio=groups.volume/groups.volume.shift().rolling(96).mean().replace(0,np.nan)
    depth=1-groups.low/peak
    wick=(groups.close-groups.low)/(groups.high-groups.low).replace(0,np.nan)
    recovery=groups.close/groups.low-1
    liquidity=(groups.volume.rolling(96).sum()>=2e6)&(groups.volume>0)
    return dict(depth=depth,wick=wick,recovery=recovery,volumeRatio=volumeRatio,liquidity=liquidity,
                closing=closing,barUnit=barUnit,index=frame.index)


def signalScores(values,parameters):
    mask=(values['depth']>=parameters['sensitivity'])&(values['wick']>=.65)&(values['recovery']>=.01)&(
        values['volumeRatio']>=parameters['volumeRatio'])&values['liquidity']
    scores=(values['depth']+.01*values['volumeRatio'].clip(upper=10)).where(mask&~mask.shift(fill_value=False))
    result=pd.Series(np.nan,index=values['index'],dtype=float)
    closing=values['closing']
    barUnit=values['barUnit']
    aligned=np.flatnonzero(closing%(3*barUnit)==0)
    groups=(closing[aligned]-1)//(3*barUnit)
    result.iloc[aligned]=scores.reindex(groups).to_numpy()
    return result


def validateParameters(parameters):
    if parameters not in parameterGrid():
        raise ValueError('Unknown tail frequency parameters')
