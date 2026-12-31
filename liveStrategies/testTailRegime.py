import unittest
from types import SimpleNamespace

import numpy as np
import pandas as pd

import tailRegimeResearch as research


class TailRegimeTests(unittest.TestCase):
    def testBaselineParityAndPrefix(self):
        generator=np.random.default_rng(42)
        count=2500
        closes=100*np.exp(np.cumsum(generator.normal(0,.01,(count,3)),axis=0))
        opens=np.vstack([closes[0],closes[:-1]])
        bars=SimpleNamespace(names=['BTC','ETH','SOL'],minutes=15,time=pd.date_range('2025-01-01',periods=count,freq='15min',tz='UTC'),opens=opens,closes=closes,highs=np.maximum(opens,closes)*1.01,lows=np.minimum(opens,closes)*.96,volume=generator.uniform(10000,300000,(count,3)))
        values=research.features(bars)
        cutoff=1800
        cropped=SimpleNamespace(names=bars.names,minutes=15,time=bars.time[:cutoff],**{field:getattr(bars,field)[:cutoff] for field in ('opens','highs','lows','closes','volume')})
        croppedValues=research.features(cropped)
        for policy in research.policies():
            events=research.eventsFor(bars,values,policy)
            self.assertEqual(research.eventsFor(cropped,croppedValues,policy),{entry:coins for entry,coins in events.items() if entry<=cutoff})
            if policy['family']=='baseline':
                self.assertEqual(events,research.research.groupSignals(bars,policy['depth']))


if __name__=='__main__':
    unittest.main()
