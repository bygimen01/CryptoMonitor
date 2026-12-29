import argparse
import datetime
import heapq
import json
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import marketDataLoader
import passiveRules as rules
import rotationResearch as selection

warmupStart = '2024-12-01'
boundaries = selection.boundaries


def loadHistory(directory):
    histories = {}
    failures = {}
    for asset in rules.assets:
        try:
            frame = marketDataLoader.loadMarketData(directory, asset, 5, 'spot', warmupStart, boundaries[-1])
            values = frame[['open','high','low','close','volume']].to_numpy(dtype=float)
            if not np.all(np.isfinite(values)) or np.any(values[:, :4] <= 0) or np.any(values[:, 4] < 0):
                raise ValueError('Invalid data')
            if np.any(values[:, 1] < np.maximum(values[:, 0], values[:, 3])) or np.any(values[:, 2] > np.minimum(values[:, 0], values[:, 3])):
                raise ValueError('Invalid OHLC')
            histories[asset] = values
        except Exception as error:
            failures[asset] = str(error)
    names = sorted(histories)
    if 'BTC' not in names or len(names) < 20:
        raise ValueError(f'Incomplete history: {failures}')
    expected = (selection.epoch(boundaries[-1]) - selection.epoch(warmupStart)) // 300
    if any(len(values) != expected for values in histories.values()):
        raise ValueError('History calendar mismatch')
    opening, high, low, close, volume = [
        np.column_stack([histories[asset][:, index] for asset in names]) for index in range(5)]
    features = rules.featureMatrices(close[11::12], volume.reshape(-1, 12, len(names)).sum(axis=1), names)
    return dict(names=names, opening=opening, high=high, low=low, close=close, features=features,
                origin=selection.epoch(warmupStart), failures=failures)


def entryFill(low, start, end, limit, penetration):
    indexes = np.flatnonzero(low[start:end] <= limit * (1 - penetration))
    return start + int(indexes[0]) if len(indexes) else None


def exitFill(high, close, opening, fillBar, end, limit, parameters, penetration, halfSpread):
    nextBar = fillBar + 1
    if nextBar >= end - 1:
        return end - 1, opening[end - 1] * (1 - halfSpread) * (1 - rules.slippage), 'periodEnd'
    deadline = min(end - 1, nextBar + parameters['holdHours'] * 12)
    targetPrice = limit * (1 + parameters['target'])
    stopPrice = limit * (1 - parameters['stop'])
    targets = np.flatnonzero(high[nextBar:deadline] >= targetPrice * (1 + penetration))
    stops = np.flatnonzero(close[nextBar:deadline] <= stopPrice)
    targetBar = nextBar + int(targets[0]) if len(targets) else deadline
    stopBar = nextBar + int(stops[0]) if len(stops) else deadline
    if targetBar < stopBar:
        return targetBar + 1, targetPrice, 'target'
    if stopBar < deadline:
        execution = stopBar + 1
        return execution, opening[execution] * (1 - halfSpread) * (1 - rules.slippage), 'stop'
    return deadline, opening[deadline] * (1 - halfSpread) * (1 - rules.slippage), 'periodEnd' if deadline == end - 1 else 'timeout'


