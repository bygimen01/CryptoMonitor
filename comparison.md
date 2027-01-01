# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T02:45:45.078000+00:00 | 2027-01-01T02:46:02.002000+00:00 |
| Equity (executable estimate) | 907.54 | 1000.00 |
| Indicative equity (best bid, not executable) | 907.54 | 1000.00 |
| Realized PnL since start | -90.80 | 0.00 |
| Fees since start | 47.82 | 0.00 |
| Closed trades | 59.00 | 0.00 |
| Wins | 11.00 | 0.00 |
| Free balance | 509.20 | 1000.00 |
| Open positions | 2.00 | 0.00 |
| Max drawdown % | 9.71 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -70.94 | +0.00 |
| Fees | +31.06 | +0.00 |
| Closed trades | +40.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -69.90 | +0.00 |
| Indicative equity return % | -7.15 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
