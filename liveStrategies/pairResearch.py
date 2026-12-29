import argparse
import base64
import datetime
import gzip
import hashlib
import json
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import marketDataLoader
import pairRules as rules
import rotationResearch as selection

warmupStart = '2024-12-01'
boundaries = ['2025-01-01', '2025-04-01', '2025-07-01', '2025-10-01', '2026-01-01', '2026-04-01', '2026-07-01', '2026-10-01', '2026-12-27']


def epoch(value):
    return int(pd.Timestamp(value, tz='UTC').timestamp())


def loadHistory(directory, carryDirectory, start, end):
    manifest = json.loads((carryDirectory / 'manifest.json').read_text())
    priceFrames = []
    fundingEvents = []
    for asset in rules.assets:
        frame = marketDataLoader.loadMarketData(directory, asset, 5, 'futures', start, end)
        values = frame[['open', 'high', 'low', 'close']].to_numpy(dtype=float)
        if not np.all(np.isfinite(values)) or np.any(values <= 0):
            raise ValueError(f'Invalid historical prices for {asset}')
        priceFrames.append(values)
        decoded = gzip.decompress(base64.b64decode((carryDirectory / (asset + '.json.gz.b64')).read_bytes()))
        if hashlib.sha256(decoded).hexdigest() != manifest['data'][asset]['sha256Uncompressed']:
            raise ValueError(f'Funding cache checksum mismatch for {asset}')
        carry = json.loads(decoded)
        events = np.asarray(carry['funding'], dtype=float)
        if not len(events) or not np.isfinite(events).all() or np.any(np.diff(events[:, 0]) <= 0) or np.any(events[:, 2] <= 0):
            raise ValueError(f'Invalid funding events for {asset}')
        if np.max(np.diff(events[:, 0])) > 43200000 or events[0, 0] - epoch(start) * 1000 > 43200000 or epoch(end) * 1000 - events[-1, 0] > 43200000:
            raise ValueError(f'Missing funding events for {asset}')
        fundingEvents.append(events)
    expected = (epoch(end) - epoch(start)) // 300
    if expected % rules.barsPerHour or any(len(values) != expected for values in priceFrames):
        raise ValueError('Incomplete futures history')
    opening, high, low, close = [np.column_stack([values[:, column] for values in priceFrames]) for column in range(4)]
    rawTime = epoch(start) * 1000 + np.arange(expected + 1, dtype=np.int64) * 300000
    pairs, features = rules.pairFeatures(close[rules.barsPerHour - 1::rules.barsPerHour], rules.assets)
    return dict(names=rules.assets, opening=opening, high=high, low=low, close=close, origin=epoch(start),
                time=rawTime, events=fundingEvents,
                pairs=pairs, features=features)


def fundingForLeg(history, asset, quantity, direction, entry, exitIndex):
    events = history['events'][asset]
    first = np.searchsorted(events[:, 0], history['time'][entry], side='left')
    last = np.searchsorted(events[:, 0], history['time'][exitIndex], side='right')
    selected = events[first:last]
    payments = -direction * quantity * selected[:, 1] * selected[:, 2]
    payments = np.where((selected[:, 0] < history['time'][entry] + 60000) & (payments > 0), 0., payments)
    return float(payments.sum())


def filledPrice(price, direction, opening, halfSpread):
    side = direction if opening else -direction
    return price * (1 + side * halfSpread) * (1 + side * rules.slippage)


def openLeg(history, asset, direction, execution, halfSpread):
    fill = filledPrice(history['opening'][execution, asset], direction, True, halfSpread)
    notional = rules.legBudget / (1 + rules.fee)
    quantity = notional / fill
    commission = notional * rules.fee
    return dict(asset=asset, direction=direction, quantity=quantity, entryPrice=fill, entryFee=commission)


def legValue(history, leg, entry, execution, marketPrice, halfSpread):
    quantity = leg['quantity']
    direction = leg['direction']
    fill = filledPrice(marketPrice, direction, False, halfSpread)
    funding = fundingForLeg(history, leg['asset'], quantity, direction, entry, execution)
    exitFee = quantity * fill * rules.fee
    profit = direction * quantity * (fill - leg['entryPrice']) + funding - leg['entryFee'] - exitFee
    return profit, funding, exitFee


