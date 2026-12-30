import json
import unittest

import numpy as np

import tailLimitResearch as research
import tailLimitRules as rules


class TailLimitTests(unittest.TestCase):
    def parameters(self):
        return dict(family='tailLimit',sensitivity=.08,volumeRatio=3.,entryOffset=.01,positionBudget=200.,
                    target=.025,stop=.06,holdBars=24,protect=.018)

    def prices(self,count=100):
        return {key:np.full(count,100.) for key in ('opening','high','low','close')}

    def testStrictTradeThroughAndExpiry(self):
        low=np.array([100.,99.,98.99,98.8,98.])
        self.assertIsNone(research.entryFill(low,0,3,99.,.001))
        self.assertEqual(research.entryFill(low,0,4,99.,.001),3)
        self.assertIsNone(research.entryFill(low,0,4,99.,.003))

    def testNoTargetFromEntryCandle(self):
        prices=self.prices()
        prices['high'][10]=110.
        prices['high'][12]=104.
        result=research.exitFill(prices,10,100,100.,self.parameters(),.0008,.0005,0)
        self.assertEqual(result,(13,102.49999999999999,'target'))

    def testAmbiguousExitUsesStop(self):
        prices=self.prices()
        prices['high'][11]=105.
        prices['close'][11]=90.
        prices['opening'][12]=92.
        result=research.exitFill(prices,10,100,100.,self.parameters(),.0008,.0005,0)
        self.assertEqual(result[0],12)
        self.assertEqual(result[2],'stop')
        self.assertLess(result[1],92.)

    def testFillCandleAdverseCloseTriggersStopWithDelay(self):
        prices=self.prices()
        prices['close'][10]=90.
        prices['opening'][12]=90.
        result=research.exitFill(prices,10,100,100.,self.parameters(),.003,.002,1)
        self.assertEqual(result[0],12)
        self.assertEqual(result[2],'stop')

    def testProtectionUsesPreviousClosedBars(self):
        prices=self.prices()
        prices['close'][11]=102.
        prices['close'][12]=100.
        prices['opening'][13]=100.5
        result=research.exitFill(prices,10,100,100.,self.parameters(),.0008,.0005,0)
        self.assertEqual(result[0],13)
        self.assertEqual(result[2],'protectedStop')

    def testReservedCapitalFeesAndPositionLimit(self):
        history={asset:self.prices() for asset in ('BTC','ETH','SOL','BNB','XRP')}
        for values in history.values():
            values['low'][10]=98.
            values['high'][12]=103.
        events=[(10,-1.,asset,99.) for asset in history]
        result=research.replay(history,events,self.parameters(),0,100,.0008,.0005,0)
        self.assertEqual(result['ordersSubmitted'],4)
        self.assertEqual(result['ordersFilled'],4)
        self.assertEqual(result['trades'],4)
        self.assertEqual(result['reasons']['target'],4)
        expected=4*200*((1+.025)*(1-rules.fee)/(1+rules.fee)-1)
        self.assertAlmostEqual(result['netPnl'],expected,places=5)
        json.dumps(result,allow_nan=False)
        history={asset:self.prices() for asset in history}
        result=research.replay(history,events,self.parameters(),0,100,.0008,.0005,0)
        self.assertEqual(result['ordersExpired'],4)
        self.assertEqual(result['feesPaid'],0.)
        self.assertEqual(result['maxDrawdownPct'],0.)
        self.assertEqual(result['endingEquity'],1000.)

    def testDelayUsesSignalPriceNotFuturePrice(self):
        prices=self.prices()
        prices['close'][8]=120.
        history={'BTC':prices}
        signals={'BTC':{.08:(np.array([8]),np.array([1.]))}}
        events=research.ordersFor(history,signals,self.parameters(),0,100,1)
        self.assertEqual(events[0][0],10)
        self.assertAlmostEqual(events[0][3],118.8)


if __name__=='__main__':
    unittest.main()
