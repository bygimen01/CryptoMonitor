# Event-pattern learning — 2027-01-02

A new training target instead of broad price prediction: recognize the realized net outcome of a specific market event. Four deterministic closed-candle patterns (rebound after decline, breakout, trend pullback, abnormal-volume shock); for perpetuals the four mirrored short patterns are added. Eight spot assets, three perpetual assets, hourly real Binance archives from Jan 2025 through Nov 2026. 12,671 spot and 8,721 futures event records, overlapping events are not independent trades. Prior return-model feature set (29 features), pattern flags and asset identity. Signal after close, execution at open two hours after signal candle's opening, one-hour delay beyond next open. Triple exit policies: target/stop/max hold 1.8%/1.2%/12h, 3.5%/2%/36h, 5.5%/3%/72h. Targets/stops are checked at the closed price and filled at next opening, not idealized limit prices. Fees and adverse friction per side: spot 0.20%, futures 0.05%, plus 0.10% normal or 0.30% stress; actual settlement funding for derivatives. Max two positions at up to 300 USDT, adaptive sizing alternative, no intentional leverage. Hourly close drawdown and adverse mark range check; no tick/order book execution simulation.

Training is monthly on trailing up-to-180-day event records with outcomes completed strictly before retraining. First approach: logistic, shallow gradient boosting, separate pattern models and consensus estimate probability of actual positive net outcome; convert probabilities into expected PnL using training pattern-specific average win/loss. Also compare historical pattern-average and unfiltered controls. Second modification: mirror short patterns on futures. Third: direct regression of actual net outcome on event data (Ridge, boosting, conservative agreement) for both venues. 93 spot classification/control configurations, 93 futures classification/control, 108 direct net-return profiles = 294. Each in normal/stress and three chronological reset periods. Candidate parameters chosen on March–June 2025 stress calibration only, with July–December 2025 and Jan–Nov 2026 subsequent replay. 2026 is retrospective and repeatedly used, not a new independent holdout. Minimum +1/+1/+3% after costs, 24/36/60 trades, drawdown <=20%, PnL excluding best trade positive, PF >=1.15; no adverse margin breach. No configuration passed.

| Selected stress diagnostic | Mar–Jun 2025 | Jul–Dec 2025 | Jan–Nov 2026 | 2026 DD | 2026 trades |
|---|---:|---:|---:|---:|---:|
| Spot logistic | -7.23% | +2.11% | 0% | 0% | 0 |
| Spot separate-pattern classifier | -6.03% | -3.67% | -5.95% | 7.47% | 21 |
| Spot boost | -2.02% | 0% | 0% | 0% | 0 |
| Futures historical pattern average | +4.87% | -0.82% | -21.80% | 24.42% | 72 |
| Futures logistic | +2.28% | -0.40% | -3.55% | 4.44% | 10 |
| Futures boost | +0.07% | -2.02% | -1.13% | 1.57% | 16 |
| Spot direct net Ridge | -5.40% | +1.76% | -9.75% | 10.80% | 17 |
| Futures direct net Ridge | +6.06% | -34.92% | -34.92% | 46.47% | 208 |
| Futures direct net conservative | +5.19% | -1.77% | -0.16% | 1.73% | 3 |

Unfiltered controls incurred substantial losses: selected wide spot -82.08% in 2026, perpetual -44.94%. The classifiers learned to avoid most trades, not to make consistent profit. Fast spot outcome labels include 3,722 positive out of 12,664 valid event labels (~29.4%); overlapping events, no portfolio inference. Model weights are not deployed; all fits are reproducible from code and source archives, no existing paper accounts changed. The hourly event hypothesis lacks validated edge, so further research should seek materially different features/data, e.g. 5m candles and historical trade-level volume rather than infinitely tuning these grids.

The full result arrays are stored as deterministic gzip-compressed JSON; readable per-family summaries are stored separately. Reproduce from repository root after fundingResearch/fundingCarryDownload.py and fundingResearch/multiRegimeDownload.py with the three scripts under overnightResearch/2027-01-02. The independent GitHub Actions workflow runs all three and uploads full plain JSON reports.
