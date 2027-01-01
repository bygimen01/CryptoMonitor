import unittest

import numpy as np
import pandas as pd

import adaptiveReboundResearch as research


class AdaptiveReboundTests(unittest.TestCase):
    def testPrefixInvariant(self):
        generator=np.random.default_rng(42)
        count=1500
        closes={asset:pd.Series(100*np.exp(np.cumsum(generator.normal(0,.006,count)))) for asset in ('ETH','BTC','SOL')}
        close=closes['ETH']
        opening=close.shift().fillna(close.iloc[0])
        frame=pd.DataFrame(dict(open=opening,close=close,high=np.maximum(opening,close)*1.003,low=np.minimum(opening,close)*.997,volume=generator.uniform(10000,50000,count)))
        cutoff=1100
        full=research.candidateFeatures(frame,research.marketFeatures(closes))
        prefix=research.candidateFeatures(frame.iloc[:cutoff],research.marketFeatures({asset:values.iloc[:cutoff] for asset,values in closes.items()}))
        pd.testing.assert_frame_equal(full.loc[full.index<cutoff],prefix)

    def testLabelBoundaryAndFee(self):
        first,last=research.replay.indexes(*research.periods['train'])
        prices=dict(opening=np.full(last,100.),close=np.full(last,100.))
        features=pd.DataFrame(dict(atr=[.003,.003]),index=[first+10,last-4])
        rows=research.eventRows('BTC',prices,features,research.profiles[0],research.periods['train'],'stress')
        self.assertEqual(len(rows['indices']),1)
        self.assertGreater(rows['entry'][0],rows['indices'][0])
        self.assertLess(rows['exit'][0],last)
        self.assertLess(rows['net'][0],0)

    def testRejectedFillIsNotProfitableLabel(self):
        first,last=research.replay.indexes(*research.periods['train'])
        prices=dict(opening=np.full(last,110.),close=np.full(last,100.))
        features=pd.DataFrame(dict(atr=[.003]),index=[first+10])
        rows=research.eventRows('BTC',prices,features,research.profiles[0],research.periods['train'],'stress')
        self.assertFalse(rows['eligible'][0])
        self.assertEqual(rows['net'][0],0.)
        self.assertEqual(research.eventsFrom([rows],None,0.),[])


if __name__=='__main__':
    unittest.main()
