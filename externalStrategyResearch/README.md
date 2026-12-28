# Published strategy hypotheses: spot screening

Screening date: 2026-12-28. Tested the 27 USDT spot assets from the existing Dip Rebound 14 / Tail Bounce 12 studies using daily and 4-hour historical Binance candles. Daily data span 2024-09-01 through 2026-12-26; four-hour data span 2024-12-01 through 2026-12-26. Daily OHLC and quote turnover were checked against aggregation of the overlapping four-hour source for all assets. This is a practical test of long-only adaptations, not an exact reproduction of the published papers, many of which examine long-short factor portfolios, different assets, and older sample periods.

## Research basis

- [Gerritsen et al., The profitability of technical trading rules in the Bitcoin market (2020)](https://doi.org/10.1016/j.frl.2019.08.011): breakout rules in trending Bitcoin markets.
- [Liu & Tsyvinski, Risks and Returns of Cryptocurrency](https://www.nber.org/papers/w24877) and [Liu, Tsyvinski & Wu, Common Risk Factors in Cryptocurrency](https://www.nber.org/papers/w25882): time-series and cross-sectional momentum.
- [Zaremba et al., Up or down? Short-term reversal, momentum, and liquidity effects in cryptocurrency markets (2021)](https://doi.org/10.1016/j.irfa.2021.101908): daily continuation in the largest liquid coins versus reversal in smaller, less liquid coins.
- [De Nicola, On the Intraday Behavior of Bitcoin (2021)](https://doi.org/10.5195/ledger.2021.213): intraday reversal at one-, two-, and four-hour horizons.
- [Deprez & Frömmel, Are simple technical trading rules profitable in bitcoin markets? (2024)](https://doi.org/10.1016/j.iref.2024.05.003): large-scale screening of technical rules with cost and data-mining controls.
- [Anghel, A reality check on trading rule performance in the cryptocurrency market (2021)](https://doi.org/10.1016/j.frl.2020.101655): positive significant excess returns are uncommon after accounting for costs and multiple testing.
- [Schmeling, Schrimpf & Todorov, Crypto carry (BIS)](https://www.bis.org/publications/working-paper-1087-crypto-carry): potential market-neutral cash-and-carry hypothesis for separate future testing. Not tested here.

## Execution

Both periods are independently initialized at 1000 USDT. Position size is 300 USDT including purchase costs; up to three simultaneous positions (one for BTC-only tests). No borrowing or leverage. The 27-asset rules have a 2m USDT turnover requirement (prior 20 daily bars for daily rankings, current and previous five 4h bars for intraday signals). Entries and exits occur at the next bar open following a closed signal bar; final open positions are marked as liquidated at the last close of the period. Costs include 0.20% fee and either 0.05% or 0.15% simulated slippage per side. Drawdown uses bar-close equity after estimated exit costs. Price gaps, spread, partial fills, and intrabar drawdown are not fully represented; positions are not compounded and can be missed when cash falls below 300 USDT.

## Rules

| Name | Entry | Exit |
|---|---|---|
| Donchian20/10 | Daily close breaks prior 20-day high; rank depth | Close below previous 10-day low |
| SMA20Trend | Daily close crosses above 20-day average and mean is rising versus five days earlier | Close below 20-day mean |
| WeeklyMomentum7 | Weekly rebalance into three positive 7-day leaders | No longer qualifies among leaders |
| LiquidDailyMomentum | Three positive daily leaders among ten largest by additional turnover filter | No longer qualifies at daily rebalance |
| AltDailyReversal | Up to three daily losers down at least 3%, excluding top ten by turnover | No longer qualifies at daily rebalance |
| ShockReversal4h | 4h fall at least 3% and 2.5 trailing standard deviations | Close +2%, -4%, or 12 hours |
| TrendPullback4h | Close crosses EMA20 above rising EMA50, BTC above EMA50 | Close +4%, -3%, below EMA50, or 24h |
| SqueezeBreakout4h | Low prior channel width relative to 120-bar history, breakout beyond prior 20-bar high with volume >1.5 times prior average | Close -4%, below previous 10-bar low, or 72h |
| BTC-SMA20/BTC-SMA50 | Buy only BTC if daily close above moving average | Close below it |
| BTC-Donchian20/10 | Buy only BTC if daily close above prior 20-day high | Close below prior 10-day low |

BTC-only strategies do not use the universe liquidity filter.

## Results

See [daily summary](results/summary.csv), [intraday summary](results/intradaySummary.csv) and [BTC-only summary](results/bitcoinSummary.csv). With default costs, all eight multi-asset rules lost money in both annual periods. BTC-SMA50 was the only tested candidate positive in both years: +8.14 USDT (2025) and +42.60 USDT (2026 through Dec 26), with daily-close maximum drawdown of 5.39% and 6.11%. At higher execution costs these gains fell to +0.33 and +36.52 USDT. Only two trades were profitable in each annual sample. It has not been validated on independent future data and is not a robust winner. Existing Dip Rebound and Tail Bounce rules and live workers are unchanged.

## Reproduce

From repository root using Python with numpy and pandas, run the two one-time download scripts only when their input files are missing, then run the test scripts:

```bash
python externalStrategyResearch/downloadDaily.py
python externalStrategyResearch/downloadFourHour.py
python externalStrategyResearch/backtest.py --directory externalStrategyResearch/dailyInput
python externalStrategyResearch/intraday.py --directory externalStrategyResearch/fourHourInput
python externalStrategyResearch/bitcoin.py --directory externalStrategyResearch/dailyInput
```

The test programs also accept `--directory ../history/cachedMarketData --fromCache` to aggregate the project's existing 5-minute market-data-cache branch without additional exchange requests. The published daily downloads include three extra warmup months; the BTC-SMA50 run in cache mode will differ early in 2025 if the existing cache starts in December 2024. Other daily rules require no more than 25 days of warmup, and intraday input starts in December in both modes. Raw data is not duplicated on master because the historical candles already have their own repository branch.
