import json
import unittest

import numpy as np

import directionalLimitRules as rules
import directionalLimitResearch as research
import pairResearch as execution


class DirectionalLimitTests(unittest.TestCase):
    def parameters(self):
        return dict(family='breakout',window=48,regime='btc',entryOffset=.005,holdHours=48,target=.03,stop=.02,protect=0.)

    def history(self,days=3):
        count=288*days
        prices=np.full((count,len(rules.assets)),100.)
        origin=execution.epoch('2025-01-01')
        time=origin*1000+np.arange(count+1,dtype=np.int64)*300000
        return dict(opening=prices.copy(),high=prices.copy(),low=prices.copy(),close=prices.copy(),
                    names=rules.assets,origin=origin,time=time,events=[np.empty((0,3)) for asset in rules.assets])

    def signals(self,history):
        signal=dict(direction=np.zeros((len(history['close'])//12,len(rules.assets)),dtype=int),
                    score=np.full((len(history['close'])//12,len(rules.assets)),-np.inf))
        signal['direction'][0,:]=[1,-1,1,-1,1,-1]
        signal['score'][0,:]=1.
        return signal

    def testStrictTradeThroughAndExpiration(self):
        history=self.history()
        history['low'][12:15,0]=[99.50,99.43,99.40]
        history['high'][12:15,1]=[100.50,100.55,100.61]
        self.assertEqual(research.findFill(history,0,1,12,15,99.5,.0008),14)
        self.assertEqual(research.findFill(history,1,-1,12,15,100.5,.0008),14)
        self.assertIsNone(research.findFill(history,0,1,12,14,99.5,.0008))

    def testTargetCannotFillOnEntryBar(self):
        history=self.history()
        history['high'][12,0]=110.
        history['high'][14,0]=104.
        leg=research.fillLeg(0,1,100.)
        result=research.exitTrade(history,leg,12,100,self.parameters(),.0008,.0005,0)
        self.assertEqual(result['exitIndex'],15)
        self.assertEqual(result['reason'],'target')
        self.assertGreater(result['profit'],0.)
        self.assertLessEqual(leg['quantity']*100.+leg['entryFee'],rules.legBudget+1e-8)

    def testShortAndFundingBoundaries(self):
        history=self.history()
        history['low'][14,0]=96.
        history['events'][0]=np.array([[history['time'][12],.001,100.],
                                       [history['time'][13],.001,100.],
                                       [history['time'][15],.001,97.]])
        leg=research.fillLeg(0,-1,100.)
        result=research.exitTrade(history,leg,12,100,self.parameters(),.0008,.0005,0)
        self.assertEqual(result['exitIndex'],15)
        self.assertEqual(result['reason'],'target')
        self.assertAlmostEqual(result['funding'],leg['quantity']*.1)
        self.assertGreater(result['profit'],0.)

    def testStopDelay(self):
        history=self.history()
        history['close'][13,0]=96.
        history['low'][13,0]=96.
        history['opening'][14,0]=96.
        history['opening'][15,0]=95.
        leg=research.fillLeg(0,1,100.)
        normal=research.exitTrade(history,leg,12,100,self.parameters(),.0008,.0005,0)
        stress=research.exitTrade(history,leg,12,100,self.parameters(),.003,.002,1)
        self.assertEqual(normal['exitIndex'],14)
        self.assertEqual(stress['exitIndex'],15)
        self.assertEqual(stress['reason'],'stop')
        self.assertLess(stress['profit'],normal['profit'])

    def testReservedCapitalExpiration(self):
        history=self.history()
        result=research.replay(history,self.signals(history),self.parameters(),'2025-01-01','2025-01-03',.0008,.0005,0)
        self.assertEqual(result['ordersSubmitted'],3)
        self.assertEqual(result['ordersExpired'],3)
        self.assertEqual(result['trades'],0)
        self.assertEqual(result['endingEquity'],1000.)
        self.assertEqual(result['maxDrawdownPct'],0.)

    def testFilledBothDirections(self):
        history=self.history()
        history['low'][12,:]=99.
        history['high'][12,:]=101.
        history['high'][13,:]=104.
        history['low'][13,:]=96.
        result=research.replay(history,self.signals(history),self.parameters(),'2025-01-01','2025-01-03',.0008,.0005,0)
        self.assertEqual(result['ordersFilled'],3)
        self.assertEqual(result['trades'],3)
        self.assertEqual(result['longTrades'],2)
        self.assertEqual(result['shortTrades'],1)
        self.assertGreater(result['netPnl'],0.)
        json.dumps(result,allow_nan=False)


if __name__=='__main__':
    unittest.main()
