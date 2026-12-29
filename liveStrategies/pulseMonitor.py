import argparse
import concurrent.futures
import json
import math
import pathlib
import subprocess
import time

import pandas as pd

import monitor as live
import pulseRules as rules

stateFile = 'pulseState.json'
policyFile = 'pulsePolicy.json'
balanceFolder = 'pulseBalances'
branch = 'live-intraday-pulse-data'


def readPolicy(path):
    policy = json.loads(path.read_text())
    if policy.get('schemaVersion') != 1 or policy.get('mode') != 'paper' or policy.get('account') != rules.accountName:
        raise ValueError('Invalid pulse policy')
    if policy.get('status') not in ('validated', 'unqualifiedResearchBaseline'):
        raise ValueError('Unknown pulse policy status')
    rules.validateParameters(policy['parameters'])
    selectedAssets = policy['assets']
    if not isinstance(selectedAssets, list) or not selectedAssets or len(selectedAssets) != len(set(selectedAssets)) or not set(selectedAssets) <= set(rules.assets):
        raise ValueError('Invalid selected assets')
    for key, value in dict(startingCapital=rules.capital, positionBudget=rules.positionBudget,
                           maxPositions=rules.maxPositions, feesPerSide=rules.fee, slippagePerSide=rules.slippage).items():
        if policy.get(key) != value:
            raise ValueError('Pulse risk configuration changed')
    return policy


def configuration(policy):
    return dict(initialCapital=rules.capital, positionBudget=rules.positionBudget, maxPositions=rules.maxPositions,
                feePerSide=rules.fee, extraSlippagePerSide=rules.slippage, maxSpread=rules.maxSpread,
                entryCap=rules.entryCap, cooldownBars=rules.cooldownBars, barMinutes=5,
                parameters=policy['parameters'], assets=policy['assets'], policyStatus=policy['status'],
                selectedAt=policy['selectedAt'], market='Binance Spot USDT')


def newState(policy):
    return dict(schemaVersion=1, mode='paper', startedAt=None, configuration=configuration(policy),
                accounts={rules.accountName: live.account()}, lastBoundaries={}, cooldown={}, events=[], lastSnapshot=None)


def candleFrame(asset, boundary):
    rows = live.request('/api/v3/klines', symbol=asset + 'USDT', interval='5m', limit=rules.warmupBars, endTime=boundary - 1)
    if not isinstance(rows, list) or len(rows) < rules.warmupBars:
        raise ValueError('Incomplete candle warmup')
    candles = []
    for row in rows:
        openingTime, closingTime = int(row[0]), int(row[6]) + 1
        opening, high, low, close, volume = map(float, [row[1], row[2], row[3], row[4], row[7]])
        if closingTime != openingTime + rules.barMs or openingTime % rules.barMs or closingTime > boundary:
            raise ValueError('Unexpected candle timestamp')
        if not all(math.isfinite(value) for value in (opening, high, low, close, volume)) or min(opening, high, low, close) <= 0 or volume < 0:
            raise ValueError('Invalid candle')
        if high < max(opening, close) or low > min(opening, close):
            raise ValueError('Invalid OHLC')
        candles.append((closingTime, opening, high, low, close, volume))
    expected = boundary - (len(candles) - 1) * rules.barMs
    if any(candle[0] != expected + index * rules.barMs for index, candle in enumerate(candles)):
        raise ValueError('Missing closed candles')
    return pd.DataFrame(candles, columns=rules.columns)


def buyFill(book):
    remaining = rules.positionBudget / ((1 + rules.fee) * (1 + rules.slippage))
    rawCost = 0.
    quantity = 0.
    for price, available in live.levels(book, 'asks'):
        cost = min(remaining, price * available)
        rawCost += cost
        quantity += cost / price
        remaining -= cost
        if remaining <= 1e-8:
            break
    if remaining > 1e-8 or quantity <= 0:
        raise ValueError('Insufficient ask liquidity')
    effectiveCost = rawCost * (1 + rules.slippage)
    return dict(quantity=quantity, referencePrice=rawCost / quantity, fillPrice=effectiveCost / quantity,
                fee=effectiveCost * rules.fee, slippageCost=effectiveCost - rawCost, cashSpent=rules.positionBudget)


def ledgerFor(state):
    return state['accounts'][rules.accountName]


def processCandles(state, boundary, parameters, getFrame=candleFrame):
    candidates = []
    errors = {}
    needed = [asset for asset in state['configuration']['assets'] if state['lastBoundaries'].get(asset) != boundary]
    ledger = ledgerFor(state)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        futures = {executor.submit(getFrame, asset, boundary): asset for asset in needed}
        for future in concurrent.futures.as_completed(futures):
            asset = futures[future]
            try:
                frame = future.result()
                previousBoundary = state['lastBoundaries'].get(asset)
                position = ledger['positions'].get(asset)
                if position and position['pendingExit'] is None:
                    for candle in frame.itertuples(index=False):
                        if candle.time <= max(position['entryBoundary'], previousBoundary or 0):
                            continue
                        elapsed = (int(candle.time) - position['entryBoundary']) // rules.barMs
                        reason = rules.exitReason(float(candle.close), position['referencePrice'], elapsed, parameters)
                        if reason:
                            position['pendingExit'] = dict(reason=reason, signalTime=int(candle.time), signalClose=float(candle.close))
                            break
                score = rules.signalScores(rules.features(frame), parameters).iloc[-1]
                if previousBoundary is not None and math.isfinite(score):
                    candidates.append((float(score), asset, boundary, float(frame.close.iloc[-1])))
                state['lastBoundaries'][asset] = boundary
            except Exception as error:
                errors[asset] = str(error)
    return candidates, errors


