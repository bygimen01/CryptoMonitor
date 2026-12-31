import unittest
from types import SimpleNamespace

import numpy as np
import pandas as pd

import tailStaggerResearch as research


class TailStaggerTests(unittest.TestCase):
    def testGridAndBaseline(self):
        generator=np.random.default_rng(42)
        count=1500
        closes=100*np.exp(np.cumsum(generator.normal(0,.01,(count,2)),axis=0))
        opens=np.vstack([closes[0],closes[:-1]])
        raw=SimpleNamespace(names=['BTC','ETH'],minutes=5,time=pd.date_range('2025-01-01',periods=count,freq='5min',tz='UTC'),opens=opens,closes=closes,highs=np.maximum(opens,closes)*1.01,lows=np.minimum(opens,closes)*.96,volume=generator.uniform(10000,300000,(count,2)))
        signals=research.signalList(raw,12)
        anchor=research.selectEvents(signals,dict(method='anchor',cooldown=0))
        bars=research.shiftedBars(raw,0)
        original={entry*3:coins for entry,coins in research.base.groupSignals(bars,12).items()}
        self.assertEqual(anchor,original)
        self.assertEqual(research.shiftedBars(raw,1).time[0],raw.time[1])
        cutoff=1100
        cropped=SimpleNamespace(names=raw.names,minutes=5,time=raw.time[:cutoff],**{field:getattr(raw,field)[:cutoff] for field in ('opens','highs','lows','closes','volume')})
        for policy in research.policies():
            full=research.selectEvents(research.signalList(raw,policy['depth']),policy)
            prefix=research.selectEvents(research.signalList(cropped,policy['depth']),policy)
            self.assertEqual(prefix,{decision:coins for decision,coins in full.items() if decision<=cutoff})

    def testConfirmationAndDeduplication(self):
        signals=[(100,-.14,0,1),(101,-.13,0,2),(102,-.15,0,0),(140,-.16,0,2)]
        self.assertEqual(research.selectEvents(signals,dict(method='earliest',cooldown=12)),{100:[0],140:[0]})
        self.assertEqual(research.selectEvents(signals,dict(method='double',cooldown=12)),{101:[0]})

    def testReplayParity(self):
        count=90
        closes=np.full((count,1),100.)
        closes[20:]=104.
        opens=closes.copy()
        raw=SimpleNamespace(names=['BTC'],minutes=5,time=pd.date_range('2025-01-01',periods=count,freq='5min',tz='UTC'),opens=opens,closes=closes,highs=closes, lows=closes,volume=np.ones_like(closes))
        bars=research.shiftedBars(raw,0)
        for delay,cost in research.base.scenarios.values():
            old=research.base.replay(raw,bars,{3:[0]},research.base.profile('baseline'),0,count//3,delay,cost)
            new=research.replay(raw,{9:[0]},0,count,delay,cost)
            for key in ('netPnl','trades','maxDrawdownPct','feesPaid'):
                self.assertEqual(old[key],new[key])


if __name__=='__main__':
    unittest.main()
