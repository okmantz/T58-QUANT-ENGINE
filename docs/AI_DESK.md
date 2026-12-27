# AI Desk

Open **AI Desk** in the sidebar (`/ai-desk`). Paper only.

## Connect a model
- **Ollama:** install it, `ollama pull llama3.1`, then type `ollama:llama3.1` in a model box and press Test.
- **LM Studio, llama.cpp, OpenRouter, Groq:** `compatible:<model>` plus the server address ending in `/v1`. A key, if needed, goes in the `T58_LLM_API_KEY` environment variable.
- **Claude / OpenAI:** `claude:<model>` or `openai:<model>`, using the keys in Account Settings.
- With no model the desk still runs, on a built-in idea list.

## Who does what
The model proposes rules (at most 5 a run), may veto a bot's intraday entry, and writes one lesson. Code does the testing, the re-check,
the sealed exam, the brief and the Risk Wall.

A rule passes only with 100+ trades, a t-stat above a luck bar (never under 3.0, rising with each rule tried), profit in both halves,
profit with doubled slippage, a clean re-run with no lookahead, and then 30+ trades with profit factor 1.15+ on data from 2025-09-01,
which each rule sees once.

## Differences from the original desk prompt
- Costs are the engine's per-contract futures costs, not 0.1% per side (about 28 NQ points a side, which nothing intraday survives).
- The exam window starts 2025-09-01: the bundled data ends before the prompt's 2026-11-01.
- The coach comments on test results, not on individual paper trades. No Claude Code agent cards: the desk runs inside the app.
- The Risk Wall sits in front of the desk's paper replay. Bots keep their own risk governor.

## Why this could fail
| Risk | What to do |
|---|---|
| Enough tries eventually pass by luck | Keep the logbook; never delete `data/trading_desk/trials.csv` to lower the bar |
| The sealed window stops being unseen as you keep choosing by it | Forward test at least 40 paper trades before trusting a pass |
| A model remembers market history | It sees no dates or raw prices; judge it only on forward paper results |
| A local model is slow or down | Bot entries are skipped when there is no answer within 45 s |
| Stale feed, partial fill, missed stop, timezone error on a real broker | Not stress-tested here. The reviewer is never attached to a broker account |
