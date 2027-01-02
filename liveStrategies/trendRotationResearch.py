import argparse
import itertools
import json
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))

import marketDataLoader
import pulseRules

warmupStart='2024-12-01'
periods=dict(calibration=('2025-01-01','2025-07-01'),validation=('2025-07-01','2026-01-01'),retrospective=('2026-01-01','2026-12-29'))
capital=1000.
positionBudget=200.
maxPositions=4
fee=pulseRules.fee
slippage=pulseRules.slippage
scenarios=dict(normal=(pulseRules.normalHalfSpread,0),stress=(pulseRules.stressHalfSpread,1))


def offset(date):
    return int((pd.Timestamp(date)-pd.Timestamp(warmupStart)).total_seconds()//300)


def configurations():
    return [dict(lookbackHours=lookback,rebalanceHours=cadence,rankRetention=retention,marketGate=gate,volatilityAdjusted=adjusted) for lookback,cadence,retention,gate,adjusted in itertools.product((24,72,168),(4,12),(6,10),('none','bullish'),(False,True))]


def prepare(opening,closing,assets):
    if opening.shape!=closing.shape or opening.ndim!=2 or len(assets)!=opening.shape[1] or len(opening)%12:
        raise ValueError('Misaligned 5-minute history')
    if not np.isfinite(opening).all() or not np.isfinite(closing).all() or (opening<=0).any() or (closing<=0).any():
        raise ValueError('Invalid prices')
    hourly=pd.DataFrame(closing[11::12],columns=assets)
    hourlyReturns=hourly.pct_change(fill_method=None)
    volatility=hourlyReturns.rolling(72).std().clip(lower=.001)
    trend=hourly.ewm(span=72,adjust=False,min_periods=72).mean()
    breadth=(hourly>trend).mean(axis=1)
    bullish=((hourly['BTC']>trend['BTC'])&(breadth>=.45)).to_numpy()
    scores={}
    for lookback in (24,72,168):
        momentum=hourly.pct_change(lookback,fill_method=None)
        positive=(momentum>0)&(hourly>trend)
        for adjusted in (False,True):
            raw=momentum/volatility if adjusted else momentum
            scores[(lookback,adjusted)]=raw.where(positive).to_numpy()
    return dict(opening=opening,closing=closing,assets=assets,scores=scores,bullish=bullish)


def loadHistory(directory):
    assets=sorted(pulseRules.assets)
    opening=[]
    closing=[]
    for asset in assets:
        frame=marketDataLoader.loadMarketData(directory,asset,5,'spot',warmupStart,periods['retrospective'][1])
        values=frame[['open','high','low','close','volume']].to_numpy(dtype=float)
        if not np.isfinite(values).all() or (values[:,:4]<=0).any() or (values[:,4]<0).any() or (values[:,1]<np.maximum(values[:,0],values[:,3])).any() or (values[:,2]>np.minimum(values[:,0],values[:,3])).any():
            raise ValueError(f'Invalid historical OHLCV: {asset}')
        opening.append(values[:,0])
        closing.append(values[:,3])
        print(f'Loaded {asset}: {len(frame)} candles',flush=True)
    return prepare(np.stack(opening,axis=1),np.stack(closing,axis=1),assets)


def rankedAssets(scores):
    ordered=np.argsort(-np.where(np.isfinite(scores),scores,-np.inf),kind='stable')
    return [int(assetIndex) for assetIndex in ordered if np.isfinite(scores[assetIndex])]


def replay(history,policy,start,end,scenario):
    spread,delay=scenarios[scenario]
    opening,closing=history['opening'],history['closing']
    scores=history['scores'][(policy['lookbackHours'],policy['volatilityAdjusted'])]
    first,last=offset(start),offset(end)
    if first<12 or last>len(opening) or last-first<24:
        raise ValueError('Unavailable replay interval')
    buyMultiplier=(1+spread)*(1+slippage)
    sellMultiplier=(1-spread)*(1-slippage)
    cadence=policy['rebalanceHours']*12
    scheduled=range(first,last-1-delay,cadence)
    executed=[(boundary+delay,boundary//12-1) for boundary in scheduled]
    executed.append((last-1,None))
    cash=capital
    positions={}
    profits=[]
    fees=0.
    totalHolding=0
    peak=capital
    drawdown=0.
    previous=first
    exposureBars=0
    for execution,signalHour in executed:
        if execution>previous:
            equity=np.full(execution-previous,cash,dtype=float)
            for assetIndex,(quantity,entryIndex,budget) in positions.items():
                equity+=closing[previous:execution,assetIndex]*quantity*sellMultiplier*(1-fee)
            runningPeak=np.maximum.accumulate(np.r_[peak,equity])[1:]
            drawdown=max(drawdown,float(np.max(1-equity/runningPeak)))
            peak=max(peak,float(runningPeak[-1]))
            if positions:
                exposureBars+=execution-previous
        if signalHour is None or (policy['marketGate']=='bullish' and not history['bullish'][signalHour]):
            ranking=[]
        else:
            ranking=rankedAssets(scores[signalHour])
        retained=set(ranking[:policy['rankRetention']])
        for assetIndex in list(positions):
            if assetIndex in retained:
                continue
            quantity,entryIndex,budget=positions.pop(assetIndex)
            fill=opening[execution,assetIndex]*sellMultiplier
            gross=quantity*fill
            proceeds=gross*(1-fee)
            cash+=proceeds
            fees+=gross*fee
            profits.append(proceeds-budget)
            totalHolding+=execution-entryIndex
        for assetIndex in ranking[:maxPositions]:
            if assetIndex in positions or len(positions)>=maxPositions or cash+1e-8<positionBudget:
                continue
            fill=opening[execution,assetIndex]*buyMultiplier
            quantity=positionBudget/(fill*(1+fee))
            cash-=positionBudget
            fees+=quantity*fill*fee
            positions[assetIndex]=(quantity,execution,positionBudget)
        if cash<-1e-7:
            raise RuntimeError('Negative cash')
        previous=execution
    drawdown=max(drawdown,1-cash/max(peak,cash))
    if positions:
        raise RuntimeError('Unclosed positions')
    grossProfit=sum(profit for profit in profits if profit>0)
    grossLoss=-sum(profit for profit in profits if profit<0)
    trades=len(profits)
    return dict(netPnl=round(cash-capital,6),endingEquity=round(cash,6),returnPct=round((cash/capital-1)*100,6),maxDrawdownPct=round(drawdown*100,6),trades=trades,wins=int(sum(profit>0 for profit in profits)),profitFactor=round(grossProfit/grossLoss,6) if grossLoss else None,feesPaid=round(fees,6),meanHoldHours=round(totalHolding*5/60/trades,2) if trades else None,exposurePct=round(100*exposureBars/(last-first),3))


def meets(metrics,months):
    return metrics['trades']>=20*months and metrics['netPnl']>0 and metrics['maxDrawdownPct']<=10 and (metrics['profitFactor'] is None or metrics['profitFactor']>=1.15)


def run(history):
    rows=[]
    for policy in configurations():
        metrics={section:{scenario:replay(history,policy,*interval,scenario) for scenario in scenarios} for section,interval in periods.items()}
        calibration=metrics['calibration']
        qualified=all(meets(value,6) for value in calibration.values())
        score=min(value['returnPct'] for value in calibration.values())-.3*max(value['maxDrawdownPct'] for value in calibration.values())
        rows.append(dict(policy=policy,metrics=metrics,calibrationQualified=qualified,score=round(score,6)))
        print(json.dumps(dict(policy=policy,calibration=calibration['stress'],validation=metrics['validation']['stress'],retrospective=metrics['retrospective']['stress'])),flush=True)
    selected=max(rows,key=lambda row:(row['calibrationQualified'],min(value['trades'] for value in row['metrics']['calibration'].values())>=120,row['score']))
    eligible=selected['calibrationQualified'] and all(meets(value,6) for value in selected['metrics']['validation'].values()) and all(meets(value,12) for value in selected['metrics']['retrospective'].values())
    return dict(method='Long-only cross-sectional momentum rotation with absolute positive momentum and EMA trend, optional BTC/breadth gate, rank retention, and optional volatility normalization. Rankings from fully closed hourly candles, executions at the next 5-minute open or after a five-minute stress delay. Fixed 200 USDT per new entry, up to 4 holdings, 0.2% fee each side, slippage and spread. Portfolio marked at 5-minute closes net of hypothetical liquidation cost. Calibration only selects the policy; 2026 has been used in prior research and is retrospective, not independent holdout. Universe fixed to available complete historical assets; ignores historical book depth and survivorship bias.',assets=history['assets'],capital=capital,positionBudget=positionBudget,maxPositions=maxPositions,periods=periods,scenarios=scenarios,selected=selected,calibrationQualifiedCount=sum(row['calibrationQualified'] for row in rows),eligibleForPaperReview=eligible,rows=rows)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    options=parser.parse_args()
    report=run(loadHistory(options.history))
    options.output.parent.mkdir(exist_ok=True,parents=True)
    options.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:value for key,value in report.items() if key!='rows'},indent=2),flush=True)


if __name__=='__main__':
    main()
