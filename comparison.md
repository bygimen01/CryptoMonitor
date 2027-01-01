# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T21:05:23.411000+00:00 | 2027-01-01T21:08:23.010000+00:00 |
| Equity (executable estimate) | 894.31 | 1000.00 |
| Indicative equity (best bid, not executable) | 894.31 | 1000.00 |
| Realized PnL since start | -96.03 | 0.00 |
| Fees since start | 59.80 | 0.00 |
| Closed trades | 73.00 | 0.00 |
| Wins | 17.00 | 0.00 |
| Free balance | 103.97 | 1000.00 |
| Open positions | 4.00 | 0.00 |
| Max drawdown % | 10.63 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -76.17 | +0.00 |
| Fees | +43.05 | +0.00 |
| Closed trades | +54.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -83.13 | +0.00 |
| Indicative equity return % | -8.50 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
