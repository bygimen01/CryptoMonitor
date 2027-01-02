# Multi-regime selection research (2027-01-02)

244 selector/profile configurations across four experiments. None qualified for deployment; no live account changed. This experiment extends the funding research and differs from the existing quarterly selector by using market state, adaptive shadow performance and direction-specific loss brakes at shorter timescales.

Input: BTC, ETH, SOL, BNB, XRP, ADA, DOGE and LINK 1h Binance spot data; BTC, ETH and SOL also have perpetual, mark and actual funding histories. All 16,776 hourly bars per asset from Jan 2025 through Nov 2026 are checked for contiguous UTC coverage. Uses 279 existing funding-study ZIP files and 115 additional spot ZIP files. The funding research downloader includes the actual June 29 2026 mark-price daily archive patch. No synthetic price/funding gap filling.

Common execution: 1000 virtual USDT; up to two positions; spot 300 USDT, short 200 USDT notional with 400 USDT allocated margin, pair 200 USDT spot plus 400 USDT allocated margin. Spot fee 0.20%, futures fee 0.05% per side; 0.10% normal / 0.30% stressed execution friction per side. Closed hourly candles determine signals; next hourly opening prices estimate fills; mark-price highs screen potential liquidation using 1% assumed maintenance. Signed historical funding charged on held positions, estimated using hourly mark open. Positions close at each evaluation period end. No order book execution, exact margin tiers, taxes or outage/latency simulation; hourly close drawdown can understate actual intrabar drawdown. Data for 2026 has already been reused across experiments and is exploratory, not untouched future validation.

Calibration: March–June 2025. Validation: July–December 2025. Retrospective: January–November 2026. A candidate is selected on stressed calibration only for each family, before validation and retrospective. The fixed thresholds are minimum return +1%, +1%, +3%; minimum closed trades 12, 12, 30; max drawdown 15%; positive return excluding best trade; no potential liquidation, in both cost scenarios.

## Experiments

- Multi-regime: 13 modules (spot breakouts, pullback, slow trend, range and relative reversals, tail recovery, funding reversal, two short modules, funding carry). 52 configurations across fixed regime routing, a global rolling selector and a regime-conditioned selector. The shadow modules independently replay stressed fills and selectors use only prior-hour outcomes. Selection scores refresh on six-hour boundaries; context is the latest closed-bar market regime. Contextual scores use completed trade PnL attributed to entry regime. Global scores use trailing marked equity and closed trades. Failed shadow modules are unavailable only after the actual failure hour. Open positions keep entry module.
- Swing: 72 configurations. Longer trend windows, lower turnover, long in bullish markets, optional collateralized shorts in bearish markets, cash/reversal/carry in sideways market, no new positions during panic. Stops and hysteresis keep existing positions independent of selector decisions. The 'spotOnly' result group has no directional shorts; candidate itself uses cash range and no derivatives.
- Adaptive swing: 24 selector configurations and 72 independent stressed shadow swing profiles. Recent 30/60/90-day marked shadow returns and closed trades determine which profile to use every 7 or 30 days. Strict and permissive two-window filters, cash when no selection. Existing positions retain entry profile for exits.
- Side gate: 96 configurations. Direction-specific previous closed-trade PnL from a stressed shadow swing account gates only new positions, not exits. Tests positive confirmation and loss brake, with 30/60/90-day windows. Range cash only.

## Selected candidates, stressed costs

| Method | Mar–Jun 2025 | Jul–Dec 2025 | Jan–Nov 2026 | 2026 trades | 2026 drawdown |
|---|---:|---:|---:|---:|---:|
| Fixed regimes | -46.09% | -9.49% | -61.87% | 199 | 66.13% |
| Global adaptive selector | 0.00% | -1.77% | +3.71% | 15 | 8.43% |
| Contextual adaptive selector | +0.27% | -47.55% | -38.74% | 79 | 40.23% |
| Swing spot only | +6.16% | +14.25% | -15.13% | 39 | 28.80% |
| Swing spot + short | +6.12% | +12.55% | -4.18% | 72 | 25.60% |
| Adaptive swing | +5.57% | -6.37% | -39.62% | 62 | 44.69% |
| Swing direction loss brake | +6.76% | +4.03% | -2.07% | 11 | 10.37% |

The direction loss brake reduces losses relative to the same fixed spot-only swing profile, but reduces trade count too. The global adaptive candidate has positive 2026 results but failed the prior intervals and minimum trade count. No qualification criteria were weakened.

## Reproduce

From repository root, install numpy and pandas if needed, then:

```bash
python fundingResearch/fundingCarryDownload.py
python fundingResearch/multiRegimeDownload.py
python fundingResearch/multiRegimeResearch.py
python fundingResearch/multiRegimeSwing.py
python fundingResearch/multiRegimeAdaptiveSwing.py
python fundingResearch/multiRegimeSideGate.py
```

All result files contain calibration screens for every configuration and full held-out metrics for the selected candidates. Raw exchange ZIPs are not committed; scripts reproduce the archived input. Paper research only.
