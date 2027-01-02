# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-02T13:15:45.945000+00:00 | 2027-01-02T13:19:24.817000+00:00 |
| Equity (executable estimate) | 833.47 | 1000.00 |
| Indicative equity (best bid, not executable) | 833.47 | 1000.00 |
| Realized PnL since start | -164.92 | 0.00 |
| Fees since start | 78.47 | 0.00 |
| Closed trades | 98.00 | 0.00 |
| Wins | 20.00 | 0.00 |
| Free balance | 635.08 | 1000.00 |
| Open positions | 1.00 | 0.00 |
| Max drawdown % | 16.66 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -145.06 | +0.00 |
| Fees | +61.71 | +0.00 |
| Closed trades | +79.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -143.97 | +0.00 |
| Indicative equity return % | -14.73 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
