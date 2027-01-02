import argparse
import itertools
import json
import pathlib

import numpy as np
import pandas as pd

from fundingCarryResearch import assets, capital, load, periods, scenarios, spotFee

positionBudget = 300.
maxPositions = 2

def prepare(history):
    for asset, values in history.items():
        close = pd.Series(values['spot'][:, 3])
        values['hourReturn'] = close.pct_change().shift(1).to_numpy()
        values['dayReturn'] = close.pct_change(24).shift(1).to_numpy()
        values['trend'] = (close / close.rolling(72).mean()-1).shift(1).to_numpy()

def replay(index, history, start, end, policy, friction):
    first, last = index.searchsorted(pd.Timestamp(start,tz='UTC')), index.searchsorted(pd.Timestamp(end,tz='UTC'))
    cash = peak = capital
    fees = drawdown = 0.
    positions = {}
    trades = []
    lastExit = {}
    for hour in range(first,last):
        for asset, position in list(positions.items()):
            quantity, entry, entryHour = position
            values = history[asset]
            signalPrice = values['spot'][hour-1,3]
            change = signalPrice / entry - 1
            if hour == last-1 or change >= policy['target'] or change <= -policy['stop'] or hour-entryHour >= policy['holdHours']:
                fill = values['spot'][hour,0] * (1-friction)
                fee = quantity * fill * spotFee
                proceeds = quantity * fill - fee
                cash += proceeds
                fees += fee
                trades.append(dict(asset=asset, entry=str(index[entryHour]), exit=str(index[hour]), net=proceeds-positionBudget))
                del positions[asset]
                lastExit[asset] = hour
        if hour < last-1 and len(positions) < maxPositions and cash >= positionBudget:
            candidates = []
            for asset, values in history.items():
                if asset in positions or hour-lastExit.get(asset,-1000) < policy['holdHours'] // 2:
                    continue
                annual = values['annual'][policy['lookbackDays']][hour]
                previous = values['annual'][policy['lookbackDays']][hour-1]
                daily = values['dayReturn'][hour]
                recovery = values['hourReturn'][hour]
                if not np.isfinite(annual) or not np.isfinite(previous):
                    continue
                if policy['family']=='contrarian':
                    valid = annual <= -policy['threshold'] and annual >= previous and daily <= -.01 and recovery >= .002
                    score = -annual
                else:
                    valid = annual >= policy['threshold'] and annual >= previous and daily >= .01 and values['trend'][hour] > 0 and recovery > 0
                    score = annual
                if valid:
                    candidates.append((score,asset))
            for _,asset in sorted(candidates,reverse=True):
                if len(positions) >= maxPositions or cash < positionBudget:
                    break
                entry = history[asset]['spot'][hour,0]*(1+friction)
                quantity = positionBudget/(entry*(1+spotFee))
                fees += quantity * entry * spotFee
                cash -= positionBudget
                positions[asset] = (quantity,entry,hour)
        equity = cash + sum(quantity*history[asset]['spot'][hour,3]*(1-friction)*(1-spotFee) for asset,(quantity,entry,entryHour) in positions.items())
        peak = max(peak,equity)
        drawdown = max(drawdown,(peak-equity)/peak*100)
    return dict(netPnl=cash-capital,returnPct=(cash/capital-1)*100,maxDrawdownPct=drawdown,trades=len(trades),wins=int(sum(trade['net']>0 for trade in trades)),fees=fees,tradeDetails=trades)

def run(directory):
    index,history = load(directory)
    prepare(history)
    policies = [dict(family=family,lookbackDays=days,threshold=threshold,holdHours=hold,target=target,stop=stop) for family,days,threshold,(hold,target,stop) in itertools.product(('contrarian','continuation'),(1,3),(.06,.12,.24),((12,.02,.02),(24,.035,.025),(72,.06,.04)))]
    rows = []
    for policy in policies:
        scores = {scenario:replay(index,history,*periods['calibration'],policy,friction) for scenario,friction in scenarios.items()}
        rows.append(dict(policy=policy,calibration=scores))
    def passes(result, minReturn=.5,minTrades=10):
        return result['returnPct']>=minReturn and result['maxDrawdownPct']<=15 and result['trades']>=minTrades
    ranked = sorted(rows,key=lambda row:row['calibration']['stress']['returnPct'],reverse=True)
    eligible = [row for row in ranked if all(passes(result) for result in row['calibration'].values())]
    chosen = eligible[0] if eligible else ranked[0]
    for period in ('validation','retrospective'):
        chosen[period] = {scenario:replay(index,history,*periods[period],chosen['policy'],friction) for scenario,friction in scenarios.items()}
    qualified=bool(eligible) and all(passes(result,1. if period=='retrospective' else .5,20 if period=='retrospective' else 10) for period in periods for result in chosen[period].values())
    compact=lambda result:{key:value for key,value in result.items() if key!='tradeDetails'}
    report=dict(qualified=qualified,selection='Single policy selected on stressed calibration, min return 0.5% in both 2025 halves, 1% in 2026; min trades 10 per half, 20 in 2026, max close drawdown 15%',assets=assets,periods=periods,scenarios=scenarios,spotFee=spotFee,positionBudget=positionBudget,maxPositions=maxPositions,policyCount=len(rows),calibrationEligible=len(eligible),candidate=chosen,calibrationResults=[dict(policy=row['policy'],normal=compact(row['calibration']['normal']),stress=compact(row['calibration']['stress'])) for row in ranked])
    pathlib.Path('fundingSentimentResults.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    print(json.dumps({key:value for key,value in report.items() if key not in ('calibrationResults','candidate')},indent=2))
    print(json.dumps({key:({scenario:compact(result) for scenario,result in values.items()} if key!='policy' else values) for key,values in chosen.items()},indent=2))

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,default=pathlib.Path('carryData'))
    run(parser.parse_args().directory)
