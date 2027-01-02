import json
import unittest

import numpy as np

import trendRotationResearch as research


class TrendRotationTests(unittest.TestCase):
    def setUp(self):
        self.start='2025-01-01'
        self.end='2025-01-02'
        length=research.offset(self.end)
        self.assets=['AAA','BTC','CCC','DDD','EEE']
        self.opening=np.full((length,len(self.assets)),100.)
        self.closing=self.opening.copy()
        self.policy=dict(lookbackHours=24,rebalanceHours=4,rankRetention=6,marketGate='none',volatilityAdjusted=False)

    def testFlatMarketCosts(self):
        history=research.prepare(self.opening,self.closing,self.assets)
        scores=history['scores'][(24,False)]
        scores[:,0]=1.
        result=research.replay(history,self.policy,self.start,self.end,'normal')
        expected=research.positionBudget*(1-.0005)*(1-research.slippage)*(1-research.fee)/((1+.0005)*(1+research.slippage)*(1+research.fee))-research.positionBudget
        self.assertEqual(result['trades'],1)
        json.dumps(result,allow_nan=False)
        self.assertAlmostEqual(result['netPnl'],expected,places=5)
        self.assertGreater(result['maxDrawdownPct'],0)
        stress=research.replay(history,self.policy,self.start,self.end,'stress')
        self.assertLess(stress['netPnl'],result['netPnl'])

    def testGate(self):
        history=research.prepare(self.opening,self.closing,self.assets)
        history['scores'][(24,False)][:,0]=1.
        result=research.replay(history,dict(self.policy,marketGate='bullish'),self.start,self.end,'normal')
        self.assertEqual(result['trades'],0)
        self.assertEqual(result['endingEquity'],research.capital)

    def testFeaturesDoNotUseFuture(self):
        generator=np.random.default_rng(42)
        prices=100*np.exp(np.cumsum(generator.normal(0,.002,self.closing.shape),axis=0))
        prefix=research.offset(self.start)
        short=research.prepare(prices[:prefix],prices[:prefix],self.assets)
        complete=research.prepare(prices,prices,self.assets)
        for key in short['scores']:
            np.testing.assert_allclose(short['scores'][key],complete['scores'][key][:prefix//12],equal_nan=True)
        np.testing.assert_array_equal(short['bullish'],complete['bullish'][:prefix//12])

    def testRankRetention(self):
        history=research.prepare(self.opening,self.closing,self.assets)
        scores=history['scores'][(24,False)]
        scores[:]=np.arange(5)
        scores[research.offset(self.start)//12+3:]=np.arange(5)[::-1]
        result=research.replay(history,self.policy,self.start,self.end,'normal')
        self.assertEqual(result['trades'],4)

    def testExecutionAfterSignal(self):
        history=research.prepare(self.opening,self.closing,self.assets)
        first=research.offset(self.start)
        history['scores'][(24,False)][first//12-1:,0]=1.
        self.opening[first,0]=50.
        normal=research.replay(history,self.policy,self.start,self.end,'normal')
        stress=research.replay(history,self.policy,self.start,self.end,'stress')
        self.assertGreater(normal['netPnl'],190.)
        self.assertLess(stress['netPnl'],0.)


if __name__=='__main__':
    unittest.main()
