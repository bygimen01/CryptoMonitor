# Walk-forward asset return models — 2027-01-02

New direction: learn the realized forward gross return per coin, then trade only when predicted gross return exceeds a preset hurdle. Realized replay metrics deduct fees, adverse execution friction, and (for derivatives) actual settlement funding. Eight spot assets BTC, ETH, SOL, BNB, XRP, ADA, DOGE and LINK; derivatives BTC, ETH and SOL. Data covers 2025-01-01 to 2026-12-01 exclusive (16,776 aligned hourly bars). Features include multiple past returns and volatility windows, candle shape, volume and taker-buy imbalance, relative strength, market breadth, BTC regime, drawdown and time-of-day. A feature-prefix invariance check was executed on the first 4,000 observations. Monthly expanding-to-180-day training windows, subsampling every 3h; labels ending at or after retraining boundary purged. No 2026 model selection: candidate policy selected solely on March–June 2025 stress calibration, applied to July–December 2025 validation and Jan–Nov 2026 retrospective. 2026 has been repeatedly viewed and is not an untouched holdout. Monthly retraining rules remain fixed.

45 initial spot configurations: per-asset Ridge, per-asset shallow histogram gradient boosting, shared gradient boosting, and two simple momentum/reversal baselines, crossed with 6/24/72h holding and 0.5/1.0/1.5% forecast hurdle. Three additional modifications (27 spot configurations): model sign consensus, trend/breadth regime gating, and online bias correction from settled historical forecast errors with uncertainty penalty. 36 derivatives configurations: pooled or consensus models, long-only vs long/short, same holding and hurdle grid. Total 108 configurations, 90 model-based and 18 rule baselines, each replayed in two friction scenarios and three periods. Spot 0.20% fee per side, futures 0.05%; normal/stress friction 0.10%/0.30% per side. All orders use one-hour delay beyond next-hour opening, max two positions of up to 300 USDT each, no intentional leverage. Forced close before period ends; hourly close mark drawdown, not tick or order-book simulation. Futures adverse hourly mark range margin check; funding uses realized settlement events. No live trades.

| Selected stress diagnostic | Mar–Jun 2025 | Jul–Dec 2025 | Jan–Nov 2026 | 2026 DD | 2026 trades |
|---|---:|---:|---:|---:|---:|
| Individual Ridge | -1.25% | +0.25% | -1.58% | 3.30% | 5 |
| Individual boosting | -1.34% | -40.01% | -71.60% | 75.36% | 172 |
| Pooled boosting (6h) | +5.29% | -1.55% | +0.10% | 2.42% | 11 |
| Simple momentum | -11.98% | -36.76% | -30.99% | 38.86% | 61 |
| Simple reversal | -12.01% | -11.82% | -24.02% | 32.93% | 68 |
| Consensus (6h) | +9.49% | -0.46% | -0.08% | 3.40% | 7 |
| Consensus (24/72h grid) | +4.12% | -38.95% | -59.30% | 64.35% | 127 |
| Market gate (24/72h grid) | -6.58% | -33.73% | -42.14% | 46.95% | 101 |
| Online correction (24/72h grid) | -6.06% | -18.00% | -21.42% | 26.25% | 62 |
| Futures pooled long | +2.35% | -13.38% | -22.56% | 24.33% | 75 |
| Futures pooled both | -2.40% | -0.004% | -1.84% | 2.96% | 3 |
| Futures consensus long | +8.88% | -12.42% | -32.73% | 36.84% | 71 |
| Futures consensus both | +1.76% | 0% | 0% | 0% | 0 |

Qualification: >= +1/+1/+3% after stressed costs, min 24/36/60 trades, drawdown <=20%, positive net excluding best trade, profit factor >=1.15, no margin breach. No candidate passed. Two training-qualified selected candidates failed later segments. Shared 6h model and 6h consensus reduce losses versus simple rule families but activity and robustness remain insufficient. The pooled +0.10% retrospective result disappears after excluding the best trade. Separate training for each asset performed substantially worse. Never describe these results as projected earnings.

Reproduce: `python fundingResearch/fundingCarryDownload.py`, `python fundingResearch/multiRegimeDownload.py`, then run returnModelResearch.py, returnModelAdaptive.py, returnModelAdaptive.py carryData returnModelAdaptive6Replay.json 6, and returnModelFutures.py from the repository root with the script paths under overnightResearch/2027-01-02. The independent GitHub Actions workflow runs all four evaluations. Existing live paper accounts are unchanged.
