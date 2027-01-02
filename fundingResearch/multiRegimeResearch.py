import argparse
import itertools
import json
import pathlib

import numpy as np
import pandas as pd

from fundingCarryResearch import load, capital, spotFee, perpFee
from fundingAdaptiveResearch import prepare

assets=('BTC','ETH','SOL','BNB','XRP','ADA','DOGE','LINK')
derivativeAssets=('BTC','ETH','SOL')
scenarios={'normal':.001,'stress':.003}
periods={'calibration':('2025-03-01','2025-07-01'),'validation':('2025-07-01','2026-01-01'),'retrospective':('2026-01-01','2026-12-01')}
spotBudget=300.
shortBudget=200.
marginBudget=400.
pairBudget=200.
maxPositions=2
regimeNames=('bull','range','bear','panic')
modules={
    'breakout24':('long','trend',.045,.025,48),
    'breakout72':('long','trend',.07,.04,96),
    'pullback':('long','trend',.045,.025,48),
    'slowTrend':('long','trend',.20,.06,240),
    'rangeReversal':('long','range',.025,.025,24),
    'deepRange':('long','range',.045,.04,48),
    'tail6':('long','panic',.035,.045,48),
    'tail10':('long','panic',.05,.065,96),
    'relative':('long','range',.045,.035,72),
    'fundingReversal':('long','panic',.04,.04,72),
    'shortBreakdown':('short','bear',.045,.025,48),
    'shortPullback':('short','bear',.05,.03,72),
    'fundingCarry':('pair','carry',0.,0.,720)
}

def loadSpot(directory):
    index,history=load(directory)
    prepare(history)
    for asset in assets:
        if asset in history:
            continue
        files=sorted((directory/asset/'spot').glob('*.zip'))
        if len(files)!=23:
            raise ValueError(f'Incomplete monthly data {asset}')
        frames=[]
        for file in files:
            frame=pd.read_csv(file,header=None,usecols=[0,1,2,3,4])
            frame=frame[pd.to_numeric(frame[0],errors='coerce').notna()].astype(float)
            frames.append(frame)
        frame=pd.concat(frames,ignore_index=True)
        timestamp=frame[0].to_numpy()
        timestamp=np.where(timestamp>1e14,timestamp/1000,timestamp)
        frame.index=pd.to_datetime(timestamp,unit='ms',utc=True)
        values=frame[[1,2,3,4]].to_numpy()
        if not frame.index.equals(index) or not np.isfinite(values).all() or (values<=0).any() or (values[:,1]<values[:,[0,2,3]].max(axis=1)).any() or (values[:,2]>values[:,[0,1,3]].min(axis=1)).any():
            raise ValueError(f'Invalid hourly data {asset}')
        history[asset]={'spot':values}
    return index,history

