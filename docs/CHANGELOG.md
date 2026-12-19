# Changelog

## 2026-12-19 - Trading Apps: the Kalshi Trading Bot and the T58 Trade Engine inside the Quant Engine

- **Sidebar > Trading Apps** has two new sections. **Kalshi Trading Bot** (`/kalshi-bot`) and **T58 Trade Engine** (`/trade-engine`) each open the complete app,
  every page and tab, inside the Quant Engine. "Open full screen / install" opens each app on its own address (`/kalshi-bot/app/`, `/trade-engine/app/`)
  so it can be installed as a web app.
- **Kalshi bot: unchanged.** It is copied as shipped to `integrations/kalshi_bot/`. The Quant Engine now does the job of the bot's Node desktop program:
  the signed-request relay to Kalshi (live trading), encrypted account sync across devices, the "one device trades live" lease, the phone watch
  mirror, connection info and QR codes. Use `localhost` on the computer, or the Tailscale https address on a phone (browsers only allow the bot's
  encryption there).
- **Trade Engine on Android**: the app's Install card links to the Android download from inside the app (Trading Apps > T58 Trade Engine > Download for
  Android), and the floating overlay scanner comes with the APK. CI builds the APK (`android` job in web-cross-platform.yml), bundles it into the packaged
  app and attaches it to the release as `T58-Trade-Engine.apk`. Phones can also install the web app from the browser menu.
- Packaging bundles only the runtime files of both apps (`EMBEDDED_APP_*` in `build_tools/spec_common.py`). The quant service worker no longer deletes other
  apps' caches. New tests: `tests/web/test_embedded_apps.py`, `tests/web/test_embedded_apps_suites.py` (runs both apps' own Node suites and drives the bot's real
  browser clients against this server). See `integrations/README.md`.

## 2026-12-08 - Start Trading: prices that arrive, on-time signals, email signals, clearer setup, CI

- **"Waiting for the first price" now says why**: every TradingView delivery is recorded and explained on the page (delayed exchange data, wrong message,
  wrong interval, old or changed address, market closed, missing symbol). "Test my link" checks the address end to end.
- **T58 Price Feed script**: one TradingView alert per chart sends the last 60 one-minute bars, so a missed delivery repairs itself. The manual alert still works.
  CME futures must be real-time on the TradingView account; the free feed is about 10 minutes late and late bars never open a trade.
- **Late entries fixed**: Open Drive (5m) and Context Drive Long (1m) signaled one bar after the backtest. Live entries now fire on the same bar.
- **Signals**: ENTRY / STOP / TARGET / RISK on separate lines, prices snapped to real ticks, shown on Start Trading and emailed to the sign-in address.
  Email needs the license-sheet script redeployed (license_sheet/SETUP.md) or a mail app password entered on the page.
- **Connect**: choose practice, signals, or automatic trading, with a ready-made bot or any single library strategy. One "Do this next" line is always on screen.
- **CI**: the link check no longer fails on example home-network addresses in the docs; UI tests can no longer hang on a dialog; the desktop test step has a time
  limit and names failing tests on the run page.

## 2026-12-07 - Broker read safety, no-setup practice signals, trade alerts, walkthrough

- **Unreadable is not flat**: TradeLocker, DXtrade, cTrader and MT5 could report "no positions" when the read had FAILED. A bot could then book an exit
  that never happened and enter on top of a real position. All adapters now have a strict read that raises; entries, closes, the copier, the webhook relay and
  the forward test treat it as unknown. DXtrade logs in again when its session token expires. A flatten that cannot read retries.
- **Signal Desk**: practice mode on free delayed data, one-click warm-up history, "still good / too late" on waiting tickets, ticket age, platform link,
  keep-screen-on, and an ACT NOW bar on every page.
- **Per bot**: optional message on every automatic entry and exit (broker accounts).
- **Sync**: running bots appear in the floating P&L pill on every page, desktop and phone.
- **Layout**: Trading Bots added to the sidebar; walkthrough covers bots, Signal Desk and phone and shows once more after updating; Quick Optimize no longer
  scrolls sideways.
- Order rules for firms that ban bots (Alpha Futures and others) are unchanged: no automated orders.

## 2026-12-03 - Re-audit fixes: copier, market-data login, warm-up history, contract cap, loss floor

- **Copier (re-audit item 1)**: a follower now holds one copied position PER INSTRUMENT (`Follower.positions`, keyed by NQ / ES / GC), the same shape as the
  leader's lanes. Entries, stop moves and closes are matched to the leader's instrument and leg: a leader long NQ and short ES gives the follower both, and
  moving or closing ES never touches the follower's NQ copy. Snapshots keep the old `pos` key so an older build can still read them. Optional per-follower
  guard (`loss_floor`, `daily_loss_limit` in the copier config): the follower's own net liquidation is checked on every poll and a follower at its limit is
  flattened and switched off (item 8, partly).
- **Market-data login (item 2)**: the Tradovate adapter keeps `mdAccessToken` from the login and every renewal, and the market-data socket is authorized with
  it (Tradovate's documented flow); the trading token is tried second, and the client remembers whichever one the server accepted.
- **Long-lookback legs (item 3)**: when the 1-minute warm-up is shorter than a leg needs (Context Drive Long: 500 days, Prior-day break GC: 200), it is
  extended with daily "stub" sessions built from the broker's CONTINUOUS contract (`@MNQ`, `@MGC`), price-offset and range-calibrated on the sessions both
  cover. On the bundled history the last 30 days of signals from 50 days of 1-minute bars + daily stubs equal the full-history signals exactly for both legs
  (before: zero signals). Gate 27 daily history also tries the continuous contract first.
- **Contract cap (item 5)**: an entry is cut (minis, then micros) or skipped so the ACCOUNT never holds more than the firm's limit (Lucid 50K: 4 minis or 40
  micros, a micro = 1/10). On a live broker the count is read from the broker's own positions, so other bots and manual trades count; an unreadable account
  blocks new entries.
- **Loss floor (item 6)**: a live run starts from the higher of the stored floor, (broker balance - loss limit, capped at the lock) and the new
  "Current loss floor" the user copies from the prop dashboard (bot Settings, broker accounts; `AccountLink.floor_at_start`).
- **Outages (item 7)**: after `max_data_outage_seconds` without bars the bot flattens everything (followers included) and WAITS, polling every 15 s; when
  data returns it re-arms on the newest bar (missed bars are never traded) and rebuilds the warm-up after a gap of 3 h+. After 6 h it halts. The old
  flatten-and-halt is `BotConfig.halt_on_data_outage = True`.
- **Sizing (item 9)**: `BotConfig.size_in_micros` (default on) sizes whole micros like the research, so the dollars at risk track the target (a 15-point NQ
  stop at $450: 15 micros, not 1 mini); whole tens still go out as minis.
- **Gold contract (item 10)**: metals roll to the next ACTIVE month (gold G J M Q V Z); the thin serial months (MGCF7 in December) are never picked.
- **Hedge guard (part of item 4)**: the research arbiter's `hedge_guard` (book.merge) is now in the live engine (`BotConfig.hedge_guard`, on for Bots A and B as in
  the T58 picks). No NQ entry is taken against an open or pending opposite-direction ES position, or the reverse. Recipe revision 9; a refresh keeps the
  user's connected broker account, its loss floor and the followers.
- **Smoke test**: `scripts/tradovate_smoke_test.py` also checks the mdAccessToken, 400 daily bars of the continuous contract, and MES / MGC bars (`--also`).
- **Still not ported (item 4)**: the five prior-day entry filters (VIX change, VIX term, NYSE TICK, value-area direction, gap size). Their input definitions
  live in the research module `r6`, which is not in this repo, and Tradovate does not supply VIX or TICK. The live bots therefore still trade more signals
  than the round-9 research book.
- **Tests**: `tests/bots/test_live_readiness_2026_12_03.py` (new), `tests/bots/test_bot_copier.py` and `tests/backtest/test_tradovate_live_data.py` extended.

## 2026-12-02 - Live execution hardening (Tradovate / prop accounts)

