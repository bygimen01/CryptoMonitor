import argparse
import datetime
import heapq
import json
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'research2025'))
from priceHistory import aggregate, readHistory
from signals import tailBounce

capital = 1000.
fee = .002
scenarios = {'normal': (0, .001), 'stress': (1, .003)}
periods = {
    'train': ('2025-01-01', '2025-07-01'),
    'validation': ('2025-07-01', '2026-01-01'),
    'retrospective2026': ('2026-01-01', '2026-12-27')
}


def profile(name, budget=400., maxPositions=2, target=.02, holdBars=96, stop=0., lowStop=False, stallBars=0, trail=0., depth=12):
    return dict(name=name, budget=budget, maxPositions=maxPositions, target=target, holdBars=holdBars,
                stop=stop, lowStop=lowStop, stallBars=stallBars, trail=trail, depth=depth)


def parameterGrid():
    return [
        profile('baseline400'),
        profile('baseline300', budget=300., maxPositions=3),
        profile('single400', maxPositions=1),
        profile('limited200', budget=200.),
        profile('halfDay', holdBars=48),
        profile('target35', target=.035),
        profile('stop8', stop=.08),
        profile('stop12', stop=.12),
        profile('signalLowStop', lowStop=True),
        profile('stall6h', stallBars=24),
        profile('trailAfter2', target=.04, trail=.01),
        profile('protected', lowStop=True, stallBars=24),
        profile('singleProtected', maxPositions=1, lowStop=True, stallBars=24),
        profile('deeper14', depth=14),
        profile('depth10', depth=10)
    ]


def groupSignals(bars, depth):
    signal = tailBounce(bars, depth=depth)
    events = {}
    for entry, coin in zip(signal.entries, signal.coins, strict=True):
        events.setdefault(int(entry), []).append(int(coin))
    return events


def expectedExit(bars, decision, coin, reference, parameters, right, delay):
    best = reference
    signalLow = float(bars.lows[decision - 1, coin])
    for exitDecision in range(decision + 1, min(decision + parameters['holdBars'] + 1, right)):
        observed = float(bars.closes[exitDecision - 1, coin])
        best = max(best, observed)
        move = observed / reference - 1
        elapsed = exitDecision - decision
        if parameters['stop'] and move <= -parameters['stop']:
            return exitDecision * 3 + delay, 'stop'
        if parameters['lowStop'] and observed < signalLow:
            return exitDecision * 3 + delay, 'signalLow'
        if move >= parameters['target']:
            return exitDecision * 3 + delay, 'target'
        if parameters['trail'] and best >= reference * 1.02 and observed <= best * (1 - parameters['trail']):
            return exitDecision * 3 + delay, 'trail'
        if parameters['stallBars'] and elapsed >= parameters['stallBars'] and best < reference * 1.005 and move <= -.02:
            return exitDecision * 3 + delay, 'stall'
        if elapsed >= parameters['holdBars']:
            return exitDecision * 3 + delay, 'timeout'
    return right * 3 - 1, 'periodEnd'


def replay(raw, bars, events, parameters, left, right, delay, executionCost):
    firstIndex, finalIndex = left * 3, right * 3 - 1
    cash = capital
    cashDeltas = np.zeros(finalIndex - firstIndex + 1)
    marks = np.zeros_like(cashDeltas)
    active = {}
    queue = []
    trades = []
    fees = 0.
    skipped = 0
    budget = parameters['budget']

    def closePosition(coin):
        nonlocal cash, fees
        position = active.pop(coin)
        exitIndex = position['exitIndex']
        reason = position['reason']
        exitPrice = float(raw.closes[exitIndex, coin] if reason == 'periodEnd' else raw.opens[exitIndex, coin])
        gross = position['quantity'] * exitPrice * (1 - executionCost)
        exitFee = gross * fee
        proceeds = gross - exitFee
        cash += proceeds
        fees += exitFee
        exitOffset = exitIndex - firstIndex
        cashDeltas[exitOffset] += proceeds
        entryOffset = position['entryIndex'] - firstIndex
        marks[entryOffset:exitOffset] += position['quantity'] * raw.closes[position['entryIndex']:exitIndex, coin] * (1 - executionCost) * (1 - fee)
        trades.append(dict(asset=raw.names[coin], entryTime=raw.time[position['entryIndex']].isoformat(),
                           exitTime=(raw.time[exitIndex] + (pd.Timedelta(minutes=5) if reason == 'periodEnd' else pd.Timedelta(0))).isoformat(),
                           pnl=float(proceeds - budget), reason=reason))

    for decision, coins in sorted(events.items()):
        if decision < left or decision >= right:
            continue
        entryIndex = decision * 3 + delay
        if entryIndex >= finalIndex:
            continue
        exited = set()
        while queue and queue[0][0] <= entryIndex:
            exitIndex, coin = heapq.heappop(queue)
            if exitIndex == entryIndex:
                exited.add(coin)
            closePosition(coin)
        for coin in coins:
            if len(active) >= parameters['maxPositions'] or cash + 1e-9 < budget or coin in active or coin in exited:
                skipped += 1
                continue
            reference = float(raw.opens[entryIndex, coin])
            if reference * (1 + executionCost) > float(bars.closes[decision - 1, coin]) * 1.005:
                skipped += 1
                continue
            notional = budget / (1 + fee)
            entryFee = notional * fee
            quantity = notional / (reference * (1 + executionCost))
            exitIndex, reason = expectedExit(bars, decision, coin, reference, parameters, right, delay)
            cash -= budget
            fees += entryFee
            cashDeltas[entryIndex - firstIndex] -= budget
            active[coin] = dict(entryIndex=entryIndex, quantity=quantity, exitIndex=exitIndex, reason=reason)
            heapq.heappush(queue, (exitIndex, coin))
    while queue:
        exitIndex, coin = heapq.heappop(queue)
        closePosition(coin)
    equity = np.concatenate(([capital], capital + np.cumsum(cashDeltas) + marks))
    net = cash - capital
    if not np.isclose(equity[-1], cash) or not np.isclose(sum(trade['pnl'] for trade in trades), net):
        raise ArithmeticError('Ledger mismatch')
    profits = [trade['pnl'] for trade in trades]
    winners = sum(value > 0 for value in profits)
    grossProfit = sum(max(value, 0.) for value in profits)
    grossLoss = -sum(min(value, 0.) for value in profits)
    daily = {}
    reasons = {}
    for trade in trades:
        day = trade['entryTime'][:10]
        daily[day] = daily.get(day, 0.) + trade['pnl']
        reasons[trade['reason']] = reasons.get(trade['reason'], 0) + 1
    bestDay = max([0., *daily.values()])
    return dict(endingEquity=round(cash, 6), netPnl=round(net, 6), returnPct=round(net / capital * 100, 6),
                maxDrawdownPct=round(float((1 - equity / np.maximum.accumulate(equity)).max() * 100), 6),
                trades=len(trades), wins=winners, winRatePct=round(100 * winners / len(trades), 4) if trades else 0.,
                profitFactor=round(grossProfit / grossLoss, 6) if grossLoss else None, feesPaid=round(fees, 6),
                netWithoutBestEntryDay=round(net - bestDay, 6), bestEntryDayPnl=round(bestDay, 6),
                entryDays=len(daily), skipped=skipped, reasons=reasons)


