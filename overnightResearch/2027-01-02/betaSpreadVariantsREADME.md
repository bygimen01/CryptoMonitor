# Beta spread iterative variants — 2027-01-02

Following the user's request to refine a hypothesis several times before rejection, the prior 48-profile beta-hedged spread was extended by 72 profiles in three distinct stages (entry confirmation using residual direction and beta stability, adaptive exit on residual convergence/fade, combined entry/exit plus volatility-adjusted exposure). A fourth stage (32 profiles) adds a causal trailing shadow-trade profitability gate per pair. Shadow hypothetical positions can overlap, their fixed-horizon PnL uses actual prices, funding and stress costs, and is only recorded after the simulated exit; this is a filter, not executable portfolio PnL. The actual portfolio replay uses one pair at once and only observed closed-hour signals. 104 new configurations, two scenarios, three sequential reset periods. Both original selected policies were replayed with identical new assumptions (one hour execution delay in stress; 0.30% adverse execution friction plus 0.05% fee per leg per side; normal 0.10% friction, no delay; realized funding; max 400 USDT gross). Retrospective 2026 has been used before, not untouched holdout. Hourly close drawdown, not an intrahour execution simulation. The selections per family/stage use training only, requiring +1/+1/+3% returns, 12/12/24 minimum trades, max 15% drawdown, positive PnL without best trade and no margin stress. No configuration is promoted. The gate's shadow histories are causal but overlap and can have few observations; robust independent forward evidence is essential.

| Selected stress diagnostic | Mar-Jun 2025 | Jul-Dec 2025 | Jan-Nov 2026 | 2026 max DD | 2026 trades |
|---|---:|---:|---:|---:|---:|
| Reversion entry confirmation | +0.32% | +0.33% | -0.76% | 2.05% | 6 |
| Reversion adaptive exit | -3.66% | -4.75% | -8.99% | 8.99% | 35 |
| Reversion combined | -0.02% | -0.75% | -1.12% | 1.47% | 7 |
| Reversion shadow gate | +1.33% | 0.00% | 0.00% | 0.00% | 0 |
| Momentum entry confirmation | +5.84% | -0.94% | -4.78% | 5.55% | 31 |
| Momentum adaptive exit | -0.95% | -3.01% | -7.39% | 7.73% | 29 |
| Momentum combined | -0.71% | -1.53% | -3.16% | 4.87% | 25 |
| Momentum shadow gate | +6.66% | -2.19% | -3.16% | 3.90% | 2 |

Same-cost/delay baseline: reversion +1.73%, -3.77%, -4.39%; momentum +6.13%, -7.42%, -10.02%. The entry filter is a material risk/return improvement but neither reliably profitable nor sufficiently active. Combined changes reduce losses yet fail calibration; shadow gate became too restrictive. No paper or actual trading account was created or modified. Keep entry confirmation as a research candidate; investigate activity and out-of-sample stability before considering deployment.

Run from repository root after funding archive download: `python overnightResearch/2027-01-02/betaSpreadVariants.py carryData betaSpreadVariantsReplay.json` and `python overnightResearch/2027-01-02/betaSpreadShadowGate.py carryData betaSpreadShadowGateReplay.json`. Full parameter grids and numeric metrics are saved alongside the scripts. The existing independent research workflow reruns all three scripts.
