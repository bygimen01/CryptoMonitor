import argparse
import itertools
import json
import pathlib

import numpy as np
import pandas as pd

from multiRegimeResearch import assets, derivativeAssets, interval, loadSpot, periods, scenarios, spotFee, perpFee, capital, passes

longBudget=300.
shortBudget=200.
marginBudget=400.
pairBudget=200.

def prepareSwing(history):
    close=pd.DataFrame({asset:values['spot'][:,3] for asset,values in history.items()})[list(assets)]
    returns=close.pct_change()
    volatility=returns.rolling(168).std().clip(lower=.0015)
    features={}
    for fastHours,slowHours in ((48,168),(72,336),(168,720)):
        fast=close.ewm(span=fastHours,adjust=False,min_periods=fastHours).mean()
        slow=close.ewm(span=slowHours,adjust=False,min_periods=slowHours).mean()
        gap=fast/slow-1
        breadth=(close>slow).mean(axis=1)
        momentum=close.pct_change(slowHours)
        daily=close.pct_change(24)
        four=close.pct_change(4)
        retreat=(close/close.rolling(72).max()-1)
        panic=(four['BTC']<-.035)|(daily['BTC']<-.065)
        bull=(gap['BTC']>.003)&(close['BTC']>slow['BTC'])&(breadth>=.5)
        bear=(gap['BTC']<-.003)&(close['BTC']<slow['BTC'])&(breadth<=.5)
        regime=np.where(panic,3,np.where(bull,0,np.where(bear,2,1)))
        upward=(gap>.002)&(close>slow)&(momentum>0)
        downward=(gap<-.002)&(close<slow)&(momentum<0)
        longScore=(momentum/volatility).where(upward)
        shortScore=(-momentum/volatility).where(downward)
        rangeScore=(-retreat/volatility).where((retreat<=-.04)&(close>fast*.95)&(returns>0))
        shifted=lambda frame:frame.shift(1).to_numpy()
        features[(fastHours,slowHours)]=dict(regime=np.r_[1,regime[:-1]],longScore=shifted(longScore),shortScore=shifted(shortScore),rangeScore=shifted(rangeScore),up=shifted(upward.astype(float)),down=shifted(downward.astype(float)),gap=shifted(gap),panicRecovery=shifted((daily<-.045)&(four>.01)))
    return features

