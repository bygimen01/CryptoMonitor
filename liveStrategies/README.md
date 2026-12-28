# Live paper trading

Two independent 1,000 USDT spot-only paper accounts track the documented Dip Rebound 14 and base Tail Bounce 12 strategies across the 27 original research assets on Binance.

Only closed 15-minute candles generate signals. The initial candle history is used exclusively to warm up indicators. An entry must be observed within 120 seconds of the signal; missed entries are logged rather than backfilled at an unavailable historical price. Exits triggered while the worker is offline are executed at the next observed book and recorded with the delay. The worker polls every 60 seconds, subject to API and runner latency.

Paper orders consume the currently observed public order-book depth, with an additional 0.05% modeled slippage and 0.20% fee on each side. Each buy costs 300 USDT including the fee. Each account allows up to three distinct positions; no leverage, averaging, or stop loss. Target exits use the closed-candle price relative to the pre-slippage average market entry price (+4% Dip, +2% Tail); timeouts occur at 12 and 24 hours respectively. The base Tail strategy is used, not the experimental entry price cap. A full-size paper fill requires sufficient observed depth. Exchange orders are never placed. No API credentials are used.

The data branch `live-rebound-strategy-data` contains:
- `liveStrategyState.json`: latest balance, equity, realized/unrealized P&L, maximum drawdown, open positions, indicators, and complete buy/sell/skipped-signal event log.
- `liveStrategyBalances/YYYY-MM-DD.jsonl`: timestamped balance and bid/ask snapshots, including stale/unavailable data flags.

Equity marks open positions at the current best bid, less modeled exit costs; if that bid does not cover the position, equity is unknown rather than invented. Quotes and fills are simulations, not guarantees of executable market orders.

GitHub Actions runs for approximately four hours and restarts on a four-hour schedule with a small overlap to reduce gaps. Concurrency serializes runs. State is written locally every iteration and pushed at startup, on trades/events, every five minutes and at completion. GitHub-hosted scheduling and market APIs can be delayed; monitoring gaps are possible. No historical fills are used to conceal them.

Run a single scan locally with `python liveStrategies/monitor.py --directory paperData`. Run the offline tests with `python liveStrategies/testMonitor.py`.
