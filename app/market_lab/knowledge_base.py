"""Permanent research knowledge base: every behaviour ever tested, including the failures.

Keyed by (instrument, behaviour). Each record keeps the latest result and a history of verdicts, so T58 can answer: what was investigated, what
was rejected, what has positive/negative expectancy, what is instrument-specific, and which department x instrument cells are still unexplored.
Each run also books its family size to the trial ledger (label ``market_lab:<instrument>``) so downstream deflated-Sharpe tests count the search.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

from .departments import DEPARTMENTS

_LOCK = threading.RLock()


def _path() -> Path:
    try:
        from app.data.storage import user_data_dir
        base = Path(user_data_dir())
    except Exception:
        base = Path(__file__).resolve().parents[2] / "reports"
    base.mkdir(parents=True, exist_ok=True)
    return base / "market_lab_kb.json"


def _load(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"records": {}, "runs": []}
    except ValueError as exc:
        raise RuntimeError(f"Research knowledge base {p} is corrupt ({exc}); refusing to overwrite it.")


def _save(p: Path, d: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def record_run(result: dict, *, path: Optional[Path] = None) -> None:
    p = path or _path()
    with _LOCK:
        kb = _load(p)
        now = time.time()
        inst = result["instrument"]
        for f in result["findings"]:
            key = f"{inst}|{f['behavior']}"
            rec = kb["records"].setdefault(key, {"instrument": inst, "behavior": f["behavior"], "dept": f["dept"], "history": []})
            rec["latest"] = {k: f[k] for k in ("verdict", "best_horizon_min", "event_days", "q_value", "years_positive", "reasons", "mechanism", "kind")}
            rec["latest"]["discovery_mean"] = f["discovery"]["mean"]; rec["latest"]["holdout_mean"] = f["holdout"]["mean"]; rec["latest"]["net_discovery_mean"] = f["net_discovery"]["mean"]
            rec["history"].append({"t": now, "verdict": f["verdict"], "window": [result["first"], result["last"]], "q": f["q_value"]})
            rec["history"] = rec["history"][-20:]
        kb["runs"].append({"t": now, "instrument": inst, "window": [result["first"], result["last"]], "counts": result["counts"], "family_size": result["family_size"]})
        kb["runs"] = kb["runs"][-200:]
        _save(p, kb)
    try:
        from app.objective_engine.vault import record_trials
        record_trials(f"market_lab:{inst}", int(result["family_size"]))
    except Exception:
        pass


def summary(path: Optional[Path] = None) -> dict:
    kb = _load(path or _path())
    recs = list(kb["records"].values())
    by = lambda v: [r for r in recs if r.get("latest", {}).get("verdict") == v]
    tested = {(r["instrument"], r["dept"]) for r in recs}
    insts = sorted({r["instrument"] for r in recs})
    unexplored = [{"instrument": i, "dept": d} for i in insts for d in DEPARTMENTS if (i, d) not in tested]
    positive = [r for r in recs if (r.get("latest", {}).get("net_discovery_mean") or 0) > 0 and r.get("latest", {}).get("verdict") in ("LEAD", "PROMISING")]
    return {"n_records": len(recs), "n_runs": len(kb["runs"]), "leads": by("LEAD"), "promising": by("PROMISING"), "rejected": by("REJECTED"), "weak": by("WEAK"),
            "underpowered": by("UNDERPOWERED"), "positive_expectancy": positive, "unexplored": unexplored, "instruments": insts}


def already_rejected(instrument: str, behavior: str, *, path: Optional[Path] = None) -> bool:
    r = _load(path or _path())["records"].get(f"{instrument}|{behavior}")
    return bool(r and r.get("latest", {}).get("verdict") == "REJECTED")
