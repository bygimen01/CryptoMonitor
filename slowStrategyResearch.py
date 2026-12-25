import json
from concurrent.futures import ThreadPoolExecutor, as_completed
import numpy as np
import pandas as pd
from independentBreakout import assets, capital, loadHistory, timestamp

trainStart = timestamp('2025-01-01')
validationStart = timestamp('2025-07-01')
testStart = timestamp('2026-01-01')
testEnd = timestamp('2026-09-01')
normalCost = .001
stressCost = .002

def candidates(frame):
    indexed = frame.set_index(pd.to_datetime(frame.time,unit='ms',utc=True))
    output = {}
    for timeframe in ('1h','4h'):
        bars = indexed.resample(timeframe,closed='left',label='left').agg({'open':'first','high':'max','low':'min','close':'last'})
        close = bars.close
        trend = close.ewm(span=200,adjust=False,min_periods=200).mean()
        def add(name,direction):
            direction = pd.Series(direction,index=bars.index).fillna(0)
            direction.index = direction.index+pd.Timedelta(timeframe)
            output[timeframe+'-'+name+'-longShort'] = direction.reindex(indexed.index,method='ffill').fillna(0).to_numpy(dtype=np.int8)
            output[timeframe+'-'+name+'-longOnly'] = np.maximum(output[timeframe+'-'+name+'-longShort'],0)
        for fast,slow in ((12,48),(24,96)):
            fastEma = close.ewm(span=fast,adjust=False,min_periods=fast).mean()
            slowEma = close.ewm(span=slow,adjust=False,min_periods=slow).mean()
            add(f'EMA{fast}-{slow}',np.where(fastEma>slowEma,1,np.where(fastEma<slowEma,-1,0)))
        for window in (48,96):
            upper = bars.high.rolling(window).max().shift()
            lower = bars.low.rolling(window).min().shift()
            middle = close.rolling(window//2).mean()
            crossed = ((close<middle)&(close.shift()>=middle.shift()))|((close>middle)&(close.shift()<=middle.shift()))
            direction = pd.Series(np.where(close>upper,1,np.where(close<lower,-1,np.where(crossed,0,np.nan))),index=bars.index).ffill().fillna(0)
            add(f'Breakout{window}',direction)
        mean = close.rolling(20).mean()
        distance = (close-mean)/close.rolling(20).std()
        direction = pd.Series(np.where((distance<-2)&(close>trend),1,np.where((distance>2)&(close<trend),-1,np.where((distance.abs()<.3)|((distance>0)&(distance.shift()<=0))|((distance<0)&(distance.shift()>=0)),0,np.nan))),index=bars.index).ffill().fillna(0)
        add('TrendPullback20',direction)
    return output

def evaluate(data,direction,start,end,cost):
    times,opens,highs,lows,closes,marks,rates = data
    left = int(np.searchsorted(times,start))
    right = int(np.searchsorted(times,end))
    if right<=left:
        raise ValueError('Empty evaluation period')
    directions = direction[left:right]
    changes = np.flatnonzero(directions[1:]!=directions[:-1])+left+1
    bounds = np.r_[left,changes,right]
    cash = capital
    fees = fundingPnl = 0.0
    trades = wins = 0
    equity = np.full(right-left,capital,dtype=float)
    adverse = np.full(right-left,capital,dtype=float)
    settlements = marks*rates
    for segmentStart,segmentEnd in zip(bounds[:-1],bounds[1:]):
        segment = slice(segmentStart-left,segmentEnd-left)
        position = int(direction[segmentStart])
        if not position or cash<=0:
            equity[segment] = cash
            adverse[segment] = cash
            continue
        entryCash = cash
        entry = opens[segmentStart]
        quantity = position*.9*cash/entry
        entryFee = abs(quantity)*entry*cost
        cash -= entryFee
        fees += entryFee
        funding = np.zeros(segmentEnd-segmentStart)
        if len(funding)>1:
            funding[1:] = -quantity*np.cumsum(settlements[segmentStart+1:segmentEnd])
        equity[segment] = cash+quantity*(closes[segmentStart:segmentEnd]-entry)+funding
        adverse[segment] = cash+quantity*((lows if position>0 else highs)[segmentStart:segmentEnd]-entry)+funding
        if np.any(adverse[segment]<=0):
            cash = 0.0
            first = segmentStart-left+int(np.flatnonzero(adverse[segment]<=0)[0])
            equity[first:] = 0.0
            adverse[first:] = 0.0
            trades += 1
            break
        exitPrice = opens[segmentEnd] if segmentEnd<right else closes[segmentEnd-1]
        settlement = -quantity*settlements[segmentEnd] if segmentEnd<right else 0.0
        exitFee = abs(quantity)*exitPrice*cost
        fundingPnl += funding[-1]+settlement
        fees += exitFee
        cash += quantity*(exitPrice-entry)+funding[-1]+settlement-exitFee
        trades += 1
        wins += cash>entryCash
        if segmentEnd==right:
            equity[segmentEnd-left-1] = cash
    equity = np.maximum(equity,0)
    peaks = np.maximum.accumulate(np.r_[capital,equity])
    drawdown = np.max(1-np.minimum(equity,adverse)/peaks[1:])
    dates = pd.to_datetime(times[left:right],unit='ms',utc=True)
    monthly = pd.Series(equity,index=dates).resample('ME').last()
    previous = capital
    monthlyReturns = {}
    monthlyEquity = {}
    for date,value in monthly.items():
        name = date.strftime('%Y-%m')
        monthlyReturns[name] = round(float(100*(value/previous-1)),4) if previous>0 else 0.0
        monthlyEquity[name] = round(float(value),4)
        previous = value
    return dict(profit=round(float(equity[-1]-capital),2),drawdown=round(float(drawdown*100),2),trades=trades,wins=int(wins),costs=round(float(fees),2),funding=round(float(fundingPnl),2),monthlyReturns=monthlyReturns,monthlyEquity=monthlyEquity)

def run(asset):
    try:
        frame,events,proxies = loadHistory(asset)
        data = tuple(frame[key].to_numpy() for key in ('time','open','high','low','close','mark','funding'))
        configurations = candidates(frame)
        screening = []
        for name,direction in configurations.items():
            train = evaluate(data,direction,trainStart,validationStart,normalCost)
            validation = evaluate(data,direction,validationStart,testStart,normalCost)
            stress = evaluate(data,direction,validationStart,testStart,stressCost)
            screening.append(dict(name=name,train=round(train['profit'],2),validation=round(validation['profit'],2),validationStress=round(stress['profit'],2),trainTrades=train['trades'],validationTrades=validation['trades'],validationDrawdown=validation['drawdown']))
        eligible = [row for row in screening if row['train']>0 and row['validation']>0 and row['validationStress']>0 and row['trainTrades']>=5 and row['validationTrades']>=5 and row['validationDrawdown']<=35]
        selected = max(eligible,key=lambda row:row['validationStress']/(10+row['validationDrawdown'])) if eligible else None
        bestRejected = max(screening,key=lambda row:min(row['train'],row['validationStress']))
        result = dict(asset=asset,selected=selected,eligible=len(eligible),configurations=len(configurations),bestScreened=bestRejected,fundingEvents=events,markProxyEvents=proxies)
        benchmark = np.ones(len(frame),dtype=np.int8)
        result['hold'] = evaluate(data,benchmark,testStart,testEnd,normalCost)
        if selected:
            direction = configurations[selected['name']]
            result['test'] = evaluate(data,direction,testStart,testEnd,normalCost)
            result['stress'] = evaluate(data,direction,testStart,testEnd,stressCost)
        return result
    except Exception as error:
        return dict(asset=asset,error=str(error))

if __name__=='__main__':
    rows = []
    with open('slowStrategyResearch.jsonl','w') as output, ThreadPoolExecutor(max_workers=3) as executor:
        futures = {executor.submit(run,asset):asset for asset in assets}
        for future in as_completed(futures):
            row = future.result()
            rows.append(row)
            line = json.dumps(row,allow_nan=False,default=lambda value:value.item())
            output.write(line+'\n')
            output.flush()
            print(line,flush=True)
    completed = [row for row in rows if 'error' not in row]
    selected = [row for row in completed if row.get('selected')]
    if not completed:
        raise RuntimeError('No market histories evaluated')
    portfolio = {}
    for metric in ('test','stress'):
        if selected:
            ending = sum(capital+row[metric]['profit'] for row in selected)/len(selected)
            months = {month:sum(row[metric]['monthlyEquity'][month] for row in selected)/len(selected) for month in selected[0][metric]['monthlyEquity']}
        else:
            ending = capital
            months = {}
        portfolio[metric] = dict(profit=round(ending-capital,2),monthlyEquity=months)
    print(json.dumps(dict(summary=True,completed=len(completed),selected=len(selected),positive=sum(row['test']['profit']>0 for row in selected),positiveStress=sum(row['stress']['profit']>0 for row in selected),portfolio=portfolio,holdEqualWeight=round(sum(row['hold']['profit'] for row in completed)/len(completed),2)),allow_nan=False),flush=True)
