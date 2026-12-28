import argparse
import concurrent.futures
import datetime
import json
import math
import os
import pathlib
import subprocess
import time
import urllib.parse
import urllib.request

assets = 'AAVE ADA APT ARB ATOM AVAX BCH BNB BTC DOGE DOT ETC ETH FIL HBAR INJ LINK LTC NEAR OP PEPE SOL SUI TRX UNI WIF XRP'.split()
endpoints = ('https://data-api.binance.vision', 'https://api.binance.com')
rules = {'Dip Rebound 14': {'target': .04, 'holdBars': 48}, 'Tail Bounce 12': {'target': .02, 'holdBars': 96}}
capital = 1000.
size = 300.
fee = .002
slippage = .0005
barMs = 900000
maxSignalAgeMs = 120000


def nowMs():
    return time.time_ns() // 1000000


def utc(timestamp):
    return datetime.datetime.fromtimestamp(timestamp / 1000, datetime.timezone.utc).isoformat()


def request(path, **parameters):
    query = urllib.parse.urlencode(parameters)
    errors = []
    for endpoint in endpoints:
        try:
            url = endpoint + path + ('?' + query if query else '')
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'CryptoMonitorPaper/1.0'}), timeout=12) as response:
                result = json.load(response)
            if isinstance(result, dict) and 'code' in result and result['code'] < 0:
                raise ValueError(result)
            return result
        except Exception as error:
            errors.append(str(error))
    raise RuntimeError('; '.join(errors))


