# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T20:00:55.246000+00:00 | 2027-01-01T20:03:23.049000+00:00 |
| Equity (executable estimate) | 901.01 | 1000.00 |
| Indicative equity (best bid, not executable) | 901.01 | 1000.00 |
| Realized PnL since start | -92.52 | 0.00 |
| Fees since start | 59.01 | 0.00 |
| Closed trades | 72.00 | 0.00 |
| Wins | 17.00 | 0.00 |
| Free balance | 107.48 | 1000.00 |
| Open positions | 4.00 | 0.00 |
| Max drawdown % | 10.00 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -72.66 | +0.00 |
| Fees | +42.25 | +0.00 |
| Closed trades | +53.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -76.44 | +0.00 |
| Indicative equity return % | -7.82 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
