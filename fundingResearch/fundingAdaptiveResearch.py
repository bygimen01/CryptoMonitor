import argparse
import itertools
import json
import pathlib

import numpy as np
import pandas as pd

from fundingCarryResearch import assets, capital, load, maintenance, perpFee, scenarios, spotFee

boundaries = ('2025-01-15','2025-04-01','2025-07-01','2025-10-01','2026-01-01','2026-04-01','2026-07-01','2026-10-01','2026-12-01')
carryProfiles = [dict(lookbackDays=days,entryAnnual=entry,exitAnnual=exit,minimumBasis=basis,spotBudget=budget,maximumHoldHours=hold) for days,entry,exit,basis,budget,hold in itertools.product((3,7,14),(.02,.08,.15),(-.05,0.),(-.003,0.),(250.,350.),(0,720))]
sentimentProfiles = [dict(lookbackDays=days,fundingZ=threshold,gate=gate,recovery=recovery,holdHours=hold,target=target,stop=stop) for days,threshold,gate,recovery,(hold,target,stop) in itertools.product((1,3),(-1.,-2.),('none','coin','market'),(.001,.003),((12,.025,.02),(24,.04,.03),(72,.065,.045)))]
positionBudget = 300.
marginBudget = 500.

def prepare(history):
    for asset, values in history.items():
        dailyRate = values['rate'].fillna(0.)
        values['annual'][14] = dailyRate.rolling(14*24,min_periods=14*24).sum().shift(1).to_numpy()*365/14
        values['basis'] = np.r_[np.nan, values['perp'][:-1,3]/values['spot'][:-1,3]-1]
        closing = pd.Series(values['spot'][:,3])
        values['recovery'] = closing.pct_change().shift(1).to_numpy()
        values['daily'] = closing.pct_change(24).shift(1).to_numpy()
        values['trend'] = (closing/closing.ewm(span=168,adjust=False,min_periods=168).mean()-1).shift(1).to_numpy()
        values['fundingZ'] = {}
        for days in (1,3):
            annual = pd.Series(values['annual'][days])
            mean = annual.shift(1).rolling(30*24,min_periods=14*24).mean()
            deviation = annual.shift(1).rolling(30*24,min_periods=14*24).std().clip(lower=.015)
            values['fundingZ'][days] = ((annual-mean)/deviation).to_numpy()
    return history

def bounds(index,start,end):
    return int(index.searchsorted(pd.Timestamp(start,tz='UTC'))),int(index.searchsorted(pd.Timestamp(end,tz='UTC')))

def metrics(cash,initial,equities,profits,fees,**extra):
    path = np.array([initial,*equities])
    peak = np.maximum.accumulate(path)
    return dict(netPnl=float(cash-initial),returnPct=float((cash/initial-1)*100),maxDrawdownPct=float(((peak-path)/peak).max()*100),trades=len(profits),wins=int(sum(value>0 for value in profits)),fees=float(fees),**extra)

