import unittest

import numpy as np
import pandas as pd

import tailFrequencyRules as rules


class TailFrequencyTests(unittest.TestCase):
    def frame(self):
        count=1500
        frame=pd.DataFrame(dict(time=np.arange(count,dtype=np.int64)*300+1733011200,open=np.full(count,100.),
                                high=np.full(count,100.1),low=np.full(count,99.9),close=np.full(count,100.),
                                volume=np.full(count,10000.)))
        frame.loc[1197:1199,'volume']=50000.
        frame.loc[1197,'low']=90.
        frame.loc[1199,'close']=98.
        return frame

    def testOnlyClosedAggregateSignals(self):
        frame=self.frame()
        parameters=dict(family='tailFrequency',sensitivity=.08,volumeRatio=3.,target=.02,stop=.08,holdBars=288)
        result=rules.signalScores(rules.features(frame),parameters)
        self.assertTrue(np.isnan(result.iloc[1197]))
        self.assertTrue(np.isnan(result.iloc[1198]))
        self.assertTrue(np.isfinite(result.iloc[1199]))
        for count in (1198,1199,1200,1234):
            prefix=frame.iloc[:count]
            np.testing.assert_allclose(rules.signalScores(rules.features(prefix),parameters).to_numpy(),
                                       result.iloc[:count].to_numpy(),equal_nan=True)

    def testLiveAndHistoricalTimestampParity(self):
        frame=self.frame()
        liveFrame=frame.copy()
        liveFrame['time']=(liveFrame.time+300)*1000
        for parameters in rules.parameterGrid():
            np.testing.assert_allclose(rules.signalScores(rules.features(frame),parameters),
                                       rules.signalScores(rules.features(liveFrame),parameters),equal_nan=True)


if __name__=='__main__':
    unittest.main()
