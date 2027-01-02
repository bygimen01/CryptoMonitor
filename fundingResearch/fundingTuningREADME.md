# Funding tuning, January 2, 2027

Exploratory follow-up to the first funding carry and funding sentiment research. Same Binance archival data through Nov 2026. Data already repeatedly examined, so results are not untouched out-of-sample samples and cannot establish real-money viability.

- Carry grid: 144 policies varying trailing funding (3/7/14 days), entry/exit thresholds, basis threshold, spot allocation 250/350 USDT with fixed 500 USDT isolated margin, and maximum hold (30 days/unbounded).
- Sentiment grid: 72 policies using a relative funding z-score against trailing funding distribution, optional BTC/coin trend filter, recovery threshold and 12/24/72-hour exits.
- Adaptive replay: each policy must have profitable stressed net PnL in both preceding quarters with minimum trades (1 carry, 5 sentiment) and limited drawdown; choose using worst-quarter net. Lock for next quarter or allocate to cash. Continuous virtual cash with fixed positions; close on each quarter boundary. First two quarters train, July 2025–Nov 2026 tests.
- Fixed replay: choose only on first-half 2025 stressed results. Validate second-half 2025 and Jan–Nov 2026 with no further adjustment. Minimum returns 0.5%, 0.5%, 1%; minimum trades 1/1/2 carry or 10/10/20 sentiment; maximum drawdown 10%/15%; no potential liquidation. The lower-friction scenario is hypothetical (0.03%/0.15% per side vs 0.10%/0.30%) with unchanged fees.
- All entries use funding/candle data available before the simulated opening price. Execution timing and funding mark are estimates using 1h data. Funding sampled at actual recorded settlement hours; rates at the current decision hour are not used in entry signals. Liquidation detection uses actual mark highs with assumed maintenance, not exact exchange mechanics.

| Fixed selected profile, stressed | 2025 H1 | 2025 H2 | 2026 Jan–Nov |
|---|---:|---:|---:|
| Carry | +0.015% | -0.406% | -1.112% |
| Sentiment | +6.850% | -9.669% | -15.861% |
| Carry, hypothetical lower friction | +0.204% | +0.540% | +0.040% |

Adaptive carry never qualified a profile and remained 1000 USDT. Adaptive sentiment lost 121.45 USDT (14 closed trades, 1 win), 12.53% drawdown, no qualifying profile in 2026, ending at 878.55 USDT under stress. Normal costs also lost money (891.32 USDT).

Neither family justifies a new paper worker under the qualification rules. No existing worker changes. The fixed carry candidate under lower hypothetical friction has insufficient net return and too few independent trades.

Reproduce from repository root after fundingCarryDownload.py:

```bash
python fundingResearch/fundingAdaptiveResearch.py
python fundingResearch/fundingFixedTuning.py
```
