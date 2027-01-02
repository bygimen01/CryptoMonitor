import json
import unittest
from types import SimpleNamespace

import numpy as np
import pandas as pd

import marketPanicResearch as research


class MarketPanicTests(unittest.TestCase):
    def setUp(self):
        closes=np.full((300,2),100.)
        closes[48,0]=97.
        self.raw=SimpleNamespace(names=['BTC','ETH'],minutes=5,time=pd.date_range('2025-01-01',periods=len(closes),freq='5min',tz='UTC'),opens=closes.copy(),closes=closes,highs=closes.copy(),lows=closes.copy(),volume=np.ones_like(closes))
        self.policy=dict(normalBudget=150,panicBudget=300,threshold=.02,lookbackHours=4)

    def testBudgetUsesClosedCandles(self):
        self.assertEqual(research.budgetFor(self.raw,self.policy,49,0),300)
        self.raw.closes[49:,0]=25.
        self.assertEqual(research.budgetFor(self.raw,self.policy,49,0),300)
        self.raw.closes[48,0]=99.
        self.assertEqual(research.budgetFor(self.raw,self.policy,49,0),150)

    def testFixedBudgetMatchesExistingReplay(self):
        events={51:[1],96:[0]}
        fixed=dict(normalBudget=150,panicBudget=150,threshold=.02,lookbackHours=4)
        metrics=research.stagger.replay(self.raw,events,0,len(self.raw.time),0,.001,maxPositions=3,budgetFor=lambda decision,coin:research.budgetFor(self.raw,fixed,decision,0))
        reference=research.stagger.replay(self.raw,events,0,len(self.raw.time),0,.001,maxPositions=3,budget=150)
        self.assertEqual(metrics,reference)
        json.dumps(metrics,allow_nan=False)

    def testRiskGate(self):
        self.assertFalse(research.qualifies(dict(trades=30,netPnl=30,maxDrawdownPct=11,netWithoutBestEntryDay=20,profitFactor=1.5),20))
        self.assertFalse(research.qualifies(dict(trades=30,netPnl=30,maxDrawdownPct=5,netWithoutBestEntryDay=-1,profitFactor=1.5),20))


if __name__=='__main__':
    unittest.main()
