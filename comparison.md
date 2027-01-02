# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-02T08:45:20.692000+00:00 | 2027-01-02T08:48:37.416000+00:00 |
| Equity (executable estimate) | 835.22 | 1000.00 |
| Indicative equity (best bid, not executable) | 835.22 | 1000.00 |
| Realized PnL since start | -159.51 | 0.00 |
| Fees since start | 75.68 | 0.00 |
| Closed trades | 93.00 | 0.00 |
| Wins | 19.00 | 0.00 |
| Free balance | 40.49 | 1000.00 |
| Open positions | 4.00 | 0.00 |
| Max drawdown % | 16.59 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -139.65 | +0.00 |
| Fees | +58.92 | +0.00 |
| Closed trades | +74.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -142.22 | +0.00 |
| Indicative equity return % | -14.55 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
