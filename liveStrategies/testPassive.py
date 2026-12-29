import unittest

import numpy as np

import passiveResearch as research
import passiveRules as rules


class PassiveTests(unittest.TestCase):
    def parameters(self):
        return dict(regime='range', entryOffset=.012, cadence=4, target=.012, stop=.018, holdHours=18)

    def testEntryRequiresPenetration(self):
        low = np.array([100., 99., 98.99, 98.8])
        self.assertEqual(research.entryFill(low, 0, 4, 99., .001), 3)
        self.assertIsNone(research.entryFill(low, 0, 4, 99., .003))

    def testExitCannotUseEntryCandle(self):
        high = np.array([110., 100., 102., 100., 100.])
        close = np.full(5, 100.)
        self.assertEqual(research.exitFill(high, close, close, 0, 5, 99., self.parameters(), .0008, .0005)[0], 3)

    def testAmbiguousStopWins(self):
        high = np.array([100., 105., 100., 100., 100.])
        close = np.array([100., 95., 95., 95., 95.])
        self.assertEqual(research.exitFill(high, close, close, 0, 5, 100., self.parameters(), .0008, .0005)[2], 'stop')

    def testReservedCapitalAndFees(self):
        count=288*3
        names=['BTC','ETH','SOL','XRP','ADA']
        prices=np.full((count,len(names)),100.)
        low=prices.copy()
        high=prices.copy()
        low[288] = 98.
        high[289] = 102.
        history=dict(names=names, opening=prices, high=high, low=low, close=prices, origin=research.selection.epoch('2025-01-01'))
        scores=np.full((count//12,len(names)), -np.inf)
        scores[23]=1.
        limits=np.full_like(scores,99.)
        market=np.ones(len(scores),dtype=bool)
        result=research.replay(history,self.parameters(),(limits,scores,market),'2025-01-02','2025-01-03',.0008,.0005)
        self.assertEqual(result['trades'],4)
        self.assertEqual(result['ordersSubmitted'],4)
        self.assertEqual(result['ordersFilled'],4)
        self.assertEqual(result['reasons']['target'],4)
        expected=4*rules.positionBudget*((1+.012)*(1-rules.fee)/(1+rules.fee)-1)
        self.assertAlmostEqual(result['net'],expected,places=5)
        history['low']=prices.copy()
        result=research.replay(history,self.parameters(),(limits,scores,market),'2025-01-02','2025-01-03',.0008,.0005)
        self.assertEqual(result['ordersExpired'],4)
        self.assertEqual(result['fees'],0.)
        self.assertEqual(result['net'],0.)
        self.assertEqual(result['maxDrawdownPct'],0.)

    def testNoFutureSignalLeakage(self):
        generator=np.random.default_rng(42)
        names=['BTC','ETH','SOL']
        prices=100*np.cumprod(1+generator.normal(0,.01,(400,len(names))),axis=0)
        volume=generator.uniform(150000,500000,prices.shape)
        full=rules.featureMatrices(prices,volume,names)
        prefix=rules.featureMatrices(prices[:300],volume[:300],names)
        for parameters in rules.parameterGrid():
            for fullValues,prefixValues in zip(rules.entryOrders(full,parameters),rules.entryOrders(prefix,parameters)):
                np.testing.assert_allclose(fullValues[:300],prefixValues)


if __name__=='__main__':
    unittest.main()
