# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T22:05:24.017000+00:00 | 2027-01-01T22:07:32.264000+00:00 |
| Equity (executable estimate) | 873.59 | 1000.00 |
| Indicative equity (best bid, not executable) | 873.59 | 1000.00 |
| Realized PnL since start | -122.29 | 0.00 |
| Fees since start | 64.55 | 0.00 |
| Closed trades | 79.00 | 0.00 |
| Wins | 17.00 | 0.00 |
| Free balance | 77.71 | 1000.00 |
| Open positions | 4.00 | 0.00 |
| Max drawdown % | 13.12 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -102.42 | +0.00 |
| Fees | +47.79 | +0.00 |
| Closed trades | +60.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -103.85 | +0.00 |
| Indicative equity return % | -10.63 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
