# T58 round 9 pre-registration (written 2026-11-29, before any round-9 strategy test)

Request (Owen, 2026-11-29 21:15Z): analyse the repo and the objectives PDF, treat the data as fresh, build new hypotheses, test them with the
T58 quant engine's test engine, and build one bot each for A (speed to funded), B (timely payout) and C (net profit, must contain Gate 27).

## 1. Data, and what "fresh" can honestly mean
- Market data: ES, NQ, GC 1-minute, 2016-11-24 .. 2026-11-20 (2,581 sessions), the same mats as rounds 5-8.
- The Drive folder he linked (1GOcy...) holds five files whose names and byte sizes match the round-4 pack in data_holdout3/ exactly
  (GOLD 21,146,032; MNQ 16,253,981; MES 8,747,104; NQ 22,931,980; ES 21,191,835). No new market data arrived.
- Every session was read in rounds 1-8, and every factory leg was discovered with all of it. So no window is a true out-of-sample test for
  the old legs. Round 9 treats the data as fresh in procedure only: one chronological dev window for every search and selection step,
  and the engine's own holdouts read once per finalist. All results are labelled with that caveat.
- Round-9 dev window (search and selection only): sessions 2016-11-24 .. 2023-11-08. That is the in-sample part of the engine's Objective C
  split (first 70% of 2,581 sessions minus the 10-day embargo), the earliest of the three cuts, so no search step sees any engine holdout day.
- Final scoring: the repo engine on the full 2,581-session stream; its own holdouts are A 2024-11-22 on, B 2024-05-27 on, C 2023-11-23 on.

## 2. Test engine
- The repo's objective engine, app/objective_engine at GitHub main d0ca80f (2026-11-29), run unchanged: run_objective_suite with the
  two-layer day-block bootstrap, the firm rule engine, scorecards A/B/C. Its own tests: 133 passed on this checkout.
- Bridge (new, code/r9dp.py, no factory or engine change): factory trade books -> bar-marked day records (close, high, low, intraday max
  drawdown) at a FIXED dollar risk per trade, base costs (commission + 1 tick per side, the PDF's 9.2 default). The engine applies x1.5 / x2.
  Checked against the repo's own daypath.from_bars (test_r9dp.py) before any result is used.
- Firm profile: the repo's own preset lucid_50k (LucidPro 50K: EOD trailing $2,000 locking at +$100, $1,200 daily loss pauses the day,
  $3,000 target, $172 evaluation fee, 40% payout consistency, payout floor +$2,100, cap $2,000, 5 days between payouts) for A and B.
  lucid_flex_50k is reported for B as a secondary line only. C: no firm, capital K = $100,000.
- Trial count for the deflated Sharpe: 16,313 bot trials in rounds 1-8 plus every round-9 trial, logged in research/r9/trials.csv.

## 3. Selection rules (fixed now)
- A (speed to funded): candidates must pass every Scorecard A hard gate the engine can rate. V_f = the final BOT-B's ENP_H on lucid_50k
  (the PDF: V_f comes from B); the engine's default (the strategy's own ENP_H) is reported beside it. Rank by expected trading days to
  funded, T_f = E[days per attempt] / P_pass (renewal time with immediate resets), then ROES. If no candidate passes every gate, rank by the
  number of failing hard gates, then T_f.
- B (timely payout): Scorecard B hard gates; rank by ENP_H over 120 trading days, then S(90); median days to first payout reported.
- C (net profit): must include the Gate 27 sleeve (repo app/bots/gate27.py rules) with weight > 0. Scorecard C hard gates; rank by OOS
  Calmar (engine split), then DSR. Sized so the MC 95th-percentile drawdown stays within 20% of K.
- Search and ranking use the dev window at "screening" effort (labelled screening, never a verdict). At most 6 finalists per objective
  get the full-effort run on the full stream; that run is the one read of the holdouts and the reported verdict.
- Beat the bar: a new bot ships only if, at full effort on the full stream, it beats the best baseline on its objective's primary metric
  (A: T_f; B: ENP_H; C: OOS Calmar) and fails no more hard gates. Otherwise the exact shortfall is reported and the baseline stays.

## 4. Baselines (scored on the same engine, same bridge, each at its own best fixed size on the same size grid)
- A: repo bot-pass (round 6, A59) and round-8 BOT-A (A4-0486-0385-0008).
- B: repo bot-payout (round 4) and round-8 BOT-B (alt, B3-0554-0044, Owen's pick).
- C: repo bot-profit (BOT_C, 2026-11-20: six intraday sleeves + Compression ORB ES/NQ + Gate 27 tuned 150/40/1%).
- Their dynamic research sizing policies cannot be expressed as a fixed-size stream, which is what the engine scores; the baselines are
  scored on their legs, filters and arbiter at fixed size. The old Lucid-simulator numbers stay in the round-8 report.
- Size grid: risk per trade $50, 75, 100, 125, 150, 200, 250, 300, 400, 500, 600 (micros, 40-micro open cap = the 4-mini rule).

## 5. Hypotheses (round 9)
- H9-1 Intraday momentum (Gao, Han, Li and Zhou 2018): the return from the prior close to 10:00 ET predicts the last half hour
  (15:30-16:00 ET) on ES and NQ. One trade a day, flat by the close, so it also lifts the active-day rate A needs (>= 60%).
- H9-2 Overnight drift (C only, held overnight): index futures earn most of their return outside RTH; long ES / NQ from the 16:44 ET
  close to the next 09:30 ET open, gated by the Gate 27 trend state.
- H9-3 Volatility-managed sizing (Moreira and Muir 2017): scale each day's risk by target / trailing 20-day realised volatility,
  clipped to 0.5 .. 2. Known before the day starts, so it is a fixed rule, not account-state sizing.
- H9-4 Turn of the month (Ariel 1987; Lakonishok and Smidt 1988): long ES from the last session of a month to the third of the next
  (C only), and an RTH-only version for A / B.
- H9-5 Gate 27 variants for C: add NQ; a trend ensemble (vote of 50 / 100 / 150 / 210-day SMAs) instead of one window; the repo's
  tuned 150 / 40 / 1% parameters vs the original 210 / 60 / 0.5%.
- H9-6 Day-level governors baked into the stream: a day stop (stop for the day once the day is down $X) and a day profit lock
  (stop once up $Y). A deterministic per-day rule, so the bootstrap still resamples real days.
- H9-7 Leg weights by shrunk inverse covariance of dev daily P&L (half-Kelly shape) instead of hand weights.
- H9-8 Objective-specific leg sets: A favours many active days and fast drift, B low variance and many $ winning days, C low
  correlation with Gate 27 and the best per-day Sharpe.
- Each hypothesis is a family of variants; every variant is logged before its result is read.

## 6. Integrity
- No change to the engine's or the factory's accounting. Any new code is additive and tested; changes are listed in the report.
- Research and code only. No orders, no sign-ins, no account or settings changes, no alerts, nothing sent outside the project.