def carryReplay(index,history,start,end,policy,friction,initial=capital,includePath=False):
    first,last = bounds(index,start,end)
    cash = initial
    position = None
    fees = funding = basisPnl = 0.
    profits = []
    equities = []
    marginExits = 0
    spotBudget = policy['spotBudget']
    for hour in range(first,last):
        exited = False
        if position is not None:
            asset,quantity,spotEntry,perpEntry,margin,entryHour,entryFee,received = position
            values = history[asset]
            payment = quantity*values['mark'][hour,0]*values['funding'][hour]
            margin += payment
            received += payment
            funding += payment
            position = (asset,quantity,spotEntry,perpEntry,margin,entryHour,entryFee,received)
            mark = values['mark'][hour,0]
            if margin+quantity*(perpEntry-mark) <= maintenance*quantity*mark:
                return dict(netPnl=None,returnPct=None,maxDrawdownPct=None,trades=len(profits),wins=0,fees=float(fees),liquidations=1)
            forceExit = margin+quantity*(perpEntry-mark) <= .40*quantity*mark
            annual = values['annual'][policy['lookbackDays']][hour]
            expired = policy['maximumHoldHours']>0 and hour-entryHour>=policy['maximumHoldHours']
            signalExit = hour%24==1 and hour-entryHour>=24 and (annual<policy['exitAnnual'] or values['basis'][hour]<-.005 or expired)
            if hour==last-1 or forceExit or signalExit:
                spotExit = values['spot'][hour,0]*(1-friction)
                perpExit = values['perp'][hour,0]*(1+friction)
                exitFee = quantity*(spotExit*spotFee+perpExit*perpFee)
                pricePnl = quantity*(spotExit-spotEntry+perpEntry-perpExit)
                cash += quantity*spotExit+margin+quantity*(perpEntry-perpExit)-exitFee
                profits.append(pricePnl+received-entryFee-exitFee)
                fees += exitFee
                basisPnl += pricePnl
                marginExits += int(forceExit)
                position = None
                exited = True
        if position is None and not exited and hour%24==1 and hour<last-1 and cash>=spotBudget+marginBudget+2:
            candidates = [(values['annual'][policy['lookbackDays']][hour],asset) for asset,values in history.items() if values['annual'][policy['lookbackDays']][hour]>=policy['entryAnnual'] and values['basis'][hour]>=policy['minimumBasis']]
            if candidates:
                _,asset = max(candidates)
                values = history[asset]
                spotEntry = values['spot'][hour,0]*(1+friction)
                perpEntry = values['perp'][hour,0]*(1-friction)
                quantity = spotBudget/spotEntry
                entryFee = quantity*(spotEntry*spotFee+perpEntry*perpFee)
                cash -= spotBudget+marginBudget+entryFee
                fees += entryFee
                position = (asset,quantity,spotEntry,perpEntry,marginBudget,hour,entryFee,0.)
        equity = cash
        if position is not None:
            asset,quantity,spotEntry,perpEntry,margin,entryHour,entryFee,received = position
            values = history[asset]
            markHigh = values['mark'][hour,1]
            if margin+quantity*(perpEntry-markHigh)<=maintenance*quantity*markHigh:
                return dict(netPnl=None,returnPct=None,maxDrawdownPct=None,trades=len(profits),wins=0,fees=float(fees),liquidations=1)
            spotClose = values['spot'][hour,3]*(1-friction)
            perpClose = values['perp'][hour,3]*(1+friction)
            equity += quantity*spotClose*(1-spotFee)+margin+quantity*(perpEntry-perpClose)-quantity*perpClose*perpFee
        equities.append(equity)
    result = metrics(cash,initial,equities,profits,fees,funding=float(funding),basisPnl=float(basisPnl),liquidations=0,marginExits=marginExits)
    if includePath:
        result['equities']=equities
    return result

def sentimentSignals(history,policy):
    result = {}
    for asset,values in history.items():
        annual = values['annual'][policy['lookbackDays']]
        score = -values['fundingZ'][policy['lookbackDays']]
        mask = (score>=-policy['fundingZ'])&(annual<.02)&(values['daily']<-.005)&(values['recovery']>=policy['recovery'])
        if policy['gate']=='coin':
            mask &= values['trend']>0
        if policy['gate']=='market':
            mask &= history['BTC']['trend']>0
        result[asset] = np.where(mask,score,-np.inf)
    return result

