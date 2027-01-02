import argparse
import itertools
import json
import pathlib

import numpy as np
import pandas as pd

assets=('BTC','ETH','SOL','BNB','XRP','ADA','DOGE','LINK')
derivativeAssets=('BTC','ETH','SOL')
periods={'calibration':('2025-02-01','2025-07-01'),'validation':('2025-07-01','2026-01-01'),'retrospective':('2026-01-01','2026-12-01')}
capital=1000.
budget=300.
fee=.002
costs={'normal':.001,'stress':.003}

def load(directory):
    index=pd.date_range('2025-01-01','2026-12-01',freq='h',inclusive='left',tz='UTC')
    history={}
    for asset in assets:
        data={}
        for market in ('spot','perp') if asset in derivativeAssets else ('spot',):
            files=sorted((directory/asset/market).glob('*.zip'))
            if len(files)!=23:
                raise ValueError(f'Incomplete {asset} {market}')
            frames=[]
            for file in files:
                frame=pd.read_csv(file,header=None,usecols=[0,1,2,3,4,7,10])
                frame=frame[pd.to_numeric(frame[0],errors='coerce').notna()].astype(float)
                frames.append(frame)
            frame=pd.concat(frames,ignore_index=True)
            timestamp=frame[0].to_numpy()
            frame.index=pd.to_datetime(np.where(timestamp>1e14,timestamp/1000,timestamp),unit='ms',utc=True)
            values=frame[[1,2,3,4,7,10]].to_numpy()
            if not frame.index.equals(index) or not np.isfinite(values).all() or (values[:,:4]<=0).any() or (values[:,4]<=0).any() or (values[:,5]<0).any() or (values[:,5]>values[:,4]+1e-6).any() or (values[:,1]<values[:,[0,2,3]].max(axis=1)).any() or (values[:,2]>values[:,[0,1,3]].min(axis=1)).any():
                raise ValueError(f'Invalid historical OHLC/volume {asset} {market}')
            data[market]=values
        history[asset]=data
    return index,history

def features(history):
    closes=pd.DataFrame({asset:values['spot'][:,3] for asset,values in history.items()})
    trend=closes.ewm(span=168,adjust=False,min_periods=168).mean()
    marketTrend=(closes['BTC']>trend['BTC'])&((closes>trend).mean(axis=1)>=.5)
    result={}
    for asset,values in history.items():
        opening,high,low,close,volume,buy=map(pd.Series,values['spot'].T)
        imbalance=2*buy/volume-1
        volumeRatio=volume/volume.shift().rolling(72).median()
        ret=close.pct_change()
        ret4=close.pct_change(4)
        daily=close.pct_change(24)
        wick=(close-low)/(high-low).replace(0,np.nan)
        flowMean=imbalance.shift().rolling(168).mean()
        flowStd=imbalance.shift().rolling(168).std().clip(lower=.015)
        flowZ=(imbalance-flowMean)/flowStd
        values=dict(imbalance=imbalance,flowZ=flowZ,volumeRatio=volumeRatio,ret=ret,ret4=ret4,daily=daily,wick=wick,marketTrend=marketTrend)
        if 'perp' in history[asset]:
            futureVolume=pd.Series(history[asset]['perp'][:,4])
            futureBuy=pd.Series(history[asset]['perp'][:,5])
            futureImbalance=2*futureBuy/futureVolume-1
            values['divergence']=imbalance-futureImbalance
        result[asset]=values
    return result

def signals(features,policy):
    result={}
    for asset,values in features.items():
        flow=values['flowZ']
        volume=values['volumeRatio']
        ret=values['ret']
        if policy['family']=='continuation':
            valid=(flow>=policy['threshold'])&(ret>=.002)&(values['ret4']>=.003)&(values['wick']>=.65)
            score=flow
        elif policy['family']=='sellAbsorption':
            valid=(flow<=-policy['threshold'])&(ret>=-.002)&(values['wick']>=.65)&(values['daily']<=-.005)
            score=-flow
        elif policy['family']=='spotPerpDivergence':
            if 'divergence' not in values:
                result[asset]=np.full(len(flow),-np.inf)
                continue
            divergence=values['divergence']
            valid=(divergence>=policy['threshold']*.04)&(values['imbalance']>=0)&(values['ret4']<=-.005)&(ret>=.001)
            score=divergence*10
        else:
            raise ValueError('Unknown family')
        valid &= volume>=policy['volumeRatio']
        if policy['gate']=='bull':
            valid &= values['marketTrend']
        observed=(score+volume.clip(upper=5)*.1).where(valid & ~valid.shift(fill_value=False)).shift(1).to_numpy()
        result[asset]=np.where(np.isfinite(observed),observed,-np.inf)
    return result

