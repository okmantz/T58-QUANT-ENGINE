"""One run of the desk, its settings, its history and the optional nightly schedule."""
from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from datetime import datetime

from app.ai.trading_desk import exam, models
from app.discovery.rule_spec import SPEC_SCHEMA, SpecError, validate_spec

log = logging.getLogger("t58.desk")
MAX_IDEAS = 5
DEFAULTS = {"market": "NQ", "timeframes": ["5m", "15m", "30m"], "ideas": 5, "research_model": "auto", "coach_model": "auto",
            "review_model": "auto", "base_url": "", "account_size": 50000.0, "max_loss": 2000.0, "risk_per_trade": 200.0,
            "nightly": False, "nightly_at": "01:00"}
RESEARCH_SYSTEM = ("You are the research agent on a futures trading desk. You propose simple, testable intraday rules. You never claim "
                   "results: code tests every rule with real costs. Reply with JSON only.")
COACH_SYSTEM = ("You are the desk coach. You get the test results of rejected and accepted rules. Give exactly one lesson in at most two "
                "sentences, grounded only in the numbers shown. Do not invent numbers and do not give financial advice.")


# ------------------------------------------------------------------------------------------------------------ settings
def settings() -> dict:
    p = exam.home() / "settings.json"
    try:
        saved = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        saved = {}
    return {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}


def save_settings(new: dict) -> dict:
    s = settings()
    for k, v in (new or {}).items():
        if k not in DEFAULTS:
            continue
        if k == "market" and v not in exam.MARKETS:
            raise ValueError("unknown market")
        if k == "timeframes":
            v = [t for t in v if t in exam.TIMEFRAMES] or DEFAULTS[k]
        elif k == "ideas":
            v = max(1, min(MAX_IDEAS, int(v)))
        elif k in ("account_size", "max_loss", "risk_per_trade"):
            v = float(v)
            if not 0 < v < 1e8:
                raise ValueError(f"{k} must be a positive number")
        elif k == "nightly":
            v = bool(v)
        elif k == "nightly_at":
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(v)):
                raise ValueError("time must look like 01:00")
        else:
            v = str(v).strip()[:300]
        s[k] = v
    (exam.home() / "settings.json").write_text(json.dumps(s, indent=1), encoding="utf-8")
    return s


# ------------------------------------------------------------------------------------------------------------ research
def _json_list(text: str) -> list:
    """The first JSON array in a model reply (models like to wrap it in prose or code fences)."""
    dec = json.JSONDecoder()
    for m in re.finditer(r"[\[{]", text or ""):
        try:
            v, _ = dec.raw_decode(text[m.start():])
        except ValueError:
            continue
        if isinstance(v, list) and all(isinstance(x, dict) for x in v):
            return v
        if isinstance(v, dict) and isinstance(v.get("ideas"), list):
            return v["ideas"]
    return []


def _built_in(market: str, timeframes: list, n: int, tried: set, seed: int) -> list:
    """No model, or not enough usable ideas: walk a spread of sensible parameter choices not tried before."""
    rng, out = random.Random(seed), []
    for _ in range(400):
        if len(out) >= n:
            break
        kind = rng.choice(exam.KINDS)
        params = {}
        for name, (default, lo, hi, is_int) in SPEC_SCHEMA[kind].items():
            v = min(max(default * rng.choice((0.5, 0.75, 1.0, 1.5, 2.0)), lo), hi)
            params[name] = int(round(v)) if is_int else round(float(v), 2)
        try:
            spec = validate_spec({"kind": kind, "params": params, "direction": rng.choice(("both", "both", "long", "short"))})
        except SpecError:
            continue
        tf = rng.choice(timeframes)
        key = exam.spec_hash(market, tf, spec)
        if key in tried:
            continue
        tried.add(key)
        out.append({"timeframe": tf, "spec": spec, "idea": f"{kind.replace('_', ' ')} ({spec['direction']})", "source": "built-in"})
    return out


def research(s: dict, client=None) -> tuple:
    """(ideas, note). Only practice-window results are shown to the model: it never learns how the sealed window looks."""
    history = exam.read_trials()
    tried = {t["hash"] for t in history}
    want = int(s["ideas"])
    client = client or models.client_for(s["research_model"], base_url=s["base_url"], json_mode=False)
    kinds = {k: {p: [lo, hi] for p, (_d, lo, hi, _i) in SPEC_SCHEMA[k].items()} for k in exam.KINDS}
    recent = [{k: t[k] for k in ("timeframe", "kind", "params", "direction", "trades", "mean_r", "t_stat")} for t in history[-15:]]
    prompt = (f"Market: {s['market']} futures, regular session only, flat by 16:00 New York. Timeframes: {s['timeframes']}.\n"
              f"Rule kinds and allowed parameter ranges: {json.dumps(kinds)}\n"
              f"Already tested (practice window): {json.dumps(recent)}\n"
              f"Propose {want} NEW rules that differ from those. Reply with a JSON array only. Each item: "
              '{"idea": "why it might work, one sentence", "timeframe": "15m", "kind": "donchian_breakout", '
              '"params": {"lookback": 40, "stop_atr": 2, "target_r": 2}, "direction": "both"}')
    text, why = models.ask(client, prompt, RESEARCH_SYSTEM)
    ideas, rejected = [], 0
    for item in _json_list(text):
        if len(ideas) >= want:
            break
        try:
            spec = validate_spec({"kind": item.get("kind"), "params": item.get("params"), "direction": item.get("direction", "both")})
            tf = item.get("timeframe")
            if tf not in s["timeframes"] or spec["kind"] not in exam.KINDS:
                raise SpecError("timeframe or kind not allowed")
        except (SpecError, TypeError, AttributeError):
            rejected += 1
            continue
        key = exam.spec_hash(s["market"], tf, spec)
        if key in tried:
            rejected += 1
            continue
        tried.add(key)
        ideas.append({"timeframe": tf, "spec": spec, "idea": str(item.get("idea", ""))[:200], "source": "model"})
    note = f"{len(ideas)} idea(s) from the model" if ideas else ("No model reply" + (f": {why[:160]}" if why else " that could be used"))
    if rejected:
        note += f"; {rejected} dropped (invalid or already tested)"
    if len(ideas) < want:
        extra = _built_in(s["market"], s["timeframes"], want - len(ideas), tried, seed=len(history) + 1)
        note += f"; {len(extra)} from the built-in list"
        ideas += extra
    return ideas, note


