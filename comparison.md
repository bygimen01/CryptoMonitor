# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T23:25:23.457000+00:00 | 2027-01-01T23:27:32.278000+00:00 |
| Equity (executable estimate) | 862.41 | 1000.00 |
| Indicative equity (best bid, not executable) | 862.41 | 1000.00 |
| Realized PnL since start | -126.46 | 0.00 |
| Fees since start | 65.34 | 0.00 |
| Closed trades | 80.00 | 0.00 |
| Wins | 17.00 | 0.00 |
| Free balance | 73.54 | 1000.00 |
| Open positions | 4.00 | 0.00 |
| Max drawdown % | 13.88 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -106.59 | +0.00 |
| Fees | +48.59 | +0.00 |
| Closed trades | +61.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -115.03 | +0.00 |
| Indicative equity return % | -11.77 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