def replay(history, parameters, orders, start, end, penetration, halfSpread, startingCapital=rules.capital):
    startIndex, endIndex = selection.rangeIndexes(history, start, end)
    opening, high, low, close = (history[key] for key in ('opening','high','low','close'))
    limits, scores, market = orders
    cash = startingCapital
    cashChanges = np.zeros(endIndex - startIndex)
    marks = np.zeros(endIndex - startIndex)
    pending = []
    occupied = set()
    trades = []
    sequence = 0
    totalFees = 0.
    submitted = 0
    filled = 0
    expired = 0

    def process(moment):
        nonlocal cash, totalFees, filled, expired
        while pending and pending[0][0] <= moment:
            timestamp, _, asset, eventType, order = heapq.heappop(pending)
            if eventType == 'expire':
                cash += rules.positionBudget
                cashChanges[timestamp - startIndex] += rules.positionBudget
                marks[order['submitted'] - startIndex:timestamp - startIndex] += rules.positionBudget
                occupied.remove(asset)
                expired += 1
            elif eventType == 'fill':
                filled += 1
                fillBar = timestamp - 1
                limit = order['limit']
                quantity = rules.positionBudget / (limit * (1 + rules.fee))
                totalFees += quantity * limit * rules.fee
                marks[order['submitted'] - startIndex:fillBar - startIndex] += rules.positionBudget
                exitIndex, exitPrice, reason = exitFill(high[:,asset], close[:,asset], opening[:,asset], fillBar,
                                                        endIndex, limit, parameters, penetration, halfSpread)
                proceeds = quantity * exitPrice * (1 - rules.fee)
                totalFees += quantity * exitPrice * rules.fee
                marks[fillBar - startIndex:exitIndex - startIndex] += quantity * close[fillBar:exitIndex,asset] * (1 - halfSpread) * (1 - rules.slippage) * (1 - rules.fee)
                heapq.heappush(pending, (exitIndex, order['sequence'], asset, 'close',
                                         dict(proceeds=proceeds, reason=reason, fillBar=fillBar)))
            else:
                cash += order['proceeds']
                cashChanges[timestamp - startIndex] += order['proceeds']
                occupied.remove(asset)
                trades.append(dict(pnl=float(order['proceeds'] - rules.positionBudget), reason=order['reason'],
                                   hours=(timestamp - order['fillBar']) / 12))

    for boundary in range(startIndex, endIndex - 2, 12):
        process(boundary)
        hour = boundary // 12
        index = hour - 1
        if hour % parameters['cadence'] or not market[index]:
            continue
        ranked = np.argsort(-scores[index], kind='stable')
        eligible = [int(asset) for asset in ranked if np.isfinite(scores[index,asset]) and asset not in occupied]
        for asset in eligible:
            if len(occupied) >= rules.maxPositions or cash < rules.positionBudget:
                break
            limit = float(limits[index,asset])
            if not np.isfinite(limit) or limit <= 0:
                continue
            expiration = min(endIndex - 1, boundary + parameters['cadence'] * 12)
            fillBar = entryFill(low[:,asset], boundary, expiration, limit, penetration)
            if fillBar is not None and fillBar >= endIndex - 2:
                fillBar = None
            submitted += 1
            sequence += 1
            cash -= rules.positionBudget
            cashChanges[boundary-startIndex] -= rules.positionBudget
            occupied.add(asset)
            eventType = 'fill' if fillBar is not None else 'expire'
            timestamp = fillBar + 1 if fillBar is not None else expiration
            heapq.heappush(pending,(timestamp,sequence,asset,eventType,dict(submitted=boundary,limit=limit,sequence=sequence)))
    process(endIndex - 1)
    if pending or occupied:
        raise RuntimeError('Unsettled quote or position at end of replay')
    equity = startingCapital + np.cumsum(cashChanges) + marks
    peak = np.maximum.accumulate(np.r_[startingCapital,equity])[1:]
    profits = [trade['pnl'] for trade in trades]
    count = len(trades)
    days = (selection.epoch(end) - selection.epoch(start)) / 86400
    return dict(endingEquity=round(float(cash),6),net=round(float(cash-startingCapital),6),
                returnPct=round(float((cash/startingCapital-1)*100),6),
                maxDrawdownPct=round(float(np.max(1-equity/peak)*100),6),trades=count,
                wins=sum(profit>0 for profit in profits), fees=round(float(totalFees),6), tradesPerDay=round(count/days,4),
                ordersSubmitted=submitted, ordersFilled=filled, ordersExpired=expired,
                meanTradePnl=round(float(np.mean(profits)),6) if profits else None,
                meanHoldHours=round(float(np.mean([trade['hours'] for trade in trades])),3) if trades else None,
                reasons={reason:sum(trade['reason']==reason for trade in trades) for reason in ('target','stop','timeout','periodEnd')})


