import json
import unittest

import numpy as np

import rotationResearch as research
import rotationRules as rules


class RotationTests(unittest.TestCase):
    def buildHistory(self, days=4):
        count = (days + 1) * 288
        names = ['BTC', 'ETH', 'SOL', 'XRP', 'ADA']
        prices = np.full((count, len(names)), 100.)
        return dict(names=names, opening=prices.copy(), close=prices.copy(),
                    origin=research.epoch('2025-01-01'))

    def testRoundTripCostsAndPositionLimit(self):
        history = self.buildHistory()
        scores = np.ones((len(history['close']) // rules.barsPerHour, 5))
        active = np.ones(len(scores), dtype=bool)
        parameters = dict(family='momentum', horizon=24, regime='none', cadence=2, rankBuffer=2)
        result = research.replay(history, parameters, scores, active, '2025-01-02', '2025-01-03', rules.normalHalfSpread, 0)
        self.assertEqual(result['trades'], rules.maxPositions)
        self.assertLess(result['net'], 0)
        self.assertGreater(result['fees'], 0)
        self.assertGreater(result['maxDrawdownPct'], 0)
        self.assertEqual(result['reasons']['periodEnd'], rules.maxPositions)
        json.dumps(result, allow_nan=False)

    def testRiskOffAndCooldown(self):
        history = self.buildHistory()
        hours = len(history['close']) // rules.barsPerHour
        scores = np.ones((hours, 5))
        active = np.zeros(hours, dtype=bool)
        active[23:26] = True
        parameters = dict(family='momentum', horizon=24, regime='bitcoin', cadence=2, rankBuffer=2)
        result = research.replay(history, parameters, scores, active, '2025-01-02', '2025-01-03', rules.normalHalfSpread, 0)
        self.assertEqual(result['reasons']['marketRiskOff'], rules.maxPositions)
        self.assertEqual(result['trades'], rules.maxPositions)

    def testPriceDelayAndCap(self):
        history = self.buildHistory()
        scores = np.ones((len(history['close']) // rules.barsPerHour, 5))
        active = np.ones(len(scores), dtype=bool)
        history['opening'][1::rules.barsPerHour] *= 1.02
        parameters = dict(family='momentum', horizon=24, regime='none', cadence=2, rankBuffer=2)
        result = research.replay(history, parameters, scores, active, '2025-01-02', '2025-01-03', rules.stressHalfSpread, 1)
        self.assertEqual(result['trades'], 0)
        self.assertGreater(result['rejected'], 0)

    def testNoFutureRankLeakage(self):
        generator = np.random.default_rng(42)
        names = ['BTC', 'ETH', 'SOL']
        prices = 100 * np.cumprod(1 + generator.normal(0, .005, (400, len(names))), axis=0)
        volumes = generator.uniform(150000, 500000, prices.shape)
        full = rules.featureMatrices(prices, volumes, names)
        truncated = rules.featureMatrices(prices[:300], volumes[:300], names)
        for parameters in rules.parameterGrid():
            fullScores, fullMode = rules.rankScores(full, parameters)
            prefixScores, prefixMode = rules.rankScores(truncated, parameters)
            np.testing.assert_array_equal(fullMode[:300], prefixMode)
            np.testing.assert_allclose(fullScores[:300], prefixScores)

    def testSelectionUsesOnlyPrecedingEpisodes(self):
        def metrics(returnPct):
            return dict(returnPct=returnPct, trades=30, maxDrawdownPct=2.)
        first = dict(parameters={'name': 'first'}, episodes=[dict(normal=metrics(5.), stress=metrics(4.)),
                      dict(normal=metrics(5.), stress=metrics(4.)), dict(normal=metrics(-90.), stress=metrics(-90.))])
        second = dict(parameters={'name': 'second'}, episodes=[dict(normal=metrics(-5.), stress=metrics(-4.)),
                       dict(normal=metrics(-5.), stress=metrics(-4.)), dict(normal=metrics(99.), stress=metrics(99.))])
        ranked = research.rankConfigurations([first, second], (0, 1))
        self.assertEqual(ranked[0]['parameters']['name'], 'first')
        self.assertTrue(ranked[0]['qualified'])


if __name__ == '__main__':
    unittest.main()
