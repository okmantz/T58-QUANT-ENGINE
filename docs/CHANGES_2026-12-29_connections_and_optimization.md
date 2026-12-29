# 2026-12-29: account connections, optimisation round, fixes

## Accounts
- New: TopstepX / ProjectX connection (user name + API key). **View only**: balances, bars, positions and working orders. It never sends an order.
- All connected accounts show live balance, positions and orders, refreshed every 30 s, with "Sync all now".
- "Import all accounts on this login" for platforms that list several accounts.
- Not possible here: Alpha Futures (bans bots, publishes no API); Tradovate prop accounts (no API access); Rithmic (needs app approval).
- No connector has been run against a real account from this change.

## Optimisation
See `research/t58_opt_2026-12-29/README.md`. Bots A, B and C unchanged. `VWAPPullback_NQ_1m_v1.py` stop 0.35 -> 0.2975 ATR14.

## Fixes
- Renamed two strategy files to the naming convention (the test was failing):
  `ORB_Playbook_NQ_5m_v1.py` -> `ORBPlaybook_NQ_5m_v1.py`, `T58_DTR_NQ_3m_v1.pine` -> `T58DTR_NQ_3m_v1.pine`. Delete the two old files.
- Kalshi bot 6.14.1: `cli/winrate.mjs` crashed on a missing export; `npm run check` now also checks imports.
  Copy the Kalshi changes to the KALSHI-TRADING-BOT repo too.
