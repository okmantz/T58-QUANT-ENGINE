# T58 round 9: bots A, B and C (2026-11-29)

All three new bots pass every gate the engine could rate on the full stream, and each beats the best existing bot on its objective's primary metric.
Pre-registration: research/PREREG_R9.md (written before any round-9 test, unchanged). Files: final/ROUND9/BOT-A, BOT-B, BOT-C.

## Data honesty (read first)
- No new market data arrived. The Drive folder holds the same five files as the round-4 pack (names and byte sizes match). ES, NQ, GC 1-minute,
  2016-11-24 .. 2026-11-20, 2,581 sessions. Every session was read in rounds 1-8, and every factory leg was found with all of it.
- "Fresh" was applied as procedure: every search and selection step used one dev window, 2016-11-24 .. 2023-11-08. The engine's own holdouts
  (A from 2024-11-22, B from 2024-05-27, C from 2023-11-23) were read once per finalist at full effort. Because the legs themselves were found
  on all the data in earlier rounds, those holdout numbers are not a true out-of-sample test. Treat every number here as in-sample in that sense.
- One slip: two diagnostic scripts early in the round printed post-dev Sharpe for single legs and sleeves. Nothing was selected on them.
- Trial count used for the deflated Sharpe: 16,313 from rounds 1-8 plus 3,184 round-9 trials (research/r9/trials.csv), about 19,500.

## Engine and costs
- The repo engine (app/objective_engine at GitHub main d0ca80f), unchanged; its own tests pass. Firm preset lucid_50k for A and B, K = $100,000 for C.
- Base costs = commission + 1 tick per side; the engine applies its 1.5x (A, B) and 2x (C) stress itself. Firm rules replayed with the repo's
  compliance.apply_firm_rules. No change to engine accounting.

## Results (full effort, full stream, seed 2027)

| | New bot | Best existing bot (bar) |
|---|---|---|
| **A: expected trading days to funded (T_f)** | **32.4** | 38.1 (round-8 BOT-A legs at $400) |
| A: median days to pass / P_pass / ROES | 15 / 0.514 / 4.36 | 20 / 0.558 / 4.73 |
| A: holdout P_pass retention (gate 0.8) | 0.805 | 0.876 |
| **B: ENP over 120 days (ENP_H)** | **$1,460** | $1,220 (round-8 BOT-A legs at $200) |
| B: P(first payout) / S(90) / median days to first payout | 0.750 / 0.759 / 47 | 0.775 / 0.822 / 52 |
| B: holdout ENP_H / ruin | $1,191 / 0.165 | $942 / 0.126 |
| **C: holdout Calmar** | **2.47** | 2.15 (round-6 bot-pass legs at $500) |
| C: net profit (2016-11 .. 2026-11) / CAGR / MDD95 | $351,395 / 15.9% / 15.4% of K | $218,730 / 12.0% / 9.4% |
| C: holdout net / deflated Sharpe / PF / PF at 2x | $103,540 / 0.966 / 1.51 / 1.42 | $78,447 / 0.943 (fails) / 1.45 / 1.29 |
| Hard gates failed | A 0, B 0, C 0 | A 0, B 0, C 1 (C4) |

The trade-offs, stated plainly:
- BOT-A gets funded faster by trading bigger ($450 vs $400 risk) on more days (93% active), so it passes less often per attempt (51% vs 56%)
  and its holdout retention is only just above the 0.8 gate.
- BOT-B pays more, but each account is a little less likely to reach a first payout and a little more likely to be ruined than the bar.
- BOT-C has the higher drawdown of the two because it is sized up for net profit (MDD95 15.4% vs 9.4%); its Sharpe on the holdout is lower
  (1.96 vs 2.28), but its Calmar, net profit and every other C gate are better.
- Existing dedicated bots scored lower than the A/B legs: repo bot-payout and round-8 BOT-B fail 4-5 B gates; repo bot-profit (BOT_C) fails 3 C gates.

Gates the engine could not rate (for the bots and the bars alike) and what I did instead:
- Parameter plateau (A11, B13, C13): run separately on dev with the engine's own plateau_test (+/-20% one at a time + corners).
  BOT-A PASS (worst 0.92). BOT-C PASS (worst 0.90, size and Gate 27 weight). BOT-B: PASS on its day stop and day lock (worst 0.98), FAIL if
  the trade size counts as a parameter (-20% size keeps 0.70 of ENP_H); the bar fails the same way (0.62).
