import datetime
import json
import subprocess
from types import SimpleNamespace

import pulseMonitor
import pulseRules as originalRules
import pulseSelectiveRules as selectiveRules

baselineBranch = 'live-intraday-pulse-data'
candidateBranch = 'live-selective-pulse-data'
baselineAccount = originalRules.accountName
candidateAccount = selectiveRules.accountName
maxSnapshotSkewSeconds = 600
maxSnapshotAgeSeconds = 1200


def validateParameters(parameters):
    if parameters not in selectiveRules.parameterGrid():
        raise ValueError('Unknown selective paper policy parameters')


def adaptedRules():
    attributes = {name: getattr(originalRules, name) for name in (
        'assets', 'capital', 'positionBudget', 'maxPositions', 'fee', 'slippage',
        'maxSpread', 'entryCap', 'cooldownBars', 'barMs', 'maxSignalAgeMs', 'warmupBars', 'columns', 'exitReason')}
    attributes.update(accountName=candidateAccount, features=selectiveRules.features,
                      signalScores=selectiveRules.signalScores, validateParameters=validateParameters)
    return SimpleNamespace(**attributes)


def timestamp(value):
    return datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))


def summarize(state, accountName):
    snapshot = state['lastSnapshot']
    balance = snapshot['balances'][accountName]
    mark = float(balance['cash'])
    for asset, position in balance['positions'].items():
        quote = snapshot.get('quotes', {}).get(asset)
        if not quote or not quote.get('bid') or not quote.get('observedAt'):
            mark = None
            break
        if abs((timestamp(quote['observedAt']) - timestamp(snapshot['timestamp'])).total_seconds()) > 60:
            mark = None
            break
        mark += position['quantity'] * quote['bid'] * (1 - originalRules.fee) * (1 - originalRules.slippage)
    if snapshot.get('marketError'):
        mark = None
    return dict(account=accountName, timestamp=snapshot['timestamp'], startedAt=state['startedAt'],
                equity=balance['equity'], indicativeEquity=mark, realizedPnl=balance['realizedPnl'],
                fees=balance['feesPaid'], trades=balance['closedTrades'], wins=balance['winningTrades'],
                cash=balance['cash'], positions=len(balance['positions']), maxDrawdownPct=balance['maxDrawdownPct'],
                marketError=snapshot.get('marketError'), candleErrors=snapshot.get('candleErrors', {}))


def compare(baseline, candidate, previous, now):
    anchors = previous.get('anchors', {})
    result = dict(mode='paper', baseline=baseline, candidate=candidate, anchors=anchors, commonPeriod=None,
                  note='Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.')
    if baseline is None:
        result['error'] = 'Baseline snapshot unavailable'
        return result
    gap = abs((timestamp(baseline['timestamp']) - timestamp(candidate['timestamp'])).total_seconds())
    ages = [(now - timestamp(account['timestamp'])).total_seconds() for account in (baseline, candidate)]
    if gap > maxSnapshotSkewSeconds or any(age < -30 or age > maxSnapshotAgeSeconds for age in ages):
        result['error'] = 'Snapshots stale or too far apart'
        return result
    if timestamp(baseline['timestamp']) < timestamp(candidate['startedAt']):
        result['error'] = 'Waiting for first baseline snapshot after candidate start'
        return result
    if baseline.get('marketError') or candidate.get('marketError') or baseline.get('candleErrors') or candidate.get('candleErrors'):
        result['error'] = 'Market or candle data incomplete'
        return result
    if not anchors:
        anchors.update(baseline=baseline, candidate=candidate)
    common = {}
    for key, account in [('baseline', baseline), ('candidate', candidate)]:
        anchor = anchors[key]
        change = dict(realizedPnl=account['realizedPnl'] - anchor['realizedPnl'],
                      fees=account['fees'] - anchor['fees'], trades=account['trades'] - anchor['trades'],
                      wins=account['wins'] - anchor['wins'])
        for field in ('equity', 'indicativeEquity'):
            begin = anchor[field]
            current = account[field]
            change[field+'Change'] = current-begin if begin is not None and current is not None else None
            change[field+'ReturnPct'] = (current/begin-1)*100 if begin and current is not None else None
        common[key] = change
    result.update(commonPeriod=common, snapshotGapSeconds=gap)
    return result


