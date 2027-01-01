# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T13:00:27.160000+00:00 | 2027-01-01T13:02:15.194000+00:00 |
| Equity (executable estimate) | 911.48 | 1000.00 |
| Indicative equity (best bid, not executable) | 911.48 | 1000.00 |
| Realized PnL since start | -87.36 | 0.00 |
| Fees since start | 55.42 | 0.00 |
| Closed trades | 68.00 | 0.00 |
| Wins | 16.00 | 0.00 |
| Free balance | 312.64 | 1000.00 |
| Open positions | 3.00 | 0.00 |
| Max drawdown % | 9.88 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -67.50 | +0.00 |
| Fees | +38.67 | +0.00 |
| Closed trades | +49.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -65.97 | +0.00 |
| Indicative equity return % | -6.75 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
