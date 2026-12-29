import json
import unittest

import numpy as np

import pairResearch as research
import pairRules as rules


class PairTests(unittest.TestCase):
    def makeHistory(self):
        count=4*288
        prices=np.full((count, 2), 100.)
        origin=research.epoch('2025-01-01')
        moments=origin*1000+np.arange(count+1,dtype=np.int64)*300000
        return dict(names=['BTC','ETH'], opening=prices.copy(), high=prices.copy(), low=prices.copy(), close=prices.copy(),
                    origin=origin, time=moments, events=[np.empty((0,3)),np.empty((0,3))])

    def testFundingSignsAndFirstMinute(self):
        history=self.makeHistory()
        entry=288
        history['events'][0]=np.array([[history['time'][entry],.01,100.],
                                         [history['time'][entry]+30000,.01,100.],
                                         [history['time'][entry+12],.01,100.]])
        self.assertAlmostEqual(research.fundingForLeg(history,0,2.,1,entry,entry+12),-6.)
        self.assertAlmostEqual(research.fundingForLeg(history,0,2.,-1,entry,entry+12),2.)
        long=research.openLeg(history,0,1,entry,rules.normalHalfSpread)
        short=research.openLeg(history,0,-1,entry,rules.normalHalfSpread)
        for leg in (long,short):
            marks=research.markLeg(history,leg,entry,entry+12,rules.normalHalfSpread)
            pnl,_,_=research.legValue(history,leg,entry,entry+12,100.,rules.normalHalfSpread)
            self.assertAlmostEqual(marks[-1],rules.legBudget+pnl)

    def testFlatPairPaysFourLegFees(self):
        history=self.makeHistory()
        hours=len(history['close'])//12
        z=np.full(hours, 3.)
        score=np.full(hours,-np.inf)
        score[23]=.05
        signals=[dict(first=0,second=1,z=z,score=score,sign=np.full(hours,-1))]
        parameters=rules.parameterGrid()[0]
        result=research.replay(history,parameters,signals,'2025-01-02','2025-01-03',rules.normalHalfSpread,0)
        self.assertEqual(result['trades'],1)
        self.assertLess(result['net'],0.)
        self.assertGreater(result['fees'],0.)
        self.assertGreater(result['maxDrawdownPct'],0.)
        self.assertEqual(result['funding'],0.)
        json.dumps(result,allow_nan=False)

    def testMarketNeutralMoveAndConvergence(self):
        history=self.makeHistory()
        entry=288
        history['opening'][entry+12:,:]=np.array([98.,102.])
        history['close'][entry+12:,:]=np.array([98.,102.])
        history['high'][entry+12:,:]=np.array([98.,102.])
        history['low'][entry+12:,:]=np.array([98.,102.])
        hours=len(history['close'])//12
        z=np.full(hours,3.)
        z[25:]=0.
        score=np.full(hours,-np.inf)
        score[23]=.05
        signals=[dict(first=0,second=1,z=z,score=score,sign=np.full(hours,-1))]
        result=research.replay(history,rules.parameterGrid()[0],signals,'2025-01-02','2025-01-03',rules.normalHalfSpread,0)
        self.assertEqual(result['trades'],1)
        self.assertGreater(result['net'],0.)

    def testPairFeaturesHaveNoFutureLeak(self):
        generator=np.random.default_rng(42)
        prices=100*np.cumprod(1+generator.normal(0,.01,(400,3)),axis=0)
        names=['BTC','ETH','SOL']
        pairs,full=rules.pairFeatures(prices,names)
        _,partial=rules.pairFeatures(prices[:300],names)
        for parameters in rules.parameterGrid():
            fullSignals=rules.pairSignals(pairs,full,parameters)
            pastSignals=rules.pairSignals(pairs,partial,parameters)
            for future,past in zip(fullSignals,pastSignals):
                np.testing.assert_allclose(future['z'][:300],past['z'],equal_nan=True)
                np.testing.assert_allclose(future['score'][:300],past['score'],equal_nan=True)


if __name__=='__main__':
    unittest.main()