- **Data**: Tradovate now supplies 1-minute bars (`tradovate_md.py`, md/getChart over the market-data WebSocket). The feed warms up from the bundled history
  plus the broker's bars with the contract-roll offset removed, polls just after each minute boundary and fetches only what is new. A price outage is
  tolerated for `max_data_outage_seconds`, then the bot flattens and halts.
- **Orders**: entries go out as an OSO bracket (stop + target at the broker from the instant of the fill); the stop and target are re-anchored on the real
  fill and snapped to the tick; a position whose stop cannot be confirmed is flattened; sizes are whole contracts with a 10x guard; positions are tracked by
  contract and direction (not order id), "unreadable" is never treated as "flat", and front-month contracts roll by calendar.
- **Engine**: on a live broker the order goes out the moment the bar closes (not a bar later), the session flatten runs on the wall clock before 16:45 ET,
  stop fills at the broker are noticed within seconds and booked at the broker's price, and an equity / floor guard flattens before a limit is breached.
- **Copy trading**: `app/bots/copier.py` mirrors a bot's broker trades onto follower accounts (risk / multiplier / fixed sizing), with failure isolation.
  Configure via `POST /trading-bots/api/bot/<id>/copier`.
- **Restart**: live bots resume after an app restart (broker reconciled first, stops verified / re-placed, orphans protected). Fails closed unless Deploy
  Live is enabled. A deliberate Stop is final.
- Verify against a Tradovate DEMO account with `scripts/tradovate_smoke_test.py` before funding anything.


## 2026-11-30 - Round-9 bots replace the three shipped bots
- **New bots** (`app/bots/presets.py`, `PRESET_REV` 8; ids and names unchanged, so an idle stored copy refreshes on the next start and a running one is left alone). Objective A = BOT-A (7 legs, $450 a trade, day stop $450): 32.4 expected trading days to funded vs 38.1 for the best earlier legs. Objective B = BOT-B (6 legs, one position per instrument, $250 a trade, day stop $450, day lock $800), now linked to `lucid_50k` (the rule set it was scored on): expected net payouts over 120 days $1,460 vs $1,220. Objective C = BOT-C (5 NQ intraday legs on shrunk inverse-covariance weights + Gate 27 on ES and GC, scale 2.0 on a $100,000 rule-free base, fixed dollar size): holdout Calmar 2.47 vs 2.15, net $351,395 over 2016-2026. All numbers are in-sample; read `docs/T58_FINAL_BOTS_ROUND9_2026-11-29.md` first.
- **Strategy files**: `TimeOfDayMomentum_NQ_1m_v1.py` (TOD10_NQ; A) is new, a port of the factory's `fam_tod`; `ContextDriveLongBracket_NQ_1m_v1.py` (CDLB_NQ; C) is restored from git history (it had been removed). Earlier-round legs stay in `LEG_FILES` so a saved bot still resolves.
- **Governor**: `research_governor` accepts the round-9 policy (flat dollar risk, no cushion cap / need taper, `day_room` off, dollar day stop and day lock) and still builds the round-4 and round-6 policies; new `net_governor()` for C (no compounding, no drawdown throttle). Nothing in `app/bots/risk_governor.py` changed.
- **Research files**: `research/t58_final_bots/round9/` (params, shipped day records, engine results, pre-registration, scripts) and `docs/T58_FINAL_BOTS_ROUND9_2026-11-29.md`. README bot table and `strategies/README.md` updated. Not updated: the TradingView Pine port (still round 6 / round 4).
- **Reproduced in this repo**: the shipped day records, scored through `app/objective_engine` at full effort, give the report's headline numbers exactly and no hard-gate failure (A11, B13, C5, C13 unrated, as reported).
- **Not ported to the runtime**: the prior-day entry filters, the hedge guard, and several positions on one instrument at once (the runtime holds one per instrument), so a runtime run differs from the research trade list.
- **Tests**: new `tests/objective_engine/test_round9_bots_reproduce.py`, `tests/bots/test_round9_bots.py`, `test_round9_ports_match_factory.py`, `test_round9_simulation.py`; `test_governor_parity.py` now covers the round-9, round-6 and round-4 policies; `test_presets.py`, `test_preset_refresh.py` and `test_gate27_lanes.py` follow the new bots.

## 2026-11-29 (evening) - Create tabs, multi-goal Optimize, Research pages, mobile Global Events, rebuilt Playground, governor parity
- **Create page**: Market Lab, Objective Lab and the strategy builder are three tabs of one Create page (`_create_tabs.html`); both labs left the sidebar. "Test Engine" is now "Test" everywhere.
- **Optimize**: the goals are checkboxes (check and uncheck freely, at least one required, live counter); `POST` accepts several `goal` values and merges them (`_goal_keys`, `_merge_goals`).
- **Strategy Library research + Research Ledger**: rewritten with plain-language guidance, search / filter / sort, expandable rows, a close / reopen dialog, scout cards and role details. New `POST /api/research-ledger/close`. The Coach briefing no longer auto-opens below 1100 px, which was covering the mobile pages.
- **Global Events**: every table sits in a scroll container (`.gxi-scroll`), the economic calendar has a compact layout, nothing overflows its card at 390 px.
- **Playground**: chess (drag and drop, tap-tap, sliding pieces, SAN fix), Block Stacker (real coloured blocks, 7-bag, wall kicks, hold, ghost, lock delay, touch pad), Infinity Cube (2x2 and 3x3, every slice, drag-to-twist, secrets), Liquid (fixed-step stable solver), Particle Field (batched, adaptive count; absorbs Particle Storm, whose tab was a near duplicate), Orbit Challenge (starts in the band, leapfrog physics, Hint and Fire, winnable on every level), Light Tunnel (gates with holes, shields, combo, relaxed mode), Infinite Maze (gliding, buffered keys, swipe-run, cached walls), Chart analyzer (candle-by-candle replay with SMA, EMA, Bollinger, volume, RSI, MACD, trend lines, levels, measure and paper trading).
- **Runtime governor now sizes like the frozen research policy.** `GovernorConfig` gained the research terms (dollar day stops and caps, day room, need floor, cushion exponent, target press, pace exponent, equity-drawdown throttle, one-micro floor); `presets.research_governor("A"|"B")` builds it from `T58_POLICY`; `AccountState` tracks payouts and the end-of-day equity peak; the engine passes the cost of one micro to `decide_risk`. Before, Bot A's funded stage used the evaluation risk ($920 instead of $300) and the day stops were 40% of the soft limit instead of the researched $650 / $400. `PRESET_REV` 7 refreshes untouched stored copies. Not ported (listed in `presets.py`): Pro funded consistency guard, entry filters, crash and regime filters.
- **Reading the evaluation CSV**: Bot A's size fell from 0.87 to 0.04 of full size over 19 trades. That is the researched sizing (risk x cushion^0.5, capped at 40% of the cushion) working as designed after a losing stretch (4 wins in 19); it protects the account (bust 0% in research) and cannot recover from a deep hole. Research reports P(pass in 30 days) of 35-37% for this bot, so about two evaluations in three end this way. No strategy parameters were re-tuned: the round picks are frozen, the holdout is spent, and re-searching on it would be overfitting.
- **Fixed**: `runner.load_history` raised `AttributeError` on `None` when `pyarrow` was missing; it now says what failed.
- **Tests**: `tests/web/js/pg_engine_test.js` + `tests/web/test_playground_js.py` (chess perft, Block Stacker rules, cube group laws, liquid stability, orbit winnability, tunnel fairness, maze solvability, indicator maths), `tests/bots/test_governor_parity.py` (runtime vs research policy on 3,000 random states per case), `tests/objective_engine/test_verdict_invariants.py` (verdict precedence and score caps over every gate combination), `tests/web/test_create_tabs_and_optimize_goals.py`. Two stale web tests updated to the shipped behaviour (Create a Bot links to `/bot-builder`; the Coach chat answers offline). Fixed `t58-journey.js` throwing on pages whose header is not a direct child of `main`.