def features(history):
    closes=pd.DataFrame({asset:values['spot'][:,3] for asset,values in history.items()})
    fast=closes.ewm(span=24,adjust=False,min_periods=24).mean()
    slow=closes.ewm(span=168,adjust=False,min_periods=168).mean()
    medium=closes.ewm(span=72,adjust=False,min_periods=72).mean()
    breadth=(closes>medium).mean(axis=1)
    daily=closes.pct_change(24)
    fourHour=closes.pct_change(4)
    btc=closes['BTC']
    bull=(btc>slow['BTC'])&(fast['BTC']>slow['BTC'])&(breadth>=.55)&(daily['BTC']>-.025)
    bear=(btc<slow['BTC'])&(fast['BTC']<slow['BTC'])&(breadth<=.45)
    panic=(fourHour['BTC']<=-.025)|((breadth<=.25)&(daily['BTC']<=-.04))
    market=np.where(panic,3,np.where(bull,0,np.where(bear,2,1)))
    market=np.r_[1,market[:-1]]
    signals={name:[] for name in modules}
    for asset in assets:
        values=history[asset]
        opening,high,low,close=map(pd.Series,values['spot'].T)
        previous=close.shift()
        ret=close.pct_change()
        ret4=close.pct_change(4)
        ret12=close.pct_change(12)
        atr=pd.concat([high-low,(high-previous).abs(),(low-previous).abs()],axis=1).max(axis=1).rolling(24).mean()/close
        wick=(close-low)/(high-low).replace(0,np.nan)
        depth=1-low/high.shift().rolling(48).max()
        average=close.rolling(48).mean()
        z=(close-average)/close.rolling(48).std().replace(0,np.nan)
        rising=(fast[asset]>slow[asset])&(slow[asset]>slow[asset].shift(12))
        falling=(fast[asset]<slow[asset])&(slow[asset]<slow[asset].shift(12))
        relative=ret12-closes.pct_change(12).median(axis=1)
        def signal(name,mask,score,edge=True):
            if edge:
                mask=mask&~mask.shift(fill_value=False)
            shifted=score.where(mask).shift(1).to_numpy()
            signals[name].append(np.where(np.isfinite(shifted),shifted,-np.inf))
        for window,name in ((24,'breakout24'),(72,'breakout72')):
            priorHigh=high.shift().rolling(window).max()
            signal(name,(close>priorHigh)&(close<=priorHigh*1.012)&rising&(wick>=.55),close/priorHigh-1+atr)
        signal('pullback',rising&(ret4<-.005)&(ret>=.003)&(close>slow[asset])&(wick>=.6),-ret4+ret)
        signal('slowTrend',(close>medium[asset])&(previous<=medium[asset].shift())&rising,close/medium[asset]-1+atr)
        rangeGate=(fast[asset]/slow[asset]-1).abs()<=.045
        signal('rangeReversal',rangeGate&(z<=-1.5)&(ret>=.002)&(wick>=.55),-z)
        signal('deepRange',rangeGate&(z<=-2.2)&(ret>=.003)&(wick>=.65),-z)
        signal('tail6',(depth>=.06)&(wick>=.65)&(close/low-1>=.012)&(ret>0),depth+ret)
        signal('tail10',(depth>=.10)&(wick>=.60)&(close/low-1>=.018)&(ret>0),depth+ret)
        signal('relative',(relative<=-.035)&(ret>=.003)&(close>=slow[asset]*.93)&(wick>=.55),-relative)
        if asset in derivativeAssets:
            annual=pd.Series(values['annual'][3])
            fundingZ=pd.Series(values['fundingZ'][3])
            signal('fundingReversal',(fundingZ<=-1.5)&(annual<0)&(ret>=.003)&(daily[asset]<=-.01),-fundingZ)
            priorLow=low.shift().rolling(48).min()
            signal('shortBreakdown',falling&(close<priorLow)&(close>=priorLow*.988)&(wick<=.45),1-close/priorLow+atr)
            signal('shortPullback',falling&(ret4>=.005)&(ret<=-.003)&(close<slow[asset])&(wick<=.4),ret4-ret)
            rate=values['annual'][7]
            basis=values['basis']
            signals['fundingCarry'].append(np.where((rate>=.06)&(basis>=-.001),rate,-np.inf))
        else:
            for name in ('fundingReversal','shortBreakdown','shortPullback','fundingCarry'):
                signals[name].append(np.full(len(close),-np.inf))
        values['slowTrendExit']=(close<medium[asset]).shift(1,fill_value=False).to_numpy()
    return market,{name:np.stack(scores,axis=1) for name,scores in signals.items()}

def interval(index,start,end):
    return int(index.searchsorted(pd.Timestamp(start,tz='UTC'))),int(index.searchsorted(pd.Timestamp(end,tz='UTC')))