def replay(index,history,signals,start,end,policy,friction):
    first=int(index.searchsorted(pd.Timestamp(start,tz='UTC')))
    last=int(index.searchsorted(pd.Timestamp(end,tz='UTC')))
    cash=capital
    positions={}
    exits={}
    profits=[]
    fees=0.
    peak=capital
    drawdown=0.
    for hour in range(first,last):
        blocked=set()
        for asset,(quantity,entry,entryHour) in list(positions.items()):
            values=history[asset]['spot']
            change=values[hour-1,3]/entry-1
            if hour==last-1 or change>=policy['target'] or change<=-policy['stop'] or hour-entryHour>=policy['holdHours']:
                fill=values[hour,0]*(1-friction)
                exitFee=quantity*fill*fee
                proceeds=quantity*fill-exitFee
                cash+=proceeds
                fees+=exitFee
                profits.append(proceeds-budget)
                del positions[asset]
                exits[asset]=hour
                blocked.add(asset)
        if hour<last-1 and len(positions)<2 and cash>=budget:
            eligible=[(score[hour],asset) for asset,score in signals.items() if np.isfinite(score[hour]) and asset not in positions and asset not in blocked and hour-exits.get(asset,-1000)>=6]
            for _,asset in sorted(eligible,reverse=True):
                if len(positions)>=2 or cash<budget:
                    break
                values=history[asset]['spot']
                fill=values[hour,0]*(1+friction)
                if fill>values[hour-1,3]*1.012:
                    continue
                quantity=budget/(fill*(1+fee))
                fees+=quantity*fill*fee
                cash-=budget
                positions[asset]=(quantity,fill,hour)
        equity=cash+sum(quantity*history[asset]['spot'][hour,3]*(1-friction)*(1-fee) for asset,(quantity,entry,entryHour) in positions.items())
        peak=max(peak,equity)
        drawdown=max(drawdown,(peak-equity)/peak*100)
    return dict(netPnl=float(cash-capital),returnPct=float((cash/capital-1)*100),maxDrawdownPct=float(drawdown),trades=len(profits),wins=int(sum(value>0 for value in profits)),fees=float(fees),netWithoutBestTrade=float(cash-capital-max(0.,max(profits,default=0.))))

def run(directory):
    index,history=load(directory)
    frameFeatures=features(history)
    policies=[dict(family=family,threshold=threshold,volumeRatio=volumeRatio,gate=gate,holdHours=hold,target=target,stop=stop) for family,threshold,volumeRatio,gate,(hold,target,stop) in itertools.product(('continuation','sellAbsorption','spotPerpDivergence'),(1.5,2.5),(1.2,2.),('none','bull'),((12,.025,.02),(24,.04,.03),(72,.065,.045)))]
    rows=[]
    for policy in policies:
        prepared=signals(frameFeatures,policy)
        results={scenario:replay(index,history,prepared,*periods['calibration'],policy,friction) for scenario,friction in costs.items()}
        rows.append(dict(policy=policy,calibration=results))
        if len(rows)%12==0:
            print(f'Calibration {len(rows)}/{len(policies)}',flush=True)
    def passes(result,period):
        return result['returnPct']>=(3. if period=='retrospective' else 1.) and result['maxDrawdownPct']<=15 and result['trades']>=(30 if period=='retrospective' else 12) and result['netWithoutBestTrade']>0
    candidates={}
    for family in ('continuation','sellAbsorption','spotPerpDivergence'):
        familyRows=[row for row in rows if row['policy']['family']==family]
        eligible=[row for row in familyRows if all(passes(result,'calibration') for result in row['calibration'].values())]
        selected=max(eligible or familyRows,key=lambda row:row['calibration']['stress']['netPnl'])
        candidate=dict(policy=selected['policy'],calibration=selected['calibration'],eligibleCalibration=len(eligible))
        prepared=signals(frameFeatures,selected['policy'])
        for period in ('validation','retrospective'):
            candidate[period]={scenario:replay(index,history,prepared,*periods[period],selected['policy'],friction) for scenario,friction in costs.items()}
        candidate['qualified']=bool(eligible) and all(passes(result,period) for period in periods for result in candidate[period].values())
        candidates[family]=candidate
    report=dict(method='Hourly public Binance spot and perpetual taker-buy quote volume; actual closed-bar imbalance, trailing standardized flow, volume surge, sell absorption and spot-perp divergence. Use next-hour opening fill, fixed-size spot only, no lookahead. Calibration rank fixed before validation. 2026 repeatedly reused.',assets=assets,periods=periods,costs=costs,policyCount=len(policies),candidates=candidates,calibrationRows=rows)
    pathlib.Path('overnightFlowResults.json').write_text(json.dumps(report,separators=(',',':'),allow_nan=False)+'\n')
    print(json.dumps(candidates,indent=2),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path,default=pathlib.Path('carryData'))
    run(parser.parse_args().directory)
