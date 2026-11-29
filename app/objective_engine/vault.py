"""Holdout vault and honest trial counts for the objective scorecards (document 9.3).

* HOLDOUT VAULT. The final holdout of a strategy is sealed under a key. Opening it is recorded; ``uses`` > 1 disqualifies every objective
  ("a holdout used more than once"). The vault stores only a fingerprint of the window and a counter, never the data.
* TRIAL COUNT. N for the deflated Sharpe comes from the app's trial ledger (``app.validation.trial_ledger``), which ages old trials and
  fails loudly when corrupt. If the ledger cannot be read the objective engine reports ``trial_log_complete = False`` rather than N = 0.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

_LOCK = threading.RLock()


def _path() -> Path:
    try:
        from app.data.storage import user_data_dir
        base = Path(user_data_dir())
    except Exception:
        base = Path(__file__).resolve().parents[2] / "reports"
    base.mkdir(parents=True, exist_ok=True)
    return base / "objective_vault.json"


def _load(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError:
        raise RuntimeError(f"Holdout vault {p} is corrupt; refusing to treat it as empty (that would reset every use counter).")


def _save(p: Path, d: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1, sort_keys=True)
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def window_fingerprint(dates) -> str:
    h = hashlib.sha256()
    for d in dates:
        h.update(str(d).encode())
    return h.hexdigest()[:16]


def open_holdout(key: str, objective: str, dates, *, path: Optional[Path] = None) -> dict:
    """Record that the holdout for ``key`` is being scored. The FIRST scoring of a given window is use 1; scoring the SAME window again is use 2+;
    scoring a different window (a new holdout after more data arrived) starts a new count for that window."""
    p = path or _path()
    fp = window_fingerprint(dates)
    with _LOCK:
        d = _load(p)
        ent = d.setdefault(str(key), {})
        w = ent.setdefault(fp, {"first": time.time(), "uses": 0, "objectives": []})
        w["uses"] += 1
        w["last"] = time.time()
        if objective not in w["objectives"]:
            w["objectives"].append(objective)
        _save(p, d)
        return {"fingerprint": fp, "uses": w["uses"], "first": w["first"], "objectives": list(w["objectives"])}


def peek_holdout(key: str, dates, *, path: Optional[Path] = None) -> int:
    p = path or _path()
    d = _load(p)
    return int(d.get(str(key), {}).get(window_fingerprint(dates), {}).get("uses", 0))


def trial_count(label: str, *, data_fp: Optional[str] = None) -> dict:
    """``{"n": int, "complete": bool, "error": str|None}``. ``complete`` is False when the ledger is unreadable or holds no entry for the label."""
    try:
        from app.validation import trial_ledger as tl
        n = int(tl.total(label, current_fp=data_fp))
        return {"n": max(n, 1), "raw": int(tl.raw_total(label)), "complete": n > 0, "error": None}
    except Exception as exc:
        return {"n": 1, "raw": 0, "complete": False, "error": str(exc)}


def record_trials(label: str, n: int, *, data_fp: Optional[str] = None) -> Optional[int]:
    try:
        from app.validation import trial_ledger as tl
        return tl.record(label, n, data_fp=data_fp)
    except Exception:
        return None
