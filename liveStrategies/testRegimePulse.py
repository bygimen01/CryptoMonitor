import unittest

import numpy as np
import pandas as pd

import regimePulseResearch as research
import coinAdaptiveResearch as replay


class RegimePulseTests(unittest.TestCase):
    def testPrefixInvariant(self):
        generator=np.random.default_rng(42)
        size=1200
        closes={asset:pd.Series(100*np.exp(np.cumsum(generator.normal(.0001,.004,size)))) for asset in ('BTC','ETH','SOL','ADA')}
        close=closes['ETH']
        opening=close.shift().fillna(close.iloc[0])
        frame=pd.DataFrame(dict(open=opening,close=close,high=np.maximum(opening,close)*1.002,low=np.minimum(opening,close)*.998,volume=generator.uniform(10000,50000,size)))
        cutoff=850
        full=research.signalFamilies(frame,research.marketFeatures(closes))
        truncated=research.signalFamilies(frame.iloc[:cutoff],research.marketFeatures({asset:values.iloc[:cutoff] for asset,values in closes.items()}))
        for name,values in full.items():
            pd.testing.assert_series_equal(values.iloc[:cutoff],truncated[name])

    def testBaselineParity(self):
        close=pd.Series(np.linspace(100,115,500))
        frame=pd.DataFrame(dict(open=close*.999,high=close*1.001,low=close*.998,close=close,volume=10000.))
        market=research.marketFeatures({'BTC':close,'ETH':close})
        actual=research.signalFamilies(frame,market)['baseline']
        expected=research.rules.signalScores(research.rules.features(frame),replay.baselineParameters)
        pd.testing.assert_series_equal(actual,expected)

    def testMarketWarmup(self):
        close=pd.Series(np.arange(1.,61.))
        market=research.marketFeatures({'BTC':close,'ETH':close})
        self.assertTrue(market['breadth'].iloc[:12].isna().all())
        self.assertTrue(market['trendBreadth'].iloc[:48].isna().all())
        self.assertEqual(market['breadth'].iloc[12],1.)
        self.assertEqual(market['trendBreadth'].iloc[48],1.)


if __name__=='__main__':
    unittest.main()
