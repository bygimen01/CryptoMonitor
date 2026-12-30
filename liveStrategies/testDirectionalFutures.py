import json
import unittest

import numpy as np

import directionalFuturesRules as rules
import directionalFuturesResearch as research
import pairResearch as execution


class DirectionalTests(unittest.TestCase):
    def parameters(self):
        return dict(family='breakout',window=12,regime='coin',holdHours=24,target=.018,stop=.012)

    def history(self,days=3):
        count=288*days
        prices=np.full((count,len(rules.assets)),100.)
        origin=execution.epoch('2025-01-01')
        time=origin*1000+np.arange(count+1,dtype=np.int64)*300000
        return dict(opening=prices.copy(),high=prices.copy(),low=prices.copy(),close=prices.copy(),
                    names=rules.assets,origin=origin,time=time,events=[np.empty((0,3)) for asset in rules.assets])

    def testSignalPrefixParity(self):
        generator=np.random.default_rng(42)
        complete=self.history(40)
        prices=100*np.cumprod(1+generator.normal(0,.002,complete['close'].shape),axis=0)
        complete['close']=prices
        complete['high']=prices*1.001
        complete['low']=prices*.999
        limit=12*700
        prefix={key:complete[key][:limit] for key in ('opening','high','low','close')}
        full=rules.features(complete)
        short=rules.features(prefix)
        for parameters in rules.parameterGrid():
            first=rules.signals(full,parameters)
            second=rules.signals(short,parameters)
            np.testing.assert_array_equal(first['direction'][:700],second['direction'])
            np.testing.assert_allclose(first['score'][:700],second['score'])

    def testShortDirectionAndFunding(self):
        history=self.history()
        history['close'][13,0]=97.
        history['opening'][14,0]=97.
        history['low'][13,0]=97.
        history['events'][0]=np.array([[history['time'][13],.001,97.]])
        leg=execution.openLeg(history,0,-1,12,.0005)
        self.assertLessEqual(leg['quantity']*leg['entryPrice']+leg['entryFee'],rules.legBudget+1e-8)
        result=research.exitTrade(history,leg,12,100,self.parameters(),.0005,0)
        self.assertEqual(result['exitIndex'],14)
        self.assertEqual(result['reason'],'target')
        self.assertGreater(result['profit'],0.)
        self.assertGreater(result['funding'],0.)

    def testStopAndStressDelay(self):
        history=self.history()
        history['close'][13,0]=97.
        history['opening'][14:16,0]=96.
        history['low'][13,0]=97.
        leg=execution.openLeg(history,0,1,12,.0005)
        expected=research.exitTrade(history,leg,12,100,self.parameters(),.0005,0)
        stress=research.exitTrade(history,leg,12,100,self.parameters(),.002,1)
        self.assertEqual(expected['exitIndex'],14)
        self.assertEqual(stress['exitIndex'],15)
        self.assertLess(expected['profit'],0.)
        self.assertLess(stress['profit'],expected['profit'])

    def testMarginStressUsesAdverseCandle(self):
        history=self.history()
        history['high'][13,0]=210.
        leg=execution.openLeg(history,0,-1,12,.0005)
        result=research.exitTrade(history,leg,12,100,self.parameters(),.0005,0)
        self.assertEqual(result['reason'],'marginStress')
        self.assertEqual(result['exitIndex'],14)
        self.assertLess(result['profit'],-rules.legBudget)

    def testIndependentBalanceAndDirection(self):
        history=self.history()
        signal=dict(direction=np.zeros((len(history['close'])//12,len(rules.assets)),dtype=int),
                    score=np.full((len(history['close'])//12,len(rules.assets)),-np.inf))
        signal['direction'][0,:]=[1,-1,1,-1,1,-1]
        signal['score'][0,:]=1.
        result=research.replay(history,signal,self.parameters(),'2025-01-01','2025-01-03',.0005,0)
        self.assertEqual(result['trades'],3)
        self.assertEqual(result['longTrades'],2)
        self.assertEqual(result['shortTrades'],1)
        self.assertLess(result['netPnl'],0.)
        self.assertGreater(result['feesPaid'],0.)
        json.dumps(result,allow_nan=False)


if __name__=='__main__':
    unittest.main()
