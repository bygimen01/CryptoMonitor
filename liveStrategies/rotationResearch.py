import argparse
import datetime
import json
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import marketDataLoader
import rotationRules as rules

warmupStart = '2024-12-01'
boundaries = ['2025-01-01', '2025-04-01', '2025-07-01', '2025-10-01', '2026-01-01', '2026-04-01', '2026-07-01', '2026-10-01', '2026-12-29']


def epoch(value):
    return int(pd.Timestamp(value, tz='UTC').timestamp())


def loadHistory(directory, start, end):
    histories = {}
    failures = {}
    for asset in rules.assets:
        try:
            frame = marketDataLoader.loadMarketData(directory, asset, 5, 'spot', start, end)
            values = frame[['open', 'high', 'low', 'close', 'volume']].to_numpy(dtype=float)
            if not np.all(np.isfinite(values)) or np.any(values[:, :4] <= 0) or np.any(values[:, 4] < 0):
                raise ValueError('Invalid historical values')
            if np.any(values[:, 1] < np.maximum(values[:, 0], values[:, 3])) or np.any(values[:, 2] > np.minimum(values[:, 0], values[:, 3])):
                raise ValueError('Invalid historical OHLC')
            histories[asset] = values
        except Exception as error:
            failures[asset] = str(error)
    names = sorted(histories)
    if 'BTC' not in histories or len(names) < 20:
        raise ValueError(f'Insufficient complete asset histories: {failures}')
    expected = (epoch(end) - epoch(start)) // 300
    if expected % rules.barsPerHour or any(len(values) != expected for values in histories.values()):
        raise ValueError('Incomplete aligned history')
    opening = np.column_stack([histories[asset][:, 0] for asset in names])
    close = np.column_stack([histories[asset][:, 3] for asset in names])
    volume = np.column_stack([histories[asset][:, 4] for asset in names])
    hourlyCloses = close[rules.barsPerHour - 1::rules.barsPerHour]
    hourlyVolumes = volume.reshape(-1, rules.barsPerHour, len(names)).sum(axis=1)
    return dict(names=names, opening=opening, close=close, origin=epoch(start),
                features=rules.featureMatrices(hourlyCloses, hourlyVolumes, names), failures=failures)


def rangeIndexes(history, start, end):
    startIndex = (epoch(start) - history['origin']) // 300
    endIndex = (epoch(end) - history['origin']) // 300
    if startIndex < rules.barsPerHour or endIndex > len(history['opening']) or endIndex <= startIndex:
        raise ValueError('Incomplete replay interval')
    return startIndex, endIndex