## 2026-11-29 - Objective Lab redesign, per-objective size sweep, three-verdict strip, real-frame time-index fix, strategy audit harness
- **Objective Lab** (`/objectives`, `objective_lab.html`): rebuilt as three steps (pick a firm, add trades or bars, read the verdicts). Firm preset dropdown fills every rule field; a sample-CSV generator; "Score it for A, B and C" and "Find the best position size for each" buttons; Verdicts and Best size tabs; mobile friendly. New `GET /api/objectives/firms` and `POST /api/objectives/size`.
- **Size sweep** (`app/objective_engine/sizing.py`, PDF section 11 step 6): sizes the same strategy separately for A (max ROES), B (ruin <= 25% on the post-payout buffer) and C (20% of K at the MC95 drawdown). Results are labelled screening. Adds a lesson line when the best sizes differ by 1.25x or more.
- **Three-verdict strip** (`report.py`, PDF section 11 step 8): one row of A / B / C verdicts with reason codes and headline numbers above the gate tables. Objective A's headline also shows P(daily-loss breach) and DLX.
- **Fixed: the objective engine silently degraded on real app frames.** The app's bars are a RangeIndex plus a `timestamp` column; the engine assumed a DatetimeIndex. Effects were an AttributeError, 1970 market closes and a null permutation p, all swallowed by the pipeline hook. New `ensure_time_index` (adapters), applied in the hook, permutation, sessions and market closes. Pandas 4 deprecations (`.values`, `dayofweek`) removed; the objective tests run clean with warnings as errors.
- **Audit harness** (`scripts/audit_strategies.py`): runs every shipped strategy through the backtest and the objective suite; reports OK, FEW_TRADES, NO_DATA, SUITE_ERROR, UNSUPPORTED or CRASH; retries at larger fixed risk only when sizing rounded every entry to 0 contracts. Exit 1 on a crash.
- **Fixed: every web-cross-platform build job failing.** The "Web, storage and startup tests" step failed on two stale assertions (`test_index_loads`, `test_test_start_here_redirects_to_the_test_page`) that still expected the redirect to `/full-pipeline` after the page became the Test Engine (`/test-engine`). Both now accept the new URL. That step runs before packaging, so all five matrix legs (Windows, macOS, Linux, Chromebook, Chromebook-ARM) went red. Reproduced locally: the CI web tests (92 passed), the from-source smoke test, the PyInstaller build, the frozen-app smoke test and the release zip all pass on Linux.
- **Tests**: `tests/objective_engine/test_sizing.py`, `test_time_index.py`, `tests/web/test_objective_lab_routes.py`.
- **Audit result**: 15 of 16 shipped strategy files score end to end; `T58FinalBotAB_Basket_1m_v1.pine` is a TradingView-only port the in-app parser rejects with a clear message. All 90 bot tests and the fast lane (1016 passed, 7 skipped) pass.

## 2026-11-26 - hard gates, same-days replay, research ledger, agent desk, lifecycle fix, design layer
- **Cliff gate** (`app/validation/cliff_gate.py`): every one-step parameter neighbour must stay profitable after costs, or READY is capped at MARGINAL. Uses the optimizer's own neighbourhood probe as a free pre-screen when its fitness is an R edge, then measures the neighbours with the real engine. Demote-only; unmeasurable = no cap.
- **Independent events** (`app/validation/independent_events.py`): basket and pooled runs also need `min_independent_events_for_ready` (150) independent trading-day events; the pooled promotion step enforces the same floor (`pooled_min_independent_events`). Added as a gate in the gate vector (`events`).
- **Spec conformance** (`app/validation/spec_conformance.py`): cheap pass 1 after the final backtest, full pass 2 only on survivors. Critical findings -> NOT READY, major -> MARGINAL.
- **Same-days replay** (`app/forward_test/same_days_replay.py`, wired into `ForwardTestSession`): backtest over the live days + trade-list diff; any one-sided trade kills the session.
- **Research ledger and closed families** (`app/research_ledger/`): sources / queries / coverage ledgers, A-D evidence for all 100 families, hard close rule (+ manual close / reopen with a written reason), wired into `strategy_space.active_family_names`, the discovery engine's `resolve_families` and `GraveyardGuidance`. Page: `/research-ledger`.
- **Agent desk** (`app/ai/agent_desk/`, page `/desk`): nine roles with role separation enforced at filing time.
- **Fixed: the install folder reappearing after it was deleted.** `get_app_base_dir()` created the folder (and its parents) and wrote a probe file on every call, so any process still alive recreated it, and the vault's restore thread then refilled it. It now never creates the install folder, probes once and caches. New `app/lifecycle.py`: a watchdog ends the app when its install folder disappears (or, for packaged builds, after 20 idle minutes with no job running; `T58_IDLE_EXIT_MIN`), shutdown stops the vault thread, worker pools, memory watchdog and every child process, and `/api/quit` + "Quit T58" in the profile menu close it on purpose. The vault loop, restore and final backup do nothing once the folder is gone and use one shutdown hook instead of a second `atexit`. The phone QR image is written to the temp folder, not `~/.t58-quant-engine`.
- **Design layer** (`static/t58-design.css`, `t58-design.js`): one calm surface scale, hairline borders instead of glows, a quieter backdrop, consistent buttons / inputs / tables / badges, a command palette (Ctrl/Cmd+K) over every page, and a fix for two sidebar items highlighting at once on the Test page.
- **Cleanup**: `tools/benchmark_optimizer_modes.py` moved to `scripts/`; the dead pre-S3 `_research_run_legacy_sync` stub removed. The retired lab templates stay: their job pages still serve runs started earlier.
- **Tests**: `tests/validation/test_t58_new_gates.py`, `tests/ai/test_agent_desk.py`, `tests/persistence/test_lifecycle_no_resurrection.py`; `tests/discovery_engine/test_promotion.py` updated for the event floor.

## 2026-11-25 (later) - CI green again: restored the tools CI and the app call, fixed a Forge crash, enforced the strategy naming rule
- **CI**: the `scripts/` folder had been deleted wholesale, but `full-tests.yml` runs `scripts/build_data_manifest.py` and `web-cross-platform.yml` checks for and runs `scripts/web_smoke_test.py`, so every build failed before running a single test. Restored the tools the workflows, the tests, the app's own "run scripts/..." messages and the README point at (data manifest / data pack / bootstrap, smoke test, test runner, discovery-engine CLI, graveyard seed tools, surrogate and planted-edge studies, MT5 bridge check, real-account check, calendar and macro updaters, preset restamp, run-history prune, integrity benchmark, paper-link check). One-off research scripts stay deleted. `update_macro_data`, `update_event_calendar` and `run_preregistered_families` now also run as `python scripts/<name>.py` (they only worked as `python -m scripts.<name>`).
- **Forge crash**: `run_forge` raised `NameError: _graveyard_diag_kwargs` the first time a candidate failed the Stage 3 gate (the helper was never imported), so a Forge run that reached Stage 3 with any rejection died while logging the graveyard. Fixed in `app/orchestration/forge.py`; `tests/evolution/test_forge.py::test_stage3_rejections_are_diagnosed_and_logged_to_the_graveyard` covers the path.
- **Strategy naming**: the six `*_1m_t58.py` bot legs and the Pine port broke `[STRATEGY_NAME]_[MARKET]_[TIMEFRAME]_[VERSION]` (and `test_strategy_naming` fails the build on that). Renamed to `*_1m_v1.py` and `T58FinalBotAB_Basket_1m_v1.pine`; `app/bots/presets.py`, the research engine's port map and the docs follow.
- **Flaky desktop-UI test run**: with Tk installed, `test_stop_during_step2_ga_reaches_terminal_state_fast` intermittently killed its pytest worker (SIGABRT, "node down: Not properly terminated"): Tk images left by earlier desktop tests were being garbage-collected on the Full Pipeline job thread, and Tcl aborts the interpreter when that happens. `tests/ui/conftest.py` now collects after every UI test so the finalizers run on the main thread.
- **CI guard**: `tests/packaging/test_ci_workflow_paths.py` fails when a workflow names a script or build file that is not in the repo, which is exactly how this broke.
- **Cleanup**: removed the last strategies no bot trades (`ContextDriveLongBracket`, `TrendMomentum`, `RangeBreakout`), as the 2026-11-25 entry below intended; dropped stale README / `.gitignore` references to the deleted `results/` and `scripts/audit_2026_10/`. `data/data_manifest.json` regenerated (its round-trip costs predated the current cost registry).

