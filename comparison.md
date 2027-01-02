# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-02T15:25:45.958000+00:00 | 2027-01-02T15:29:52.872000+00:00 |
| Equity (executable estimate) | 817.89 | 1000.00 |
| Indicative equity (best bid, not executable) | 817.89 | 1000.00 |
| Realized PnL since start | -174.26 | 0.00 |
| Fees since start | 81.65 | 0.00 |
| Closed trades | 101.00 | 0.00 |
| Wins | 20.00 | 0.00 |
| Free balance | 225.74 | 1000.00 |
| Open positions | 3.00 | 0.00 |
| Max drawdown % | 18.21 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -154.40 | +0.00 |
| Fees | +64.89 | +0.00 |
| Closed trades | +82.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -159.56 | +0.00 |
| Indicative equity return % | -16.32 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
