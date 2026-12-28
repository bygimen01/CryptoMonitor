import unittest

import numpy as np
import pandas as pd

from replay import SpotRule, CarryRule, assetNames, carryAssets, carryEpisode, capital, metrics, spotEpisode, spotFee, futureFee


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.index=pd.date_range('2025-01-01',periods=5,freq='4h',tz='UTC')
        self.spot={field:pd.DataFrame(100.,index=self.index,columns=assetNames) for field in ('open','high','low','close')}
        self.spot['volume']=pd.DataFrame(100000.,index=self.index,columns=assetNames)

    def testSpotSignalAfterClose(self):
        mask=np.zeros((5,len(assetNames)),dtype=bool)
        mask[0,0]=True
        self.spot['open'].iloc[1,0]=101.
        self.spot['close'].iloc[1,0]=106.
        self.spot['open'].iloc[2,0]=107.
        rule=SpotRule('test',mask,mask.astype(float),mask.astype(int),.04,.05,12)
        account=spotEpisode(self.spot,lambda current:rule,1,4,0)
        expected=300*107/101*(1-spotFee)/(1+spotFee)-300
        self.assertAlmostEqual(account['trades'][0]['pnl'],expected)
        self.assertEqual(account['trades'][0]['entryTime'],self.index[1].isoformat())
        self.assertEqual(account['trades'][0]['exitTime'],self.index[2].isoformat())
        self.assertAlmostEqual(account['cash'],capital+expected)
        self.assertAlmostEqual(metrics(account)['net'],expected,places=3)

    def testNoSignalNoTrade(self):
        account=spotEpisode(self.spot,lambda current:None,1,4,.0005)
        self.assertEqual(account['cash'],capital)
        self.assertEqual(len(account['trades']),0)

    def testMatchedCarryFundingAndFees(self):
        columns=len(carryAssets)
        timestamps=self.index.asi8//1000000
        data={field:np.full((5,columns),100.) for field in ('futureOpen','futureClose','markHigh','markClose')}
        data['fundingAt']={asset:np.full(5,.0001 if asset=='BTC' else -.0001) for asset in carryAssets}
        data['fundingMean']={(asset,3):np.full(5,.0001 if asset=='BTC' else -.0001) for asset in carryAssets}
        data['events']={asset:np.empty((0,3)) for asset in carryAssets}
        data['events']['BTC']=np.array([[timestamps[1]+1,.001,100.],[timestamps[2]+1000,.002,110.]])
        for field in ('open','high','low','close'):
            self.spot[field].loc[self.index[2]:,'BTC']=110.
        for field in ('futureOpen','futureClose','markHigh','markClose'):
            data[field][2:,0]=110.
        rule=CarryRule('test',3,.00005,30,-.01)
        account=carryEpisode(self.spot,data,lambda current:rule,1,4,0)
        trade=account['trades'][0]
        qty=120/((1+spotFee)*100)
        funding=qty*110*.002
        self.assertAlmostEqual(account['funding'],funding)
        self.assertAlmostEqual(trade['pnl'],funding-(120-qty*100)-qty*100*futureFee-qty*110*(spotFee+futureFee))
        self.assertEqual(account['marginStress'],0)
        self.assertAlmostEqual(account['cash'],capital+trade['pnl'])


if __name__=='__main__':
    unittest.main()
