import unittest
from types import SimpleNamespace

import numpy as np
import pandas as pd

import tailStaggerResearch as stagger


class TailStaggerRiskTests(unittest.TestCase):
    def testVariableAllocations(self):
        count=90
        closes=np.full((count,2),100.)
        closes[20:]=104.
        raw=SimpleNamespace(names=['BTC','ETH'],minutes=5,time=pd.date_range('2025-01-01',periods=count,freq='5min',tz='UTC'),opens=closes.copy(),closes=closes,highs=closes,lows=closes,volume=np.ones_like(closes))
        events={9:[0],10:[1]}
        constant=stagger.replay(raw,events,0,count,0,.001,budget=400)
        dynamic=stagger.replay(raw,events,0,count,0,.001,budgetFor=lambda decision,coin:400 if decision%3==0 else 200)
        self.assertEqual(dynamic['trades'],2)
        self.assertAlmostEqual(dynamic['netPnl'],constant['netPnl']*.75,places=5)
        self.assertAlmostEqual(dynamic['feesPaid'],constant['feesPaid']*.75,places=5)


if __name__=='__main__':
    unittest.main()
