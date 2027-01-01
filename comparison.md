# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T10:11:01.301000+00:00 | 2027-01-01T10:12:15.181000+00:00 |
| Equity (executable estimate) | 907.23 | 1000.00 |
| Indicative equity (best bid, not executable) | 907.23 | 1000.00 |
| Realized PnL since start | -92.47 | 0.00 |
| Fees since start | 53.01 | 0.00 |
| Closed trades | 65.00 | 0.00 |
| Wins | 13.00 | 0.00 |
| Free balance | 307.53 | 1000.00 |
| Open positions | 3.00 | 0.00 |
| Max drawdown % | 9.88 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -72.61 | +0.00 |
| Fees | +36.26 | +0.00 |
| Closed trades | +46.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -70.21 | +0.00 |
| Indicative equity return % | -7.18 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
