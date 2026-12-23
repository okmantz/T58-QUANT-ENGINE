# Changes, 2026-12-22

## Signals
- Every alert the webhook relay accepts now sends a message (Telegram / Discord / email) with side, entry, stop and target. Exits say "EXIT".
- The Signal Desk shows which strategies are not signalling yet and why.

## DTR strategy (practice / paper only)
- `strategies/python/DTR_NQ_3m_v1.py` and `strategies/pinescript/T58_DTR_NQ_3m_v1.pine`; engine support for a strategy's own break-even rule (BREAKEVEN_AT).
- `python research/dtr/backtest.py NQ` (Python version, NQ 2020-01 to 2026-02, after costs, per 1 MNQ): held-out 70% 1,137 trades, 23% wins, -0.08R a trade,
  -$2,495; at 2x cost -0.17R. It FAILS the gate. Do not buy an evaluation for it.
- Kill rule if you paper-forward it: not positive after costs at 50 trades = drop it; do not tune on the same data.

## Apps keep running
- Kalshi bot and Trade Engine stay alive while you move between pages inside the app.

## Kalshi (integrations/kalshi_bot, v6.14.0)
- See its CHANGES.md. Copy the same change into KALSHI-TRADING-BOT, and the Trade Engine change into T58-TRADE-ENGINE, or a re-vendor will undo it.

## Not done
- The shipped A/B/C bots still do not apply the research entry filters live (T58_ENTRY_FILTERS), so their live trade list is not the researched one.
- No speed changes to the Python bots: each strategy takes about 20-130 ms per bar.
