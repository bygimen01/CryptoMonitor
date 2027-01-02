# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-02T02:55:11.103000+00:00 | 2027-01-02T02:58:13.626000+00:00 |
| Equity (executable estimate) | 850.02 | 1000.00 |
| Indicative equity (best bid, not executable) | 850.02 | 1000.00 |
| Realized PnL since start | -148.28 | 0.00 |
| Fees since start | 68.90 | 0.00 |
| Closed trades | 85.00 | 0.00 |
| Wins | 17.00 | 0.00 |
| Free balance | 251.72 | 1000.00 |
| Open positions | 3.00 | 0.00 |
| Max drawdown % | 15.02 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -128.41 | +0.00 |
| Fees | +52.14 | +0.00 |
| Closed trades | +66.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -127.42 | +0.00 |
| Indicative equity return % | -13.04 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
