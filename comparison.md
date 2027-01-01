# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T15:20:27.080000+00:00 | 2027-01-01T15:22:44.070000+00:00 |
| Equity (executable estimate) | 909.69 | 1000.00 |
| Indicative equity (best bid, not executable) | 909.69 | 1000.00 |
| Realized PnL since start | -87.35 | 0.00 |
| Fees since start | 56.22 | 0.00 |
| Closed trades | 69.00 | 0.00 |
| Wins | 17.00 | 0.00 |
| Free balance | 312.65 | 1000.00 |
| Open positions | 3.00 | 0.00 |
| Max drawdown % | 9.88 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -67.49 | +0.00 |
| Fees | +39.47 | +0.00 |
| Closed trades | +50.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -67.75 | +0.00 |
| Indicative equity return % | -6.93 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
