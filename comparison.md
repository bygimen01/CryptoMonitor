# Paper trading comparison

All balances are virtual USDT. No real orders.

| Metric | Intraday Pulse 5m | Intraday Selective Sweep 5m |
|---|---:|---:|
| Snapshot UTC | 2027-01-02T15:30:45.954000+00:00 | 2027-01-02T15:34:52.877000+00:00 |
| Equity (executable estimate) | 817.79 | 1000.00 |
| Indicative equity (best bid, not executable) | 817.79 | 1000.00 |
| Realized PnL since start | -174.26 | 0.00 |
| Fees since start | 82.05 | 0.00 |
| Closed trades | 101.00 | 0.00 |
| Wins | 20.00 | 0.00 |
| Free balance | 25.74 | 1000.00 |
| Open positions | 4.00 | 0.00 |
| Max drawdown % | 18.23 | 0.00 |

## Matched-period comparison

Reference timestamps: 2026-12-30T08:30:45.470000+00:00 / 2026-12-30T08:31:06.593000+00:00.

| Change | Original | Selective |
|---|---:|---:|
| Realized PnL | -154.40 | +0.00 |
| Fees | +65.29 | +0.00 |
| Closed trades | +82.00 | +0.00 |
| Executable equity change | n/a | +0.00 |
| Indicative equity change | -159.65 | +0.00 |
| Indicative equity return % | -16.33 | +0.00 |

Indicative equity uses best bid without depth; not executable valuation. Actual equity remains null when full liquidation is not confirmed.