def replay(index,history,features,start,end,policy,friction,trace=False,entryGate=None):
    first,last=interval(index,start,end)
    cash=capital
    positions={}
    profits=[]
    fees=funding=0.
    equityPath=[capital]
    modes={}
    lastExit={}
    liquidation=False
    closedCounts=np.zeros(len(index),dtype=int)
    sidePnl=np.zeros((len(index),3))
    sideCounts=np.zeros((len(index),3),dtype=int)
    sideIndex={'long':0,'short':1,'pair':2}
    equitySeries=np.full(len(index),np.nan)
    for hour in range(first,last):
        selectedPolicy=policy(hour) if callable(policy) else policy
        selectedValues=features[selectedPolicy['fastHours'],selectedPolicy['slowHours']] if selectedPolicy else None
        selectedRegime=int(selectedValues['regime'][hour]) if selectedPolicy else None
        selectedRebalance=selectedPolicy is not None and hour%selectedPolicy['cadenceHours']==1
        blocked=set()
        for asset,position in list(positions.items()):
            direction,quantity,entry,perpEntry,margin,spent,entryHour,peak,received,entryRegime,positionPolicy=position
            values=features[positionPolicy['fastHours'],positionPolicy['slowHours']]
            regime=int(values['regime'][hour])
            rebalance=hour%positionPolicy['cadenceHours']==1
            data=history[asset]
            assetIndex=assets.index(asset)
            if direction!='long':
                payment=quantity*data['mark'][hour,0]*data['funding'][hour]
                margin+=payment
                received+=payment
                funding+=payment
                mark=data['mark'][hour,0]
                if margin+quantity*(perpEntry-mark)<=.01*quantity*mark:
                    liquidation=True
                    break
                marginExit=margin+quantity*(perpEntry-mark)<=.40*quantity*mark
            else:
                marginExit=False
            if direction=='long':
                mark=data['spot'][hour-1,3]
                peak=max(peak,mark)
                stop=mark<=entry*(1-positionPolicy['stop']) or mark<=peak*(1-positionPolicy['trailing'])
                if entryRegime==1:
                    signal=mark>=entry*1.04 or hour-entryHour>=72
                else:
                    signal=regime not in (0,3) or values['up'][hour,assetIndex]!=1
            elif direction=='short':
                mark=data['perp'][hour-1,3]
                peak=min(peak,mark)
                stop=mark>=perpEntry*(1+positionPolicy['stop']) or mark>=peak*(1+positionPolicy['trailing'])
                signal=regime not in (2,3) or values['down'][hour,assetIndex]!=1
            else:
                stop=False
                signal=data['annual'][7][hour]<-.03 or data['basis'][hour]<-.005 or hour-entryHour>=720 or (regime in (0,2) and hour-entryHour>=168)
            closeSignal=rebalance and hour-entryHour>=positionPolicy['minHoldHours'] and signal
            if stop or marginExit or closeSignal or hour==last-1:
                if direction=='long':
                    fill=data['spot'][hour,0]*(1-friction)
                    exitFee=quantity*fill*spotFee
                    proceeds=quantity*fill-exitFee
                elif direction=='short':
                    fill=data['perp'][hour,0]*(1+friction)
                    exitFee=quantity*fill*perpFee
                    proceeds=margin+quantity*(perpEntry-fill)-exitFee
                else:
                    fill=data['spot'][hour,0]*(1-friction)
                    perpFill=data['perp'][hour,0]*(1+friction)
                    exitFee=quantity*(fill*spotFee+perpFill*perpFee)
                    proceeds=quantity*fill+margin+quantity*(perpEntry-perpFill)-exitFee
                net=proceeds-spent
                cash+=proceeds
                fees+=exitFee
                profits.append(net)
                closedCounts[hour]+=1
                sidePnl[hour,sideIndex[direction]]+=net
                sideCounts[hour,sideIndex[direction]]+=1
                key=f'{direction}:{entryRegime}'
                summary=modes.setdefault(key,dict(trades=0,netPnl=0.,wins=0))
                summary['trades']+=1
                summary['netPnl']+=float(net)
                summary['wins']+=int(net>0)
                del positions[asset]
                lastExit[asset]=hour
                blocked.add(asset)
            else:
                positions[asset]=(direction,quantity,entry,perpEntry,margin,spent,entryHour,peak,received,entryRegime,positionPolicy)
        if liquidation:
            break
        if selectedRebalance and hour<last-1 and len(positions)<2:
            values=selectedValues
            regime=selectedRegime
            candidates=[]
            if regime==0:
                candidates=[(score,asset,'long') for asset,score in zip(assets,values['longScore'][hour]) if np.isfinite(score)]
            elif regime==2 and selectedPolicy['shorts']:
                candidates=[(score,asset,'short') for asset,score in zip(assets,values['shortScore'][hour]) if asset in derivativeAssets and np.isfinite(score)]
            elif regime==1 and selectedPolicy['rangeMode']=='reversal':
                candidates=[(score,asset,'long') for asset,score in zip(assets,values['rangeScore'][hour]) if np.isfinite(score)]
            elif regime==1 and selectedPolicy['rangeMode']=='carry':
                candidates=[(data['annual'][7][hour],asset,'pair') for asset,data in history.items() if asset in derivativeAssets and data['annual'][7][hour]>=.06 and data['basis'][hour]>=-.001]
            for score,asset,direction in sorted(candidates,reverse=True):
                if len(positions)>=2:
                    break
                if asset in positions or asset in blocked or hour-lastExit.get(asset,-1000)<24 or (entryGate is not None and not entryGate(hour,direction)):
                    continue
                data=history[asset]
                if direction=='long':
                    if cash<longBudget:
                        continue
                    entry=data['spot'][hour,0]*(1+friction)
                    if entry>data['spot'][hour-1,3]*1.012:
                        continue
                    quantity=longBudget/(entry*(1+spotFee))
                    entryFee=quantity*entry*spotFee
                    spent=longBudget
                    perpEntry=margin=0.
                    peak=entry
                elif direction=='short':
                    if cash<marginBudget+2:
                        continue
                    perpEntry=data['perp'][hour,0]*(1-friction)
                    if perpEntry<data['perp'][hour-1,3]*.988:
                        continue
                    quantity=shortBudget/perpEntry
                    entryFee=quantity*perpEntry*perpFee
                    spent=marginBudget+entryFee
                    entry=0.
                    margin=marginBudget
                    peak=perpEntry
                else:
                    if cash<pairBudget+marginBudget+2:
                        continue
                    entry=data['spot'][hour,0]*(1+friction)
                    perpEntry=data['perp'][hour,0]*(1-friction)
                    quantity=pairBudget/entry
                    entryFee=quantity*(entry*spotFee+perpEntry*perpFee)
                    margin=marginBudget
                    spent=pairBudget+margin+entryFee
                    peak=0.
                cash-=spent
                fees+=entryFee
                positions[asset]=(direction,quantity,entry,perpEntry,margin,spent,hour,peak,0.,regime,selectedPolicy)
        equity=cash
        for asset,position in positions.items():
            direction,quantity,entry,perpEntry,margin,spent,entryHour,peak,received,entryRegime,positionPolicy=position
            data=history[asset]
            if direction!='long':
                markHigh=data['mark'][hour,1]
                if margin+quantity*(perpEntry-markHigh)<=.01*quantity*markHigh:
                    liquidation=True
                    break
                perpClose=data['perp'][hour,3]*(1+friction)
                equity+=margin+quantity*(perpEntry-perpClose)-quantity*perpClose*perpFee
            if direction!='short':
                equity+=quantity*data['spot'][hour,3]*(1-friction)*(1-spotFee)
        equityPath.append(equity)
        equitySeries[hour]=equity
        if liquidation:
            break
    if liquidation:
        result=dict(netPnl=None,returnPct=None,maxDrawdownPct=None,trades=len(profits),liquidations=1)
        if trace:
            result.update(equity=equitySeries,counts=closedCounts,sidePnl=sidePnl,sideCounts=sideCounts,failedHour=hour)
        return result
    path=np.array(equityPath)
    peak=np.maximum.accumulate(path)
    result=dict(netPnl=float(cash-capital),returnPct=float((cash/capital-1)*100),maxDrawdownPct=float((1-path/peak).max()*100),trades=len(profits),wins=int(sum(value>0 for value in profits)),fees=float(fees),funding=float(funding),netWithoutBestTrade=float(cash-capital-max(0.,max(profits,default=0.))),liquidations=0,modeResults=modes)
    if trace:
        result.update(equity=equitySeries,counts=closedCounts,sidePnl=sidePnl,sideCounts=sideCounts)
    return result

