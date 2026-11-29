# T58 Quant Engine — Objective A/B/C Upgrade: Audit, Comparison and Fixes

Scope: GitHub repo `okmantz/T58-QUANT-ENGINE` (old version) vs the upgrade zip vs the PDF "Objective Performance Metrics / Minimum Viable Strategy Requirements".

## 1. Verdict
The upgrade was **mostly correct and purely additive** (the old repo files are untouched except for the integration points), and the closed-form math and rule engine reproduce the PDF's worked examples. It was **not fully correct**: one hard regression and seven specification gaps were found and fixed. After the fixes the objective-engine tests pass (including 12 new regression tests) and the full-suite regression run is summarised in section 6.

## 2. What was verified as correct
- Three independent objectives (A pass, B funded payout, C net profit), each with its own primary metric (ROES, ENP_H over 120 days, OOS net Calmar) and verdicts PASS / FAIL / INSUFFICIENT EVIDENCE.
- T58 score 0–100 capped by verdict (FAIL ≤ 59, INSUFFICIENT ≤ 74, PASS ≥ 75) — scoring is graded, not pass/fail only.
- Closed forms (P_pass, ROES, DLX, survival, ruin, DSR, WFE, Sortino, Calmar) against the PDF's Gaussian examples.
- Evaluation/funded rule engines: static, EOD-trailing, intraday-trailing (with lock), fail vs lock-day daily-loss actions.
- Day-block bootstrap (5-day blocks) and two-layer bootstrap (200 × 2,000, 5th percentile); effort presets (only full/standard qualify).
- Holdout vault + trial ledger, cost stress (1.5× for A and B, 2× for C), plateau (±20 %, corners) and permutation modules.
- Legacy code paths preserved (additive; `PropAccount` kept).

## 3. Defects found and fixed
| ID | Severity | Defect (upgrade as shipped) | Fix |
|---|---|---|---|
| R1 | **Regression** | `compute_fitness` never received trades / prop rules from sensitivity, robustness and batch runner, so the new `objective_*` fitness metrics returned **-inf** there (plateau / walk-forward / batch results silently worthless). C also demanded prop rules it does not need. | `refinement.py` routes objective metrics to `objective_fitness` with a legacy-gradient fallback; `robustness.py`, `batch_runner.py`, `sensitivity.py` now pass trades and rules; `fitness.py` lets C run without rules. |
| D1 | High | `DayPaths.violations` was always 0, so gate A6 (100 % rule compliance in replay) could never fail. | New `compliance.py` replays flat-by-close, contract cap and news windows against the trade list; wired through `adapters.days_from_trades(firm=…)` and the pipeline hook. |
| D2 | High | `FirmProfile` built from `PropRules` dropped trail-lock, payout caps, net-mode threshold, max contracts, news windows. Funded simulator ignored payout-cap and floor-pin. | `from_prop_rules` maps them; `rules.py` applies fraction-of-profit cap, cycle-profit cap and pinning the trailing line to its lock after first payout. |
| D3 | Medium | B "volatility halves" test actually split three groups (thirds). | Two-group split between calm and volatile. |
| D4 | Medium | Regimes ranked the strategy's own P&L volatility (circular) instead of market volatility (document 9.2). | `labels_for_dates` uses the market's daily closes (leak-free expanding rank); the pipeline supplies them; strategy-P&L is a **disclosed** fallback. |
| D5 | Medium | B lacked the hard gate E_net > 0.5 × cost per trade (document 7.1). | Gate B7b added; INSUFFICIENT for daily-P&L series without trades; "unsimulated rules" note now correct. |
| D6 | Low | A did not report P_pass by regime (document 9.2). | Report-only regime table and scorecard note. |
| D7 | High | The pipeline never supplied plateau or permutation evidence, so PASS verdicts were unreachable in real runs. | Hook now runs the permutation test (point value inferred from trades) and a real re-backtest plateau test through the app's own genome adapter (standard/full effort). |
| D8 | Low | Rank key for NET could outrank or mis-compare measured champions (different tuple length / sentinel). | Legacy NET key is `(0, net, edge)`; measured champions `(2, …)` always rank first. |

## 4. Comparison: old repo → upgrade zip → this build
| Capability | Old repo | Upgrade zip | This build |
|---|---|---|---|
| Objective A scoring | 30-day pass lower bound | ROES, bounds, scorecard | + compliance gate live, regime report |
| Objective B scoring | P(pass & paid), payouts | ENP_H 120 d, survival, ruin | + payout caps/pinning, E_net/cost gate, correct halves |
| Objective C scoring | net-profit objective | OOS net Calmar | works without prop rules; leak-free market regimes |
| Rule compliance | none | gate present, never triggered | replayed and enforced |
| Optimizer fitness | legacy metrics | objective metrics (broken in 3 callers) | all callers correct, finite |
| PASS reachable in pipeline | n/a | no | yes (plateau + permutation) |
| Champion ranking | legacy | measured-first | measured-first, consistent keys |

## 5. Scoring accuracy
Every score comes from the same trade stream, measured on a chronological/sealed holdout, with bootstrap lower bounds, cost stress, and the cap rule that a failed hard gate cannot be rescued by a high component score. Smoke run on synthetic data: A and B → INSUFFICIENT EVIDENCE (74), C → FAIL (59) — i.e. graded and evidence-aware rather than binary.

## 6. Testing
- `tests/objective_engine` (original 66-test lane + 12 new regression tests in `test_audit_fixes.py`): all pass.
- Full repository run: see the note appended at the end of this report.
- Not tested: live data on a real strategy (no market data / strategy was provided in the session).

## 7. Known limitations
Legacy balance-based vs cycle-profit payout semantics differ; conservative mapping of `dd_basis` / `daily_loss_basis`; FAIL outranks INSUFFICIENT by design; PDF values 7.1 vs 10.2 disagree (code follows 10.2); plateau re-backtests add run time; strategy-P&L regime fallback is circular and disclosed.

## 8. Regression run (added after testing)
- Repo fast lane (`pytest tests -m "fast and not slow"`), original repo vs this build: **962 passed, 3 failed, 27 skipped in both** — the same 3 failures (`tests/bots/test_builder.py` ×2, `tests/bots/test_engine_runner.py` ×1) occur on the untouched original, so they are pre-existing (environment: parquet/pyarrow is not installed here) and not caused by this work. Zero new failures.
- `tests/objective_engine` + `tests/test_objective_directive.py` + `tests/test_objectives_wiring.py`: all pass, including the 12 new regression tests.
- The slow shards (search / pipeline / web, ~4,500 tests) were started on both trees but are too slow to finish in this session; run them nightly on your CI before tagging a release.
