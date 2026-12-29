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
import pulseRules as rules

warmupStart = '2024-12-01'
trainStart = '2025-01-01'
validationStart = '2025-07-01'
holdoutStart = '2026-01-01'
holdoutEnd = '2026-12-01'


def epoch(value):
    return int(pd.Timestamp(value, tz='UTC').timestamp())


def loadHistory(directory, selectedAssets, start, end):
    histories = {}
    failures = {}
    for asset in selectedAssets:
        try:
            frame = marketDataLoader.loadMarketData(directory, asset, 5, 'spot', start, end)
            time = frame.time.to_numpy(dtype=np.int64)
            prices = frame[rules.columns[1:]].to_numpy(dtype=float)
            if not np.all(np.isfinite(prices)) or np.any(prices[:, :4] <= 0) or np.any(prices[:, 4] < 0):
                raise ValueError('Invalid historical values')
            if np.any(prices[:, 1] < np.maximum(prices[:, 0], prices[:, 3])) or np.any(prices[:, 2] > np.minimum(prices[:, 0], prices[:, 3])):
                raise ValueError('Invalid historical OHLC')
            histories[asset] = dict(time=time, opening=prices[:, 0], close=prices[:, 3], features=rules.features(frame))
        except Exception as error:
            failures[asset] = str(error)
    return histories, failures


def candidates(histories, parameters, startIndex, endIndex, halfSpread):
    output = []
    for asset, history in histories.items():
        opening = history['opening']
        close = history['close']
        scores = rules.signalScores(history['features'], parameters).to_numpy()
        signalIndexes = np.flatnonzero(np.isfinite(scores[startIndex - 1:endIndex - 1])) + startIndex - 1
        entryIndexes = signalIndexes + 1
        referencePrices = opening[entryIndexes] * (1 + halfSpread)
        valid = (referencePrices <= close[signalIndexes] * (1 + rules.entryCap)) & (referencePrices >= close[signalIndexes] * (1 - parameters['stop'])) & (entryIndexes < endIndex - 1)
        signalIndexes, entryIndexes, referencePrices = signalIndexes[valid], entryIndexes[valid], referencePrices[valid]
        if not len(entryIndexes):
            continue
        exitIndexes = np.minimum(entryIndexes + parameters['holdBars'], endIndex - 1)
        unresolved = np.ones(len(entryIndexes), dtype=bool)
        for offset in range(parameters['holdBars']):
            observation = entryIndexes + offset
            inPeriod = observation < endIndex - 1
            sampled = close[np.minimum(observation, len(close) - 1)]
            triggered = unresolved & inPeriod & ((sampled <= referencePrices * (1 - parameters['stop'])) |
                                                 (sampled >= referencePrices * (1 + parameters['target'])))
            exitIndexes[triggered] = observation[triggered] + 1
            unresolved[triggered] = False
        for signalIndex, entryIndex, exitIndex, reference in zip(signalIndexes, entryIndexes, exitIndexes, referencePrices):
            output.append((int(entryIndex), -float(scores[signalIndex]), asset, int(exitIndex), float(reference)))
    return sorted(output)


def evaluate(histories, parameters, start, end, halfSpread):
    sample = next(iter(histories.values()))
    firstTime = sample['time'][0]
    startIndex = (epoch(start) - firstTime) // 300
    endIndex = (epoch(end) - firstTime) // 300
    if startIndex < 1 or endIndex > len(sample['time']) or startIndex >= endIndex:
        raise ValueError('Incomplete evaluation period')
    events = candidates(histories, parameters, startIndex, endIndex, halfSpread)
    cash = rules.capital
    positionQueue = []
    active = set()
    cooldown = {}
    profits = []
    cashDeltas = np.zeros(endIndex - startIndex)
    marks = np.zeros(endIndex - startIndex)
    feesPaid = 0.
    totalHoldBars = 0
    signalsSkipped = 0
    for entryIndex, negativeScore, asset, exitIndex, reference in events:
        while positionQueue and positionQueue[0][0] <= entryIndex:
            closedIndex, closedAsset, proceeds, profit = heapq.heappop(positionQueue)
            cash += proceeds
            profits.append(profit)
            active.remove(closedAsset)
            cooldown[closedAsset] = closedIndex + rules.cooldownBars
        if asset in active or entryIndex < cooldown.get(asset, 0) or len(active) >= rules.maxPositions or cash < rules.positionBudget:
            signalsSkipped += 1
            continue
        fillPrice = reference * (1 + rules.slippage)
        quantity = rules.positionBudget / (fillPrice * (1 + rules.fee))
        rawExitPrice = histories[asset]['opening'][exitIndex]
        exitFill = rawExitPrice * (1 - halfSpread) * (1 - rules.slippage)
        proceeds = quantity * exitFill * (1 - rules.fee)
        profit = proceeds - rules.positionBudget
        cash -= rules.positionBudget
        active.add(asset)
        heapq.heappush(positionQueue, (exitIndex, asset, proceeds, profit))
        cashDeltas[entryIndex - startIndex] -= rules.positionBudget
        cashDeltas[exitIndex - startIndex] += proceeds
        marks[entryIndex - startIndex:exitIndex - startIndex] += (
            quantity * histories[asset]['close'][entryIndex:exitIndex] * (1 - halfSpread) * (1 - rules.slippage) * (1 - rules.fee)
        )
        feesPaid += quantity * (fillPrice + exitFill) * rules.fee
        totalHoldBars += exitIndex - entryIndex
    while positionQueue:
        _, _, proceeds, profit = heapq.heappop(positionQueue)
        profits.append(profit)
        cash += proceeds
    equity = rules.capital + np.cumsum(cashDeltas) + marks
    peak = np.maximum.accumulate(np.r_[rules.capital, equity])[1:]
    drawdown = float(np.max(1 - equity / peak) * 100)
    days = (epoch(end) - epoch(start)) / 86400
    return dict(netPnl=round(float(cash - rules.capital), 4), returnPct=round(float((cash / rules.capital - 1) * 100), 4),
                maxDrawdownPct=round(drawdown, 4), trades=len(profits), wins=int(sum(profit > 0 for profit in profits)),
                tradesPerDay=round(len(profits) / days, 3), feesPaid=round(float(feesPaid), 4),
                meanHoldMinutes=round(totalHoldBars * 5 / len(profits), 2) if profits else None,
                eligibleSignals=len(events), signalsSkipped=signalsSkipped)