# ------------------------------------------------------------------------------------------------------------ one run
STATE = {"running": False, "step": "", "done": 0, "total": 0, "error": ""}
_RUN_LOCK = threading.Lock()


def _brief(run: dict) -> list:
    res = run["results"]
    passed = [r for r in res if r["verdict"] == "PASS"]
    lines = [f"Ideas tested: {len(res)}. Accepted: {len(passed)}. Rejected: {len(res) - len(passed)}. Ever tested: {run['ever_tested']}."]
    if passed:
        for r in passed:
            lines.append(f"Accepted {r['spec']['kind'].replace('_', ' ')} {r['timeframe']}: sealed {r['sealed']['mean_r']:+.2f}R over "
                         f"{r['sealed']['trades']} trades. Decision for you: paper trade it, or leave it.")
    elif res:
        best = max(res, key=lambda r: r["practice"]["t_stat"])
        lines.append(f"Nothing passed. Closest: {best['spec']['kind'].replace('_', ' ')} {best['timeframe']} "
                     f"(t {best['practice']['t_stat']} against a bar of {best['luck_bar']}). No decision needed.")
    return lines


def run_once(s: dict | None = None, *, research_client=None, coach_client=None) -> dict:
    s = s or settings()
    if not _RUN_LOCK.acquire(blocking=False):
        raise RuntimeError("the desk is already running")
    try:
        STATE.update(running=True, step="Research: collecting ideas", done=0, total=int(s["ideas"]), error="")
        ideas, note = research(s, research_client)
        STATE["total"] = len(ideas)
        results = []
        for i, idea in enumerate(ideas):
            STATE.update(step=f"Quant and skeptic: idea {i + 1} of {len(ideas)}", done=i)
            results.append(exam.examine(s["market"], idea["timeframe"], idea["spec"], idea=idea["idea"], source=idea["source"]))
        STATE.update(step="Coach and brief", done=len(ideas))
        shown = [{"rule": r["spec"], "timeframe": r["timeframe"], "practice": r["practice"], "verdict": r["verdict"]} for r in results]
        coach = coach_client or models.client_for(s["coach_model"], base_url=s["base_url"])
        lesson, _why = models.ask(coach, "Results: " + json.dumps(shown), COACH_SYSTEM)
        run = {"at": datetime.now().isoformat(timespec="seconds"), "market": s["market"], "research_note": note, "results": results,
               "lesson": lesson.strip()[:400], "ever_tested": len({t["hash"] for t in exam.read_trials()})}
        run["brief"] = _brief(run)
        runs = exam.home() / "runs"
        runs.mkdir(exist_ok=True)
        (runs / f"{run['at'].replace(':', '-')}.json").write_text(json.dumps(run, indent=1), encoding="utf-8")
        return run
    except Exception as exc:
        STATE["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        STATE.update(running=False, step="")
        _RUN_LOCK.release()


def start_run() -> bool:
    if STATE["running"]:
        return False

    def work():
        try:
            run_once()
        except Exception:  # noqa: BLE001 -- the error is shown on the page
            log.exception("desk run failed")

    STATE.update(running=True, step="Starting", error="")
    threading.Thread(target=work, daemon=True, name="t58-desk").start()
    return True


def last_runs(n: int = 5) -> list:
    d = exam.home() / "runs"
    out = []
    for p in sorted(d.glob("*.json"), reverse=True)[:n] if d.exists() else []:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except ValueError:
            continue
    return out


def passed() -> list:
    """Every rule that has ever passed, newest first."""
    seen, out = set(), []
    for run in last_runs(200):
        for r in run.get("results", []):
            if r["verdict"] == "PASS" and r["hash"] not in seen:
                seen.add(r["hash"])
                out.append(r)
    return out


# ------------------------------------------------------------------------------------------------------------ nightly
_SCHEDULER = {"thread": None, "last_day": ""}


def start_scheduler() -> None:
    """Runs the desk once a day at the chosen local time, for as long as the app is open."""
    if _SCHEDULER["thread"] is not None:
        return

    def loop():
        while True:
            time.sleep(30)
            try:
                s = settings()
                now = datetime.now()
                day = now.strftime("%Y-%m-%d")
                if s["nightly"] and now.strftime("%H:%M") == s["nightly_at"] and _SCHEDULER["last_day"] != day:
                    _SCHEDULER["last_day"] = day
                    start_run()
            except Exception:  # noqa: BLE001
                log.exception("desk scheduler")

    _SCHEDULER["thread"] = threading.Thread(target=loop, daemon=True, name="t58-desk-clock")
    _SCHEDULER["thread"].start()
