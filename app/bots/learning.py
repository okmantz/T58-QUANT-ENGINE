"""What the bots learn from their own real results. Deliberately small and one-directional.

Two things are measured from REAL trades only (your signal-desk fills and live broker trades, never replays, which would just re-learn the
backtest):

  1. How each strategy is doing, in R (profit divided by the money risked). A strategy that has been clearly losing gets a smaller size, down to a
     quarter; it gets its size back as its recent results recover.
  2. How far your manual entries land from the signal price. That slippage is added to the sizing, so risk per trade matches how you really fill.

It can only make a trade SMALLER than the researched size, never bigger, and never edits a strategy's rules: a few dozen trades cannot tell skill
from luck, and a loop that re-tunes itself on them fits noise. The memory survives a bot reset. Set ``T58_DISABLE_BOT_LEARNING=1`` to switch off.
"""
from __future__ import annotations

import os
import statistics
from typing import Optional

from app.bots import store

WINDOW = 30                 # most recent real results per strategy
MIN_TRADES = 12             # below this nothing changes
SOFT_R, HARD_R = -0.15, -0.35
SOFT_MULT, HARD_MULT = 0.5, 0.25
MIN_FILLS = 5
MAX_SLIP_POINTS = {"NQ": 6.0, "ES": 1.5, "GC": 1.0}


def enabled() -> bool:
    return os.environ.get("T58_DISABLE_BOT_LEARNING", "").strip() not in ("1", "true", "yes")


def _add(key: str, leg: str, symbol: str, r: Optional[float], slip: Optional[float], at: str) -> None:
    with store._Tx() as cx:
        cx.execute("INSERT OR REPLACE INTO learning(key, leg, symbol, r, slip, at) VALUES(?,?,?,?,?,?)", (key, leg, symbol, r, slip, at))


def record_trade(bot_id: str, row: dict) -> None:
    """A closed trade from a live broker bot (the engine's ``on_trade`` hook)."""
    r = row.get("r_multiple")
    if r is None:
        return
    _add(f"{bot_id}:{row.get('exit_time')}:{row.get('leg')}", str(row.get("leg")), str(row.get("symbol")), float(r), None, str(row.get("exit_time")))


def record_ticket(t: dict) -> None:
    """A signal-desk ticket whose real result the person has typed in."""
    if t.get("skipped") or t.get("your_pnl") is None or not t.get("risk"):
        with store._Tx() as cx:                    # skipped or undone: whatever was learned from this ticket is withdrawn
            cx.execute("DELETE FROM learning WHERE key=?", (f"ticket:{t['id']}",))
        return
    slip = None
    if t.get("your_entry"):
        slip = float(t["direction"]) * (float(t["your_entry"]) - float(t["model_entry"]))      # positive = worse than the signal
    _add(f"ticket:{t['id']}", t["leg"], t["symbol"], float(t["your_pnl"]) / float(t["risk"]), slip, t["created"])


def _rows(where: str, arg: str, col: str, n: int) -> list:
    cx = store.connect()
    try:
        return [x[0] for x in cx.execute(f"SELECT {col} FROM learning WHERE {where}=? AND {col} IS NOT NULL ORDER BY at DESC LIMIT ?", (arg, n))]
    finally:
        cx.close()


def leg_multiplier(leg: str) -> tuple[float, str]:
    """(size multiplier in (0, 1], reason or "")."""
    if not enabled():
        return 1.0, ""
    rs = _rows("leg", leg, "r", WINDOW)
    if len(rs) < MIN_TRADES:
        return 1.0, ""
    mean = sum(rs) / len(rs)
    if mean <= HARD_R:
        return HARD_MULT, f"last {len(rs)} real trades averaged {mean:+.2f}R: quarter size"
    if mean <= SOFT_R:
        return SOFT_MULT, f"last {len(rs)} real trades averaged {mean:+.2f}R: half size"
    return 1.0, ""


def extra_slip(symbol: str) -> float:
    """Your typical adverse entry slippage in points (0 until there are enough fills)."""
    if not enabled():
        return 0.0
    xs = _rows("symbol", symbol, "slip", WINDOW)
    if len(xs) < MIN_FILLS:
        return 0.0
    return round(min(max(statistics.median(xs), 0.0), MAX_SLIP_POINTS.get(symbol, 0.0)), 2)


def summary() -> dict:
    cx = store.connect()
    try:
        legs = [x[0] for x in cx.execute("SELECT DISTINCT leg FROM learning")]
    finally:
        cx.close()
    out = []
    for leg in sorted(legs):
        rs = _rows("leg", leg, "r", WINDOW)
        m, why = leg_multiplier(leg)
        out.append({"leg": leg, "trades": len(rs), "mean_r": round(sum(rs) / len(rs), 2) if rs else None, "multiplier": m, "reason": why})
    return {"enabled": enabled(), "legs": out, "slippage": {s: extra_slip(s) for s in ("NQ", "ES", "GC")}, "min_trades": MIN_TRADES}
