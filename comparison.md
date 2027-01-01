# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T20:55:23.410000+00:00 | 2027-01-01T20:58:23.036000+00:00 |
| Equity (executable estimate) | 893.98 | 1000.00 |
| Indicative equity (best bid, not executable) | 893.98 | 1000.00 |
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
| Indicative equity change | -83.46 | +0.00 |
| Indicative equity return % | -8.54 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
