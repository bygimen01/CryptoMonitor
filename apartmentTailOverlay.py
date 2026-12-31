import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

fee = 0.002
capital = 1000.0


def loadBtc(directory):
    folder = Path(directory) / 'spot' / '5m' / 'BTC'
    paths = sorted(folder.glob('????-??.npz'))
    rows = np.concatenate([np.load(path, allow_pickle=False)['rows'] for path in paths])
    index = pd.to_datetime(rows[:, 0].astype('int64') + 300, unit='s', utc=True)
    series = pd.Series(rows[:, 4], index=index).sort_index()
    return series[~series.index.duplicated(keep='last')]


def replay(tape, bitcoin, policy, slippage):
    cash = capital
    reserved = 0.0
    peak = capital
    drawdown = 0.0
    events = []
    outcomes = []
    for row in tape.itertuples(index=False):
        entryTime = row.signalTime + pd.Timedelta(minutes=row.delayMinutes)
        exitTime = row.exitSignal + pd.Timedelta(minutes=row.delayMinutes)
        events.append((entryTime, 1, row))
        events.append((exitTime, 0, row))
    openTrades = {}
    for when, eventType, row in sorted(events, key=lambda event: (event[0], event[1])):
        key = (row.asset, row.signalTime)
        if eventType == 0:
            if key not in openTrades:
                continue
            budget = openTrades.pop(key)
            net = budget * (row.exitReference / row.entryReference * (1 - fee) * (1 - slippage) / ((1 + fee) * (1 + slippage)) - 1)
            reserved -= budget
            cash += budget + net
            outcomes.append((when, net))
        else:
            index = bitcoin.index.searchsorted(row.signalTime, side='right') - 1
            if index < 288 or bitcoin.index[index] != row.signalTime:
                raise ValueError(f'No closed BTC candle at {row.signalTime}')
            change4h = bitcoin.iloc[index] / bitcoin.iloc[index - 48] - 1
            change24h = bitcoin.iloc[index] / bitcoin.iloc[index - 288] - 1
            budget = 300.0
            if policy == 'half':
                budget = 150.0
            elif policy == 'panic4h':
                budget = 300.0 if change4h <= -0.02 else 150.0
            elif policy == 'panic24h':
                budget = 300.0 if change24h <= -0.04 else 150.0
            elif policy == 'realizedDrawdown':
                budget = 150.0 if (cash + reserved) / peak < 0.95 else 300.0
            elif policy == 'combined':
                budget = 300.0 if change4h <= -0.02 and (cash + reserved) / peak >= 0.95 else 150.0
            if key in openTrades or len(openTrades) >= 3 or cash + 1e-8 < budget:
                continue
            cash -= budget
            reserved += budget
            openTrades[key] = budget
        bookEquity = cash + reserved
        peak = max(peak, bookEquity)
        drawdown = max(drawdown, 1 - bookEquity / peak)
    if openTrades:
        raise ArithmeticError('Unclosed tape positions')
    return dict(balance=round(cash, 4), net=round(cash - capital, 4), realizedDrawdownPct=round(drawdown * 100, 4), trades=len(outcomes), positiveTrades=sum(net > 0 for _, net in outcomes))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', default='cachedMarketData')
    parser.add_argument('--trades', default='research2025/summary/trades.csv')
    parser.add_argument('--output', default='apartmentTailOverlayResults.json')
    options = parser.parse_args()
    bitcoin = loadBtc(options.directory)
    tape = pd.read_csv(options.trades, parse_dates=['signalTime', 'exitSignal'])
    tape = tape[(tape.variant == 'priceCap') & (tape.delayMinutes == 5) & (tape.exitSignal + pd.to_timedelta(tape.delayMinutes, unit='min') <= bitcoin.index[-1])]
    policies = ('base', 'half', 'panic4h', 'panic24h', 'realizedDrawdown', 'combined')
    middle = pd.Timestamp('2025-07-01', tz='UTC')
    boundary = pd.Timestamp('2026-01-01', tz='UTC')
    exitTimes = tape.exitSignal + pd.to_timedelta(tape.delayMinutes, unit='min')
    first = tape[(tape.signalTime < middle) & (exitTimes < middle)]
    second = tape[(tape.signalTime >= middle) & (exitTimes < boundary)]
    validation = tape[tape.signalTime >= boundary]
    selection = []
    for policy in policies:
        halves = [replay(sample, bitcoin, policy, 0.0015) for sample in (first, second)]
        score = min(half['net'] for half in halves)
        eligible = all(half['net'] > 0 and half['realizedDrawdownPct'] <= 12 for half in halves)
        selection.append(dict(policy=policy, halves=halves, score=score, eligible=eligible))
    selected = max((row for row in selection if row['eligible']), key=lambda row: row['score'], default=None)
    evaluation = {policy: {name: replay(validation, bitcoin, policy, slippage) for name, slippage in [('baseCost', 0.0005), ('stress', 0.0015), ('severe', 0.003)]} for policy in dict.fromkeys(['base', 'half'] + ([selected['policy']] if selected else []))}
    result = dict(mode='Fixed historical fill tape sensitivity only; not an independent backtest', validationEnd=str(bitcoin.index[-1]), selection=selection, selected=selected, evaluation=evaluation)
    Path(options.output).write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
