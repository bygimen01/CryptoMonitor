import unittest
from unittest.mock import patch

import monitor


class MonitorTests(unittest.TestCase):
    def testFillMath(self):
        book = {'asks': [['100', '10']], 'bids': [['105', '10']], 'lastUpdateId': 1}
        purchase = monitor.buyFill(book)
        sale = monitor.sellFill(book, purchase['quantity'])
        expected = 300 * 105 / 100 * (1 - monitor.fee) * (1 - monitor.slippage) / ((1 + monitor.fee) * (1 + monitor.slippage))
        self.assertAlmostEqual(sale['proceeds'], expected)
        self.assertAlmostEqual(purchase['quantity'] * purchase['fillPrice'] + purchase['fee'], 300)

    def testInsufficientDepth(self):
        with self.assertRaises(ValueError):
            monitor.buyFill({'asks': [['100', '.01']]})
        with self.assertRaises(ValueError):
            monitor.sellFill({'bids': [['100', '.01']]}, 2)

    def testDip(self):
        indicator = monitor.emptyIndicator()
        for index in range(250):
            price = 100 if index % 4 in {0, 3} else 97
            monitor.updateIndicator(indicator, ((index + 1) * monitor.barMs, price, price, price, price, 100000))
        signal = monitor.updateIndicator(indicator, (251 * monitor.barMs, 86, 86, 86, 86, 100000))
        self.assertIn('Dip Rebound 14', signal)
        again = monitor.updateIndicator(indicator, (252 * monitor.barMs, 85, 85, 85, 85, 100000))
        self.assertNotIn('Dip Rebound 14', again)

    def testTail(self):
        indicator = monitor.emptyIndicator()
        for index in range(200):
            monitor.updateIndicator(indicator, ((index + 1) * monitor.barMs, 100, 101, 99, 100, 100000))
        signal = monitor.updateIndicator(indicator, (201 * monitor.barMs, 90, 94, 86, 93, 400000))
        self.assertIn('Tail Bounce 12', signal)
        again = monitor.updateIndicator(indicator, (202 * monitor.barMs, 90, 94, 86, 93, 400000))
        self.assertNotIn('Tail Bounce 12', again)

    def testIndependentAccountsAndExit(self):
        state = monitor.newState()
        boundary = 100 * monitor.barMs
        book = {'asks': [['100', '10']], 'bids': [['105', '10']], 'lastUpdateId': 1}
        def quote(asset):
            return book, boundary + 500
        candidates = {name: [(.2, asset, boundary, 100) for asset in ['ETH', 'BTC', 'AAVE', 'SOL']] for name in monitor.rules}
        with patch.object(monitor, 'nowMs', return_value=boundary + 500):
            monitor.openPositions(state, candidates, quote)
        for ledger in state['accounts'].values():
            self.assertEqual(ledger['cash'], 100)
            self.assertEqual(list(ledger['positions']), ['AAVE', 'BTC', 'ETH'])
        monitor.markExit(state, 'BTC', (boundary + monitor.barMs, 100, 107, 99, 103, 1))
        self.assertIsNone(state['accounts']['Dip Rebound 14']['positions']['BTC']['pendingExit'])
        self.assertEqual(state['accounts']['Tail Bounce 12']['positions']['BTC']['pendingExit']['reason'], 'target')
        def laterQuote(asset):
            return book, boundary + monitor.barMs + 500
        monitor.exitPositions(state, laterQuote)
        self.assertIn('BTC', state['accounts']['Dip Rebound 14']['positions'])
        self.assertNotIn('BTC', state['accounts']['Tail Bounce 12']['positions'])
        self.assertGreater(state['accounts']['Tail Bounce 12']['realizedPnl'], 0)

    def testNoStaleFill(self):
        state = monitor.newState()
        with patch.object(monitor, 'nowMs', return_value=300000):
            monitor.openPositions(state, {'Dip Rebound 14': [(.2, 'BTC', 0, 100)]}, lambda asset: self.fail('Stale book requested'))
        self.assertEqual(state['accounts']['Dip Rebound 14']['cash'], 1000)
        self.assertEqual(state['events'][-1]['type'], 'SKIP')


if __name__ == '__main__':
    unittest.main()