- C5 permutation p-value: not run. The repo's test needs per-trade direction and single-instrument bars; the multi-instrument stream with
  overnight sleeves does not give it that. So C5 is unrated, for the bar as well.
- Secondary firm line (lucid_flex_50k): BOT-B $1,019 ENP_H vs the bar's $882; both fail 4 B gates there (S90, ruin, folds, 1.5x costs).

## The bots
**BOT-A** (final/ROUND9/BOT-A/params.json): CDL_NQ, ORB15C_NQ, ORB15C_ES, IR_NQ, OD_NQ at weight 1, PDLB_GC and TOD10_NQ at 0.25,
round-6 prior-day entry filters on, at most 2 open, $450 risk per trade, 40-micro cap, stop for the day once the day is down $450.

**BOT-B** (final/ROUND9/BOT-B/params.json): CDL_NQ, ORB15C_NQ, ORB15C_ES, IR_NQ, OD_NQ at 1, PDLB_GC at 0.25, filters on, at most 2 open,
one per instrument, $250 risk per trade, day stop -$450, day profit lock +$800.

**BOT-C** (final/ROUND9/BOT-C/params.json): five high-PF intraday legs (round-6 filters on CDL, ORB15C and OD) (IR_NQ 1.0, ORB15C_NQ 0.32, OD_NQ 0.28, CDLB_NQ 0.24,
CDL_NQ 0.20, weights from shrunk inverse covariance of dev daily P&L) plus the Gate 27 sleeve (repo rules, tuned 150/40/1%, ES + GC),
at scale 2.0 (one weight unit = $2,000 risked per trade), K = $100,000. Gate 27 is in it, but small: the dev optimum put it at about a fifth
of its stand-alone size, and it supplies under a tenth of the net profit (about $29k of $351k). A Gate 27-heavy version (floor 0.5) scored 1.14 holdout Calmar and
failed 2 gates, so it does not ship. The same bot at scale 0.75 has the higher Calmar (2.77) but a third of the profit; scale 2.0 is the
largest dev size that kept MDD95 under 20%, chosen before the holdout read because the ask was net profit.

## What round 9 tried (dev, screening or fast effort)
- H9-1 intraday momentum (prior close to 10:00 predicts the last half hour): rejected, every variant negative on dev.
- H9-2 overnight drift and H9-4 turn of the month: weak on their own; included as candidate C sleeves, not selected.
- H9-3 volatility-managed sizing: lowered portfolio Sharpe on dev; dropped.
- H9-5 Gate 27 variants: tuned 150/40/1% beat the original 210/60/0.5%; adding NQ or an SMA ensemble did not help C.
- H9-6 day governors: small but real for A (day stop lets a bigger size pass the daily-loss gate), flat for B.
- H9-7/H9-8 inverse-covariance weights and objective-specific leg sets: decisive for C (PF gate), useful for A and B.
- Search sizes: 160 B and 120 A random/local leg sets x 5 sizes, 90 B and 48 A refinements, 48 + 96 C specs x 7+ scales.

## Bridge approximations (new code, all additive; tests in code/test_r9dp.py and code/test_r9sleeve.py)
- Trade books are turned into engine day records at a fixed dollar risk per trade (whole micros; open cap 40 micros for A/B,
  400 for C). Verified against the repo's daypath.from_bars.
- Gate 27 sleeve rebuilt in code/r9sleeve.py; it matches the repo's gate27.backtest_basket to the cent ($150,951.75, max daily diff 0).
  It holds on the adjusted price as the notional; roll costs are charged on fixed calendar roll days; its trades are cut by calendar month.
- Day governors act on realised day P&L and block new entries only; open trades run to their own exits.

## Reproduce
`cd code && T58_R6=1 python r9_reproduce.py BOT-A 1459.5` (or BOT-B, BOT-C). It rebuilds the day file from params.json, checks it equals the
shipped daypaths.npz, and runs the engine at full effort. All three reproduce exactly.