def exitPositions(state, getBook, serverTime):
    ledger = ledgerFor(state)
    exited = set()
    for asset, position in list(ledger['positions'].items()):
        expiry = position['entryBoundary'] + state['configuration']['parameters']['holdBars'] * rules.barMs
        if not position['pendingExit'] and serverTime >= expiry:
            position['pendingExit'] = dict(reason='timeout', signalTime=expiry, signalClose=None)
        pending = position['pendingExit']
        if not pending:
            continue
        try:
            book, observedAt = getBook(asset)
            if live.nowMs() - observedAt > 5000:
                raise ValueError('Stale exit book')
            fill = live.sellFill(book, position['quantity'])
            pnl = fill['proceeds'] - position['cashSpent']
            ledger['cash'] += fill['proceeds']
            ledger['feesPaid'] += fill['fee']
            ledger['realizedPnl'] += pnl
            ledger['closedTrades'] += 1
            ledger['winningTrades'] += int(pnl > 0)
            del ledger['positions'][asset]
            state['cooldown'][asset] = serverTime // rules.barMs * rules.barMs + rules.cooldownBars * rules.barMs
            exited.add(asset)
            live.event(state, 'SELL', observedAt, strategy=rules.accountName, asset=asset, entryTime=position['entryAt'],
                       signalTime=live.utc(pending['signalTime']), reason=pending['reason'], pnl=pnl, cash=ledger['cash'],
                       entryFee=position['fee'], entryFillPrice=position['fillPrice'], bookUpdateId=book['lastUpdateId'], **fill)
        except Exception as error:
            live.event(state, 'EXIT_RETRY', live.nowMs(), strategy=rules.accountName, asset=asset, reason=str(error))
    return exited


def openPositions(state, candidates, getBook, exited):
    ledger = ledgerFor(state)
    for score, asset, timestamp, signalClose in sorted(candidates, key=lambda item: (-item[0], item[1])):
        information = dict(strategy=rules.accountName, asset=asset, signalTime=live.utc(timestamp), signalClose=signalClose, score=score)
        if live.nowMs() - timestamp > rules.maxSignalAgeMs:
            continue
        if asset in exited or asset in ledger['positions'] or timestamp < state['cooldown'].get(asset, 0):
            continue
        if len(ledger['positions']) >= rules.maxPositions or ledger['cash'] < rules.positionBudget:
            break
        try:
            book, observedAt = getBook(asset)
            if observedAt - timestamp > rules.maxSignalAgeMs or live.nowMs() - observedAt > 5000:
                raise ValueError('Stale entry book')
            bestBid = live.levels(book, 'bids')[0][0]
            bestAsk = live.levels(book, 'asks')[0][0]
            if bestAsk < bestBid or bestAsk / bestBid - 1 > rules.maxSpread:
                raise ValueError('Spread exceeds entry limit')
            fill = buyFill(book)
            if fill['referencePrice'] > signalClose * (1 + rules.entryCap):
                raise ValueError('Entry price cap exceeded')
            if fill['referencePrice'] < signalClose * (1 - state['configuration']['parameters']['stop']):
                raise ValueError('Signal invalidated by falling price')
            ledger['cash'] -= fill['cashSpent']
            ledger['feesPaid'] += fill['fee']
            ledger['positions'][asset] = dict(**fill, entryAt=live.utc(observedAt), entryBoundary=timestamp, pendingExit=None)
            live.event(state, 'BUY', observedAt, **information, cash=ledger['cash'], bookUpdateId=book['lastUpdateId'], **fill)
        except Exception as error:
            live.event(state, 'SKIP', live.nowMs(), **information, reason=str(error))


