import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import selectorMonitor as selector
import tail14PanicMonitor as worker


class Tail14PanicTests(unittest.TestCase):
    def setUp(self):
        self.original=(selector.accountName,selector.live.size,selector.configuration,selector.policyRules,selector.live.updateIndicator,selector.openPositions)
        worker.configure()
        self.boundary=selector.parseTime('2027-01-02T01:00:00+00:00')

    def tearDown(self):
        selector.accountName,selector.live.size,selector.configuration,selector.policyRules,selector.live.updateIndicator,selector.openPositions=self.original

    def testBudgetSynchronization(self):
        indicator=dict(lastClose=self.boundary,recentCloses=[100.]*16+[97.])
        self.assertEqual(worker.budgetForSignal(indicator,self.boundary),200.)
        self.assertIsNone(worker.budgetForSignal(indicator,self.boundary+selector.live.barMs))
        indicator['recentCloses'][-1]=99.
        self.assertEqual(worker.budgetForSignal(indicator,self.boundary),100.)

    def testIndependentEntries(self):
        state=selector.initialState()
        state['policy']=worker.policy
        state['indicators']['BTC']=dict(lastClose=self.boundary,recentCloses=[100.]*16+[97.])
        candidates={'Tail Bounce 12':[(.15,asset,self.boundary,100.) for asset in ('BTC','ETH','SOL','ADA')]}
        book={'asks':[['100','100']],'bids':[['103','100']],'lastUpdateId':1}
        with patch.object(selector.live,'nowMs',return_value=self.boundary+500):
            worker.openPositions(state,candidates,lambda asset:(book,self.boundary+500),set())
        ledger=state['accounts'][worker.accountName]
        self.assertEqual(len(ledger['positions']),3)
        self.assertEqual(ledger['cash'],400.)
        self.assertTrue(all(position['cashSpent']==200. for position in ledger['positions'].values()))
        self.assertEqual(selector.live.size,200.)

    def testMissingHistorySkips(self):
        state=selector.initialState()
        state['policy']=worker.policy
        worker.openPositions(state,{'Tail Bounce 12':[(.15,'ETH',self.boundary,100.)]},lambda asset:self.fail('Unexpected book request'),set())
        self.assertEqual(state['accounts'][worker.accountName]['cash'],1000.)
        self.assertEqual(state['events'][-1]['reason'],'Missing synchronized BTC history')

    def testFrozenPolicy(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/worker.policyFile
            path.write_text(json.dumps(worker.policy))
            self.assertEqual(worker.readPolicy(path,self.boundary)['selected'],worker.strategy)
            path.write_text(json.dumps(dict(worker.policy,panicPositionBudget=500.)))
            self.assertEqual(worker.readPolicy(path,self.boundary)['selected'],'CASH')


if __name__=='__main__':
    unittest.main()
