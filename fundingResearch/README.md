# Funding-rate research (2027-01-02)

Two independent hypotheses, 36 predeclared configurations each. Paper-only; both rejected. No new live worker.

Research references:
- BIS Working Paper 1087, [Crypto carry](https://www.bis.org/publications/working-paper-1087-crypto-carry): spot/futures carry and margin risk. This study motivates, but does not validate, a perpetual funding capture strategy.
- [Coinbase Institutional, A Primer on Perpetual Futures](https://www.coinbase.com/institutional/research-insights/research/market-intelligence/a-primer-on-perpetual-futures): funding as a measure of demand for perpetual positioning; not proof of forward directional predictability.
- [Inan, Predictability of funding rates](https://doi.org/10.1016/j.irfa.2026.105464): predictability of funding itself, not proof of directional returns.

Data: Binance public archives, BTCUSDT, ETHUSDT, SOLUSDT, January 2025 through November 2026. 1h spot, perpetual and mark price candles, realized funding events. Monthly mark-price files omit 2026-06-29 for all three assets; actual daily archives supply that day. No synthetic gap filling. 16776 aligned hourly bars per asset and price series. Funding timestamps within the first minute of their recorded hour are assigned to that hour; funding amounts use hourly mark open as a proxy for the settlement mark. Entries use funding history shifted by one hour and prior closed candles, not future funding. Replays use next hourly open fills, not order book executions.

Calibration: Jan 15–Jun 30 2025; validation: Jul–Dec 2025; retrospective: Jan–Nov 2026. The 2026 data has been reused across project experiments and is not pristine future holdout. Each interval starts at 1000 USDT; positions close at the last hourly open. Both use spot fee 0.20% per side and friction 0.10% normal / 0.30% stress per side. Carry also charges 0.05% futures fee per side. Drawdown uses hourly closes, not intrahour portfolio drawdown. No order book, latency, exchange outages, interest on cash, taxes or funding-rate forecast feeds are modelled.

Carry: equal base-asset quantity in long spot and short perpetual. 250 USDT spot notional and 500 USDT isolated collateral, up to one pair. Positive historically observed funding screens entries; exits on deterioration, basis or margin. Funding payments are signed and proportional to mark notional. Potential liquidation conservatively screened using hourly mark high and a 1% assumed maintenance margin; the exact exchange tier and liquidation mechanism are not modelled. Candidate selected only on stressed calibration; requires positive minimum return, trades, drawdown and no potential liquidation in all periods and cost cases.

Sentiment: spot-only entries after positive or negative annualized trailing funding paired with closed-price trend/recovery. Positions 300 USDT, maximum two, no leverage. Hourly close target/stop/time signals execute next hourly open. Candidate selection and validation are separate, with minimum returns, trades and maximum drawdown specified in the report.

| Candidate | 2025 H1 normal / stress | 2025 H2 normal / stress | 2026 Jan–Nov normal / stress | Status |
|---|---:|---:|---:|---|
| Funding carry | +0.188% / +0.011% | +0.605% / +0.396% | +0.375% / +0.015% | Rejected: weak net return and too few independent pairs |
| Funding sentiment | +2.631% / +1.545% | -4.399% / -4.861% | -5.188% / -9.260% | Rejected: negative validation and retrospective |

Reproduce from repository root with numpy and pandas:

```bash
python fundingResearch/fundingCarryDownload.py
python fundingResearch/fundingCarryResearch.py
python fundingResearch/fundingSentimentResearch.py
```

Archive data is downloaded into carryData; generated report files are written in the current directory. Existing live accounts and settings are unchanged. This is not a recommendation to trade real money.