def replay(index,history,market,signals,allowed,start,end,friction,trace=False):
    first,last=interval(index,start,end)
    cash=capital
    positions={}
    exits={}
    events=[]
    equity=np.full(len(index),np.nan)
    realized=np.zeros(len(index))
    counts=np.zeros(len(index),dtype=int)
    contextual=np.zeros((len(index),4))
    contextCounts=np.zeros((len(index),4),dtype=int)
    fees=0.
    funding=0.
    liquidation=False
    exposures=0
    for hour in range(first,last):
        blocked=set()
        for asset,position in list(positions.items()):
            name,quantity,entry,perpEntry,margin,entryHour,spent,entryFees,received,entryRegime=position
            direction,group,target,stop,hold=modules[name]
            values=history[asset]
            if direction!='long':
                payment=quantity*values['mark'][hour,0]*values['funding'][hour]
                margin+=payment
                received+=payment
                funding+=payment
                position=(name,quantity,entry,perpEntry,margin,entryHour,spent,entryFees,received,entryRegime)
                positions[asset]=position
                mark=values['mark'][hour,0]
                if margin+quantity*(perpEntry-mark)<=.01*quantity*mark:
                    liquidation=True
                    break
                marginExit=margin+quantity*(perpEntry-mark)<=.40*quantity*mark
            else:
                marginExit=False
            if direction=='long':
                change=values['spot'][hour-1,3]/entry-1
                exitSignal=change>=target or change<=-stop or (name=='slowTrend' and values['slowTrendExit'][hour])
            elif direction=='short':
                change=1-values['perp'][hour-1,3]/perpEntry
                exitSignal=change>=target or change<=-stop
            else:
                exitSignal=hour%24==1 and hour-entryHour>=24 and (values['annual'][7][hour]<-.03 or values['basis'][hour]<-.005)
            if exitSignal or marginExit or hour-entryHour>=hold or hour==last-1:
                if direction=='long':
                    fill=values['spot'][hour,0]*(1-friction)
                    exitFee=quantity*fill*spotFee
                    proceeds=quantity*fill-exitFee
                elif direction=='short':
                    fill=values['perp'][hour,0]*(1+friction)
                    exitFee=quantity*fill*perpFee
                    proceeds=margin+quantity*(perpEntry-fill)-exitFee
                else:
                    fill=values['spot'][hour,0]*(1-friction)
                    perpFill=values['perp'][hour,0]*(1+friction)
                    exitFee=quantity*(fill*spotFee+perpFill*perpFee)
                    proceeds=quantity*fill+margin+quantity*(perpEntry-perpFill)-exitFee
                net=proceeds-spent
                cash+=proceeds
                fees+=exitFee
                realized[hour]+=net
                counts[hour]+=1
                contextual[hour,entryRegime]+=net
                contextCounts[hour,entryRegime]+=1
                events.append((name,asset,net,entryRegime,entryHour,hour))
                del positions[asset]
                exits[asset]=hour
                blocked.add(asset)
        if liquidation:
            break
        if hour<last-1 and len(positions)<maxPositions:
            names=allowed(hour)
            candidates=[]
            for rank,name in enumerate(names):
                direction,group,target,stop,hold=modules[name]
                if direction=='pair' and hour%24!=1:
                    continue
                required=spotBudget if direction=='long' else marginBudget+2 if direction=='short' else pairBudget+marginBudget+2
                if cash<required:
                    continue
                scores=signals[name][hour]
                for assetIndex in np.flatnonzero(np.isfinite(scores)):
                    asset=assets[assetIndex]
                    if asset in positions or asset in blocked or hour-exits.get(asset,-1000)<6:
                        continue
                    candidates.append((rank,-float(scores[assetIndex]),asset,name))
            for rank,score,asset,name in sorted(candidates):
                if len(positions)>=maxPositions:
                    break
                if asset in positions:
                    continue
                values=history[asset]
                direction,group,target,stop,hold=modules[name]
                if direction=='long':
                    fill=values['spot'][hour,0]*(1+friction)
                    if cash<spotBudget or fill>values['spot'][hour-1,3]*1.012:
                        continue
                    quantity=spotBudget/(fill*(1+spotFee))
                    entryFee=quantity*fill*spotFee
                    spent=spotBudget
                    perpEntry=margin=0.
                elif direction=='short':
                    perpEntry=values['perp'][hour,0]*(1-friction)
                    if cash<marginBudget+2 or perpEntry<values['perp'][hour-1,3]*.988:
                        continue
                    quantity=shortBudget/perpEntry
                    entryFee=quantity*perpEntry*perpFee
                    spent=marginBudget+entryFee
                    fill=0.
                    margin=marginBudget
                else:
                    if cash<pairBudget+marginBudget+2:
                        continue
                    fill=values['spot'][hour,0]*(1+friction)
                    perpEntry=values['perp'][hour,0]*(1-friction)
                    quantity=pairBudget/fill
                    entryFee=quantity*(fill*spotFee+perpEntry*perpFee)
                    margin=marginBudget
                    spent=pairBudget+margin+entryFee
                cash-=spent
                fees+=entryFee
                positions[asset]=(name,quantity,fill,perpEntry,margin,hour,spent,entryFee,0.,int(market[hour]))
        value=cash
        exposures+=bool(positions)
        for asset,position in positions.items():
            name,quantity,entry,perpEntry,margin,entryHour,spent,entryFees,received,entryRegime=position
            direction=modules[name][0]
            values=history[asset]
            if direction!='long':
                high=values['mark'][hour,1]
                if margin+quantity*(perpEntry-high)<=.01*quantity*high:
                    liquidation=True
                    break
                perpClose=values['perp'][hour,3]*(1+friction)
                value+=margin+quantity*(perpEntry-perpClose)-quantity*perpClose*perpFee
            if direction!='short':
                value+=quantity*values['spot'][hour,3]*(1-friction)*(1-spotFee)
        equity[hour]=value
        if liquidation:
            break
    if liquidation:
        result=dict(netPnl=None,returnPct=None,maxDrawdownPct=None,trades=len(events),liquidations=1)
        if trace:
            result.update(equity=equity,realized=realized,counts=counts,contextual=contextual,contextCounts=contextCounts,failedHour=hour)
        return result
    profits=np.array([event[2] for event in events])
    path=np.r_[capital,equity[first:last]]
    peak=np.maximum.accumulate(path)
    totals={}
    for name in modules:
        net=[event[2] for event in events if event[0]==name]
        if net:
            totals[name]=dict(trades=len(net),netPnl=float(sum(net)),wins=int(sum(value>0 for value in net)))
    result=dict(netPnl=float(cash-capital),returnPct=float((cash/capital-1)*100),maxDrawdownPct=float((1-path/peak).max()*100),trades=len(events),wins=int((profits>0).sum()),fees=float(fees),funding=float(funding),liquidations=0,netWithoutBestTrade=float(cash-capital-max(0.,profits.max() if len(profits) else 0.)),exposurePct=100*exposures/(last-first),moduleResults=totals)
    if trace:
        result.update(equity=equity,realized=realized,counts=counts,contextual=contextual,contextCounts=contextCounts)
    return result

