import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import monitor as live
import pulseMonitor as pulse
import pulseResearch as research
import pulseRules as rules


def policy():
    return dict(schemaVersion=1, mode='paper', status='unqualifiedResearchBaseline', account=rules.accountName,
                assets=['BTC', 'ETH', 'SOL', 'XRP', 'BNB'], parameters=rules.parameterGrid()[0],
                selectedAt='2026-12-29T00:00:00+00:00', startingCapital=rules.capital, positionBudget=rules.positionBudget,
                maxPositions=rules.maxPositions, feesPerSide=rules.fee, slippagePerSide=rules.slippage)


class PulseTests(unittest.TestCase):
    def testRoundTrip(self):
        state = pulse.newState(policy())
        boundary = 100 * rules.barMs
        book = {'asks': [['100', '100']], 'bids': [['99.99', '100']], 'lastUpdateId': 1}
        def quote(asset):
            return book, boundary + 500
        with patch.object(live, 'nowMs', return_value=boundary + 500):
            pulse.openPositions(state, [(5., asset, boundary, 100.) for asset in policy()['assets']], quote, set())
        ledger = pulse.ledgerFor(state)
        self.assertEqual(len(ledger['positions']), 4)
        self.assertEqual(ledger['cash'], 200.)
        position = ledger['positions']['BTC']
        self.assertAlmostEqual(position['quantity'] * position['fillPrice'] + position['fee'], rules.positionBudget)
        position['pendingExit'] = dict(reason='target', signalTime=boundary + rules.barMs, signalClose=102.)
        book['bids'] = [['102', '100']]
        timestamp = boundary + rules.barMs + 500
        with patch.object(live, 'nowMs', return_value=timestamp):
            pulse.exitPositions(state, lambda asset: (book, timestamp), timestamp)
        self.assertEqual(ledger['closedTrades'], 1)
        self.assertGreater(ledger['realizedPnl'], 0)
        self.assertIn('BTC', state['cooldown'])
        self.assertEqual(state['events'][-1]['type'], 'SELL')

    def testStaleAndWideSpread(self):
        state = pulse.newState(policy())
        timestamp = 100 * rules.barMs
        with patch.object(live, 'nowMs', return_value=timestamp + rules.maxSignalAgeMs + 1):
            pulse.openPositions(state, [(5., 'BTC', timestamp, 100.)], lambda asset: self.fail('Stale book requested'), set())
        with patch.object(live, 'nowMs', return_value=timestamp + 500):
            pulse.openPositions(state, [(5., 'BTC', timestamp, 100.)], lambda asset: (
                {'asks': [['100', '100']], 'bids': [['98', '100']], 'lastUpdateId': 1}, timestamp + 500), set())
        self.assertEqual(pulse.ledgerFor(state)['cash'], 1000)
        self.assertEqual(state['events'][-1]['reason'], 'Spread exceeds entry limit')

    def testStopTargetAndTimeout(self):
        parameters = rules.parameterGrid()[0]
        self.assertEqual(rules.exitReason(98., 100., 1, parameters), 'stop')
        self.assertEqual(rules.exitReason(102., 100., 1, parameters), 'target')
        self.assertEqual(rules.exitReason(100., 100., parameters['holdBars'], parameters), 'timeout')
        self.assertIsNone(rules.exitReason(100., 100., 1, parameters))

    def testPolicyValidation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / 'pulsePolicy.json'
            path.write_text(json.dumps(policy()))
            self.assertEqual(pulse.readPolicy(path)['account'], rules.accountName)
            path.write_text(json.dumps(dict(policy(), positionBudget=500)))
            with self.assertRaises(ValueError):
                pulse.readPolicy(path)

    def testFeaturesNoFutureAndWarmupParity(self):
        generator = np.random.default_rng(42)
        count = 900
        close = 100 * np.cumprod(1 + generator.normal(0, .003, count))
        opening = np.r_[100, close[:-1]]
        frame = pd.DataFrame(dict(time=np.arange(count) * 300, open=opening, high=np.maximum(close, opening) * 1.001,
                                  low=np.minimum(close, opening) * .999, close=close, volume=np.full(count, 100000.)))
        for parameters in rules.parameterGrid():
            scores = rules.signalScores(rules.features(frame), parameters)
            prefix = rules.signalScores(rules.features(frame.iloc[:700]), parameters)
            recent = rules.signalScores(rules.features(frame.iloc[700-rules.warmupBars:700]), parameters)
            np.testing.assert_allclose(scores.iloc[:700], prefix, equal_nan=True)
            np.testing.assert_allclose(prefix.iloc[-1], recent.iloc[-1], equal_nan=True)

    def testPortfolioBacktestChargesCosts(self):
        start = research.epoch('2025-01-01')
        count = 600
        times = start - 300 + np.arange(count) * 300
        opening = np.full(count, 100.)
        close = np.full(count, 100.)
        scores = pd.Series(np.full(count, np.nan))
        scores.iloc[3] = 5.
        histories = {'BTC': dict(time=times, opening=opening, close=close, features={})}
        with patch.object(rules, 'signalScores', return_value=scores):
            result = research.evaluate(histories, rules.parameterGrid()[0], '2025-01-01', '2025-01-02', rules.normalHalfSpread)
        self.assertEqual(result['trades'], 1)
        self.assertLess(result['netPnl'], 0.)
        self.assertGreater(result['feesPaid'], 0.)
        self.assertGreater(result['maxDrawdownPct'], 0.)
        self.assertEqual(result['wins'], 0)
        json.dumps(result, allow_nan=False)

    def testPolicySelectionJson(self):
        outcome = dict(netPnl=np.float64(20), returnPct=np.float64(2), maxDrawdownPct=np.float64(1),
                       trades=100, tradesPerDay=np.float64(1), feesPaid=1.)
        with patch.object(research, 'evaluate', return_value=outcome), patch.object(rules, 'parameterGrid', return_value=rules.parameterGrid()[:1]):
            result = research.selectPolicy({'BTC': {}}, {}, '2025-01-01', '2025-07-01', '2026-01-01', '2026-12-01')
        json.dumps(result, allow_nan=False)
        self.assertEqual(result['status'], 'validated')

    def testNoHistoricalEntryOnWarmup(self):
        configured = dict(policy(), assets=['BTC'])
        state = pulse.newState(configured)
        boundary = 360 * rules.barMs
        count = rules.warmupBars
        frame = pd.DataFrame(dict(time=np.arange(1, count + 1) * rules.barMs, open=np.full(count, 100.),
                                  high=np.full(count, 101.), low=np.full(count, 99.), close=np.full(count, 100.),
                                  volume=np.full(count, 100000.)))
        with patch.object(rules, 'signalScores', return_value=pd.Series(np.full(count, 5.))):
            candidates, errors = pulse.processCandles(state, boundary, configured['parameters'], lambda asset, moment: frame)
        self.assertEqual(candidates, [])
        self.assertEqual(errors, {})
        self.assertEqual(state['lastBoundaries']['BTC'], boundary)


if __name__ == '__main__':
    unittest.main()
