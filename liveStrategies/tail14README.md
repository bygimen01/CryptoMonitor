# Tail Bounce 14 priceCap 400

A fixed independent paper-only candidate selected from 15 entry/exit/allocation profiles on both 2025 halves, using normal and stressed costs. The 2026 interval is reused retrospective data, not a new independent holdout.

The threshold rises from 12% to 14%; other original entry conditions remain (15-minute closed candle, 12-hour peak, recovery and 3x turnover). Starting capital: 1,000 USDT, 400 USDT total cost per position, maximum two assets, no leverage. Enter only if the simulated depth-weighted buy price plus slippage is at most 0.5% beyond the signal close. Exit after a confirmed +2% close or 24 hours; no stop-loss. The stricter signal is independently de-duplicated rather than filtered from 12% signals.

In the 2026 retrospective normal replay, net PnL was +109.61 USDT (19 trades, 9.49% marked drawdown) versus +165.45 USDT (28 trades, 13.15%) for Tail Bounce 12 400. Under a five-minute delay and 0.30% combined half-spread/slippage per side, net PnL was +78.80 USDT (16 trades, 7.20% drawdown) versus +76.26 USDT (21 trades, 13.32%). Both models include a 0.20% fee per side. These are sample-dependent results; the candidate trades infrequently and has substantial single-day exposure in 2025.

Live paper state and balance history are in [live-tail14-data](https://github.com/bygimen01/CryptoMonitor/tree/live-tail14-data), with frozen policy tail14Policy.json. Existing workers are unchanged. No real orders or keys. [Full research results](https://github.com/bygimen01/CryptoMonitor/blob/tail-exit-research/tailExitReport.json).
