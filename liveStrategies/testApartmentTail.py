import unittest
from unittest.mock import patch

import apartmentTailMonitor as worker


class ApartmentTailTest(unittest.TestCase):
    def setUp(self):
        worker.configure()
        self.timestamp = worker.selector.parseTime('2027-01-01T12:00:00+00:00')

    def testBudget(self):
        indicator = dict(lastClose=self.timestamp, recentCloses=[100.0] * 16 + [97.0])
        self.assertEqual(worker.budgetForSignal(indicator, self.timestamp), 300.0)
        indicator['recentCloses'][-1] = 99.0
        self.assertEqual(worker.budgetForSignal(indicator, self.timestamp), 150.0)
        self.assertIsNone(worker.budgetForSignal(indicator, self.timestamp + 900000))
        self.assertIsNone(worker.budgetForSignal({}, self.timestamp))

    def testPaperOrder(self):
        for close, expected in [(97.0, 300.0), (99.0, 150.0)]:
            state = worker.selector.initialState()
            state['policy'] = worker.readPolicy(None, self.timestamp)
            state['indicators']['BTC'] = dict(lastClose=self.timestamp, recentCloses=[100.0] * 16 + [close])
            candidates = {'Tail Bounce 12': [(0.15, 'ETH', self.timestamp, 100.0)]}
            def book(asset):
                return dict(asks=[['100', '100']], lastUpdateId=1), self.timestamp + 1000
            with patch.object(worker.selector.live, 'nowMs', return_value=self.timestamp + 1000):
                worker.openPositions(state, candidates, book, set())
            ledger = state['accounts'][worker.accountName]
            self.assertEqual(ledger['cash'], 1000.0 - expected)
            self.assertEqual(ledger['positions']['ETH']['cashSpent'], expected)
            self.assertAlmostEqual(worker.selector.live.size, 300.0)
            self.assertGreater(ledger['feesPaid'], 0)

    def testMissingBtc(self):
        state = worker.selector.initialState()
        state['policy'] = worker.readPolicy(None, self.timestamp)
        with patch.object(worker.selector.live, 'nowMs', return_value=self.timestamp + 1000):
            worker.openPositions(state, {'Tail Bounce 12': [(0.15, 'ETH', self.timestamp, 100.0)]}, None, set())
        self.assertEqual(state['accounts'][worker.accountName]['cash'], 1000.0)
        self.assertEqual(state['events'][-1]['type'], 'SKIP')


if __name__ == '__main__':
    unittest.main()
