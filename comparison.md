# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T23:45:23.713000+00:00 | 2027-01-01T23:47:32.271000+00:00 |
| Equity (executable estimate) | 859.28 | 1000.00 |
| Indicative equity (best bid, not executable) | 859.28 | 1000.00 |
| Realized PnL since start | -139.68 | 0.00 |
| Fees since start | 66.52 | 0.00 |
| Closed trades | 83.00 | 0.00 |
| Wins | 17.00 | 0.00 |
| Free balance | 660.32 | 1000.00 |
| Open positions | 1.00 | 0.00 |
| Max drawdown % | 14.15 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -119.81 | +0.00 |
| Fees | +49.76 | +0.00 |
| Closed trades | +64.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -118.17 | +0.00 |
| Indicative equity return % | -12.09 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
