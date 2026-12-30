import datetime
import unittest

import selectivePulseMonitor as candidate
import pulseRules
import pulseSelectiveRules


class SelectivePulseTests(unittest.TestCase):
    def balance(self, time, equity, realized, closed=0):
        return dict(timestamp=time,startedAt='2026-12-30T08:00:00+00:00',equity=equity,
                    indicativeEquity=equity,realizedPnl=realized,fees=closed*.8,trades=closed,
                    wins=closed,marketError=None,candleErrors={})

    def testIndependentRules(self):
        rules = candidate.adaptedRules()
        self.assertNotEqual(rules.accountName,pulseRules.accountName)
        self.assertIs(rules.signalScores,pulseSelectiveRules.signalScores)
        self.assertEqual(rules.positionBudget,pulseRules.positionBudget)
        rules.validateParameters(dict(family='dropReversal',sensitivity=.08,target=.05,stop=.06,holdBars=288))
        with self.assertRaises(ValueError):
            rules.validateParameters(pulseRules.parameterGrid()[0])

    def testCommonAnchorIsNotReset(self):
        time='2026-12-30T08:05:00+00:00'
        base=self.balance(time,980.,-20.,10)
        variant=self.balance(time,1000.,0.)
        first=candidate.compare(base,variant,{},candidate.timestamp(time))
        later='2026-12-30T08:10:00+00:00'
        second=candidate.compare(self.balance(later,970.,-30.,11),self.balance(later,1004.,4.,1),
                                 first,candidate.timestamp(later))
        self.assertEqual(second['commonPeriod']['baseline']['equityChange'],-10.)
        self.assertEqual(second['commonPeriod']['candidate']['equityChange'],4.)
        self.assertEqual(second['anchors'],first['anchors'])

    def testUnavailableOrStale(self):
        time='2026-12-30T08:05:00+00:00'
        variant=self.balance(time,1000.,0.)
        result=candidate.compare(None,variant,{},candidate.timestamp(time))
        self.assertIsNone(result['commonPeriod'])
        result=candidate.compare(variant,variant,{},candidate.timestamp(time)+datetime.timedelta(minutes=21))
        self.assertIsNone(result['commonPeriod'])

    def testIndicativeMarkIsExplicitWhenDepthUnavailable(self):
        time='2026-12-30T08:05:00+00:00'
        state=dict(startedAt=time,lastSnapshot=dict(timestamp=time,marketError=None,candleErrors={},
                   quotes={'BTC':{'bid':100.,'bidQuantity':.1,'observedAt':time}},
                   balances={candidate.candidateAccount:dict(cash=800.,equity=None,realizedPnl=0.,
                   feesPaid=.4,closedTrades=0,winningTrades=0,maxDrawdownPct=0.,
                   positions={'BTC':{'quantity':2.}})}))
        result=candidate.summarize(state,candidate.candidateAccount)
        self.assertIsNone(result['equity'])
        self.assertAlmostEqual(result['indicativeEquity'],800+200*(1-.002)*(1-.0005))


if __name__=='__main__':
    unittest.main()
