import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import selectorMonitor as selector
import tail14Monitor as worker


class Tail14Tests(unittest.TestCase):
    def setUp(self):
        self.original = (selector.accountName, selector.live.size, selector.configuration, selector.policyRules, selector.live.updateIndicator)
        worker.configure()
        self.boundary = selector.parseTime('2026-12-30T18:00:00+00:00')
        self.policy = dict(schemaVersion=1, mode='paper', status='fixed', selected=worker.strategy, positionBudget=400.,
                           maxPositions=2, tailDepthPct=14, target=.02, holdBars=96, entryCap=.005,
                           effectiveFrom='2026-12-30T17:00:00+00:00')

    def tearDown(self):
        selector.accountName, selector.live.size, selector.configuration, selector.policyRules, selector.live.updateIndicator = self.original

    def testIndependentThreshold(self):
        indicator = selector.live.emptyIndicator()
        indicator['recentCloses'] = [100.] * 48
        indicator['recentVolumes'] = [1e6] * 96
        self.assertEqual(worker.updateIndicator(indicator, (self.boundary, 100, 100, 87.5, 99, 5e6)), {})
        result = worker.updateIndicator(indicator, (self.boundary + selector.live.barMs, 99, 100, 85, 99, 5e6))
        self.assertAlmostEqual(result['Tail Bounce 12'], .15)
        self.assertEqual(worker.updateIndicator(indicator, (self.boundary + 2 * selector.live.barMs, 99, 100, 84, 99, 5e6)), {})

    def testFixedPolicyAndNoOverspend(self):
        state = selector.initialState()
        selector.updatePolicy(state, self.policy, self.boundary)
        candidates = {'Tail Bounce 12': [(.15, asset, self.boundary, 100.) for asset in ('BTC', 'ETH', 'SOL')]}
        book = {'asks': [['100', '100']], 'bids': [['103', '100']], 'lastUpdateId': 1}
        with patch.object(selector.live, 'nowMs', return_value=self.boundary + 500):
            selector.openPositions(state, candidates, lambda asset: (book, self.boundary + 500), set())
        ledger = state['accounts'][worker.accountName]
        self.assertEqual(len(ledger['positions']), 2)
        self.assertEqual(ledger['cash'], 200.)
        self.assertEqual(ledger['positions']['BTC']['strategy'], worker.strategy)
        self.assertEqual(state['events'][-1]['reason'], 'position limit')
        selector.markExit(state, 'BTC', (self.boundary + selector.live.barMs, 100, 104, 99, 103, 1))
        selector.closePositions(state, lambda asset: (book, self.boundary + selector.live.barMs + 500), self.boundary + selector.live.barMs + 500)
        self.assertEqual(ledger['closedTrades'], 1)
        self.assertGreater(ledger['realizedPnl'], 0)

    def testIncompatiblePolicyDoesNotTrade(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / worker.policyFile
            path.write_text(json.dumps(self.policy))
            self.assertEqual(worker.readPolicy(path, selector.parseTime('2027-01-02T00:00:00+00:00'))['selected'], worker.strategy)
            path.write_text(json.dumps(dict(self.policy, tailDepthPct=12)))
            self.assertEqual(worker.readPolicy(path, self.boundary)['selected'], 'CASH')


if __name__ == '__main__':
    unittest.main()
