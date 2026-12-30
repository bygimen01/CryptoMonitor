import itertools

import numpy as np
import pandas as pd

from pairRules import assets,capital,legBudget,fee,slippage,normalHalfSpread,stressHalfSpread,barsPerHour,cooldownHours,maintenance

accountName='Directional Futures Trend'
maxPositions=3


def parameterGrid():
    return [dict(family=family,window=window,regime=regime,holdHours=hold,target=target,stop=stop)
            for family,window,regime,(hold,target,stop) in itertools.product(
                ('breakout','pullback'),(12,24,48),('coin','btc'),((24,.018,.012),(48,.03,.02),(72,.05,.035)))]


def features(history):
    opening=history['opening'][::barsPerHour]
    close=history['close'][barsPerHour-1::barsPerHour]
    high=history['high'].reshape(-1,barsPerHour,len(assets)).max(axis=1)
    low=history['low'].reshape(-1,barsPerHour,len(assets)).min(axis=1)
    frame=pd.DataFrame(close,columns=assets)
    highs=pd.DataFrame(high,columns=assets)
    lows=pd.DataFrame(low,columns=assets)
    previous=frame.shift().to_numpy()
    trueRange=np.fmax(high-low,np.fmax(np.abs(high-previous),np.abs(low-previous)))
    atr=pd.DataFrame(trueRange,columns=assets).rolling(24).mean()/frame
    daily=frame.ewm(span=24,adjust=False,min_periods=24).mean()
    weekly=frame.ewm(span=168,adjust=False,min_periods=168).mean()
    marketTrend=np.sign((daily['BTC']/weekly['BTC']-1).where(
        (daily['BTC']/weekly['BTC']-1).abs()>=.003,0.))
    cached={}
    for window in (12,24,48):
        fast=frame.ewm(span=window,adjust=False,min_periods=window).mean()
        slow=frame.ewm(span=window*4,adjust=False,min_periods=window*4).mean()
        cached[window]=dict(fast=fast,slow=slow,previousHigh=highs.shift().rolling(window).max(),
                             previousLow=lows.shift().rolling(window).min(),slowSlope=slow/slow.shift(6)-1,
                             pullbackLow=lows.rolling(3).min(),pullbackHigh=highs.rolling(3).max())
    return dict(close=frame,opening=opening,atr=atr,marketTrend=marketTrend,cached=cached)


def signals(values,parameters):
    close=values['close']
    atr=values['atr']
    frame=values['cached'][parameters['window']]
    fast=frame['fast']
    slow=frame['slow']
    trend=fast/slow-1
    common=(atr>=.002)&(atr<=.035)
    rising=(trend>=.003)&(frame['slowSlope']>0)
    falling=(trend<=-.003)&(frame['slowSlope']<0)
    if parameters['family']=='breakout':
        high=frame['previousHigh']
        low=frame['previousLow']
        upward=(close>high)&(close<=high*(1+1.5*atr))&rising
        downward=(close<low)&(close>=low*(1-1.5*atr))&falling
    elif parameters['family']=='pullback':
        upward=(close>fast)&(close.shift()<=fast.shift())&(frame['pullbackLow']<=fast*(1-.5*atr))&rising
        downward=(close<fast)&(close.shift()>=fast.shift())&(frame['pullbackHigh']>=fast*(1+.5*atr))&falling
    else:
        raise ValueError('Unknown directional family')
    if parameters['regime']=='btc':
        upward=upward.mul(values['marketTrend']>0,axis=0).astype(bool)
        downward=downward.mul(values['marketTrend']<0,axis=0).astype(bool)
    upward=upward&common
    downward=downward&common
    upward=upward&~upward.shift(fill_value=False)
    downward=downward&~downward.shift(fill_value=False)
    direction=np.where(upward,1,np.where(downward,-1,0))
    score=(trend.abs()/atr+(close/close.shift()-1).abs()/atr).to_numpy()
    return dict(direction=direction,score=np.where(direction!=0,score,-np.inf))
