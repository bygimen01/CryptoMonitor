# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-02T09:20:19.735000+00:00 | 2027-01-02T09:23:37.581000+00:00 |
| Equity (executable estimate) | 839.55 | 1000.00 |
| Indicative equity (best bid, not executable) | 839.55 | 1000.00 |
| Realized PnL since start | -160.29 | 0.00 |
| Fees since start | 76.08 | 0.00 |
| Closed trades | 94.00 | 0.00 |
| Wins | 19.00 | 0.00 |
| Free balance | 239.71 | 1000.00 |
| Open positions | 3.00 | 0.00 |
| Max drawdown % | 16.59 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -140.43 | +0.00 |
| Fees | +59.32 | +0.00 |
| Closed trades | +75.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -137.89 | +0.00 |
| Indicative equity return % | -14.11 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