def evaluate(history, parameters):
    orders = rules.entryOrders(history['features'], parameters)
    episodes = []
    for start,end in zip(boundaries,boundaries[1:]):
        normal = replay(history,parameters,orders,start,end,rules.normalPenetration,rules.normalHalfSpread)
        stress = replay(history,parameters,orders,start,end,rules.stressPenetration,rules.stressHalfSpread)
        episodes.append(dict(start=start,end=end,normal=normal,stress=stress))
    return dict(parameters=parameters,episodes=episodes)


def adaptive(history,configurations):
    records=[]
    balances={'normal':rules.capital,'stress':rules.capital}
    for period in range(2,len(boundaries)-1):
        ranked=selection.rankConfigurations(configurations,(period-2,period-1))
        selected=ranked[0] if ranked[0]['qualified'] else None
        record=dict(start=boundaries[period],end=boundaries[period+1],selected=selected,
                    qualifiedCount=sum(item['qualified'] for item in ranked),bestDiagnostic=ranked[0],balances={})
        if selected:
            orders=rules.entryOrders(history['features'],selected['parameters'])
        for scenario,penetration,spread in [('normal',rules.normalPenetration,rules.normalHalfSpread),('stress',rules.stressPenetration,rules.stressHalfSpread)]:
            cash=balances[scenario]
            result=replay(history,selected['parameters'],orders,boundaries[period],boundaries[period+1],penetration,spread,cash) if selected else selection.flatEpisode(cash)
            balances[scenario]=result['endingEquity']
            record['balances'][scenario]=result
        records.append(record)
        print('Adaptive',json.dumps(record),flush=True)
    summary={}
    for scenario,cash in balances.items():
        values=[record['balances'][scenario] for record in records]
        summary[scenario]=dict(endingEquity=cash,returnPct=round((cash/rules.capital-1)*100,4),
                               trades=sum(item['trades'] for item in values),fees=round(sum(item['fees'] for item in values),4),
                               worstQuarterDrawdown=max(item['maxDrawdownPct'] for item in values),
                               positiveQuarters=sum(item['net']>0 for item in values))
    return summary,records


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--history',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    options=parser.parse_args()
    history=loadHistory(options.history)
    configurations=[]
    for parameters in rules.parameterGrid():
        result=evaluate(history,parameters)
        configurations.append(result)
        print(json.dumps(result),flush=True)
    fixedRank=selection.rankConfigurations(configurations,(0,1,2,3))
    fixedSelected=fixedRank[0]
    orders=rules.entryOrders(history['features'],fixedSelected['parameters'])
    fixed={scenario:replay(history,fixedSelected['parameters'],orders,'2026-01-01',boundaries[-1],penetration,spread)
           for scenario,penetration,spread in [('normal',rules.normalPenetration,rules.normalHalfSpread),('stress',rules.stressPenetration,rules.stressHalfSpread)]}
    adaptiveResults,records=adaptive(history,configurations)
    finalRank=selection.rankConfigurations(configurations,(6,7))
    report=dict(schemaVersion=1,mode='researchOnly',createdAt=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                strategy=rules.accountName,assets=history['names'],excludedAssets=history['failures'],configurations=len(configurations),
                boundaries=boundaries,initialCapital=rules.capital,positionBudget=rules.positionBudget,maxPositions=rules.maxPositions,
                feePerSide=rules.fee,normalPenetration=rules.normalPenetration,stressPenetration=rules.stressPenetration,
                takerSlippagePerSide=rules.slippage,fixedSelection2025=fixedSelected,fixed2026=fixed,adaptive=adaptiveResults,
                adaptiveSelections=records,prospectiveSelection=finalRank[0],prospectiveQualified=sum(item['qualified'] for item in finalRank),
                allConfigurations=configurations,prospectiveRanking=finalRank,
                limitations='Retrospective chronological replay on previously explored years. Resting orders require price to cross beyond the quote; fills at the limit are modeled, not proven, with no historical queue/depth. Entry and exit cannot fill from the same five-minute candle. Stop and timeout use next-open modeled market fills. No real orders.')
    options.output.parent.mkdir(parents=True,exist_ok=True)
    options.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:value for key,value in report.items() if key not in ('allConfigurations','prospectiveRanking','adaptiveSelections')},indent=2),flush=True)


if __name__=='__main__':
    main()
