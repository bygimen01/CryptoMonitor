import unittest
from types import SimpleNamespace

import numpy as np
import pandas as pd

from tailExitResearch import expectedExit, profile, rank, replay


class TailExitTests(unittest.TestCase):
    def setUp(self):
        self.bars = SimpleNamespace(closes=np.array([[100.], [101.], [103.], [101.], [100.]]),
                                    lows=np.array([[90.], [99.], [100.], [99.], [99.]]))
        self.raw = SimpleNamespace(names=['BTC'], time=pd.date_range('2025-01-01', periods=15, freq='5min', tz='UTC'),
                                   opens=np.full((15, 1), 100.), closes=np.full((15, 1), 100.))

    def testTargetConfirmedAtNextOpen(self):
        self.assertEqual(expectedExit(self.bars, 1, 0, 100., profile('test'), 5, 1), (10, 'target'))

    def testTrailingExit(self):
        self.assertEqual(expectedExit(self.bars, 1, 0, 100., profile('test', target=.04, trail=.01), 5, 0), (12, 'trail'))

    def testFeesAndBudget(self):
        self.raw.opens[9, 0] = 103.
        result = replay(self.raw, self.bars, {1: [0]}, profile('test'), 0, 5, 0, .001)
        expected = 400 / ((1 + .002) * 100 * 1.001) * 103 * .999 * .998 - 400
        self.assertAlmostEqual(result['netPnl'], expected, places=5)
        self.assertEqual(result['trades'], 1)
        self.assertGreater(result['feesPaid'], 0)

    def testEntryCapAndPeriodEnd(self):
        self.raw.opens[3, 0] = 102.
        result = replay(self.raw, self.bars, {1: [0]}, profile('test'), 0, 5, 0, .001)
        self.assertEqual(result['trades'], 0)
        self.raw.opens[3, 0] = 100.
        result = replay(self.raw, self.bars, {1: [0]}, profile('test', target=.5), 0, 5, 0, .001)
        self.assertEqual(result['reasons'], {'periodEnd': 1})
        self.assertLess(result['netPnl'], 0)

    def testRejectBestDayDependence(self):
        metrics = dict(trades=20, maxDrawdownPct=5., netPnl=10., netWithoutBestEntryDay=-1., profitFactor=1.5)
        self.assertFalse(rank({'normal': metrics}, {'stress': metrics})['qualified'])


if __name__ == '__main__':
    unittest.main()
