import json
import unittest

import numpy as np
import pandas as pd

import coinAdaptiveResearch as research
import coinAdaptiveRules as rules


class CoinAdaptiveTests(unittest.TestCase):
    def parameters(self):
        return dict(family='failedBreakdown',sensitivity=.025,target=.025,stop=.018,holdBars=72)

    def testSignalHasNoFutureLeakage(self):
        generator=np.random.default_rng(42)
        close=100*np.cumprod(1+generator.normal(0,.006,600))
        opening=np.r_[close[0],close[:-1]]
        frame=pd.DataFrame(dict(time=np.arange(600)*300,open=opening,close=close,
                                high=np.maximum(close,opening)*1.002,low=np.minimum(close,opening)*.998,
                                volume=generator.uniform(9000,20000,len(close))))
        full=rules.features(frame)
        prefix=rules.features(frame.iloc[:450])
        for parameters in rules.parameterGrid():
            np.testing.assert_allclose(rules.signalScores(full,parameters).to_numpy()[:450],
                                       rules.signalScores(prefix,parameters).to_numpy(),equal_nan=True)

    def testDelayAndExitRequireClosedCandle(self):
        opening=np.full(100,100.)
        close=opening.copy()
        close[12]=103.
        scores=np.full(100,np.nan)
        scores[10]=1.
        normal=research.makeEvents('BTC',opening,close,scores,self.parameters(),0,100,.0005,0)
        stress=research.makeEvents('BTC',opening,close,scores,self.parameters(),0,100,.002,1)
        self.assertEqual(normal[0][:4],(11,-1.,'BTC',13))
        self.assertEqual(stress[0][:4],(12,-1.,'BTC',14))
        self.assertEqual(normal[0][-1],'target')

    def testEntryPriceCap(self):
        opening=np.full(100,100.)
        close=opening.copy()
        scores=np.full(100,np.nan)
        scores[10]=1.
        opening[11]=101.
        self.assertEqual(research.makeEvents('BTC',opening,close,scores,self.parameters(),0,100,.0005,0),[])

    def testBalanceAndCosts(self):
        opening=np.full(100,100.)
        close=opening.copy()
        history={'BTC':dict(opening=opening,close=close)}
        result=research.replay(history,[(10,-1.,'BTC',20,100.,'timeout')],0,100,.0005)
        self.assertLess(result['netPnl'],0)
        self.assertEqual(result['trades'],1)
        self.assertEqual(result['profitFactor'],0.)
        self.assertGreater(result['feesPaid'],0.)
        self.assertEqual(result['reasons'],{'timeout':1})
        json.dumps(result,allow_nan=False)
        expected=rules.positionBudget*((1-.0005)*(1-rules.slippage)*(1-rules.fee)/((1+rules.slippage)*(1+rules.fee))-1)
        self.assertAlmostEqual(result['netPnl'],expected,places=5)

    def testRiskAndActivityFilter(self):
        good=dict(trades=20,maxDrawdownPct=4.,returnPct=5.,profitFactor=1.5,grossProfit=7.)
        bad=dict(good,returnPct=-1.,profitFactor=.9)
        self.assertTrue(research.resultRank(good,good,good,12,10,1.15)['qualified'])
        self.assertFalse(research.resultRank(good,good,bad,12,10,1.15)['qualified'])
        self.assertFalse(research.resultRank(good,good,dict(good,trades=2),12,10,1.15)['qualified'])


if __name__=='__main__':
    unittest.main()