## 2026-11-25 - repo cleanup: one set of bots, one research folder
- **The three shipped bots are now the latest research bots** (`app/bots/presets.py`, `PRESET_REV` 6): Objective A = T58 final bot A, round 6 (pick A59); Objective B = T58 final bot B (round-4 pick, confirmed best again in rounds 5 and 6); Objective C = BOT_C (2026-11-20), the only later C bot and the only 2026-11-20 pick that beat its predecessor on the sealed holdout. Ids and names are unchanged (`bot-pass`, `bot-payout`, `bot-profit`), so an idle copy in an existing bots database is refreshed on the next start (a running copy is left alone). `app/bots/t58_final_bots.py` and `research_configs()` are gone (merged into `presets.py`). The runtime governor is still an approximation of the research sizing policy, and the round-6 entry filters (A) and crash / regime filters (B) are not applied by the live runtime; `research/t58_final_bots/run_bot.py` is the exact policy.
- **Strategies**: removed the ones no bot trades (ContextDriveLongBracket, IndRuleB, LevelBreakout, TrendMomentum, GoLong, RangeBreakout, TSMOM Pine, Gate27 v2 EA).
- **Folders**: `research/t58-final-bots` and `research/t58_final_bots` (and the matching `results/` pair) were two copies of the same research; one remains (`research/t58_final_bots`, round 6, with only the engine modules round 6 imports). Old-round output, the old bot-search scripts, superseded reports and unused templates / scripts / modules were removed (all of it stays in git history).

## 2026-11-22 - every deployed trade is logged, exports, nav consolidation, Research Integrity fix
- **One trade log for everything deployed** (`app/journal/capture.py`, `app/journal/export.py`): trades from Trading Bots (T58 demo, paper, broker venues), the T58 demo account, and Webhook Relay paper / broker trades now land in the Trading Journal with entry / exit times, price, R, fees, account, strategy, bot and venue. Capture is idempotent (hashed `externalId`), runs at the bot's persist points, and `/api/journal/sync` backfills existing bots. Backtests are never logged.
- **Trade log on the Deploy page**: the Demo tab has its own Trade log card; a "Your bot is trading" strip (Deploy and Forward Test) links straight to the bot page once a bot is running.
- **CSV export with stats**: Trading Journal (`/api/journal/export.csv`, `/export-stats.csv`), the bot page Trades tab (`/trading-bots/api/bot/<id>/trades.csv`, `/stats.csv`) and the demo account (`/api/demo-account/trades.csv`). Cells are guarded against spreadsheet formula injection.
- **Navigation**: Research Lab and Portfolio Builder are now tabs / cards inside Quant Lab; the Strategy Graveyard is a tab inside the Strategy Library; "Book Library" is "Library".
- **Research Integrity page** no longer goes blank: the API degrades block by block and the page script is null-safe, shows a retry message on failure.
- **Prop-firm comparison**: the plans table and side-by-side comparison sit above the firm list.
- **Mission banner** is sticky, clears the header profile cluster (Demo chip, bell, avatar) and compacts its labels when space is short.
- **Coach** avatars: four portraits cross-fade on the launcher and panel header.

## 2026-11-19 - scorer lookahead fix, Payout Hunter gains a Context Drive Long bracket
- **Objective scorecard lookahead** (`app/prop/objective_scorecard.py`): `simulate_starts` booked each trade the moment it was sized, so an overlapping NQ + ES pair was sized (and let through or stopped by the day stop) already knowing the first trade's result. Trades are now sized at entry from closed trades only, booked in exit order, and positions still open pass their risk as `open_risk`, as the bot engine does. `score_net` sized at the exit and is fixed the same way. The research bundler's daily loss cap (`scripts/run_objective_scores.bundle`) now counts realised P&L only, and `as_weight=True` hands the leg weight to the governor before the caps instead of multiplying it into the P&L. The fix lowers the shipped bots' numbers a little and removes most of the gain an NQ + ES book seemed to have.
- **Payout Hunter** (`PRESET_REV` 4): + Context Drive Long Bracket (NQ) x0.5, `strategies/python/ContextDriveLongBracket_NQ_1m_v1.py` (Context Drive Long entries, stop 0.2 x ATR14, target 3x, no trail). P(first payout) train / val / test 80.5 / 61.5 / 7.1 % -> 83.1 / 73.4 / 42.9 %, no busts either way (test has only 14 starts).
- **Evaluation Passer unchanged**: the S&P 500 bracket legs tested for it lost on train and validation after the fix (`docs/T58_BOT_AB_COMBOS_2026-11-19.md`).
- **Tests**: `tests/prop/test_objective_scorecard_no_lookahead.py`, `tests/bots/test_ab_combo_bots.py` (books, bracket file through the real engine: no lookahead, exits are stop / target / flatten, target at 3x the stop), `test_preset_refresh` updated for the four-leg Payout Hunter.

## 2026-11-18 (later) - why the Evaluation Passer stopped, bots in every dropdown, adaptive governors
- **"6 trades then nothing" / "12 months and no trade"**: the demo account's day only advanced when a trade was booked, so one -$526 day made every later bar "down $526 today" and the day stop blocked all entries for months. `demo_account.roll_day`, a session-day key (rolls 18:00 ET), a stale-day guard in `bots/venues.py`, and `row["day"]` on booked trades fix it. A bot backtested on a full NQ/ES contract also rounded to zero contracts; `BotStrategy.risk_overlay` now sizes in micros like the live bot.
- **Risk governor**: leg weight is applied before the cap (a 3x leg could exceed the cushion share); slippage-aware contract sizing; pace-aware sizing, loss-streak / cold-expectancy damping, win-day lock, cushion floor. Presets retuned (`PRESET_REV` 3): the Evaluation Passer was selected on train+validation (hold-out read once); the other two use conservative, unsearched values.
- **Bots everywhere**: Simulator and Replay dropdowns (Manual, Python, PineScript, MQL5, Bots), edge probe and payout forecast accept `bot`, Bots tab on all strategy-tab pages, replay widens to 30,000 bars for a bot.
- **Trading Bots tabs**: the global glossary no longer hijacks tab buttons (`t58-metrics.js` skips controls).
- **Research**: `docs/T58_OBJECTIVES_RESEARCH_2026-11-18.md`, `scripts/run_objectives_research.py`.

## 2026-11-18 - bots everywhere, profit lock, Objective B payout rule
- **Bots as strategies** (`app/strategy/bot_strategy.py`, picker value `bot::<id>`): Test, Optimize, Validate, Full Pipeline, Compare, Payout Planner, Risk Sweep and Replay list bots next to strategies. Leg weights reach the sizer (`StrategyResult.size_multiplier`); the bot's profit lock and loser cut reach the engine. A one-instrument test names the legs it leaves out (Gate 27 swing, other instruments); Trading Bots > Simulation runs the whole bot.
- **Bot optimizer** (`app/optimize/bot_optimizer.py`): leg weights + overlays on train / validation / hold-out; adopts a change only when train AND validation both improve; saves an "(optimized)" copy.
- **Profit lock + adaptive loser cut** (`app/backtest/profit_lock.py`, bot engine): ratcheting stop ladder (100/0, 200/75, 300/150, 400/250, 600/420, 72% trail beyond) and a cut for trades that stay under water. Off by default and shipped OFF: measured on the shipped strategies neither adds edge (see the study doc), so they are options in the bot builder (`lock_scale` 6 is the near-neutral setting).
- **Objective B payout rule** (`payout_rule_mode="winning_days_net_positive"`): payout is due after 5 days of at least $250 (any order) with positive cycle net P&L. Wired into PropRules, the vectorised account, lifecycle, bot governor and the Objective B directive. Payout Hunter retuned to Ind Rule x1 + Compression ORB (ES) x0.25 + Open Drive x0.25; `preset_rev` migration refreshes stopped, untouched copies once.
- **Research**: `docs/T58_BOT_OPTIMIZATION_2026-11.md`. Objective A pass odds unchanged (35-59% in 30 days, not 65%); NET unchanged; FOMC shows no edge as a strategy or filter.
- **Tests**: new bot, profit-lock, payout-rule and preset-refresh tests; stale naming/stub tests aligned with the current naming convention.