def display(value):
    return 'n/a' if value is None else f'{value:+.2f}'


def writeComparison(directory, result):
    pulseMonitor.live.atomicWrite(directory / 'comparison.json', result)
    baseline = result.get('baseline')
    candidate = result['candidate']
    common = result.get('commonPeriod')
    lines = ['# Paper trading comparison', '', 'All balances are virtual USDT. No real orders.',
             '', '| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |',
             '|---|---:|---:|']
    for label, key in [('Snapshot UTC','timestamp'), ('Equity (executable estimate)','equity'),
                       ('Indicative equity (best bid, not executable)','indicativeEquity'), ('Realized PnL since start','realizedPnl'),
                       ('Fees since start','fees'), ('Closed trades','trades'), ('Wins','wins'),
                       ('Free balance','cash'), ('Open positions','positions'), ('Max drawdown %','maxDrawdownPct')]:
        values = [account.get(key) if account else None for account in (baseline, candidate)]
        formatted = [value if isinstance(value,str) else 'n/a' if value is None else f'{value:.2f}' for value in values]
        lines.append(f'| {label} | {formatted[0]} | {formatted[1]} |')
    lines.extend(['', '## Matched-period comparison', ''])
    if common:
        lines.extend([f"Reference timestamps: {result['anchors']['baseline']['timestamp']} / {result['anchors']['candidate']['timestamp']}.",
                      '', '| Change | Original | Selective |', '|---|---:|---:|'])
        for label,key in [('Realized PnL','realizedPnl'), ('Fees','fees'), ('Closed trades','trades'),
                          ('Executable equity change','equityChange'), ('Indicative equity change','indicativeEquityChange'),
                          ('Indicative equity return %','indicativeEquityReturnPct')]:
            lines.append(f"| {label} | {display(common['baseline'][key])} | {display(common['candidate'][key])} |")
    else:
        lines.append(result.get('error', 'Comparison unavailable'))
    lines.extend(['', result['note'], ''])
    (directory / 'comparison.md').write_text('\n'.join(lines), encoding='utf-8')


def publishComparison(directory):
    previousPath = directory / 'comparison.json'
    previous = json.loads(previousPath.read_text()) if previousPath.exists() else {}
    current = json.loads((directory / 'pulseState.json').read_text())
    candidate = summarize(current, candidateAccount)
    baseline = None
    try:
        subprocess.run(['git','-C',str(directory),'fetch','--depth=1','origin','refs/heads/'+baselineBranch],
                       timeout=30, check=True, capture_output=True, text=True)
        source = subprocess.run(['git','-C',str(directory),'show','FETCH_HEAD:pulseState.json'],
                                timeout=10, check=True, capture_output=True, text=True)
        baseline = summarize(json.loads(source.stdout),baselineAccount)
    except Exception as error:
        print(f'Baseline comparison unavailable: {error}', flush=True)
    result = compare(baseline,candidate,previous,datetime.datetime.now(datetime.timezone.utc))
    writeComparison(directory,result)
    subprocess.run(['git','-C',str(directory),'add','comparison.json','comparison.md'],check=True)


def main():
    pulseMonitor.rules = adaptedRules()
    pulseMonitor.branch = candidateBranch
    originalPersist = pulseMonitor.persistGit
    def persist(directory):
        try:
            publishComparison(directory)
        except Exception as error:
            print(f'Comparison publishing failed: {error}', flush=True)
        originalPersist(directory)
    pulseMonitor.persistGit = persist
    pulseMonitor.main()


if __name__ == '__main__':
    main()
