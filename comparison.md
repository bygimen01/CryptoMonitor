# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-02T15:15:46.176000+00:00 | 2027-01-02T15:19:52.875000+00:00 |
| Equity (executable estimate) | 823.91 | 1000.00 |
| Indicative equity (best bid, not executable) | 823.91 | 1000.00 |
| Realized PnL since start | -169.88 | 0.00 |
| Fees since start | 81.26 | 0.00 |
| Closed trades | 100.00 | 0.00 |
| Wins | 20.00 | 0.00 |
| Free balance | 30.12 | 1000.00 |
| Open positions | 4.00 | 0.00 |
| Max drawdown % | 17.62 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -150.02 | +0.00 |
| Fees | +64.50 | +0.00 |
| Closed trades | +81.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -153.53 | +0.00 |
| Indicative equity return % | -15.71 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
