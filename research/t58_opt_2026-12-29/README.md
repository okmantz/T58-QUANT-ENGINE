# Optimisation round, 2026-12-29

## Rules, fixed before the searches were run
- DEV = 2020-03 to 2023-12 (selection). VALIDATION = 2024-01 to 2026-02 (read once, for the single DEV winner).
- A change ships only if it beats the current setting on DEV **and** on VALIDATION, including at higher costs.
- A (Evaluation Passer): expected trading days per pass down, without a lower pass probability or ROES.
- B (Payout Hunter): expected net payouts (ENP_H) up, without a lower probability of a first payout or 90-day survival.
- C (Net Profit Compounder): Calmar up, without less net profit or a deeper drawdown.
- Strategies: total R / max drawdown and total R up, and the paired daily difference more than one standard error above zero.

The validation years are **not** untouched data: earlier research rounds used them. Passing here is weaker evidence than a forward test.
Only the repo's bundled bars were used (2020 onward), not the 2016-2026 set behind the round-9 numbers, so figures differ from those.

## Result: the three bots are unchanged
Each search tried 239 to 263 one-step changes (leg weights, entry filters, risk, day stop, day lock, open positions).
The DEV winners, on VALIDATION (`results/search_A.json`, `_B`, `_C`):

| Bot | Measure | Current | DEV winner | Why rejected |
|---|---|---|---|---|
| A | days per pass / pass probability | 29.8 / 66.2% | 21.8 / 64.2% | faster, but passes less often and ROES falls 7.70 -> 7.46 |
| B | ENP_H / P(first payout) / S90 | $3,205 / 93.1% / 92.2% | $3,148 / 90.9% / 89.9% | worse on all three (on DEV it looked 41% better) |
| C | net / max drawdown / Calmar | $83,533 / $9,335 / 4.00 | $93,206 / $10,165 / 4.10 | deeper drawdown, Sharpe 2.98 -> 2.83 |

A large DEV gain that disappears on VALIDATION is what fitting to noise looks like.

## Result: one strategy changed
18 strategy files, stop x {0.7, 0.85, 1, 1.2, 1.4} and target x {0.75, 1, 1.33, none} (`results/strat_*.json`).

`VWAPPullback_NQ_1m_v1.py`: stop 0.35 -> 0.2975 ATR14, target distance unchanged at 0.70 ATR14. Confirmed on the real bot engine
($1,000 risked a trade, after the engine's costs):

| | 2020-2023 before | after | 2024-2026 before | after |
|---|---|---|---|---|
| Net | $66,988 | $81,678 | $30,580 | $44,061 |
| Max drawdown | $10,165 | $9,717 | $14,665 | $12,215 |
| Profit factor | 1.359 | 1.392 | 1.327 | 1.431 |

One pass out of 18 strategies can be luck, so forward-test it. None of the three shipped bots uses this strategy.

The Pine basket `T58FinalBotAB_Basket_1m_v1.pine` still uses the old 0.35 ATR / 2R for this leg; it was not re-tested as a basket.
Bots saved from an older preset that include VWPB_NQ pick up the new stop.

The other 17 keep their settings. DTR_NQ_3m_v1 loses at every stop/target tried and should not be traded.

## Kalshi
No settled-market price file is in the repo and Kalshi could not be reached, so no setting was re-tuned: there is nothing real to tune on.

## Rerun
`python books.py <LEG>:f` per leg, then `python search.py A|B|C` (C also needs `python books.py G27`),
and `python strat.py <strategy> ...`. Outputs go to `work/`.