def snapshot(state, timestamp, quotes, errors, marketError=None):
    ledger = ledgerFor(state)
    positions = {}
    value = 0.
    complete = marketError is None
    parameters = state['configuration']['parameters']
    for asset, position in ledger['positions'].items():
        quote = quotes.get(asset)
        proceeds = None
        if quote is not None and quote['bidQuantity'] >= position['quantity']:
            proceeds = position['quantity'] * quote['bid'] * (1 - rules.fee) * (1 - rules.slippage)
            value += proceeds
        else:
            complete = False
        positions[asset] = dict(quantity=position['quantity'], entryPrice=position['fillPrice'], entryTime=position['entryAt'],
                                entryCost=position['cashSpent'], estimatedProceeds=proceeds,
                                unrealizedPnl=None if proceeds is None else proceeds - position['cashSpent'],
                                targetClose=position['referencePrice'] * (1 + parameters['target']),
                                stopClose=position['referencePrice'] * (1 - parameters['stop']), pendingExit=position['pendingExit'])
    equity = ledger['cash'] + value if complete else None
    if equity is not None:
        ledger['peakEquity'] = max(ledger['peakEquity'], equity)
        ledger['maxDrawdownPct'] = max(ledger['maxDrawdownPct'], (1 - equity / ledger['peakEquity']) * 100)
    balance = dict(cash=ledger['cash'], equity=equity, netPnl=None if equity is None else equity - rules.capital,
                   realizedPnl=ledger['realizedPnl'], feesPaid=ledger['feesPaid'], closedTrades=ledger['closedTrades'],
                   winningTrades=ledger['winningTrades'], maxDrawdownPct=ledger['maxDrawdownPct'], positions=positions)
    return dict(timestamp=live.utc(timestamp), mode='paper', policyStatus=state['configuration']['policyStatus'],
                selected=parameters, activeAssets=sum(value == timestamp // rules.barMs * rules.barMs for value in state['lastBoundaries'].values()),
                marketError=marketError, candleErrors=errors, quotes=quotes, balances={rules.accountName: balance})


def tick(state):
    try:
        serverTime = int(live.request('/api/v3/time')['serverTime'])
        if abs(serverTime - live.nowMs()) > 30000:
            raise ValueError('Exchange and local time differ')
    except Exception as error:
        return snapshot(state, live.nowMs(), {}, {}, str(error))
    if state['startedAt'] is None:
        state['startedAt'] = live.utc(serverTime)
        live.event(state, 'START', serverTime, note='Independent paper research; historical candles only warm indicators')
    boundary = serverTime // rules.barMs * rules.barMs
    candidates, errors = processCandles(state, boundary, state['configuration']['parameters'])
    books = {}
    def getBook(asset):
        if asset not in books or live.nowMs() - books[asset][1] > 5000:
            books[asset] = live.quoteBook(asset)
        return books[asset]
    exited = exitPositions(state, getBook, serverTime)
    openPositions(state, candidates, getBook, exited)
    try:
        quotes = live.bookTickers()
        quotes = {asset: quote for asset, quote in quotes.items() if asset in state['configuration']['assets']}
        marketError = None if len(quotes) == len(state['configuration']['assets']) else 'Missing current book tickers'
    except Exception as error:
        quotes = {}
        marketError = str(error)
    return snapshot(state, live.nowMs(), quotes, errors, marketError)


def storeSnapshot(directory, value):
    path = directory / balanceFolder / (value['timestamp'][:10] + '.jsonl')
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as output:
        output.write(json.dumps(value, separators=(',', ':'), allow_nan=False) + '\n')


def persistGit(directory):
    def git(*arguments):
        return subprocess.run(['git', '-C', str(directory), *arguments], check=True, capture_output=True, text=True)
    git('add', stateFile, policyFile, balanceFolder)
    changes = subprocess.run(['git', '-C', str(directory), 'diff', '--cached', '--quiet'], capture_output=True)
    if changes.returncode == 1:
        git('commit', '-m', 'Record intraday pulse paper balances')
    elif changes.returncode != 0:
        raise RuntimeError(changes.stderr.decode())
    for attempt in range(3):
        try:
            git('push', 'origin', 'HEAD:' + branch)
            return
        except subprocess.CalledProcessError as error:
            print(f'Git push attempt {attempt + 1} failed: {error.stderr}', flush=True)
            if attempt == 2:
                raise
            time.sleep(10)


def run(directory, minutes, interval, gitEnabled):
    policy = readPolicy(directory / policyFile)
    path = directory / stateFile
    if path.exists():
        state = json.loads(path.read_text())
        if state['schemaVersion'] != 1 or state['configuration'] != configuration(policy) or state['mode'] != 'paper':
            raise ValueError('Persisted account configuration differs; refusing reset')
    else:
        state = newState(policy)
    deadline = time.monotonic() + minutes * 60
    lastPublish = None
    while True:
        iteration = time.monotonic()
        oldEvents = len(state['events'])
        value = tick(state)
        state['lastSnapshot'] = value
        live.atomicWrite(path, state)
        storeSnapshot(directory, value)
        print(json.dumps({key: item for key, item in value.items() if key != 'quotes'}, allow_nan=False), flush=True)
        if gitEnabled and (lastPublish is None or iteration - lastPublish >= 300 or oldEvents != len(state['events'])):
            persistGit(directory)
            lastPublish = iteration
        if minutes == 0 or time.monotonic() >= deadline:
            break
        time.sleep(max(0, min(interval - (time.monotonic() - iteration), deadline - time.monotonic())))
    if gitEnabled:
        persistGit(directory)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', required=True, type=pathlib.Path)
    parser.add_argument('--minutes', type=int, default=0)
    parser.add_argument('--interval', type=int, default=60)
    parser.add_argument('--persistGit', action='store_true')
    options = parser.parse_args()
    if options.minutes < 0 or options.interval < 10:
        parser.error('Invalid duration or interval')
    run(options.directory, options.minutes, options.interval, options.persistGit)


if __name__ == '__main__':
    main()