def profilesList():
    return [dict(fastHours=fast,slowHours=slow,cadenceHours=cadence,minHoldHours=hold,stop=stop,trailing=trail,shorts=shorts,rangeMode=rangeMode) for (fast,slow),(cadence,hold),(stop,trail),shorts,rangeMode in itertools.product(((48,168),(72,336),(168,720)),((12,48),(24,72)),((.055,.075),(.08,.12)),(False,True),('cash','reversal','carry'))]

def run(directory):
    index,history=loadSpot(directory)
    features=prepareSwing(history)
    profiles=profilesList()
    rows=[]
    for policy in profiles:
        scores={scenario:replay(index,history,features,*periods['calibration'],policy,friction) for scenario,friction in scenarios.items()}
        rows.append(dict(policy=policy,calibration=scores))
        if len(rows)%12==0:
            print(f'Calibration {len(rows)}/{len(profiles)}',flush=True)
    candidates={}
    for shorts in (False,True):
        group=[row for row in rows if row['policy']['shorts']==shorts]
        eligible=[row for row in group if all(passes(result,'calibration') for result in row['calibration'].values())]
        selected=max(eligible or group,key=lambda row:row['calibration']['stress']['returnPct'] if row['calibration']['stress']['returnPct'] is not None else -1e9)
        result=dict(policy=selected['policy'],calibration=selected['calibration'],eligibleCalibration=len(eligible))
        for period in ('validation','retrospective'):
            result[period]={scenario:replay(index,history,features,*periods[period],selected['policy'],friction) for scenario,friction in scenarios.items()}
        result['qualified']=bool(eligible) and all(passes(metrics,period) for period in periods for metrics in result[period].values())
        candidates['spotFutures' if shorts else 'spotOnly']=result
    report=dict(method='Slow multi-regime rotation: bullish spot long, bearish collateralized perpetual short (optional), range cash/reversal/carry, panic no new positions. Next-hour open, one-sided adverse fill cap, funding debits/credits, explicit collateral, no leverage above allocated margin, held positions exit according to frozen module rules and hysteresis. Outer profile selected on calibration only.',policyCount=len(profiles),assets=assets,derivativeAssets=derivativeAssets,periods=periods,scenarios=scenarios,candidates=candidates,calibrationRows=rows)
    pathlib.Path('multiRegimeSwingResults.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    print(json.dumps(candidates,indent=2),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,default=pathlib.Path('carryData'))
    run(parser.parse_args().directory)
