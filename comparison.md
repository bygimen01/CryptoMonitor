# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-02T07:05:54.745000+00:00 | 2027-01-02T07:08:37.366000+00:00 |
| Equity (executable estimate) | 840.81 | 1000.00 |
| Indicative equity (best bid, not executable) | 840.81 | 1000.00 |
| Realized PnL since start | -157.13 | 0.00 |
| Fees since start | 74.08 | 0.00 |
| Closed trades | 91.00 | 0.00 |
| Wins | 19.00 | 0.00 |
| Free balance | 42.87 | 1000.00 |
| Open positions | 4.00 | 0.00 |
| Max drawdown % | 16.23 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -137.26 | +0.00 |
| Fees | +57.33 | +0.00 |
| Closed trades | +72.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -136.63 | +0.00 |
| Indicative equity return % | -13.98 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