def evaluate(raw, bars, events, parameters, period):
    left, right = map(int, bars.time.searchsorted([pd.Timestamp(value, tz='UTC') for value in period]))
    return {name: replay(raw, bars, events, parameters, left, right, delay, executionCost)
            for name, (delay, executionCost) in scenarios.items()}


def rank(training, validation):
    metrics = [*training.values(), *validation.values()]
    minimumTrades = min(value['trades'] for value in metrics)
    maximumDrawdown = max(value['maxDrawdownPct'] for value in metrics)
    weakestNet = min(value['netPnl'] for value in metrics)
    weakestExcludingBestDay = min(value['netWithoutBestEntryDay'] for value in metrics)
    passed = minimumTrades >= 10 and maximumDrawdown <= 20 and weakestNet > 0 and weakestExcludingBestDay > 0
    passed = passed and all(value['profitFactor'] is None or value['profitFactor'] >= 1.1 for value in metrics)
    return dict(qualified=bool(passed), minimumTrades=minimumTrades, maximumDrawdownPct=maximumDrawdown,
                weakestNet=weakestNet, weakestNetWithoutBestEntryDay=weakestExcludingBestDay,
                score=round(weakestExcludingBestDay - maximumDrawdown, 6))


def prefixAudit(bars, events):
    cutoff = int(bars.time.searchsorted(pd.Timestamp('2026-01-01', tz='UTC')))
    from types import SimpleNamespace
    cropped = SimpleNamespace(names=bars.names, minutes=15, time=bars.time[:cutoff],
                              **{field: getattr(bars, field)[:cutoff] for field in ('opens', 'highs', 'lows', 'closes', 'volume')})
    for depth, groups in events.items():
        if groupSignals(cropped, depth) != {entry: coins for entry, coins in groups.items() if entry <= cutoff}:
            raise AssertionError(f'Prefix mismatch for depth {depth}')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--history', required=True, type=pathlib.Path)
    parser.add_argument('--output', required=True, type=pathlib.Path)
    options = parser.parse_args()
    raw = readHistory(options.history)
    bars = aggregate(raw, 15)
    profiles = parameterGrid()
    events = {depth: groupSignals(bars, depth) for depth in sorted({parameters['depth'] for parameters in profiles})}
    prefixAudit(bars, events)
    rows = []
    for parameters in profiles:
        groups = events[parameters['depth']]
        training = evaluate(raw, bars, groups, parameters, periods['train'])
        validation = evaluate(raw, bars, groups, parameters, periods['validation'])
        row = dict(parameters=parameters, train=training, validation=validation, rank=rank(training, validation))
        rows.append(row)
        print(json.dumps(row), flush=True)
    ranked = sorted(rows, key=lambda row: (row['rank']['qualified'], row['rank']['score']), reverse=True)
    for row in rows:
        parameters = row['parameters']
        row['retrospective2026'] = evaluate(raw, bars, events[parameters['depth']], parameters, periods['retrospective2026'])
    report = dict(schemaVersion=1, mode='researchOnly', strategy='Tail Exit and Exposure Control',
                  createdAt=datetime.datetime.now(datetime.timezone.utc).isoformat(), capital=capital, feePerSide=fee,
                  scenarios={name: dict(delayMinutes=delay * 5, combinedSlippageAndHalfSpread=cost) for name, (delay, cost) in scenarios.items()},
                  periods=periods, assets=raw.names, configurations=len(rows), qualifiedCount=sum(row['rank']['qualified'] for row in rows),
                  selection='Ranked only on the two 2025 halves, normal and stress; 2026 is reused and retrospective.',
                  baseline=rows[0], selected=ranked[0], rows=ranked,
                  limitations='Five-minute historical OHLC, closed 15-minute decisions, modeled next-open fills, no order depth or queue and no intra-bar stop fills. Net without best entry day is arithmetic exclusion, not a resimulation. No real orders.')
    options.output.parent.mkdir(exist_ok=True, parents=True)
    options.output.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    print(json.dumps({key: value for key, value in report.items() if key != 'rows'}, indent=2), flush=True)


if __name__ == '__main__':
    main()
