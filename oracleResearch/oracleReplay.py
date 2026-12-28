import argparse
import csv
import json
import math
import pathlib
import struct
import subprocess
import sys
import tempfile

import numpy as np
import pandas as pd

capital=1000.
positionBudget=400.
fee=.002
slippages=(.0005,.0015)
periods=(5,15,60,1440)


def priceFactor(slippage):
    return (1-slippage)*(1-fee)/((1+slippage)*(1+fee))


def compoundOracle(prices,slippage):
    logPrices=np.log(prices)
    buyCost=math.log((1+slippage)*(1+fee))
    sellFactor=math.log((1-slippage)*(1-fee))
    cash=math.log(capital)
    quantities=np.full(prices.shape[1],-np.inf)
    tradeCounts=np.zeros(prices.shape[1],dtype=np.int64)
    cashTrades=0
    for index,row in enumerate(logPrices):
        sale=quantities+row+sellFactor
        assetIndex=int(np.argmax(sale))
        if sale[assetIndex]>cash+1e-12:
            cash=float(sale[assetIndex])
            cashTrades=int(tradeCounts[assetIndex])+1
        if index==len(logPrices)-1:
            break
        buy=cash-row-buyCost
        improved=buy>quantities+1e-12
        quantities[improved]=buy[improved]
        tradeCounts[improved]=cashTrades
    log10=cash/math.log(10)
    power=math.floor(log10)
    significant=10**(log10-power)
    return dict(finalBalance=f'{significant:.6f}e{power:+d}',log10FinalBalance=log10,
                log10Growth=log10-math.log10(capital),closedTrades=cashTrades)


def fixedOracle(prices,slippage,binary):
    prices=np.ascontiguousarray(prices,dtype='<f8')
    data=struct.pack('<ii',*prices.shape)+prices.tobytes()
    result=subprocess.run([str(binary),str(priceFactor(slippage))],input=data,capture_output=True,check=True)
    profit,trades=result.stdout.decode().strip().split(',')
    return float(profit),int(trades)


def alternatingSleeves(prices,slippage):
    returns=prices[1:]/prices[:-1]*priceFactor(slippage)-1
    choices=np.partition(returns,-2,axis=1)[:,-2:]
    positive=np.maximum(choices,0)
    return dict(net=float(positive.sum()*positionBudget),closedTrades=int((positive>0).sum()))


def bruteFixed(prices,slippage):
    factor=priceFactor(slippage)
    cash=np.zeros(len(prices))
    for index in range(1,len(prices)):
        outcomes=cash[:index,None]+prices[index]/prices[:index]*factor-1
        cash[index]=max(cash[index-1],outcomes.max())
    return float(cash[-1])


def bruteCompound(prices,slippage):
    factor=priceFactor(slippage)
    cash=np.full(len(prices),capital)
    for index in range(1,len(prices)):
        outcomes=cash[:index,None]*prices[index]/prices[:index]*factor
        cash[index]=max(cash[index-1],outcomes.max())
    return float(cash[-1])


def verify(binary):
    random=np.random.default_rng(42)
    for trial in range(40):
        prices=np.exp(np.cumsum(random.normal(0,.1,(24,4)),axis=0))
        for slippage in slippages:
            result,trades=fixedOracle(prices,slippage,binary)
            if not math.isclose(result,bruteFixed(prices,slippage),rel_tol=1e-10,abs_tol=1e-10):
                raise AssertionError('Fixed position optimizer differs from exhaustive search')
            result=compoundOracle(prices,slippage)
            actual=10**result['log10FinalBalance']
            if not math.isclose(actual,bruteCompound(prices,slippage),rel_tol=1e-10):
                raise AssertionError('Compounded optimizer differs from exhaustive search')
    print('PASS: both exact optimizers match exhaustively enumerated small histories',flush=True)


