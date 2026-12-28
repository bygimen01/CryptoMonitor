# Tail Bounce 12 priceCap 400

Independent paper-only worker using 1,000 USDT initial capital, 400 USDT total cost per position, at most three positions when cash allows, no leverage. A 15-minute Tail Bounce signal needs a tail at least 12% below the previous peak, a strong close and increased volume. Entry is skipped if the simulated execution price exceeds the signal close by more than 0.5%. Exit at a closed-candle price 2% above the entry reference or after 96 fifteen-minute bars. Execution uses public order-book depth with 0.2% fee and 0.05% extra slippage per side.

This fixed candidate had +41.4965% normal and +38.3655% stressed return over the prior walk-forward experiment; its stressed drawdown was 16.5705%. Selection is by best stressed result, not highest optimistic return. Results are historical, not guaranteed.

The account is independent of the two original workers and quarterly selector. Live status and events are recorded to the live-best-risk-data branch in bestRiskState.json and bestRiskBalances. The fixed policy is persisted in bestRiskPolicy.json, and does not change quarterly. No live orders or keys are used.
