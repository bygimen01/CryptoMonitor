import datetime
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import monitor
import selectorMonitor as selector


class SelectorTests(unittest.TestCase):
    def setUp(self):
        quarter=datetime.datetime(2026,10,1,tzinfo=datetime.timezone.utc)
        self.boundary=int((quarter+datetime.timedelta(days=10)).timestamp()*1000)
        self.policy=dict(schemaVersion=1,status='validated',selected='Tail Bounce 12 priceCap',positionBudget=300,
                         quarterStart=quarter.isoformat(),validUntil=datetime.datetime(2027,1,1,tzinfo=datetime.timezone.utc).isoformat(),
                         trainedFrom=(quarter-datetime.timedelta(days=180)).isoformat(),trainedThrough=quarter.isoformat())

    def testPolicyValidation(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'selectorPolicy.json'
            self.assertEqual(selector.readPolicy(path,self.boundary)['selected'],'CASH')
            path.write_text(json.dumps(self.policy))
            self.assertEqual(selector.readPolicy(path,self.boundary)['selected'],self.policy['selected'])
            expired=selector.parseTime(self.policy['validUntil'])
            self.assertEqual(selector.readPolicy(path,expired)['status'],'expired')
            path.write_text(json.dumps(dict(self.policy,trainedThrough=self.policy['validUntil'])))
            self.assertEqual(selector.readPolicy(path,self.boundary)['status'],'invalid')

    def testCapAndPreservedExit(self):
        state=selector.initialState()
        selector.updatePolicy(state,self.policy,self.boundary)
        signals={'Dip Rebound 14':[],'Tail Bounce 12':[(.13,'BTC',self.boundary,100.)]}
        book={'asks':[['101','20']],'bids':[['103','20']],'lastUpdateId':1}
        def quote(asset):
            return book,self.boundary+500
        with patch.object(monitor,'nowMs',return_value=self.boundary+500):
            selector.openPositions(state,signals,quote,set())
            ledger=state['accounts'][selector.accountName]
            self.assertEqual(ledger['cash'],1000)
            self.assertEqual(state['events'][-1]['reason'],'Price cap exceeded')
            book['asks']=[['100','20']]
            selector.openPositions(state,signals,quote,set())
            self.assertEqual(ledger['cash'],700)
            self.assertEqual(ledger['positions']['BTC']['strategy'],'Tail Bounce 12 priceCap')
        selector.updatePolicy(state,dict(self.policy,selected='Dip Rebound 14'),self.boundary+monitor.barMs)
        selector.markExit(state,'BTC',(self.boundary+monitor.barMs,100,104,99,103,1))
        self.assertEqual(ledger['positions']['BTC']['pendingExit']['reason'],'target')
        def laterQuote(asset):
            return book,self.boundary+monitor.barMs+500
        selector.closePositions(state,laterQuote,self.boundary+monitor.barMs+500)
        self.assertEqual(ledger['closedTrades'],1)
        self.assertGreater(ledger['realizedPnl'],0)
        self.assertFalse(ledger['positions'])

    def testCashAndExpiredPolicy(self):
        state=selector.initialState()
        selector.updatePolicy(state,dict(self.policy,selected='CASH'),self.boundary)
        signals={'Dip Rebound 14':[(.13,'BTC',self.boundary,100.)],'Tail Bounce 12':[(.13,'BTC',self.boundary,100.)]}
        selector.openPositions(state,signals,lambda asset:self.fail('Unexpected book request'),set())
        self.assertEqual(state['accounts'][selector.accountName]['cash'],1000)
        selector.updatePolicy(state,self.policy,self.boundary)
        with patch.object(monitor,'nowMs',return_value=selector.parseTime(self.policy['validUntil'])):
            selector.openPositions(state,signals,lambda asset:self.fail('Unexpected book request'),set())
        self.assertEqual(state['events'][-1]['reason'],'policy expired')


if __name__=='__main__':
    unittest.main()