## 2026-11-17 - custom bot builder, objectives wired into every engine, strategy testing plan
- **Custom bots** (`app/bots/builder.py`, `/trading-bots` "+ New bot"): one form with five choices (name and goal, strategies, risk style, where it trades, daily limits) and a live plain-words summary ("risks $500 per trade, 25% of the loss limit, stands down after losing 40% of the daily limit"). Strategies come from a catalog of every file in the library (instrument, timeframe, one-line idea, daily-bar files flagged unsupported), each with a size weight; a pasted or uploaded strategy can be saved to the library from the same form and is load-checked before it is accepted. Risk is three styles per goal (Conservative / Balanced / Aggressive) plus every governor setting with a plain-words help text; out-of-range numbers are clamped with a warning, never a dead end. New bots start in the bot sandbox. "Edit everything" on the Settings tab reopens the same form for any bot, including the shipped ones. New API: `/trading-bots/api/builder`, `builder/preview`, `bots/create`, `bot/<id>/update`, `strategies/add`.
- **Objectives in the engines** (`app/objectives.py`): one registry for Objective A (pass), B (get paid), Net profit and the legacy Balanced blend (still the default, so existing behaviour and tests are unchanged). Discovery engine (ranking, champion annotation, `EngineResult.objective_key`), Forge (fitness and CPCV/PBO metric), full pipeline (lifecycle mode, audit report, rulebook gate), Evolution Lab (`EvolutionConfig.objective_mode`), Speed Run, the portfolio composer (`PortfolioConfig.objective_mode`, objective-aware combo scoring) and the bot engine all read it. Net profit ignores every prop-firm rule, including on the bot engine (rule-free live rules on a sandbox bot). The web form offers A / B / Net profit / Balanced. `tests/test_objectives_wiring.py` fails if an engine drops the wiring.
- **Bot presets**: the three shipped bots no longer reference two strategy files that are not in the repo (Gap Aligned Drive, Liquidity Sweep Reclaim); they follow Open Drive + Ind Rule + Context Drive. A bot whose strategy file is missing skips that leg with a warning instead of halting.
- **Research**: `T58_Strategy_Testing_Plan.pdf` (hypotheses, tests and kill rules per objective, built from re-running all seven intraday strategies).
- **Tests**: `tests/bots/test_builder.py`, `tests/test_objectives_wiring.py`.

## 2026-11-16 - Trading Bots (Deploy section)
- **Trading Bots page** (`/trading-bots`, `app/web/bots_routes.py`, `trading_bots.html`): three preloaded bots calibrated from the Game Plan (Evaluation Passer = Objective A, Payout Hunter = Objective B, Net Profit Compounder = net profit). Default venue is the T58 demo account; one dropdown switches to a paper sandbox or a connected prop-firm/broker account (broker start needs the live-deploy unlock and the typed phrase).
- **Bot engine** (`app/bots/`): risk governor sizes every trade from account size, rules, P&L, drawdown, progress and day state; engine with level-signal entry semantics matching the backtest; simulation replay of the bundled 1m history or a live feed; full trade log, equity curve, per-strategy breakdown and plain-words "why trading / not trading".
- **Research** (`docs/T58_BOT_RESEARCH.md`, `scripts/bundle_research.py`): 162 bundles and 228 Open Drive variants tested; recovered Gap Aligned Drive and Liquidity Sweep Reclaim into `strategies/python/`.
- **Tests**: `tests/bots/`.

## 2026-11-15 - renamed to T58 Quant Engine; every shipped strategy is preloaded
- **Rename**: the app, window titles, web/PWA name, reports, launchers, build artefacts (`T58-Quant-Engine`), docs and the README / social / logo images now say **T58 Quant Engine** instead of "T58 Quant Algo Backtester". The per-user data folder is now `T58 Quant Engine`; an existing `T58 Prop Algo Backtester` folder is renamed in place on first launch so no data is lost. The internal OS-keychain service id (`T58PropAlgoBacktester`) is intentionally unchanged so saved licence / API keys keep working.
- **Strategy preload fix**: `app/strategy/default_library.py` listed only four Python files, so on first sign-in every other shipped strategy (all MQL5 and Pine Script ones, and the other Python ones) was moved to a backup folder. The default list is now discovered from the shipped `strategies/` folder (the bundle in a packaged build), so every `.py` / `.pine` / `.mq5` file committed there is preloaded for every new user, with no list to maintain.

## 2026-11-12 - one number everywhere, exact failure diagnosis, definitions on every metric and check
- **Why the numbers disagreed**: the dashboard, test page, Library and Champion page mixed two windows (development ~80% vs full history incl. the sealed holdout). Every stored result now carries `window` / `window_info`; dashboard cards and Library rows use one window per card; the Library Backtest tab has a Development / Full-history toggle and a reconciliation table (e.g. 390 + 73 = 463 trades).
- **Exact failure diagnosis** (`app/guidance/failure_diagnosis.py`): turns Champion Check reasons into named causes with the failing numbers, quantified fixes (e.g. trades still needed for the lower bound to clear zero), and a straight answer on whether the optimizer can help. Shown on dashboard cards, the Library Backtest/Optimize tabs, Optimize page, verdict popup. Re-running the same pipeline is no longer suggested when it cannot change the result.
- **Definitions everywhere**: Eval/Payout pass chance, Walk-Forward, WF-GA, Sensitivity, Parameter robustness, Regime matrix, Pooled OOS, Champion Check, PBO and the rest are clickable (popup: what it is, how it is calculated, what counts as a pass, what to do if it is not). Validate check cards get an info icon.
- **EV verdict**: `EVVerdict.blockers` so the "EV TEST FAILED" message quotes the actual blockers, not the trailing notes.
- **Tests**: new suites for diagnosis, window reconciliation and definitions; updated stale tests for the unseen-evidence gate (P1-10), fail-closed holdout (P1-11), Alpha Futures presets, Buy Challenge firm cards, whole-contract live sizing.

## 2026-11-11 - audit follow-ups: 30-day scoring wired in, sequential forward test, champion ladder, mission fix
- **Index-401 crash**: `PythonStrategy` cached the imported module, so a strategy holding state sized for one DataFrame raised `index N is out of bounds` on the next, longer one. On failure the cached module is evicted and the call retried once on a fresh import; genuine strategy errors still surface unchanged.
- **Discovery Engine scores the 30-day objective**: every champion carries a `thirty_day` record (`evaluate_thirty_day`: P(pass <= 30d), dependence-aware 95% interval, bust rate) and prop-mode ranking is by (lower bound, P(pass 30d), edge_lb_r). The CLI takes `--prop-preset` (default `lucid_50k`) instead of a bare `PropRules()`.
- **Forward gate**: the "95% lower bound >= 65%" gate needed 12/12 passes at n=12 (6.9% power at a true 80%). It is not loosened; `app/validation/sequential_forward.py` adds a pre-registered Wald SPRT (p0 0.40, p1 0.65, alpha 0.05, beta 0.20, n_max 40) with an exact operating characteristic, non-overlapping attempts and an INCONCLUSIVE outcome. `validate_prop30` confirms only on ACCEPT_TARGET.
- **Opportunity scanner**: `max_contracts` is in minis (x10 micros), one position at a time, and trades are cut at the preset's flatten time (late entries skipped).
- **Lucid**: payout cadence is 5 trading days (was 3).
- **Exit lab**: simulation starts on the entry bar for open-filled entries (`fills_at_open`); close-filled entries still start at the next bar.
- **Champion ladder**: candidate -> champion -> forward testing -> production ready. One "Promote to Champion" step replaces "Promote to Validated"; legacy `validated` reads as candidate and `champion_candidate` as champion.
- **T58 Mission** follows the strategy's record on the Champion board, so a tested, validated and promoted strategy no longer leaves the mission on "Test a strategy".

