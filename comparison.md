# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T11:06:01.693000+00:00 | 2027-01-01T11:07:15.184000+00:00 |
| Equity (executable estimate) | 912.38 | 1000.00 |
| Indicative equity (best bid, not executable) | 912.38 | 1000.00 |
| Realized PnL since start | -89.25 | 0.00 |
| Fees since start | 53.42 | 0.00 |
| Closed trades | 66.00 | 0.00 |
| Wins | 14.00 | 0.00 |
| Free balance | 510.75 | 1000.00 |
| Open positions | 2.00 | 0.00 |
| Max drawdown % | 9.88 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -69.39 | +0.00 |
| Fees | +36.66 | +0.00 |
| Closed trades | +47.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -65.07 | +0.00 |
| Indicative equity return % | -6.66 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