Research and code only: no orders, no sign-ins, no account or alert changes, nothing sent outside the project.

## In this repo (integration notes, 2026-11-30)
- **Where things are.** The report's `final/ROUND9/BOT-x` is `research/t58_final_bots/round9/BOT-x` (params, shipped day records `daypaths.npz`, the engine's full-stream result). `research/PREREG_R9.md` is
  `research/t58_final_bots/round9/PREREG_R9.md`, `research/r9/*.jsonl` is `.../round9/results/`, and `code/` is `.../round9/code/`. The two scripts the report calls `test_r9dp.py` and `test_r9sleeve.py` are
  `check_r9dp.py` and `check_r9sleeve.py` there: they are scripts that need the factory's market matrices (not in this repo), so they are not named like tests and pytest never collects them.
- **The runtime bots** (`app/bots/presets.py`, `PRESET_REV` 8; an idle stored copy refreshes on the next start, a running one is left alone) replace the earlier A, B and C one for one: same ids
  (`bot-pass`, `bot-payout`, `bot-profit`) and names. Two strategy files were added for them: `TimeOfDayMomentum_NQ_1m_v1.py` (TOD10_NQ, a port of the factory family `fam_tod`) and
  `ContextDriveLongBracket_NQ_1m_v1.py` (CDLB_NQ, the Context Drive Long entries with a 0.2 x ATR14 stop and a 3x target; restored from git history, where it had been removed).
- **Reproduced here, exactly.** `tests/objective_engine/test_round9_bots_reproduce.py` scores each bot's shipped day records through this repo's `app/objective_engine` at full effort (seed 2027, 19,497 trials):
  A: P(pass) 0.5137, median 15 days, T_f 32.41, holdout retention 0.805. B: ENP_H $1,459.50, P(first payout) 0.7501, S(90) 0.7587, median 47 days, holdout ENP_H $1,191. C: net $351,395, PF 1.514 (1.423 at 2x costs),
  CAGR 15.9%, holdout Calmar 2.470, MDD95 15.4% of K. No hard gate fails. A11, B13, C5 and C13 stay unrated, as in the report. (The ES close series the research fed to the regime splits is not shipped; none of the headline numbers read it.)
- **What the runtime does and does not do.** Sizing and day governors are ported term for term and parity-tested (`tests/bots/test_governor_parity.py`): BOT-A $450 a trade with a $450 day stop; BOT-B $250 with a $450 day stop and a
  stand-down once the day is up $800; BOT-C a fixed dollar base (account size $100,000 x leg weight in percent, weights already multiplied by the scale 2.0, so Ind Rule risks $2,000), no compounding, no drawdown throttle.
  **Not ported:** the prior-day entry filters (VIX, TICK, value-area and gap inputs; `T58_ENTRY_FILTERS`), the ES/NQ hedge guard, the research's open-micro caps (40 for A and B, 400 for C; the runtime uses the account's own contract limits), and the research's several
  positions on one instrument at once (A and C; the runtime holds one per instrument). So a runtime run is not the research trade list; the research numbers above come from the day records, not from the runtime.
- **BOT-B account.** The report scores B on the `lucid_50k` (Pro) rule set, so the runtime preset links it to `lucid_50k`. On `lucid_flex_50k` it earns $1,019 ENP_H and fails four B gates (report, "Secondary firm line").
- **TOD10_NQ port check.** `tests/bots/test_round9_ports_match_factory.py` runs the research factory (`fam_tod`) and the strategy file on the repo's NQ history: 1,385 of the factory's 1,392 sessions are traded, all in the same direction,
  stop within 0.25 point (median) of the factory's. The file also takes about 3% extra trades on exchange-holiday and halted sessions, because the factory drops sessions that end up under 80% complete, which a strategy cannot know in advance.
- **Not updated for round 9:** the TradingView port `strategies/pinescript/T58FinalBotAB_Basket_1m_v1.pine` (still the round-6 A / round-4 B) and the research runner `research/t58_final_bots/run_bot.py` (rounds 4 to 6). The round-9 research code in
  `round9/code/` needs the factory's market matrices (rounds 5 to 8 caches) and the 2016-2019 data pack, neither of which is in this repo; the shipped day records are what the tests re-score.