## 2026-11-10 - 30-day prop evaluation research initiative
- **New evaluator** `app/prop/thirty_day.py`: P(pass within 30/60 calendar days of purchase), purchased every weekday, floating drawdown/daily loss, cost stress, regimes, losing streaks and a dependence-aware 95% interval. It never reports eventual/chain MC pass as a 30-day number.
- **Audit fixes**: `sizing_summary.skip_rate` is now per signal (was episodes/bars); `run_attempt_replay` gains opt-in calendar-day, truncation and mid-signal controls (defaults unchanged); rolling-evaluation labels say *trading* days.
- **Research stack**: feasibility screen, opportunity scanner (NQ/ES/GC), frozen-entry exit lab, shared-risk portfolio builder, validation gate with independence audit and forward registry, plus `scripts/run_prop30_research.py` and `scripts/audit_gad_engine.py`. See `docs/PROP30_AUDIT.md`.
- **Result**: the bundled data does not establish a strategy meeting the 65% (95% lower bound) 30-day target; the existing NQ Gap-Aligned Drive passes 0.0% within 30 days.
- **Tests**: `tests/journal` suite skips cleanly when `app/journal` modules are absent.

## 2026-11-09 (second pass) - tabs, demo deploy, trimmed navigation
- **Account Settings** is one tabbed page: Account, Notifications (with the Discord and briefing cards), API Keys, Achievements, Support. The old `/settings/api-keys`, `/support`, `/achievements`, `/settings/notifications` URLs redirect to the matching tab.
- **University** is three separate pages: Courses, Resources, User Manual (rewritten). `/education/knowledge-check` still redirects to the course module.
- **Deploy** has a *T58 demo account* pane (pick a saved strategy, get the TradingView alert) beside the MT5 pane; `/demo-account` redirects there.
- **Removed pages**: Prop Firm Rulebook page and Trader Profile (the rulebook library stays inside the pipeline and discovery engine, whose run notes now record looks and G0 status).
- **Quant Lab menu** lists only Quant Lab and Research Lab. Investing: click a holding for details and a one-click sell (`/investing/api/close`).
- **Global Events map** is readable in light mode; the Endless Sands scene has a walking traveller.
- **Vectorized screen** now covers breakeven and time-stop exits (scalar-parity tested). Resting orders, partial exits, flatten rules and prop state still go to the full engine.
- **Bundled data** is ES, NQ and GC only (`data/data_pack.json` refrozen). The pooled-edge test needs 8 markets and reports INSUFFICIENT until the extended pack is added.
- **TradingView bridge**: a Pine *strategy* template in addition to the settings indicator, plus a Bridge page (`/pine-indicator/bridge`) that decodes and verifies a settings ID.
- **Reports** open with a plain-English summary; validation reports explain each check in a sentence.

## 2026-11-09 - University, starter data, planner and a calmer interface
- **First launch**: the first screen is always the license key + email page. A leftover app password from an earlier install is cleared on first activation, so a fresh install never asks for a password it does not have. Re-activating on an existing install keeps your password.
- **Starter data**: ES, NQ and GC history ship inside the app and are copied into your data folder on first run (each file once; delete one and it stays deleted). GC is a plain dataset: it is not part of the sealed-holdout data pack.
- **Payout Planner** (Test): expected attempts to a first payout, expected fee spend, expected calendar days, the budget for 90% confidence, Lucid 50k vs 100k side by side, and the effect of running two to four evaluations in parallel. Enter a price for any account the fee table does not list.
- **TradingView bridge**: every report carries a settings ID. Add the *T58 Settings* Pine indicator once, paste the ID, and the chart shows the exact configuration of the backtest. A cut-off ID is caught by its checksum.
- **Adaptive risk modes**: Conservative (survival first), Balanced (the previous behaviour, unchanged) and Accelerated (sizes up to 1.25x while every protection is quiet and drops the extra the instant one fires). No mode can override the account's hard daily-loss / drawdown protections.
- **Reports**: tap-to-exclude breakdowns by weekday, killzone and hour, a month-by-year heatmap, and plain-words ablation ("With this rule: -18.3% result, 377 trades removed").
- **Data health cards** with one-click fixes (back-adjust contract rolls, drop duplicates, sort, remove impossible bars). Fixes always save a new file; your original is never touched.
- **Indicator cache**: a shared disk tier keyed by a content hash of the data, so parallel workers reuse each other's indicator series.
- **Dashboard**: an optional, collapsed-by-default live P&L panel, earned by promoting a first strategy to champion and switched on under Account > Personalize.
- **T58 prop-firm demo**: every rule shown in plain words with where you stand, a pass-chance estimate once 15 trades have closed, and a card on the Deploy page.
- **Pages**: "Education (Course)" is now **University**. Search Lab, Evolution Lab, Forge, Speed Run and Multi-Instrument Speed Run are retired as pages (their searches are Strategy Discovery presets). Research Agent and Research Director are one **AI Research** page. Optimize / Validate / Test lead with three steps: strategy, market data, timeframe.
- **CI**: a fast lane (unit + parity, `pytest -m "fast and not slow"`) on every push, and the full suite in four shards (`--shard N/4`) nightly, on tags and on demand.
- **Tests**: the suite no longer needs a committed EURUSD sample: a deterministic stand-in is generated for the session and removed afterwards.



## 2026-11-07

Implements the independent code audit (all findings except the LAN warning, which was deliberately skipped), plus the Replay / Live Monitor / prop-simulator overhaul and a payout-forecast layer on validation.

## Read this first: numbers that move

**Equity-curve timing (audit finding 4).** Equity is now marked when a signal-exit is *scheduled*, not one bar earlier, matching how fills actually happen. Reported **max drawdown and Sharpe shift slightly** on strategies with signal exits; trade lists are unchanged. No existing test pinned the old numbers, so none needed re-baselining; new tests cover the timing and the portfolio-engine mirror. Switch: `_EQUITY_SIGNAL_EXIT_TIMING` in `app/backtest/execution.py`; the same ordering is mirrored bit-for-bit in `portfolio_engine.py`. Re-run saved strategies before comparing to old reports.

## Performance and reliability
- **Skip-memo in the bar loop (finding 1).** Repeated identical skipped entries are cached (keyed on direction, equity, stop/target/trail distances, and the raw price for fallback stops); only *skipped* plans are cached and it is disabled under adaptive risk. Parity tests compare trades, equity and counters against the old path on plain, adaptive-risk and prop-account configs. Measured 4.6-5.7x on a workload that was ~99.8% skips; the gain scales with the share of skipped entries, so ordinary strategies will see less.
- **Day-index cache lock + `_LOOKAHEAD_CACHE` (finding 3).** Removes a rare crash in long jobs.
- **`dayofweek` -> `day_of_week` (finding 5)** across 18 files.
- **Process workers for sweeps (finding 2).** Walk-forward, sensitivity and parameter robustness run on a spawn-safe process pool (`app/validation/process_sweep.py`, same initializer pattern as Search Lab) with a serial fallback. Tested on a spawn pool on Linux; **not yet run on the Windows build**.
- **Speed Run Phase 2 stays on threads.** The benchmark (`scripts/bench_speed_run_phase2.py`) did not finish in the time available, so the move was not made without a measurement. Re-run it on a real machine before changing.
- **Build hygiene (findings 6/7).** `config/requirements-core.txt` and `requirements-extras.txt` added (`requirements.txt` remains the full install for CI/release); the web build job now `needs: test`. A fully pinned cross-platform lock must be generated on your machine (`pip freeze > config/requirements.lock`).

