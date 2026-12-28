import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import bestRiskMonitor as best
import selectorMonitor as selector

class BestRiskTests(unittest.TestCase):
    def setUp(self):
        self.original=(selector.accountName,selector.live.size,selector.configuration)
        best.configure()
        self.boundary=selector.parseTime('2026-12-28T20:00:00+00:00')
        self.policy=dict(schemaVersion=1,status='fixed',selected=best.strategy,positionBudget=400.,effectiveFrom='2026-12-28T19:00:00+00:00')

    def tearDown(self):
        selector.accountName,selector.live.size,selector.configuration=self.original

    def testIndependentFixedBudget(self):
        state=selector.initialState()
        selector.updatePolicy(state,self.policy,self.boundary)
        candidates={'Dip Rebound 14':[],'Tail Bounce 12':[(.13,asset,self.boundary,100.) for asset in ('BTC','ETH','SOL')]}
        book={'asks':[['100','100']],'bids':[['103','100']],'lastUpdateId':1}
        def quote(asset):
            return book,self.boundary+500
        with patch.object(selector.live,'nowMs',return_value=self.boundary+500):
            selector.openPositions(state,candidates,quote,set())
        ledger=state['accounts'][best.accountName]
        self.assertEqual(len(ledger['positions']),2)
        self.assertEqual(ledger['cash'],200)
        self.assertEqual(ledger['positions']['BTC']['cashSpent'],400)
        self.assertEqual(state['events'][-1]['reason'],'insufficient cash')
        selector.markExit(state,'BTC',(self.boundary+selector.live.barMs,100,104,99,103,1))
        selector.closePositions(state,lambda asset:(book,self.boundary+selector.live.barMs+500),self.boundary+selector.live.barMs+500)
        self.assertEqual(ledger['closedTrades'],1)
        self.assertGreater(ledger['realizedPnl'],0)

    def testFixedPolicyDoesNotExpireQuarterly(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/best.policyFile
            path.write_text(json.dumps(self.policy))
            self.assertEqual(best.readPolicy(path,selector.parseTime('2027-01-02T00:00:00+00:00'))['selected'],best.strategy)
            path.write_text(json.dumps(dict(self.policy,positionBudget=300)))
            self.assertEqual(best.readPolicy(path,self.boundary)['selected'],'CASH')


if __name__=='__main__':
    unittest.main()