def markLeg(history, leg, entry, exitIndex, halfSpread):
    asset = leg['asset']
    direction = leg['direction']
    quantity = leg['quantity']
    prices = history['close'][entry:exitIndex, asset]
    fills = filledPrice(prices, direction, False, halfSpread)
    events = history['events'][asset]
    first = np.searchsorted(events[:, 0], history['time'][entry], side='left')
    last = np.searchsorted(events[:, 0], history['time'][exitIndex], side='right')
    selected = events[first:last]
    payments = -direction * quantity * selected[:, 1] * selected[:, 2]
    payments = np.where((selected[:, 0] < history['time'][entry] + 60000) & (payments > 0), 0., payments)
    fundingChanges = np.zeros(exitIndex - entry)
    if len(selected) and len(fundingChanges):
        indexes = np.searchsorted(history['time'][entry+1:exitIndex+1], selected[:, 0], side='left')
        np.add.at(fundingChanges, indexes, payments)
    funding = np.cumsum(fundingChanges)
    return rules.legBudget + direction * quantity * (fills - leg['entryPrice']) + funding - leg['entryFee'] - quantity * fills * rules.fee


def replay(history, parameters, signals, start, end, halfSpread, delay, startingCapital=rules.capital):
    startIndex = (epoch(start) - history['origin']) // 300
    endIndex = (epoch(end) - history['origin']) // 300
    if startIndex < rules.barsPerHour or endIndex > len(history['opening']) or endIndex <= startIndex:
        raise ValueError('Incomplete pair replay period')
    opening, close, high, low = (history[key] for key in ('opening', 'close', 'high', 'low'))
    cash = startingCapital
    positions = {}
    activeAssets = set()
    cooldown = {}
    cashChanges = np.zeros(endIndex - startIndex)
    marks = np.zeros(endIndex - startIndex)
    closed = []
    totalFees = 0.
    totalFunding = 0.
    marginStress = 0

    def closePair(pairIndex, execution, reason, adverse=None):
        nonlocal cash, totalFees, totalFunding, marginStress
        position = positions.pop(pairIndex)
        proceeds = 2 * rules.legBudget
        for leg in position['legs']:
            asset = leg['asset']
            marketPrice = opening[execution, asset] if adverse is None else adverse[asset]
            profit, funding, exitFee = legValue(history, leg, position['entry'], execution, marketPrice, halfSpread)
            proceeds += profit
            totalFees += exitFee
            totalFunding += funding
            marks[position['entry'] - startIndex:execution - startIndex] += markLeg(history, leg, position['entry'], execution, halfSpread)
            activeAssets.remove(asset)
        cash += proceeds
        cashChanges[execution - startIndex] += proceeds
        cooldown[pairIndex] = execution + rules.cooldownHours * rules.barsPerHour
        closed.append(dict(pnl=float(proceeds - 2 * rules.legBudget), reason=reason,
                           hours=(execution - position['entry']) / rules.barsPerHour))
        marginStress += int(reason == 'marginStress')

    scores = np.column_stack([candidate['score'] for candidate in signals])
    for boundary in range(startIndex, endIndex - delay - 1, rules.barsPerHour):
        hour = boundary // rules.barsPerHour
        signalIndex = hour - 1
        execution = boundary + delay
        for pairIndex, position in list(positions.items()):
            adverse = {}
            stressed = False
            estimated = 0.
            for leg in position['legs']:
                asset = leg['asset']
                direction = leg['direction']
                since = max(position['entry'], boundary - rules.barsPerHour)
                worst = close[boundary - 1, asset] if since >= boundary else (
                    np.min(low[since:boundary, asset]) if direction > 0 else np.max(high[since:boundary, asset]))
                adverse[asset] = float(worst)
                profit, _, _ = legValue(history, leg, position['entry'], boundary, worst, halfSpread)
                if rules.legBudget + profit <= rules.maintenance * leg['quantity'] * worst:
                    stressed = True
                markedProfit, _, _ = legValue(history, leg, position['entry'], boundary, close[boundary - 1, asset], halfSpread)
                estimated += markedProfit
            z = signals[pairIndex]['z'][signalIndex]
            if stressed:
                closePair(pairIndex, execution, 'marginStress', adverse)
            elif estimated <= -parameters['stop'] * 2 * rules.legBudget:
                closePair(pairIndex, execution, 'stop')
            elif estimated >= parameters['target'] * 2 * rules.legBudget:
                closePair(pairIndex, execution, 'target')
            elif parameters['family'] == 'reversion' and np.isfinite(z) and position['direction'] * z >= -.25:
                closePair(pairIndex, execution, 'convergence')
            elif parameters['family'] == 'momentum' and np.isfinite(z) and position['direction'] * z <= .25:
                closePair(pairIndex, execution, 'trendBreak')
            elif (boundary - position['entry']) / rules.barsPerHour >= parameters['maxHoldHours']:
                closePair(pairIndex, execution, 'timeout')
        available = np.flatnonzero(np.isfinite(scores[signalIndex]))
        ranked = sorted(available, key=lambda pairIndex: (-scores[signalIndex, pairIndex], pairIndex))
        for pairIndex in ranked:
            pairIndex = int(pairIndex)
            if pairIndex in positions or execution < cooldown.get(pairIndex, 0):
                continue
            if len(positions) >= rules.maxPairs or cash < 2 * rules.legBudget:
                break
            candidate = signals[pairIndex]
            first, second = candidate['first'], candidate['second']
            if first in activeAssets or second in activeAssets:
                continue
            if max(abs(opening[execution, asset] / close[boundary - 1, asset] - 1) for asset in (first, second)) > .01:
                continue
            direction = int(candidate['sign'][signalIndex])
            legs = [openLeg(history, first, direction, execution, halfSpread), openLeg(history, second, -direction, execution, halfSpread)]
            positions[pairIndex] = dict(entry=execution, direction=direction, legs=legs)
            activeAssets.update((first, second))
            cash -= 2 * rules.legBudget
            cashChanges[execution - startIndex] -= 2 * rules.legBudget
            totalFees += sum(leg['entryFee'] for leg in legs)
    for pairIndex in list(positions):
        closePair(pairIndex, endIndex - 1, 'periodEnd')
    equity = startingCapital + np.cumsum(cashChanges) + marks
    peak = np.maximum.accumulate(np.r_[startingCapital, equity])[1:]
    profits = [trade['pnl'] for trade in closed]
    count = len(closed)
    days = (epoch(end) - epoch(start)) / 86400
    return dict(endingEquity=round(float(cash), 6), net=round(float(cash - startingCapital), 6),
                returnPct=round(float((cash / startingCapital - 1) * 100), 6),
                maxDrawdownPct=round(float(np.max(1 - equity / peak) * 100), 6), trades=count,
                wins=sum(profit > 0 for profit in profits), fees=round(float(totalFees), 6),
                funding=round(float(totalFunding), 6), marginStress=marginStress,
                tradesPerDay=round(count / days, 4), meanTradePnl=round(float(np.mean(profits)), 6) if profits else None,
                meanHoldHours=round(float(np.mean([trade['hours'] for trade in closed])), 3) if closed else None)