def replay(history, parameters, scores, marketMode, start, end, halfSpread, delay, startingCapital=rules.capital):
    startIndex, endIndex = rangeIndexes(history, start, end)
    opening = history['opening']
    close = history['close']
    positions = {}
    cooldown = {}
    cash = startingCapital
    cashChanges = np.zeros(endIndex - startIndex)
    marks = np.zeros(endIndex - startIndex)
    closed = []
    totalFees = 0.
    rejected = 0
    days = (epoch(end) - epoch(start)) / 86400
    buyFactor = (1 + halfSpread) * (1 + rules.slippage)
    sellFactor = (1 - halfSpread) * (1 - rules.slippage)
    sellNet = sellFactor * (1 - rules.fee)

    def closePosition(assetIndex, execution, reason):
        nonlocal cash, totalFees
        position = positions.pop(assetIndex)
        fillPrice = opening[execution, assetIndex] * sellFactor
        proceeds = position['quantity'] * fillPrice * (1 - rules.fee)
        cash += proceeds
        totalFees += position['quantity'] * fillPrice * rules.fee
        cashChanges[execution - startIndex] += proceeds
        entry = position['entry']
        marks[entry - startIndex:execution - startIndex] += position['quantity'] * close[entry:execution, assetIndex] * sellNet
        closed.append(dict(pnl=float(proceeds - position['cost']), holdHours=(execution - entry) / rules.barsPerHour, reason=reason))
        cooldown[assetIndex] = execution + rules.cooldownHours * rules.barsPerHour

    for boundary in range(startIndex, endIndex - delay - 1, rules.barsPerHour):
        hour = boundary // rules.barsPerHour
        signalIndex = hour - 1
        execution = boundary + delay
        riskOn = marketMode[signalIndex]
        signalPrices = close[boundary - 1]
        ranking = rules.rankedAssets(scores[signalIndex]) if riskOn else []
        ranks = {assetIndex: rank for rank, assetIndex in enumerate(ranking)}
        rebalance = hour % parameters['cadence'] == 0
        for assetIndex, position in list(positions.items()):
            heldHours = (boundary - position['entry']) / rules.barsPerHour
            reason = None
            if signalPrices[assetIndex] <= position['reference'] * (1 - rules.stopLoss):
                reason = 'stop'
            elif not riskOn:
                reason = 'marketRiskOff'
            elif rebalance and heldHours >= rules.minimumHoldHours and ranks.get(assetIndex, len(ranking) + rules.maxPositions + parameters['rankBuffer']) >= rules.maxPositions + parameters['rankBuffer']:
                reason = 'rotation'
            if reason:
                closePosition(assetIndex, execution, reason)
        if not riskOn or not rebalance:
            continue
        exited = {assetIndex for assetIndex, until in cooldown.items() if until > execution}
        for assetIndex in ranking[:rules.maxPositions]:
            if assetIndex in positions or assetIndex in exited:
                continue
            if cash < rules.positionBudget or len(positions) >= rules.maxPositions:
                break
            reference = opening[execution, assetIndex] * (1 + halfSpread)
            signalPrice = signalPrices[assetIndex]
            if reference > signalPrice * (1 + rules.entryCap) or reference < signalPrice * .98:
                rejected += 1
                continue
            fillPrice = opening[execution, assetIndex] * buyFactor
            quantity = rules.positionBudget / (fillPrice * (1 + rules.fee))
            cash -= rules.positionBudget
            totalFees += quantity * fillPrice * rules.fee
            cashChanges[execution - startIndex] -= rules.positionBudget
            positions[assetIndex] = dict(entry=execution, quantity=quantity, cost=rules.positionBudget, reference=reference)
    for assetIndex in list(positions):
        closePosition(assetIndex, endIndex - 1, 'periodEnd')
    equity = startingCapital + np.cumsum(cashChanges) + marks
    peak = np.maximum.accumulate(np.r_[startingCapital, equity])[1:]
    profits = [trade['pnl'] for trade in closed]
    count = len(closed)
    return dict(endingEquity=round(float(cash), 6), net=round(float(cash - startingCapital), 6),
                returnPct=round(float((cash / startingCapital - 1) * 100), 6),
                maxDrawdownPct=round(float(np.max(1 - equity / peak) * 100), 6),
                trades=count, wins=sum(profit > 0 for profit in profits),
                tradesPerDay=round(count / days, 4), fees=round(float(totalFees), 6),
                meanTradePnl=round(float(np.mean(profits)), 6) if profits else None,
                meanHoldHours=round(float(np.mean([trade['holdHours'] for trade in closed])), 3) if closed else None,
                rejected=rejected, reasons={reason: sum(trade['reason'] == reason for trade in closed)
                                          for reason in ('stop', 'marketRiskOff', 'rotation', 'periodEnd')})


def evaluate(history, parameters):
    scores, marketMode = rules.rankScores(history['features'], parameters)
    episodes = []
    for periodStart, periodEnd in zip(boundaries, boundaries[1:]):
        normal = replay(history, parameters, scores, marketMode, periodStart, periodEnd, rules.normalHalfSpread, 0)
        stress = replay(history, parameters, scores, marketMode, periodStart, periodEnd, rules.stressHalfSpread, 1)
        episodes.append(dict(start=periodStart, end=periodEnd, normal=normal, stress=stress))
    return dict(parameters=parameters, episodes=episodes)


def rankConfigurations(configurations, preceding):
    ranked = []
    for configuration in configurations:
        results = [configuration['episodes'][index][scenario] for index in preceding for scenario in ('normal', 'stress')]
        active = min(result['trades'] for result in results) >= rules.minimumQuarterTrades
        drawdown = max(result['maxDrawdownPct'] for result in results)
        weakest = min(result['returnPct'] for result in results)
        qualified = active and weakest > 0 and drawdown <= rules.maximumQuarterDrawdown
        score = weakest - .30 * drawdown + .05 * sum(result['returnPct'] for result in results)
        ranked.append(dict(parameters=configuration['parameters'], qualified=bool(qualified), active=bool(active),
                           score=round(float(score), 6), weakestReturnPct=weakest, maximumDrawdownPct=drawdown,
                           trades=[result['trades'] for result in results], returns=[result['returnPct'] for result in results]))
    return sorted(ranked, key=lambda result: (result['qualified'], result['active'], result['score']), reverse=True)


