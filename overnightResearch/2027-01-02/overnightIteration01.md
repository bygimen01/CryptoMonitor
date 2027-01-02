# Night research — iteration 01

Date: 2027-01-02, started before 03:00 Europe/Warsaw. Existing baseline commit: 5b5499dd817120b33167a24ae8c1998acd4798ce (244 multi-regime profiles, no new live worker).

## New direction: cross-exchange funding spread

Bybit official funding and mark kline historical endpoints are documented at:
- https://bybit-exchange.github.io/docs/v5/market/history-fund-rate
- https://bybit-exchange.github.io/docs/v5/market/mark-kline

Requests for historical BTCUSDT funding and hourly perpetual klines on api.bybit.com returned HTTP 403 (site unavailable); public.bybit.com also returned 403. The api.bybit.eu funding endpoint returned HTTP 200 but Bybit retCode 10001, Symbol Invalid. No reliable paired historical Bybit funding and executable prices were obtained. No cross-exchange profitability estimate or synthetic rates. Future iterations may use an independently accessible official archive or a different exchange with verified historical settlement timestamps and price data.

## Executed: taker flow and spot/perpetual divergence

Actual Binance January 2025–November 2026 archival hourly OHLC and signed taker-buy quote volume (columns 7 and 10), eight spot assets, three with perpetual data. Complete aligned 16,776 hourly rows per market/asset. No price/funding gap filling. 72 configurations: 3 signal families, 2 thresholds, 2 volume ratios, 2 trend gates, 3 predefined exits. 1000 virtual USDT, 300 fixed spot position budget, max 2 positions, 0.20% fees each side, normal 0.10% and stressed 0.30% per-side friction. Candle-close signals enter next-hour opening prices; adverse fill cap, stops/targets/timeouts on closed candles. No order book or intrahour execution; 2026 already used repeatedly and is retrospective. Predeclared minimum +1%, +1%, +3% and 12/12/30 trades, max close drawdown 15%, net positive excluding best trade. Selected on calibration only; no paper candidate passed.

| Selected diagnostic (stress) | Feb–Jun 2025 | Jul–Dec 2025 | Jan–Nov 2026 | 2026 trades | 2026 drawdown |
|---|---:|---:|---:|---:|---:|
| Flow continuation | +2.54% | -6.64% | -25.21% | 52 | 27.44% |
| Sell absorption | +0.11% | -2.78% | -2.80% | 3 | 2.80% |
| Spot/perpetual divergence | +2.82% | -5.23% | -21.33% | 36 | 25.85% |

Reproduce from repository root after fundingResearch/fundingCarryDownload.py and fundingResearch/multiRegimeDownload.py:
```bash
python overnightResearch/2027-01-02/overnightFlowResearch.py
```

Source: https://data.binance.vision/; filled with public historical archives as described in fundingResearch. Full numeric results in overnightFlowResults.json. No live accounts or workflows modified.

## Next iteration

Prioritize genuinely different hypothesis, not a rescan of the 72 flow settings or the already rejected multi-regime/funding grids. Candidate research: verified cross-venue funding spread if paired data access exists; otherwise time-of-day liquidity-conditioned breakout/pullback with actual 5m candles, conservative execution/no lookahead and measurement of per-asset signal stability. Keep 10 live paper accounts unchanged; add independent candidate only if it passes objective checks.
