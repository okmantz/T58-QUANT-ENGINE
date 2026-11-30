# Round 9 (2026-11-29): bots A, B and C

The full write-up is `docs/T58_FINAL_BOTS_ROUND9_2026-11-29.md` (with the repo integration notes at its end). Pre-registration: `PREREG_R9.md` (written before any round-9 test, unchanged).

| Folder / file | What it is |
|---|---|
| `BOT-A/`, `BOT-B/`, `BOT-C/` | `params.json` (the frozen spec the runtime presets mirror), `daypaths.npz` (the bar-marked day records the objective engine scores), `engine_result_full_stream.json` (the research run's engine output) |
| `summary.json` | Headline numbers, verdict, failed / unrated gates for each bot and its bar |
| `results/` | One JSON line per scored job: final scoring, plateau runs, the B flex-firm line |
| `code/` | The round-9 research scripts, as run. They read the factory's market matrices and write under `/mnt/project-files/...`, so they only run where those exist; they are an audit trail, not part of the app. `check_r9dp.py` and `check_r9sleeve.py` are the report's `test_r9dp.py` and `test_r9sleeve.py`, renamed so pytest does not collect them |

What is checked in the repo: `tests/objective_engine/test_round9_bots_reproduce.py` re-scores `daypaths.npz` through `app/objective_engine` and compares with `summary.json`;
`tests/bots/test_round9_bots.py` checks the runtime presets against `params.json`; `tests/bots/test_round9_ports_match_factory.py` checks the TOD10_NQ strategy file against the research factory;
`tests/bots/test_round9_simulation.py` runs each bot through the runtime on the bundled 1-minute history.

All numbers are in-sample (the legs were found on all of the data in earlier rounds); see the report's data-honesty section.
