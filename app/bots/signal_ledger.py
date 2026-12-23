"""Forward record of every entry signal a real-time bot saw, taken or not (2026-12-22).

One JSON line per signal in data/forward/signals_<bot>.jsonl: what fired, its stop and target, and why it was skipped if it was.
Append-only. It is the out-of-sample evidence a filter or a challenger strategy has to be judged on; nothing reads it back to change
how a bot trades. Writing it can never stop a bot.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path


def path_for(bot_id: str) -> Path:
    from app.data.storage import get_app_base_dir
    return Path(get_app_base_dir()) / "data" / "forward" / f"signals_{re.sub(r'[^A-Za-z0-9_-]', '_', bot_id)}.jsonl"


def recorder(bot_id: str):
    """``record(leg, signal, bar_end, status, why)`` for one bot."""
    def record(leg, ls, bar_end, status: str, why: str = "") -> None:
        try:
            p = path_for(bot_id)
            p.parent.mkdir(parents=True, exist_ok=True)
            row = {"t": bar_end.isoformat(), "leg": leg.label, "symbol": leg.symbol, "direction": int(ls.sig),
                   "stop_points": float(ls.stop) if math.isfinite(ls.stop) else None,
                   "target_points": float(ls.tp) if math.isfinite(ls.tp) else None, "status": status, "why": why}
            with p.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
        except Exception:  # noqa: BLE001
            pass

    return record
