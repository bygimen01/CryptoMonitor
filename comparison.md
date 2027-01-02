# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-02T04:15:10.706000+00:00 | 2027-01-02T04:18:13.638000+00:00 |
| Equity (executable estimate) | 845.96 | 1000.00 |
| Indicative equity (best bid, not executable) | 845.96 | 1000.00 |
| Realized PnL since start | -149.93 | 0.00 |
| Fees since start | 71.30 | 0.00 |
| Closed trades | 88.00 | 0.00 |
| Wins | 19.00 | 0.00 |
| Free balance | 250.07 | 1000.00 |
| Open positions | 3.00 | 0.00 |
| Max drawdown % | 15.44 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -130.07 | +0.00 |
| Fees | +54.54 | +0.00 |
| Closed trades | +69.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -131.49 | +0.00 |
| Indicative equity return % | -13.45 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
