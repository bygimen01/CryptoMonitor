# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-02T00:20:23.882000+00:00 | 2027-01-02T00:22:32.438000+00:00 |
| Equity (executable estimate) | 857.01 | 1000.00 |
| Indicative equity (best bid, not executable) | 857.01 | 1000.00 |
| Realized PnL since start | -139.68 | 0.00 |
| Fees since start | 66.92 | 0.00 |
| Closed trades | 83.00 | 0.00 |
| Wins | 17.00 | 0.00 |
| Free balance | 460.32 | 1000.00 |
| Open positions | 2.00 | 0.00 |
| Max drawdown % | 14.30 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -119.81 | +0.00 |
| Fees | +50.16 | +0.00 |
| Closed trades | +64.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -120.43 | +0.00 |
| Indicative equity return % | -12.32 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
