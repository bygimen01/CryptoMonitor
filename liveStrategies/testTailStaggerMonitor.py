import unittest
from types import SimpleNamespace

import numpy as np
import pandas as pd

import tailStaggerMonitor as monitor
import tailStaggerResearch as research


class TailStaggerMonitorTests(unittest.TestCase):
    def testSignalParity(self):
        generator=np.random.default_rng(42)
        count=1500
        closes=100*np.exp(np.cumsum(generator.normal(0,.01,count)))
        opens=np.r_[closes[0],closes[:-1]]
        high=np.maximum(opens,closes)*1.01
        low=np.minimum(opens,closes)*.96
        volume=generator.uniform(10000,300000,count)
        low[500:502]*=.8
        high[500:502]*=1.04
        volume[500:502]*=10
        time=pd.date_range('2025-01-01',periods=count,freq='5min',tz='UTC')
        raw=SimpleNamespace(names=['BTC'],minutes=5,time=time,opens=opens[:,None],closes=closes[:,None],highs=high[:,None],lows=low[:,None],volume=volume[:,None])
        milliseconds=time.asi8//1000000+300000
        frame=pd.DataFrame(dict(time=milliseconds,open=opens,close=closes,high=high,low=low,volume=volume))
        scores=monitor.signalScores(frame)
        historical={decision:score for decision,score,coin,offset in research.signalList(raw,14)}
        self.assertTrue(historical)
        self.assertEqual(set(scores.dropna().index+1),set(historical))
        for decision,negativeScore in historical.items():
            self.assertAlmostEqual(scores.iloc[decision-1],-negativeScore)

    def testAllocationAndFill(self):
        self.assertEqual(monitor.allocation(900000),400.)
        self.assertEqual(monitor.allocation(1200000),100.)
        book={'asks':[['100','1000']]}
        for budget in (100.,400.):
            fill=monitor.buyFill(book,budget)
            self.assertAlmostEqual(fill['quantity']*fill['fillPrice']+fill['fee'],budget)

    def testFrozenPolicy(self):
        monitor.configure()
        policy=dict(monitor.expectedPolicy(),selectedAt='2026-12-31T00:00:00Z')
        state=monitor.pulse.newState(policy)
        self.assertEqual(state['accounts'][monitor.accountName]['cash'],1000.)
        self.assertEqual(state['configuration']['parameters'],monitor.parameters)
        self.assertEqual(state['configuration']['maxPositions'],3)


if __name__=='__main__':
    unittest.main()