def atomicWrite(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    with temporary.open('w', encoding='utf-8') as output:
        json.dump(value, output, ensure_ascii=False, indent=2, allow_nan=False)
        output.write('\n')
        output.flush()
        os.fsync(output.fileno())
    temporary.replace(path)


def account():
    return {'cash': capital, 'positions': {}, 'realizedPnl': 0., 'feesPaid': 0., 'closedTrades': 0, 'winningTrades': 0,
            'peakEquity': capital, 'maxDrawdownPct': 0.}


def newState():
    return {'schemaVersion': 1, 'mode': 'paper', 'market': 'Binance Spot USDT', 'startedAt': None,
            'configuration': {'initialCapitalPerStrategy': capital, 'positionBudget': size, 'maxPositions': 3,
                              'feePerSide': fee, 'extraSlippagePerSide': slippage, 'maxSignalAgeSeconds': maxSignalAgeMs / 1000,
                              'rules': rules, 'tailVariant': 'base', 'assets': assets},
            'accounts': {name: account() for name in rules}, 'indicators': {}, 'events': [], 'lastSnapshot': None}


def event(state, kind, timestamp, **information):
    state['events'].append({'eventId': len(state['events']) + 1, 'type': kind, 'timestamp': utc(timestamp), **information})


def emptyIndicator():
    return {'lastClose': None, 'recentCloses': [], 'recentVolumes': [], 'cycleHigh': None, 'cycleLow': None,
            'cycleFalling': False, 'cycleEnds': [], 'previousDepth': None, 'previousTail': False}


def candleRows(asset, boundary, indicator):
    parameters = {'symbol': asset + 'USDT', 'interval': '15m', 'limit': 1000, 'endTime': boundary - 1}
    if indicator is not None:
        parameters['startTime'] = indicator['lastClose']
        if (boundary - indicator['lastClose']) // barMs > 1000:
            raise ValueError('Gap exceeds 1000 candles; review required')
    rows = request('/api/v3/klines', **parameters)
    if not isinstance(rows, list) or not rows:
        raise ValueError('No closed candles')
    candles = []
    for row in rows:
        openingTime, closingTime = int(row[0]), int(row[6]) + 1
        opening, high, low, close, volume = map(float, [row[1], row[2], row[3], row[4], row[7]])
        if closingTime > boundary:
            continue
        if closingTime != openingTime + barMs or openingTime % barMs or not all(math.isfinite(value) for value in (opening, high, low, close, volume)):
            raise ValueError('Invalid candle')
        if min(opening, high, low, close) <= 0 or volume < 0 or high < max(opening, close) or low > min(opening, close):
            raise ValueError('Invalid OHLC or volume')
        candles.append((closingTime, opening, high, low, close, volume))
    expected = indicator['lastClose'] + barMs if indicator is not None else (candles[0][0] if candles else None)
    if not candles or candles[-1][0] != boundary or (indicator is None and len(candles) < 193):
        raise ValueError('Incomplete candle history')
    if any(candle[0] != expected + index * barMs for index, candle in enumerate(candles)):
        raise ValueError('Missing or duplicated candles')
    return candles


def updateIndicator(indicator, candle):
    timestamp, opening, high, low, close, volume = candle
    closes = indicator['recentCloses']
    volumes = indicator['recentVolumes']
    indicator['cycleEnds'] = [cycle for cycle in indicator['cycleEnds'] if cycle >= timestamp - 192 * barMs]
    depth = None
    tailDepth = None
    tailMask = False
    signals = {}
    if len(closes) >= 48:
        peak = max(closes[-48:])
        depth = 1 - close / peak
        tailDepth = 1 - low / peak
        if len(volumes) >= 96:
            tailMask = (tailDepth >= .12 and (close - low) / max(high - low, 1e-14) >= .65
                        and close > low * 1.01 and volume > sum(volumes[-96:]) / 96 * 3)
    liquid = len(volumes) >= 95 and sum(volumes[-95:]) + volume >= 2e6 and volume > 0
    if liquid and depth is not None and indicator['previousDepth'] is not None:
        if depth >= .14 and indicator['previousDepth'] < .14 and len(indicator['cycleEnds']) >= 3:
            signals['Dip Rebound 14'] = depth
    if liquid and tailMask and not indicator['previousTail']:
        signals['Tail Bounce 12'] = tailDepth
    cycleHigh = indicator['cycleHigh'] if indicator['cycleHigh'] is not None else close
    cycleLow = indicator['cycleLow'] if indicator['cycleLow'] is not None else close
    falling = indicator['cycleFalling']
    turn = falling and close >= cycleLow * 1.02
    drop = not falling and close <= cycleHigh * .98
    if turn:
        indicator['cycleEnds'].append(timestamp)
    indicator['cycleHigh'] = close if turn else max(cycleHigh, close)
    indicator['cycleLow'] = close if drop else min(cycleLow, close)
    indicator['cycleFalling'] = (falling or drop) and not turn
    indicator['recentCloses'] = (closes + [close])[-48:]
    indicator['recentVolumes'] = (volumes + [volume])[-96:]
    indicator['lastClose'] = timestamp
    indicator['previousDepth'] = depth
    indicator['previousTail'] = tailMask
    return signals


def quoteBook(asset):
    book = request('/api/v3/depth', symbol=asset + 'USDT', limit=20)
    timestamp = nowMs()
    return book, timestamp


def levels(book, side):
    result = []
    for priceText, quantityText in book[side]:
        price, quantity = float(priceText), float(quantityText)
        if not math.isfinite(price) or not math.isfinite(quantity) or price <= 0 or quantity <= 0:
            raise ValueError('Invalid order book level')
        result.append((price, quantity))
    return result


def buyFill(book):
    remaining = size / ((1 + fee) * (1 + slippage))
    quantity = 0.
    rawCost = 0.
    for price, available in levels(book, 'asks'):
        cost = min(remaining, price * available)
        rawCost += cost
        quantity += cost / price
        remaining -= cost
        if remaining <= 1e-8:
            break
    if remaining > 1e-8 or quantity <= 0:
        raise ValueError('Insufficient ask liquidity for full fill')
    effectiveCost = rawCost * (1 + slippage)
    return {'quantity': quantity, 'referencePrice': rawCost / quantity, 'fillPrice': effectiveCost / quantity,
            'fee': effectiveCost * fee, 'slippageCost': effectiveCost - rawCost, 'cashSpent': size}


def sellFill(book, quantity):
    remaining = quantity
    rawProceeds = 0.
    for price, available in levels(book, 'bids'):
        filled = min(remaining, available)
        remaining -= filled
        rawProceeds += filled * price
        if remaining <= quantity * 1e-12:
            break
    if remaining > quantity * 1e-12 or rawProceeds <= 0:
        raise ValueError('Insufficient bid liquidity for full fill')
    effectiveProceeds = rawProceeds * (1 - slippage)
    return {'quantity': quantity, 'referencePrice': rawProceeds / quantity, 'fillPrice': effectiveProceeds / quantity,
            'fee': effectiveProceeds * fee, 'slippageCost': rawProceeds - effectiveProceeds,
            'proceeds': effectiveProceeds * (1 - fee)}


def markExit(state, asset, candle):
    timestamp, opening, high, low, close, volume = candle
    for name, rule in rules.items():
        position = state['accounts'][name]['positions'].get(asset)
        if not position or position['pendingExit'] or timestamp <= position['entryBoundary']:
            continue
        reason = None
        if close >= position['referencePrice'] * (1 + rule['target']):
            reason = 'target'
        elif timestamp >= position['entryBoundary'] + rule['holdBars'] * barMs:
            reason = 'timeout'
        if reason:
            position['pendingExit'] = {'reason': reason, 'signalTime': timestamp, 'signalClose': close}


def exitPositions(state, getBook):
    for name, ledger in state['accounts'].items():
        for asset, position in list(ledger['positions'].items()):
            pending = position['pendingExit']
            if not pending:
                continue
            try:
                book, timestamp = getBook(asset)
                fill = sellFill(book, position['quantity'])
                profit = fill['proceeds'] - position['cashSpent']
                ledger['cash'] += fill['proceeds']
                ledger['realizedPnl'] += profit
                ledger['feesPaid'] += fill['fee']
                ledger['closedTrades'] += 1
                ledger['winningTrades'] += profit > 0
                del ledger['positions'][asset]
                event(state, 'SELL', timestamp, strategy=name, asset=asset, entryTime=position['entryAt'],
                      signalTime=utc(pending['signalTime']), reason=pending['reason'], signalClose=pending['signalClose'],
                      entryFee=position['fee'], entryFillPrice=position['fillPrice'], pnl=profit, cash=ledger['cash'],
                      bookUpdateId=book['lastUpdateId'], delayedBySeconds=max(0, (timestamp - pending['signalTime']) / 1000), **fill)
            except Exception as error:
                event(state, 'EXIT_RETRY', nowMs(), strategy=name, asset=asset, reason=str(error))


def openPositions(state, candidates, getBook):
    for name, signals in candidates.items():
        ledger = state['accounts'][name]
        for depth, asset, timestamp, signalClose in sorted(signals, key=lambda signal: (-signal[0], signal[1])):
            information = {'strategy': name, 'asset': asset, 'signalTime': utc(timestamp), 'signalClose': signalClose, 'depthPct': depth * 100}
            reason = None
            if nowMs() - timestamp > maxSignalAgeMs:
                reason = 'stale signal; no historical fill'
            elif asset in ledger['positions']:
                reason = 'already open'
            elif len(ledger['positions']) >= 3:
                reason = 'position limit'
            elif ledger['cash'] < size:
                reason = 'insufficient cash'
            if reason:
                event(state, 'SKIP', nowMs(), reason=reason, **information)
                continue
            try:
                book, observedAt = getBook(asset)
                if observedAt - timestamp > maxSignalAgeMs:
                    raise ValueError('Order book arrived after signal deadline')
                fill = buyFill(book)
                ledger['cash'] -= size
                ledger['feesPaid'] += fill['fee']
                ledger['positions'][asset] = {**fill, 'entryAt': utc(observedAt), 'entryBoundary': timestamp,
                                               'signalClose': signalClose, 'pendingExit': None}
                event(state, 'BUY', observedAt, **information, cash=ledger['cash'], bookUpdateId=book['lastUpdateId'],
                      delayedBySeconds=max(0, (observedAt - timestamp) / 1000), **fill)
            except Exception as error:
                event(state, 'SKIP', nowMs(), reason=str(error), **information)


def processCandles(state, boundary):
    candidates = {name: [] for name in rules}
    unavailable = {}
    needed = [asset for asset in assets if state['indicators'].get(asset, {}).get('lastClose') != boundary]
    with concurrent.futures.ThreadPoolExecutor(max_workers=9) as executor:
        futures = {executor.submit(candleRows, asset, boundary, state['indicators'].get(asset)): asset for asset in needed}
        for future in concurrent.futures.as_completed(futures):
            asset = futures[future]
            try:
                candles = future.result()
                initializing = asset not in state['indicators']
                indicator = state['indicators'].get(asset, emptyIndicator())
                for candle in candles:
                    signals = updateIndicator(indicator, candle)
                    if initializing:
                        continue
                    markExit(state, asset, candle)
                    for name, depth in signals.items():
                        timestamp, opening, high, low, close, volume = candle
                        candidates[name].append((depth, asset, timestamp, close))
                state['indicators'][asset] = indicator
            except Exception as error:
                unavailable[asset] = str(error)
    return candidates, unavailable


def makeSnapshot(state, timestamp, quotes, candleErrors, marketError=None):
    balances = {}
    for name, ledger in state['accounts'].items():
        positions = {}
        value = 0.
        complete = marketError is None
        for asset, position in ledger['positions'].items():
            quote = quotes.get(asset)
            mark = None
            if quote is not None:
                mark = position['quantity'] * quote['bid'] * (1 - slippage) * (1 - fee)
                if position['quantity'] > quote['bidQuantity']:
                    mark = None
            if mark is None:
                complete = False
            else:
                value += mark
            positions[asset] = {'quantity': position['quantity'], 'entryPrice': position['fillPrice'],
                                'entryTime': position['entryAt'], 'entryCost': position['cashSpent'],
                                'estimatedProceeds': mark, 'unrealizedPnl': None if mark is None else mark - position['cashSpent'],
                                'targetClose': position['referencePrice'] * (1 + rules[name]['target']),
                                'pendingExit': position['pendingExit']}
        equity = ledger['cash'] + value if complete else None
        if equity is not None:
            ledger['peakEquity'] = max(ledger['peakEquity'], equity)
            ledger['maxDrawdownPct'] = max(ledger['maxDrawdownPct'], (1 - equity / ledger['peakEquity']) * 100)
        balances[name] = {'cash': ledger['cash'], 'equity': equity, 'netPnl': None if equity is None else equity - capital,
                          'realizedPnl': ledger['realizedPnl'], 'estimatedUnrealizedPnl': None if equity is None else equity - capital - ledger['realizedPnl'],
                          'feesPaid': ledger['feesPaid'], 'closedTrades': ledger['closedTrades'], 'winningTrades': ledger['winningTrades'],
                          'maxDrawdownPct': ledger['maxDrawdownPct'], 'positions': positions}
    return {'timestamp': utc(timestamp), 'mode': 'paper', 'marketError': marketError, 'candleErrors': candleErrors,
            'activeAssets': sum(indicator['lastClose'] == timestamp // barMs * barMs for indicator in state['indicators'].values()),
            'quotes': quotes, 'balances': balances}


def bookTickers():
    try:
        records = request('/api/v3/ticker/bookTicker', symbols=json.dumps([asset + 'USDT' for asset in assets], separators=(',', ':')))
    except RuntimeError:
        records = request('/api/v3/ticker/bookTicker')
    timestamp = nowMs()
    quotes = {}
    for record in records:
        if not record['symbol'].endswith('USDT') or record['symbol'][:-4] not in assets:
            continue
        asset = record['symbol'][:-4]
        bid, ask, bidQuantity, askQuantity = map(float, [record['bidPrice'], record['askPrice'], record['bidQty'], record['askQty']])
        if all(math.isfinite(value) and value > 0 for value in (bid, ask, bidQuantity, askQuantity)) and bid <= ask:
            quotes[asset] = {'bid': bid, 'ask': ask, 'bidQuantity': bidQuantity, 'askQuantity': askQuantity, 'observedAt': utc(timestamp)}
    return quotes


def tick(state):
    try:
        serverTime = int(request('/api/v3/time')['serverTime'])
        if abs(serverTime - nowMs()) > 30000:
            raise ValueError('Exchange and local time differ by more than 30 seconds')
    except Exception as error:
        return makeSnapshot(state, nowMs(), {}, {}, str(error))
    boundary = serverTime // barMs * barMs
    if state['startedAt'] is None:
        state['startedAt'] = utc(serverTime)
        event(state, 'START', serverTime, note='Historical candles are indicator warmup only; no retrospective trades')
    candidates, candleErrors = processCandles(state, boundary)
    books = {}
    def getBook(asset):
        if asset not in books or nowMs() - books[asset][1] > 5000:
            books[asset] = quoteBook(asset)
        return books[asset]
    for name, ledger in state['accounts'].items():
        for position in ledger['positions'].values():
            expiry = position['entryBoundary'] + rules[name]['holdBars'] * barMs
            if not position['pendingExit'] and serverTime >= expiry:
                position['pendingExit'] = {'reason': 'timeout', 'signalTime': expiry, 'signalClose': None}
    exitPositions(state, getBook)
    openPositions(state, candidates, getBook)
    try:
        quotes = bookTickers()
        marketError = None
    except Exception as error:
        quotes = {}
        marketError = str(error)
    return makeSnapshot(state, nowMs(), quotes, candleErrors, marketError)


def storeSnapshot(directory, snapshot):
    date = snapshot['timestamp'][:10]
    path = directory / 'liveStrategyBalances' / (date + '.jsonl')
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(snapshot, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    if path.exists():
        with path.open('rb') as previous:
            previous.seek(max(0, path.stat().st_size - 100000))
            lastLine = previous.read().splitlines()[-1:]
        if lastLine and lastLine[0].decode('utf-8') == line:
            return
    with path.open('a', encoding='utf-8') as output:
        output.write(line + '\n')
        output.flush()
        os.fsync(output.fileno())


def persistGit(directory):
    def git(*arguments):
        return subprocess.run(['git', '-C', str(directory), *arguments], check=True, capture_output=True, text=True)
    git('add', 'liveStrategyState.json', 'liveStrategyBalances')
    changed = subprocess.run(['git', '-C', str(directory), 'diff', '--cached', '--quiet'], capture_output=True)
    if changed.returncode == 1:
        git('commit', '-m', 'Record live strategy paper balances')
    elif changed.returncode != 0:
        raise RuntimeError(changed.stderr.decode())
    for attempt in range(3):
        try:
            git('push', 'origin', 'HEAD:live-rebound-strategy-data')
            return
        except subprocess.CalledProcessError as error:
            print(f'Git push attempt {attempt + 1} failed: {error.stderr}', flush=True)
            if attempt == 2:
                raise
            time.sleep(10)


def run(directory, minutes, interval, gitEnabled):
    statePath = directory / 'liveStrategyState.json'
    if statePath.exists():
        state = json.loads(statePath.read_text())
        if state['schemaVersion'] != 1 or state['configuration'] != newState()['configuration']:
            raise ValueError('Persisted state rules differ from current configuration')
        if state['lastSnapshot'] is not None:
            storeSnapshot(directory, state['lastSnapshot'])
    else:
        state = newState()
    deadline = time.monotonic() + minutes * 60
    lastPublish = None
    while True:
        iterationStart = time.monotonic()
        oldEvents = len(state['events'])
        snapshot = tick(state)
        state['lastSnapshot'] = snapshot
        atomicWrite(statePath, state)
        storeSnapshot(directory, snapshot)
        print(json.dumps({key: value for key, value in snapshot.items() if key != 'quotes'}, ensure_ascii=False), flush=True)
        if gitEnabled and (lastPublish is None or iterationStart - lastPublish >= 300 or len(state['events']) != oldEvents or iterationStart >= deadline):
            persistGit(directory)
            lastPublish = iterationStart
        if minutes == 0 or time.monotonic() >= deadline:
            break
        time.sleep(max(0., min(interval - (time.monotonic() - iterationStart), deadline - time.monotonic())))
    if gitEnabled:
        persistGit(directory)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', type=pathlib.Path, required=True)
    parser.add_argument('--minutes', type=int, default=0)
    parser.add_argument('--interval', type=int, default=60)
    parser.add_argument('--persistGit', action='store_true')
    options = parser.parse_args()
    if options.minutes < 0 or options.interval < 10:
        parser.error('Invalid duration or interval')
    run(options.directory, options.minutes, options.interval, options.persistGit)


if __name__ == '__main__':
    main()