## Interactive Replay and Live Monitor
Shared chart kit (`t58-chart-kit.js`) and rewritten drawing tools (`chart_drawing_tools.js`); both pages use it, Live Monitor panes 2-4 included.
- Chart types: candles, hollow, bars, line, area, baseline, Heikin-Ashi.
- Indicators: SMA, EMA, WMA, Bollinger, VWAP, Donchian, Supertrend on price; RSI, MACD, Stochastic, ATR in their own panes; volume.
- Drawing: trend, ray, extended, horizontal/vertical line, arrow, channel, Fib retracement/extension, measure, box, ellipse, path, text, long/short R:R. Select, move, edit handles, colour/width/dash/fill, lock, clone, magnet, undo/redo, hide/lock all, per-symbol persistence.
- Settings: 5 themes, candle colours, grid, crosshair, log/%/indexed price axis, timezone, hi/lo and last-price lines, watermark, legend, full-screen, PNG screenshot. Preferences persist.
- Replay: follow mode, entry-to-exit lines, SL/TP zones, go-to-time, step size, open-trade chip, new shortcuts (Home/End, B/S/C, Shift+arrows). The chart never receives future bars.
- Replay prop panel: trailing / end-of-day / static drawdown, daily loss, min days, consistency rule, sticky pass/fail banner, firm-preset dropdown.

## Prop firm simulator
- New rules: end-of-day trailing drawdown, floor lock at starting balance, daily-loss lock-the-day, eval time limit.
- Choosing a firm preset fills rules, fees and profit split; the preset note shows whether the firm allows algos.
- Rough EV card, plus a **Payout forecast** panel (below).

## Payout forecast (validation)
Answers "will this get paid?", not "does this pass our gates?".
- Per firm preset: Monte Carlo plus a rolling replay from real start dates; Wilson lower bounds; the decision uses the *lower* of the two.
- P(paid | pass) and expected payout, then **ranked by conservative EV per month**. Trades are rescaled to each firm's account size at constant risk %.
- Graded **OUT-OF-SAMPLE** when run on the held-out 30%, otherwise **IN-SAMPLE (optimistic)**.
- Verdicts: PAYS / MARGINAL / DOES NOT PAY / NO FEE DATA. Informational in the full pipeline: it never changes the pipeline verdict.
- Calibration ledger (`payout_forecast_ledger.jsonl`): log real eval outcomes; forecasts are shrunk toward reality when they have been too optimistic, never raised.
- `score_vs_payout`: Spearman check of whether the T58 score actually tracks payouts on your saved strategies, and it will say so when it does not.
- Routes: `POST /api/payout-forecast/run`, `POST /api/payout-forecast/outcome`, `GET /api/payout-forecast/calibration`.

## Known limits
- The forecast ranks firm fit and records real outcomes; it does not trade on live firm accounts. The existing Deploy connectors are unchanged.
- LFS market-data files were unavailable during testing; tests needing them were skipped or fail for that reason.
- Three `test_translator` failures and one 1-minute-data strategy test fail in this checkout for reasons unrelated to these changes (a shipped expression-style strategy; missing 1m data).

## 2026-11-04 reliability audit

Goal: fewer false rejections of strategies that really have an edge, without loosening what protects against fake edges. Every change
replaces a measurement that conflated two things with one that measures the thing it names. Faster strategies are preferred over slower
ones (70% in 30 days beats 80% in 150 days) as a **ranking/score** input, never as a gate.

## Calendar days, not trade-days
* `app/prop/account.py`, `simulator.py`, `vector_account.py`: every attempt records the CALENDAR days it lived (`calendar_days_to_pass`,
  first-attempt state/days). `days_to_pass` stays a trading-day count (days with a trade) and is no longer used as a calendar figure.
* `app/monte_carlo/engine.py`: `median_calendar_days_to_pass`, `pass_within_days_pct {30,60,90,180}`, `attempt_outcomes`,
  `attempt_calendar_days`, `speed_factor`, `speed_adjusted_pass_pct`. The legacy Wilson interval now uses a fixed 30-day attempt window.
* `app/scoring/speed.py`: `speed_factor = (30 / calendar_days) ** 0.5` (1.0 at <= 30 days). 70%@30d = 70.0, 80%@150d = 35.8.
  Used in the scorecard (`speed_efficiency`, weight 4), sweep ranking, planted-edge checks and `book_prop_account`.

## Report items
| Item | Change | Files |
|---|---|---|
| P0-1 | Outer (nested) bootstrap pass interval replaces the n_eff Wilson interval (which measured slowness) | `monte_carlo/outer_bootstrap.py`, `engine.py`, `full_pipeline.py` (`outer_bootstrap_*`) |
| P0-2 | DSR on unseen (holdout + OOS) trades; failure = score input (`dsr_unseen`) + cap, not NOT READY (`dsr_hard_gate=False`); same-fingerprint ledger trials decay on a 5-year half-life instead of never | `audit_layers.unseen_dsr`, `full_pipeline.py`, `validation/trial_ledger.py`, `scoring/t58_scorecard.py` |
| P0-3 | PBO: midrank ties, one representative per correlation cluster, informational (`pbo_informational=True`) | `validation/cpcv.py`, `validation/effective_trials.py`, `full_pipeline.py` |
| P1-1 | One uncertainty treatment per quantity: when the holdout confirms the edge, the search-bias deflation is not applied again | `audit_layers.py`, `ev_verdict.py` |
| P1-2 | Expectancy gate uses the UNSEEN lower bound at 2x costs; the in-sample bound only ranks | `full_pipeline._attach_unseen_cost_bound` |
| P1-3 | Stale (old but primary-verified) rules stamp = banner + deployment-checklist blocker, not a verdict demotion; never-verified rules still cap | `prop/presets.rules_stamp_state`, `audit_layers.py`, `orchestration/deployment_checklist.py` |
| P1-4 | Data manifest: READY from >= 3 years when the cross-market transfer test passes; otherwise 3-5 years still blocks READY. Synthetic / unreadable / roll-gap data stay hard blockers | `data/data_manifest.py` |
| P1-5 | Seed gate: 20 seeds x 300 sims, only the spread in EXCESS of Monte Carlo noise counts; fewer than 20 seeds = gate dropped | `full_pipeline.py` |
| P2-1 | FORWARD-TEST CANDIDATE earned on edge evidence alone (holdout confirmed, null ok, unseen cost bound > 0, EV > 0) | `orchestration/verdict_ladder.py`, `audit_layers.edge_evidence_for_ladder` |
| P2-2 | Empirical-Bayes shrinkage of the unseen edge (only ever lowers the EV pass rate), family prior, SPRT forward-test plan | `audit_layers.edge_shrinkage_and_plan` |
| P2-3 | GA objective default `edge_lb_r`; leaderboard clustering helper; edge book scored as ONE prop account | `full_pipeline.py`, `validation/effective_trials.cluster_leaderboard`, `portfolio/edge_portfolio.book_prop_account` |
| P3 | Sizing rule fixed from the firm's limit before the search (no dev result used); planted-edge tests extended | `full_pipeline._size_by_rule` (`size_rule="rule"`), `tests/orchestration/test_planted_edge_calibration.py` |

## Fix 1 -- per-attempt subscription billing in the EV
`orchestration/ev_verdict.py`: each simulated attempt is billed `monthly_fee x ceil(calendar_days / 30)` (29 -> 1, 30 -> 1, 31 -> 2, 61 -> 3);
passes also pay the activation fee. `EV(p) = p(qV - A - C_pass) - (1-p) C_fail`, break-even is the exact root, `ev_per_month` is reported,
and the pass-rate lower bound feeds an EV lower bound. Tests in `tests/packaging/test_gate_tightening_2026_10_15.py`.

## Fix 2
* 2a `orchestration/gate_histogram.py` + `scripts/gate_kill_histogram.py`: fail rate per gate, fail rate among runs with point pass >= 80%, sole-killer counts.
* 2b `scripts/planted_drift_sweep.py [--check]`: planted drift 0 / 0.05 / 0.10 / 0.15 / 0.20 / 0.30R x 20 seeds through the statistical gate stack (the nightly regression; targets: 0.15R detected >= 75%, 0R false positives <= 5%, 0.12R forward-test candidate >= 60%).
* 2c per-family DSR scope with fingerprint clustering and the ledger decay change above; the DSR on unseen data uses the clustered effective trial count.

