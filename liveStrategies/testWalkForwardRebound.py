import unittest

import walkForwardReboundResearch as research


class WalkForwardReboundTests(unittest.TestCase):
    def testTrainingEndsBeforePrediction(self):
        months=list(research.monthlyPeriods())
        self.assertEqual(months[0],('2025-06-01','2025-07-01'))
        self.assertEqual(months[-1],('2026-12-01','2026-12-29'))
        for month in months:
            for lookback in research.lookbacks:
                training=research.trainingPeriod(month,lookback)
                self.assertEqual(training[1],month[0])
                self.assertLess(training[0],training[1])

    def testVeto(self):
        self.assertFalse(research.acceptedMonth(None))
        self.assertFalse(research.acceptedMonth(dict(trades=4,netPnl=5,profitFactor=2)))
        self.assertFalse(research.acceptedMonth(dict(trades=10,netPnl=-5,profitFactor=.9)))
        self.assertTrue(research.acceptedMonth(dict(trades=10,netPnl=5,profitFactor=1.5)))


if __name__=='__main__':
    unittest.main()
