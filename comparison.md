# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T06:25:33.576000+00:00 | 2027-01-01T06:26:29.470000+00:00 |
| Equity (executable estimate) | 906.01 | 1000.00 |
| Indicative equity (best bid, not executable) | 906.01 | 1000.00 |
| Realized PnL since start | -92.57 | 0.00 |
| Fees since start | 50.21 | 0.00 |
| Closed trades | 61.00 | 0.00 |
| Wins | 11.00 | 0.00 |
| Free balance | 107.43 | 1000.00 |
| Open positions | 4.00 | 0.00 |
| Max drawdown % | 9.88 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -72.70 | +0.00 |
| Fees | +33.45 | +0.00 |
| Closed trades | +42.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -71.43 | +0.00 |
| Indicative equity return % | -7.31 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
