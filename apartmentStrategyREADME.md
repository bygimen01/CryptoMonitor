# Apartment strategy research

Paper trading only. No API credentials, real orders, leverage or changes to existing accounts.

## Daily trend / pullback screening

24 candidates on BTC, ETH and SOL, using closed daily signals and 5-minute cached execution prices. Selection uses the two halves of 2025, positive net in both, drawdown at most 15% and at least eight transactions per half. The selected candidate is tested separately in January–November 2026. Fees are 0.20% per side; stress execution delays five minutes and includes 0.15% slippage per side. Price data previously participated in other project research.

The selected daily pullback strategy failed: -67.70 USDT in the stress evaluation. It is not deployed.

## Tail Bounce 12 Market Panic

A separate experimental allocation overlay on the existing priceCap entry/exit rules:
- 300 USDT if BTC has declined at least 2% across the preceding four hours of closed candles, otherwise 150 USDT.
- Three distinct concurrent positions maximum, 1000 USDT starting paper balance.
- Existing 0.5% entry price cap, +2% target and 24-hour timeout.
- No averaging or leverage. The inherited rules have no stop loss.
- Missing synchronized BTC candles prohibit new entries but do not prevent exits.

The fixed historical fill tape sensitivity test selected the four-hour rule from six alternatives using two halves of 2025. In January–November 2026, the 28 recorded fills yielded +95.19 USDT at stressed exit/entry costs, versus +120.48 for fixed 300 USDT. At 0.30% slippage per side, the overlay yielded +75.58. Realized-only drawdown is not mark-to-market drawdown; intratrade risk can be much larger.

This is NOT a fresh full backtest: the published priceCap tape fixes the original opportunities and fills; changing allocation can change available capital and open positions, and the original price cap cannot be reevaluated for every stress fill from the tape alone. The trade history was previously researched. The overlay reduces exposure, not proven risk-adjusted performance. The new paper worker observes public order-book depth with live fees and slippage, without backfilling missed entries, and logs true mark-to-market equity when available. It is exploratory only.

## Reproduce

```bash
git worktree add --detach ../history origin/market-data-cache
python apartmentStrategyResearch.py --directory ../history/cachedMarketData
python apartmentTailOverlay.py --directory ../history/cachedMarketData
python liveStrategies/testApartmentTail.py
```

Data branch: live-apartment-tail-data. State: apartmentTailState.json. Balance snapshots: apartmentTailBalances/.
