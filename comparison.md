# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T15:00:27.331000+00:00 | 2027-01-01T15:02:44.038000+00:00 |
| Equity (executable estimate) | 907.94 | 1000.00 |
| Indicative equity (best bid, not executable) | 907.94 | 1000.00 |
| Realized PnL since start | -87.36 | 0.00 |
| Fees since start | 55.82 | 0.00 |
| Closed trades | 68.00 | 0.00 |
| Wins | 16.00 | 0.00 |
| Free balance | 112.64 | 1000.00 |
| Open positions | 4.00 | 0.00 |
| Max drawdown % | 9.88 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -67.50 | +0.00 |
| Fees | +39.06 | +0.00 |
| Closed trades | +49.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -69.50 | +0.00 |
| Indicative equity return % | -7.11 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
