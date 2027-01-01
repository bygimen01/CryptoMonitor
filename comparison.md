# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T00:22:42.158000+00:00 | 2027-01-01T00:25:34.480000+00:00 |
| Equity (executable estimate) | 908.82 | 1000.00 |
| Indicative equity (best bid, not executable) | 908.82 | 1000.00 |
| Realized PnL since start | -88.46 | 0.00 |
| Fees since start | 47.02 | 0.00 |
| Closed trades | 57.00 | 0.00 |
| Wins | 11.00 | 0.00 |
| Free balance | 111.54 | 1000.00 |
| Open positions | 4.00 | 0.00 |
| Max drawdown % | 9.71 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -68.59 | +0.00 |
| Fees | +30.26 | +0.00 |
| Closed trades | +38.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -68.62 | +0.00 |
| Indicative equity return % | -7.02 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