def saveRows(path,rows):
    fields=list(dict.fromkeys(key for row in rows for key in row))
    with path.open('w',newline='') as output:
        writer=csv.DictWriter(output,fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def run(directory,output,binary):
    sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'walkForwardResearch'))
    import legacyReplay as legacy
    raw=legacy.readHistory(directory,end='2026-01-01')
    start=pd.Timestamp('2025-01-01',tz='UTC')
    stop=pd.Timestamp('2026-01-01',tz='UTC')
    left,right=raw.time.searchsorted([start,stop])
    if right-left!=365*24*12 or len(raw.names)!=27:
        raise ValueError(f'Unexpected history coverage: {right-left} five-minute candles, {len(raw.names)} assets')
    firstPrice=raw.opens[left:right]
    finalPrice=raw.closes[right-1:right]
    output.mkdir(parents=True,exist_ok=True)
    rows=[]
    for minutes in periods:
        width=minutes//5
        prices=np.concatenate([firstPrice[::width],finalPrice],axis=0)
        for slippage in slippages:
            common=dict(period='2025',minutes=minutes,assets=len(raw.names),initialCapital=capital,
                        feePerSide=fee,slippagePerSide=slippage,priceBoundaries=len(prices))
            row=dict(common,model='exactAllInCompounding',**compoundOracle(prices,slippage))
            rows.append(row)
            print(row,flush=True)
            profit,count=fixedOracle(prices,slippage,binary)
            for budget in (400.,1000.):
                net=profit*budget
                row=dict(common,model='exactFixedOnePosition',positionBudget=budget,net=round(net,4),finalBalance=round(capital+net,4),
                         returnPct=round(net/capital*100,4),closedTrades=count)
                rows.append(row)
                print(row,flush=True)
            result=alternatingSleeves(prices,slippage)
            net=result['net']
            row=dict(common,model='adjacentBoundaryTwoDistinctPositions',positionBudget=positionBudget,net=round(net,4),
                     finalBalance=round(capital+net,4),returnPct=round(net/capital*100,4),closedTrades=result['closedTrades'])
            rows.append(row)
            print(row,flush=True)
    bars=legacy.aggregate(raw,15)
    signals=legacy.buildSignals(bars)
    left,right=bars.time.searchsorted([start,stop])
    legacy.size=400.
    for delay,slippage in ((0,.0005),(1,.0015)):
        result=legacy.stats(legacy.episode(raw,bars,signals,lambda current:'Tail Bounce 12 priceCap',left,right,delay,slippage))
        rows.append(dict(period='2025',minutes=15,assets=len(raw.names),model='causalTailBounce12PriceCap',initialCapital=capital,
                         positionBudget=400.,feePerSide=fee,slippagePerSide=slippage,delayMinutes=delay*5,
                         finalBalance=round(capital+result['net'],4),**result))
    saveRows(output/'oracleSummary.csv',rows)
    metadata=dict(start=start.isoformat(),end=stop.isoformat(),assets=raw.names,source='market-data-cache',fiveMinuteCandlesPerAsset=365*24*12,
                  costs='0.2% commission each side; adverse slippage 0.05% or 0.15% each side',
                  priceRule='Only actual candle opening prices and final candle close; no high/low execution or fabricated intrabar ordering',
                  exactAllIn='Long-only, cash or fully invested in one asset, sell and rebuy at same timestamp permitted, compounded without liquidity constraints. Uses logs for enormous theoretical outcomes.',
                  exactFixed='Long-only, one position at a time, fixed total cash spent per buy including fees; accumulated gains kept in cash, no compounding. Dynamic programming maximizes realized net over all possible entries and exits.',
                  adjacentBoundary='Two distinct assets per interval, 400 USDT each, no compounding, both must have positive known next-boundary net; this is a feasible hindsight lower bound within the price model, not an exact optimum for overlapping positions.',
                  limitations='Future data intentionally known, no order book or market impact, no guarantee of executable fills, taxes or minimum lot sizes, not a tradable strategy.')
    (output/'oracleMetadata.json').write_text(json.dumps(metadata,indent=2)+'\n')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=pathlib.Path)
    parser.add_argument('--output',type=pathlib.Path)
    parser.add_argument('--testOnly',action='store_true')
    options=parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        binary=pathlib.Path(directory)/'fixedOracle'
        source=pathlib.Path(__file__).with_name('fixedOracle.cpp')
        subprocess.run(['g++','-std=c++17','-O3',str(source),'-o',str(binary)],check=True)
        verify(binary)
        if not options.testOnly:
            if not options.directory or not options.output:
                parser.error('History and output directories required')
            run(options.directory,options.output,binary)


if __name__=='__main__':
    main()