## Measured planted-drift results (20 seeds, topstep_50k rules, 1 trade/day, $150 risk, 5 years)
| planted edge | READY-equivalent detected | FORWARD-TEST CANDIDATE | old stack passes | mean pass % | pass LB (new / old) |
|---|---|---|---|---|---|
| 0.00R | 0% | 0% | 0% | 19.7 | 8.6 / 6.5 |
| 0.05R | 0% | 5% | 0% | 36.6 | 20.0 / 16.5 |
| 0.10R | 0% | 40% | 0% | 56.3 | 36.9 / 31.7 |
| 0.12R | 0% | 60% | 0% | 63.3 | 44.3 / 38.1 |
| 0.15R | 15% | 80% | 0% | 74.0 | 57.1 / 48.8 |
| 0.20R | 65% | 95% | 20% | 85.8 | 73.1 / 62.9 |
| 0.30R | 100% | 100% | 100% | 96.9 | 92.5 / 80.4 |

Targets: 0R false positives <= 5% **met (0%)**; 0.12R forward-test candidate >= 60% **met (60%)**; 0.15R forward-test candidate 80%.
0.15R READY-equivalent detection >= 75% is **not met (15%)**. READY-equivalent includes the 70% pass-probability lower-bound bar, and a 0.15R edge
traded once a day on a 50K account only passes ~74% of attempts, so the bar cannot be cleared by any honest interval; the new interval raised the
0.15R lower bound from 48.8 to 57.1 and the old stack detected 0%. With 2-3 trades a day the 0.15R pass rate is ~78-80% and detection is 4 of 8 seeds
(0R stays 0 of 8). I did not lower the 70% bar to hit the number: it is the HIGH-CONFIDENCE label, and under P2-1 a strategy no longer needs it to
reach FORWARD-TEST CANDIDATE. `scripts/planted_drift_sweep.py --check` will therefore report the 0.15R READY target as missed until you decide
whether to relax that bar or size/trade more often.

## Not verified here
The genetic-search stage of the full pipeline was not run end to end on real market data (none in the sandbox); the planted-drift sweep exercises the
statistical gates on synthetic trade streams. Run `python scripts/planted_drift_sweep.py --check` and a real pipeline run before relying on the new defaults.

## Follow-up pass (same audit, app + docs consistency)
| Area | Change | Files |
|---|---|---|
| Prop presets | 25k accounts for FTMO, Apex (EOD and intraday) and Lucid; every preset carries a rules source link; a 30-day in-app *rules re-verified* acknowledgement (`/api/prop-presets/<key>/acknowledge`, stored in `data/preset_stamps.json`). 25k prices are unknown (None), never guessed | `prop/presets.py`, `_lifecycle_rules_js.html` |
| Edition 1.1 / Rulebook | Edge Rulebook page and calculators (z-bar, trades needed, required lift, alpha ledger, binary screen), LLR kill line in the forward-test monitor, `rulebook_screen` on every Full Pipeline result | `validation/rulebook.py`, `forward_test/sprt_monitor.py`, `templates/rulebook.html` |
| Champion | T58 score per row, 1st/2nd/3rd podium, per-row promotion assessment and *Promote to Champion*, replacement comparison against an overlapping champion; the rerun-checks block was removed | `scoring/champion_board.py`, `templates/champion_simple.html` |
| Consistency | One source for the READY bar (`orchestration/ready_bar.py`) feeds the Test side panel and popups; Full Pipeline fitness default is `edge_lb_r` on the page as in the config; stale "100 trades", "last 20%" and "Lucid only verified" text removed | `templates/full_pipeline.html`, `scoring/metric_defs.py` |
| UX | Test / Validate Advanced options split into labelled sections with one-line explanations; Run Batch / Schedule Batch moved into Test → Advanced → Batch & scheduling; Create page examples and flow strip | `templates/full_pipeline.html`, `validate_simple.html`, `section_start_here.html` |
| Deploy / Dashboard | `/api/portfolio` (per-account firm, P&L, open and past trades, health); Deploy overview with next-step line; Dashboard cards default OFF, enabled under Personalize only when an account has trading activity | `live_deploy/portfolio.py`, `static/t58-portfolio.js` |
| Global Events | Regime intelligence with printed rules, macro releases, central banks, sessions, futures stats, vol regime, cross-asset, correlations, geopolitics | `global_events/intel.py`, `static/global-events/intel.js` |
| Replay / prop sim | Next / previous trade jump, keyboard shortcuts, max speed; equity-floor-target chart, risk-per-trade sweep with a recommended level, Wilson ranges | `replay_view.html`, `static/t58-propsim.js` |
| Data | Frozen NQ / ES / MNQ / MES pack with a calendar-fixed sealed window and content hashes | `data/data_pack.py`, `scripts/freeze_data_pack.py`, `data/data_pack.json` |
| AI | Auto provider chain (saved cloud key first, Ollama fallback), longer Ollama timeouts, fake-Ollama-server tests | `ai/ollama_settings.py`, `ai/ollama_transport.py`, `tests/ai/` |
| Speed | Promotion steps reuse one built strategy per candidate instead of re-importing it for every slice | `discovery_engine/engine_steps.py` |

Done in the 2026-11-05 follow-up pass (see the section at the end of this file): E8 One 25k and LucidFlex 25k/50k/100k presets (UNVERIFIED -- secondary sources only), the GA-vs-random proof harness (`app/optimize/ga_vs_random.py`, `python -m scripts.run_ga_vs_random`), elite fitness-noise re-evaluation (`app/optimize/elite_reeval.py`), the n_eff 0.80/0.90/0.95 sensitivity display and the per-step promotion pass/fail summary on the Discovery Engine results page. Still open: the desktop (tkinter) Champion rerun button, and the surrogate false-discovery study at +0.10/+0.20/+0.30R -- the script (`python -m scripts.run_surrogate_study`) runs for hours at the full 60 null runs, and the gate (`gate_status`) stays CLOSED until a fresh saved report shows < 5% false discoveries.


## 2026-11-05 follow-up pass

* **Adaptive risk is ON by default** for Test (Full Pipeline): `FullPipelineConfig.adaptive_risk_enabled = True`, the Test page box is pre-ticked, and the CLI and Speed Run inherit it. Optimize/Refine forms are unchanged (the Test page notes the two must match to be comparable).
* **Presets:** `e8_one_25k` (scaled from the verified $100k E8 One configuration -- E8 One is configurable, no $25k page was found) and `lucid_flex_25k/50k/100k` ($1,250/$3,000/$6,000 targets, $1,000/$2,000/$3,000 loss allowance, 50% evaluation consistency; eval drawdown type assumed EOD trailing). All are unstamped, so they cannot support a READY verdict until you re-read the firm's page and acknowledge them. Prices are None.
* **GA vs random:** equal-budget paired comparison with an exact sign test. On the built-in sphere, Rastrigin and needle landscapes the GA won 29-1, 29-1 and 30-0 of 30 paired seeds. This proves the search loop climbs; it does not prove any strategy has an edge.
* **Elite re-evaluation:** the top 3 candidates are re-scored on 2 fresh Monte-Carlo seeds and the best average wins (`RefinementConfig.elite_reeval_count/repeats`; 0 disables). The report is on `RefinementResult.elite_reeval`.
* **n_eff sensitivity:** the effective-trial count at correlation cut-offs 0.80/0.90/0.95 is shown beside the Discovery Engine result (`TrialVerdictInputs.sensitivity`).
* **Promotion display:** each champion shows "N of 5 checks passed, M failed, K not run".
* **Optimize page** advanced options regrouped into six sections (same field names).
* **Fixes found while making the suite clean:** the vectorised Monte-Carlo kernel skipped the "first attempt busted" bookkeeping on steps where every live path failed (e.g. the inactivity rule), so `attempt_outcomes` disagreed with the per-path loop (10 parity cases failed); `default_library.py` listed an uncommitted strategy file; alpaca tests now skip when the optional `alpaca-py` is missing.
* **Speed:** Monte-Carlo percentiles sort each array once; `_periodic_max_drawdown` no longer copies the whole equity frame. Profiling a full pipeline run showed the remaining time is the bar-by-bar execution loop and pandas expression evaluation -- no further change there was safe to make without risking the numbers.