def regimeOrder(regime,style,includeDerivatives):
    if style=='defensive':
        order=(('pullback','slowTrend','breakout72'),('deepRange','relative','fundingCarry'),('shortPullback','shortBreakdown'),('tail10','fundingReversal','tail6'))[regime]
    else:
        order=(('breakout24','pullback','slowTrend','breakout72'),('rangeReversal','relative','deepRange','fundingCarry'),('shortBreakdown','shortPullback','tail10'),('tail6','tail10','fundingReversal'))[regime]
    return tuple(name for name in order if includeDerivatives or modules[name][0]=='long')

def rolling(values,window):
    cumulative=np.concatenate([np.zeros((1,*values.shape[1:])),np.cumsum(values,axis=0)],axis=0)
    ends=np.arange(len(values))
    starts=np.maximum(0,ends-window)
    return cumulative[ends]-cumulative[starts]

def shadowScores(shadows,mode,days):
    window=days*24
    scores={}
    for name,result in shadows.items():
        if mode=='context':
            first=rolling(result['contextual'],window)
            trades=rolling(result['contextCounts'],window)
            score=np.where((first>0)&(trades>=3),first/np.sqrt(np.maximum(trades,1)),-np.inf)
        else:
            equity=np.nan_to_num(result['equity'],nan=capital)
            delta=np.r_[0,np.diff(equity)]
            first=rolling(delta,window)
            recent=rolling(delta,window//2)
            trades=rolling(result['counts'],window)
            score=np.where((first>0)&(recent>0)&(trades>=4),np.minimum(recent,first-recent),-np.inf)
            score=np.where(score>0,score,-np.inf)
        if result['liquidations']:
            score[result['failedHour']+1:]=-np.inf
        scores[name]=score
    return scores

def configs():
    static=[dict(mode='regime',style=style,derivatives=derivatives) for style,derivatives in itertools.product(('defensive','active'),(False,True))]
    dynamic=[dict(mode=mode,days=days,slots=slots,derivatives=derivatives,gate=gate) for mode,days,slots,derivatives,gate in itertools.product(('global','context'),(30,60,90),(1,2),(False,True),(False,True))]
    return static+dynamic

def allowedFor(policy,market,scoreCache):
    if policy['mode']=='regime':
        return lambda hour:regimeOrder(market[hour],policy['style'],policy['derivatives'])
    scores=scoreCache[policy['mode'],policy['days']]
    def choose(hour):
        decisionHour=hour-hour%6
        regime=int(market[hour])
        permitted=set(regimeOrder(regime,'active',policy['derivatives'])) if policy['gate'] else set(modules)
        ranked=[]
        for name,values in scores.items():
            if name not in permitted or (not policy['derivatives'] and modules[name][0]!='long'):
                continue
            score=values[decisionHour,regime] if policy['mode']=='context' else values[decisionHour]
            if np.isfinite(score):
                ranked.append((float(score),name))
        return tuple(name for score,name in sorted(ranked,reverse=True)[:policy['slots']])
    return choose

def passes(result,period):
    limits={'calibration':(1.,12),'validation':(1.,12),'retrospective':(3.,30)}
    minimumReturn,minimumTrades=limits[period]
    return result['returnPct'] is not None and result['returnPct']>=minimumReturn and result['trades']>=minimumTrades and result['maxDrawdownPct']<=15 and result['netWithoutBestTrade']>0 and result['liquidations']==0

def run(directory):
    index,history=loadSpot(directory)
    market,signals=features(history)
    shadows={name:replay(index,history,market,signals,lambda hour,name=name:(name,),'2025-01-15','2026-12-01',scenarios['stress'],trace=True) for name in modules}
    scoreCache={(mode,days):shadowScores(shadows,mode,days) for mode in ('global','context') for days in (30,60,90)}
    profiles=configs()
    rows=[]
    for policy in profiles:
        allowed=allowedFor(policy,market,scoreCache)
        scores={scenario:replay(index,history,market,signals,allowed,*periods['calibration'],friction) for scenario,friction in scenarios.items()}
        rows.append(dict(policy=policy,calibration=scores))
        if len(rows)%8==0:
            print(f'Calibration {len(rows)}/{len(profiles)}',flush=True)
    candidates={}
    for mode in ('regime','global','context'):
        family=[row for row in rows if row['policy']['mode']==mode]
        eligible=[row for row in family if all(passes(result,'calibration') for result in row['calibration'].values())]
        selected=max(eligible or family,key=lambda row:row['calibration']['stress']['returnPct'] if row['calibration']['stress']['returnPct'] is not None else -1e9)
        candidate=dict(policy=selected['policy'],calibration=selected['calibration'],eligibleCalibration=len(eligible))
        allowed=allowedFor(candidate['policy'],market,scoreCache)
        for period in ('validation','retrospective'):
            candidate[period]={scenario:replay(index,history,market,signals,allowed,*periods[period],friction) for scenario,friction in scenarios.items()}
        candidate['qualified']=bool(eligible) and all(passes(result,period) for period in periods for result in candidate[period].values())
        candidates[mode]=candidate
    report=dict(method='Three selector families, fixed module profiles, independent stress-cost shadow accounts, completed candle signals, six-hour selector decisions, no future shadow outcomes, freeze outer profile on calibration only. 2026 reused retrospectively.',assets=assets,derivativeAssets=derivativeAssets,periods=periods,scenarios=scenarios,policyCount=len(profiles),modules=modules,qualifiedMethods=[name for name,candidate in candidates.items() if candidate['qualified']],candidates=candidates,calibrationRows=rows)
    pathlib.Path('multiRegimeResults.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    for name,candidate in candidates.items():
        print(name,json.dumps(candidate,indent=2),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,default=pathlib.Path('carryData'))
    run(parser.parse_args().directory)
