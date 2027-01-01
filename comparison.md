# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-01T23:10:23.910000+00:00 | 2027-01-01T23:12:32.271000+00:00 |
| Equity (executable estimate) | 862.78 | 1000.00 |
| Indicative equity (best bid, not executable) | 862.78 | 1000.00 |
| Realized PnL since start | -126.46 | 0.00 |
| Fees since start | 64.94 | 0.00 |
| Closed trades | 80.00 | 0.00 |
| Wins | 17.00 | 0.00 |
| Free balance | 273.54 | 1000.00 |
| Open positions | 3.00 | 0.00 |
| Max drawdown % | 13.76 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -106.59 | +0.00 |
| Fees | +48.19 | +0.00 |
| Closed trades | +61.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -114.67 | +0.00 |
| Indicative equity return % | -11.73 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