def evaluate(history, parameters):
    signals = rules.pairSignals(history['pairs'], history['features'], parameters)
    episodes = []
    for start, end in zip(boundaries, boundaries[1:]):
        normal = replay(history, parameters, signals, start, end, rules.normalHalfSpread, 0)
        stress = replay(history, parameters, signals, start, end, rules.stressHalfSpread, 1)
        episodes.append(dict(start=start, end=end, normal=normal, stress=stress))
    return dict(parameters=parameters, episodes=episodes)


def rankConfigurations(configurations, preceding):
    ranked = selection.rankConfigurations(configurations, preceding)
    byKey = {json.dumps(item['parameters'], sort_keys=True): item for item in configurations}
    for result in ranked:
        source = byKey[json.dumps(result['parameters'], sort_keys=True)]
        if any(source['episodes'][index][scenario]['marginStress'] for index in preceding for scenario in ('normal', 'stress')):
            result['qualified'] = False
    return sorted(ranked, key=lambda result: (result['qualified'], result['active'], result['score']), reverse=True)


def adaptive(history, configurations):
    selections = []
    balances = {'normal': rules.capital, 'stress': rules.capital}
    for period in range(2, len(boundaries)-1):
        ranked = rankConfigurations(configurations, (period - 2, period - 1))
        selected = ranked[0] if ranked[0]['qualified'] else None
        record = dict(start=boundaries[period], end=boundaries[period+1], selected=selected,
                      qualifiedCount=sum(item['qualified'] for item in ranked), bestDiagnostic=ranked[0], balances={})
        if selected:
            signals = rules.pairSignals(history['pairs'], history['features'], selected['parameters'])
        for scenario, spread, delay in [('normal', rules.normalHalfSpread, 0), ('stress', rules.stressHalfSpread, 1)]:
            cash = balances[scenario]
            result = replay(history, selected['parameters'], signals, boundaries[period], boundaries[period+1], spread, delay, cash) if selected else dict(selection.flatEpisode(cash), funding=0., marginStress=0)
            balances[scenario] = result['endingEquity']
            record['balances'][scenario] = result
        selections.append(record)
        print('Adaptive', json.dumps(record), flush=True)
    summary = {}
    for scenario in balances:
        records = [record['balances'][scenario] for record in selections]
        summary[scenario] = dict(endingEquity=balances[scenario], returnPct=round((balances[scenario] / rules.capital - 1) * 100, 4),
                                 trades=sum(record['trades'] for record in records), fees=round(sum(record['fees'] for record in records), 4),
                                 funding=round(sum(record['funding'] for record in records), 4),
                                 worstQuarterDrawdown=max(record['maxDrawdownPct'] for record in records),
                                 positiveQuarters=sum(record['net'] > 0 for record in records), marginStress=sum(record['marginStress'] for record in records))
    return summary, selections


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--history', required=True, type=pathlib.Path)
    parser.add_argument('--carry', required=True, type=pathlib.Path)
    parser.add_argument('--output', required=True, type=pathlib.Path)
    options = parser.parse_args()
    history = loadHistory(options.history, options.carry, warmupStart, boundaries[-1])
    configurations = []
    for parameters in rules.parameterGrid():
        result = evaluate(history, parameters)
        configurations.append(result)
        print(json.dumps(result), flush=True)
    fixedRank = rankConfigurations(configurations, (0, 1, 2, 3))
    fixedSelected = fixedRank[0]
    signals = rules.pairSignals(history['pairs'], history['features'], fixedSelected['parameters'])
    fixed = {scenario: replay(history, fixedSelected['parameters'], signals, '2026-01-01', boundaries[-1], spread, delay)
             for scenario, spread, delay in [('normal', rules.normalHalfSpread, 0), ('stress', rules.stressHalfSpread, 1)]}
    adaptiveResults, selections = adaptive(history, configurations)
    finalRank = rankConfigurations(configurations, (6, 7))
    report = dict(schemaVersion=1, mode='researchOnly', createdAt=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  strategy=rules.accountName, assets=history['names'], configurations=len(configurations), boundaries=boundaries,
                  initialCapital=rules.capital, legBudget=rules.legBudget, maxPairs=rules.maxPairs, noIntentionalLeverage=True,
                  feePerSide=rules.fee, slippagePerSide=rules.slippage, normalHalfSpread=rules.normalHalfSpread,
                  stressHalfSpread=rules.stressHalfSpread, stressDelayMinutes=5, funding='actual cached funding events and mark at settlement',
                  fixedSelection2025=fixedSelected, fixed2026=fixed, adaptive=adaptiveResults, adaptiveSelections=selections,
                  prospectiveSelection=finalRank[0], prospectiveQualified=sum(result['qualified'] for result in finalRank),
                  allConfigurations=configurations, prospectiveRanking=finalRank,
                  limitations='Retrospective chronological test on already explored years. Approximate fills and 5-minute futures prices used as margin/mark proxies; real perpetual margin and liquidation not reproduced. Equal-dollar opposing legs reduce but do not eliminate market and funding risk. No real orders.')
    options.output.parent.mkdir(parents=True, exist_ok=True)
    options.output.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    print(json.dumps({key: value for key, value in report.items() if key not in ('allConfigurations', 'prospectiveRanking', 'adaptiveSelections')}, indent=2), flush=True)


if __name__ == '__main__':
    main()
