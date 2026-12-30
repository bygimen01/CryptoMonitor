import argparse
import datetime
import json
import pathlib

import numpy as np

import coinAdaptiveResearch as research
import marketDataLoader
import tailFrequencyRules as rules


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    options=parser.parse_args()
    configurations=rules.parameterGrid()
    history={}
    signals={}
    failures={}
    for asset in rules.assets:
        try:
            frame=marketDataLoader.loadMarketData(options.history,asset,5,'spot',research.warmupStart,research.boundaries[-1])
            expected=(research.epoch(research.boundaries[-1])-research.epoch(research.warmupStart))//300
            prices=frame[rules.columns[1:]].to_numpy(dtype=float)
            if len(frame)!=expected or not np.isfinite(prices).all() or np.any(prices[:,:4]<=0) or np.any(prices[:,4]<0):
                raise ValueError('Incomplete data')
            if np.any(prices[:,1]<np.maximum(prices[:,0],prices[:,3])) or np.any(prices[:,2]>np.minimum(prices[:,0],prices[:,3])):
                raise ValueError('Invalid OHLC')
            values=rules.features(frame)
            scores={}
            for parameters in configurations:
                key=(parameters['sensitivity'],parameters['volumeRatio'])
                if key not in scores:
                    scores[key]=rules.signalScores(values,parameters).to_numpy(dtype=np.float32)
            history[asset]=dict(opening=prices[:,0].copy(),close=prices[:,3].copy())
            signals[asset]=[scores[(parameters['sensitivity'],parameters['volumeRatio'])] for parameters in configurations]
            print(f'Loaded {asset}: {len(frame)} candles',flush=True)
        except Exception as error:
            failures[asset]=str(error)
    if len(history)<20:
        raise RuntimeError(f'Incomplete history: {failures}')
    rows=[]
    for index,parameters in enumerate(configurations):
        profiles={asset:index for asset in history}
        metrics=research.trainingMetrics(history,signals,configurations,profiles)
        rank=research.resultRank(*metrics,120,15,1.3)
        row=dict(parameters=parameters,index=index,train=metrics[0],validation=metrics[1],validationStress=metrics[2],rank=rank)
        rows.append(row)
        print(json.dumps(row),flush=True)
    sortedRows=sorted(rows,key=lambda row:(row['rank']['qualified'],row['rank']['active'],row['rank']['score']),reverse=True)
    selected=sortedRows[0]
    riskFirst=max(rows,key=lambda row:(row['rank']['qualified'],row['rank']['score']))
    for row in (selected,riskFirst):
        profiles={asset:row['index'] for asset in history}
        row['retrospective2026']={scenario:research.evaluate(history,signals,configurations,profiles,'2026-01-01','2026-12-01',scenario)
                                  for scenario in ('normal','stress')}
        row['full2026']={scenario:research.evaluate(history,signals,configurations,profiles,'2026-01-01',research.boundaries[-1],scenario)
                         for scenario in ('normal','stress')}
    report=dict(schemaVersion=1,mode='researchOnly',strategy=rules.accountName,createdAt=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                initialCapital=rules.capital,positionBudget=rules.positionBudget,maxPositions=rules.maxPositions,feePerSide=rules.fee,
                slippagePerSide=rules.slippage,normalHalfSpread=rules.normalHalfSpread,stressHalfSpread=rules.stressHalfSpread,
                stressDelayMinutes=5,configurations=len(configurations),availableAssets=sorted(history),excludedAssets=failures,
                selected=selected,riskFirst=riskFirst,rows=sortedRows,
                limitations='Selection only on 2025; 2026 is reused retrospective data. 15-minute candle entries with 5-minute exit checks, next-open executions and one additional bar of stress delay. No real orders.')
    options.output.parent.mkdir(parents=True,exist_ok=True)
    options.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:value for key,value in report.items() if key!='rows'},indent=2),flush=True)


if __name__=='__main__':
    main()