def sentimentReplay(index,history,start,end,policy,friction,initial=capital,includePath=False,signals=None):
    if signals is None:
        signals = sentimentSignals(history,policy)
    first,last = bounds(index,start,end)
    cash = initial
    fees = 0.
    profits = []
    equities = []
    positions = {}
    lastExit = {}
    for hour in range(first,last):
        for asset,(quantity,entry,entryHour) in list(positions.items()):
            change = history[asset]['spot'][hour-1,3]/entry-1
            if hour==last-1 or change>=policy['target'] or change<=-policy['stop'] or hour-entryHour>=policy['holdHours']:
                fill = history[asset]['spot'][hour,0]*(1-friction)
                fee = quantity*fill*spotFee
                proceeds = quantity*fill-fee
                cash += proceeds
                fees += fee
                profits.append(proceeds-positionBudget)
                del positions[asset]
                lastExit[asset]=hour
        if hour<last-1 and len(positions)<2 and cash>=positionBudget:
            candidates = [(scores[hour],asset) for asset,scores in signals.items() if asset not in positions and hour-lastExit.get(asset,-1000)>=policy['holdHours']//2 and np.isfinite(scores[hour])]
            for _,asset in sorted(candidates,reverse=True):
                if len(positions)>=2 or cash<positionBudget:
                    break
                entry=history[asset]['spot'][hour,0]*(1+friction)
                quantity=positionBudget/(entry*(1+spotFee))
                fees+=quantity*entry*spotFee
                cash-=positionBudget
                positions[asset]=(quantity,entry,hour)
        equities.append(cash+sum(quantity*history[asset]['spot'][hour,3]*(1-friction)*(1-spotFee) for asset,(quantity,entry,entryHour) in positions.items()))
    result=metrics(cash,initial,equities,profits,fees,liquidations=0)
    if includePath:
        result['equities']=equities
    return result

def evaluate(index,history,profiles,replay,minimumTrades,maximumDrawdown):
    quarterScores={}
    for profileIndex,profile in enumerate(profiles):
        extra={'signals':sentimentSignals(history,profile)} if replay is sentimentReplay else {}
        for quarter in range(len(boundaries)-1):
            quarterScores[profileIndex,quarter]=replay(index,history,boundaries[quarter],boundaries[quarter+1],profile,scenarios['stress'],**extra)
        if (profileIndex+1)%24==0:
            print(f'{replay.__name__}: {profileIndex+1}/{len(profiles)}',flush=True)
    choices=[]
    accounts={scenario:dict(cash=capital,path=[capital],trades=0,wins=0,fees=0.,liquidations=0,quarters=[]) for scenario in scenarios}
    for quarter in range(2,len(boundaries)-1):
        eligible=[]
        for profileIndex,profile in enumerate(profiles):
            training=[quarterScores[profileIndex,previous] for previous in (quarter-2,quarter-1)]
            if all(result['netPnl'] is not None and result['netPnl']>0 and result['trades']>=minimumTrades and result['maxDrawdownPct']<=maximumDrawdown and result['liquidations']==0 for result in training):
                eligible.append((min(result['netPnl'] for result in training),sum(result['netPnl'] for result in training),profileIndex))
        selected=max(eligible)[2] if eligible else None
        policy=profiles[selected] if selected is not None else None
        choices.append(dict(start=boundaries[quarter],end=boundaries[quarter+1],eligible=len(eligible),policy=policy,training=[quarterScores[selected,previous] for previous in (quarter-2,quarter-1)] if policy else []))
        for scenario,account in accounts.items():
            previous=account['cash']
            if policy and account['liquidations']==0:
                result=replay(index,history,boundaries[quarter],boundaries[quarter+1],policy,scenarios[scenario],initial=previous,includePath=True)
                if result['liquidations']:
                    account['liquidations']+=result['liquidations']
                    account['quarters'].append(result)
                    continue
                account['cash']+=result['netPnl']
                account['path'].extend(result.pop('equities'))
                account['trades']+=result['trades']
                account['wins']+=result['wins']
                account['fees']+=result['fees']
            else:
                result=dict(netPnl=0.,trades=0,wins=0,fees=0.,maxDrawdownPct=0.,returnPct=0.,liquidations=0)
                first,last=bounds(index,boundaries[quarter],boundaries[quarter+1])
                account['path'].extend([previous]*(last-first))
            account['quarters'].append(result)
    for scenario,account in accounts.items():
        path=np.array(account.pop('path'))
        account['returnPct']=(account['cash']/capital-1)*100 if not account['liquidations'] else None
        account['maxDrawdownPct']=float(((np.maximum.accumulate(path)-path)/np.maximum.accumulate(path)).max()*100)
        account['net2025H2']=sum(row['netPnl'] or 0 for row in account['quarters'][:2])
        account['net2026']=sum(row['netPnl'] or 0 for row in account['quarters'][2:])
        account['trades2026']=sum(row['trades'] for row in account['quarters'][2:])
    qualified=all(account['liquidations']==0 and account['net2025H2']>=5 and account['net2026']>=10 and account['maxDrawdownPct']<=maximumDrawdown and account['trades2026']>=minimumTrades*4 for account in accounts.values())
    return dict(profileCount=len(profiles),qualified=qualified,choices=choices,accounts=accounts)

def run(directory):
    index,history=load(directory)
    prepare(history)
    report=dict(method='Two prior non-overlapping quarters must both be profitable after stressed costs; maximize weaker-quarter net PnL, no candidate means cash. Freeze parameters for next quarter. Fixed trade sizes; continuous balance; close at each quarter boundary. Reused historical data, exploratory only.',carry=evaluate(index,history,carryProfiles,carryReplay,1,10.),sentiment=evaluate(index,history,sentimentProfiles,sentimentReplay,5,15.))
    pathlib.Path('fundingAdaptiveResults.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    for family,result in report.items():
        if isinstance(result,dict):
            print(family,json.dumps(result,indent=2),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,default=pathlib.Path('carryData'))
    run(parser.parse_args().directory)