def flatEpisode(cash):
    return dict(endingEquity=cash, net=0., returnPct=0., maxDrawdownPct=0., trades=0, wins=0, tradesPerDay=0.,
                fees=0., meanTradePnl=None, meanHoldHours=None, rejected=0, reasons={})


def adaptiveReplay(history, configurations):
    selections = []
    balances = {'normal': rules.capital, 'stress': rules.capital}
    for period in range(2, len(boundaries) - 1):
        ranked = rankConfigurations(configurations, (period - 2, period - 1))
        selected = ranked[0] if ranked[0]['qualified'] else None
        record = dict(start=boundaries[period], end=boundaries[period + 1], qualifiedCount=sum(item['qualified'] for item in ranked),
                      selected=selected, bestDiagnostic=ranked[0], balances={})
        if selected:
            scores, marketMode = rules.rankScores(history['features'], selected['parameters'])
        for scenario, spread, delay in [('normal', rules.normalHalfSpread, 0), ('stress', rules.stressHalfSpread, 1)]:
            cash = balances[scenario]
            result = replay(history, selected['parameters'], scores, marketMode, boundaries[period], boundaries[period+1], spread, delay, cash) if selected else flatEpisode(cash)
            balances[scenario] = result['endingEquity']
            record['balances'][scenario] = result
        selections.append(record)
        print('Adaptive', json.dumps(record), flush=True)
    summary = {}
    for scenario in balances:
        records = [record['balances'][scenario] for record in selections]
        summary[scenario] = dict(endingEquity=balances[scenario], returnPct=round((balances[scenario] / rules.capital - 1) * 100, 4),
                                 trades=sum(record['trades'] for record in records), fees=round(sum(record['fees'] for record in records), 4),
                                 worstQuarterDrawdown=max(record['maxDrawdownPct'] for record in records),
                                 positiveQuarters=sum(record['net'] > 0 for record in records))
    return summary, selections


def fixedReplay(history, selected, firstPeriod=4):
    scores, marketMode = rules.rankScores(history['features'], selected['parameters'])
    results = {}
    for scenario, spread, delay in [('normal', rules.normalHalfSpread, 0), ('stress', rules.stressHalfSpread, 1)]:
        results[scenario] = replay(history, selected['parameters'], scores, marketMode, boundaries[firstPeriod], boundaries[-1], spread, delay)
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--history', required=True, type=pathlib.Path)
    parser.add_argument('--output', required=True, type=pathlib.Path)
    options = parser.parse_args()
    history = loadHistory(options.history, warmupStart, boundaries[-1])
    configurations = []
    for parameters in rules.parameterGrid():
        result = evaluate(history, parameters)
        configurations.append(result)
        print(json.dumps(result), flush=True)
    fixedRank = rankConfigurations(configurations, (0, 1, 2, 3))
    fixedSelected = fixedRank[0]
    fixed = fixedReplay(history, fixedSelected)
    adaptive, selections = adaptiveReplay(history, configurations)
    finalRank = rankConfigurations(configurations, (6, 7))
    report = dict(schemaVersion=1, mode='researchOnly', createdAt=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  strategy=rules.accountName, assets=history['names'], excludedAssets=history['failures'],
                  configurations=len(configurations), boundaries=boundaries, initialCapital=rules.capital,
                  positionBudget=rules.positionBudget, maxPositions=rules.maxPositions, feePerSide=rules.fee,
                  slippagePerSide=rules.slippage, normalHalfSpread=rules.normalHalfSpread, stressHalfSpread=rules.stressHalfSpread,
                  stressDelayMinutes=5, minimumQuarterTrades=rules.minimumQuarterTrades, maximumQuarterDrawdown=rules.maximumQuarterDrawdown,
                  fixedSelection2025=fixedSelected, fixed2026=fixed, adaptive=adaptive, adaptiveSelections=selections,
                  prospectiveSelection=finalRank[0], prospectiveQualified=sum(result['qualified'] for result in finalRank),
                  allConfigurations=configurations, prospectiveRanking=finalRank,
                  limitations='All 2025–2026 data have previously been explored; the chronological replays are retrospective, not a new independent holdout. Costs use modeled spread, slippage and next-bar execution, not historical order books. No real orders.')
    options.output.parent.mkdir(parents=True, exist_ok=True)
    options.output.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    print(json.dumps({key: value for key, value in report.items() if key not in ('allConfigurations', 'prospectiveRanking', 'adaptiveSelections')}, indent=2), flush=True)


if __name__ == '__main__':
    main()