def selectPolicy(histories, failures, start, validation, holdout, end):
    evaluations = []
    for parameters in rules.parameterGrid():
        selectedAssets = []
        for asset, history in histories.items():
            single = evaluate({asset: history}, parameters, start, validation, rules.normalHalfSpread)
            if single['trades'] >= 15 and single['returnPct'] > 0 and single['maxDrawdownPct'] <= 20:
                selectedAssets.append(asset)
        universes = [('all', histories)]
        if len(selectedAssets) >= 3 and len(selectedAssets) < len(histories):
            universes.append(('trainingScreen', {asset: histories[asset] for asset in selectedAssets}))
        for universeName, universe in universes:
            train = evaluate(universe, parameters, start, validation, rules.normalHalfSpread)
            valid = evaluate(universe, parameters, validation, holdout, rules.normalHalfSpread)
            stress = evaluate(universe, parameters, validation, holdout, rules.stressHalfSpread)
            active = min(train['tradesPerDay'], valid['tradesPerDay']) >= .5
            qualified = active and min(train['returnPct'], valid['returnPct'], stress['returnPct']) > 0 and max(
                train['maxDrawdownPct'], valid['maxDrawdownPct'], stress['maxDrawdownPct']) <= 25
            score = min(train['returnPct'], valid['returnPct'], stress['returnPct']) - .20 * max(
                train['maxDrawdownPct'], valid['maxDrawdownPct'], stress['maxDrawdownPct'])
            evaluations.append(dict(parameters=parameters, universe=universeName, assets=sorted(universe), train=train,
                                    validation=valid, validationStress=stress, qualified=bool(qualified), active=bool(active),
                                    score=round(float(score), 4)))
            print(json.dumps(evaluations[-1]), flush=True)
    chosen = max(evaluations, key=lambda result: (result['qualified'], result['active'], result['score']))
    parameters = chosen['parameters']
    selectedHistories = {asset: histories[asset] for asset in chosen['assets']}
    result = evaluate(selectedHistories, parameters, holdout, end, rules.normalHalfSpread)
    stressResult = evaluate(selectedHistories, parameters, holdout, end, rules.stressHalfSpread)
    policy = dict(schemaVersion=1, mode='paper', status='validated' if chosen['qualified'] else 'unqualifiedResearchBaseline',
                  account=rules.accountName, selectedAt=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  parameters=parameters, assets=chosen['assets'], availableAssets=sorted(histories), excludedAssets=failures, selectionSource='pre-holdout training and validation only',
                  periods=dict(train=[start, validation], validation=[validation, holdout], holdout=[holdout, end]),
                  feesPerSide=rules.fee, slippagePerSide=rules.slippage, halfSpreadNormal=rules.normalHalfSpread,
                  halfSpreadStress=rules.stressHalfSpread, startingCapital=rules.capital, positionBudget=rules.positionBudget,
                  maxPositions=rules.maxPositions, selected=chosen, holdout=result, holdoutStress=stressResult,
                  configurations=evaluations)
    return policy


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--history', required=True, type=pathlib.Path)
    parser.add_argument('--output', required=True, type=pathlib.Path)
    options = parser.parse_args()
    histories, failures = loadHistory(options.history, rules.assets, warmupStart, holdoutEnd)
    if len(histories) < 20:
        raise RuntimeError(f'Insufficient complete asset histories: {len(histories)}; {failures}')
    policy = selectPolicy(histories, failures, trainStart, validationStart, holdoutStart, holdoutEnd)
    options.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = options.output.with_suffix('.tmp')
    temporary.write_text(json.dumps(policy, indent=2, allow_nan=False) + '\n')
    temporary.replace(options.output)
    print(json.dumps({key: value for key, value in policy.items() if key != 'configurations'}, indent=2), flush=True)


if __name__ == '__main__':
    main()
