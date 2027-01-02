# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-02T03:30:11.402000+00:00 | 2027-01-02T03:33:13.628000+00:00 |
| Equity (executable estimate) | 847.89 | 1000.00 |
| Indicative equity (best bid, not executable) | 847.89 | 1000.00 |
| Realized PnL since start | -149.93 | 0.00 |
| Fees since start | 70.90 | 0.00 |
| Closed trades | 88.00 | 0.00 |
| Wins | 19.00 | 0.00 |
| Free balance | 450.07 | 1000.00 |
| Open positions | 2.00 | 0.00 |
| Max drawdown % | 15.21 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -130.07 | +0.00 |
| Fees | +54.14 | +0.00 |
| Closed trades | +69.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -129.55 | +0.00 |
| Indicative equity return % | -13.25 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
