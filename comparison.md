# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-02T12:10:20.111000+00:00 | 2027-01-02T12:14:24.803000+00:00 |
| Equity (executable estimate) | 836.36 | 1000.00 |
| Indicative equity (best bid, not executable) | 836.36 | 1000.00 |
| Realized PnL since start | -162.49 | 0.00 |
| Fees since start | 78.07 | 0.00 |
| Closed trades | 97.00 | 0.00 |
| Wins | 20.00 | 0.00 |
| Free balance | 437.51 | 1000.00 |
| Open positions | 2.00 | 0.00 |
| Max drawdown % | 16.59 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -142.63 | +0.00 |
| Fees | +61.32 | +0.00 |
| Closed trades | +78.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -141.08 | +0.00 |
| Indicative equity return % | -14.43 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
