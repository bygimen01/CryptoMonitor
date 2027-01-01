# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T02:35:45.033000+00:00 | 2027-01-01T02:36:01.641000+00:00 |
| Equity (executable estimate) | 906.80 | 1000.00 |
| Indicative equity (best bid, not executable) | 906.80 | 1000.00 |
| Realized PnL since start | -89.91 | 0.00 |
| Fees since start | 47.42 | 0.00 |
| Closed trades | 58.00 | 0.00 |
| Wins | 11.00 | 0.00 |
| Free balance | 310.09 | 1000.00 |
| Open positions | 3.00 | 0.00 |
| Max drawdown % | 9.71 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -70.05 | +0.00 |
| Fees | +30.66 | +0.00 |
| Closed trades | +39.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -70.64 | +0.00 |
| Indicative equity return % | -7.23 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
