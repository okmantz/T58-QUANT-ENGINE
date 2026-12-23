"""Did each signal come true, and is a strategy's edge fading? (2026-12-23)

``resolve`` follows every recorded entry signal (data/forward/signals_<bot>.jsonl, taken or skipped) through the 1-minute bars that came
after it: stop first, target first, or flat at 16:45 New York. A bar that touches both counts as the stop. The result is in R (multiples of
the stop distance), before costs. ``verdict`` then says whether a strategy's recent results still look like an edge.
Nothing here changes how a bot trades.
"""
from __future__ import annotations

import json
import math
from typing import Optional

import pandas as pd

from app.bots import signal_ledger
from app.validation.rulebook import llr_path

ET = "America/New_York"
MIN_TRADES = 30


def _utc(t) -> pd.Timestamp:
    t = pd.Timestamp(t)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def session_end(t: pd.Timestamp) -> pd.Timestamp:
    e = t.tz_convert(ET)
    end = e.normalize() + pd.Timedelta(hours=16, minutes=45)
    if e >= end:
        end = end + pd.Timedelta(days=1)
    return end.tz_convert("UTC")


def score_signal(row: dict, bars: pd.DataFrame) -> Optional[dict]:
    """None while the outcome is still open. ``bars``: timestamp (UTC bar open), high, low, close."""
    t, d, stop, tp = _utc(row["t"]), int(row["direction"]), row.get("stop_points"), row.get("target_points")
    if not stop or not math.isfinite(stop) or stop <= 0:
        return {"outcome": "no_data", "r": None, "exit_time": row["t"]}
    ts = bars["timestamp"]
    i = int(ts.searchsorted(t))
    if i == 0 or (t - ts.iloc[i - 1]) > pd.Timedelta(minutes=10):          # the window no longer (or never) covers the signal
        return {"outcome": "no_data", "r": None, "exit_time": row["t"]} if len(ts) and ts.iloc[-1] > t else None
    entry, end = float(bars["close"].iloc[i - 1]), session_end(t)
    stop_px = entry - d * stop
    tp_px = entry + d * tp if tp and math.isfinite(tp) and tp > 0 else None
    later = bars.iloc[i:int(ts.searchsorted(end))]
    for r in later.itertuples():
        hit_stop = r.low <= stop_px if d > 0 else r.high >= stop_px
        hit_tp = tp_px is not None and (r.high >= tp_px if d > 0 else r.low <= tp_px)
        if hit_stop:
            return {"outcome": "stop", "r": -1.0, "exit_time": r.timestamp.isoformat()}
        if hit_tp:
            return {"outcome": "target", "r": round(tp / stop, 3), "exit_time": r.timestamp.isoformat()}
    if ts.iloc[-1] >= end - pd.Timedelta(minutes=1):
        last = float(later["close"].iloc[-1]) if len(later) else entry
        return {"outcome": "session_end", "r": round(d * (last - entry) / stop, 3), "exit_time": end.isoformat()}
    return None


def _read(path) -> list:
    try:
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out
    except OSError:
        return []


def scores_path(bot_id: str):
    p = signal_ledger.path_for(bot_id)
    return p.with_name(p.name.replace("signals_", "scores_", 1))


def resolve(bot_id: str, windows: dict) -> int:
    """Score every signal that can now be decided. A strategy that stays "long" records a signal every bar, so a signal that fires while the
    same leg's earlier one in that direction is still running is the same prediction and is not counted twice."""
    done = _read(scores_path(bot_id))
    seen = {(r["t"], r["leg"]) for r in done}
    busy: dict = {}
    for r in done:
        k = (r["leg"], r["direction"])
        busy[k] = max(busy.get(k, _utc(r["exit_time"])), _utc(r["exit_time"]))
    new: list = []
    waiting: set = set()
    for row in sorted(_read(signal_ledger.path_for(bot_id)), key=lambda r: r["t"]):
        k = (row.get("leg"), row.get("direction"))
        if (row.get("t"), row.get("leg")) in seen or k in waiting:
            continue
        t = _utc(row["t"])
        if k in busy and t <= busy[k]:
            continue
        w = windows.get(row.get("symbol"))
        if w is None or not len(w):
            continue
        res = score_signal(row, w)
        if res is None:
            waiting.add(k)
            continue
        new.append({**{f: row.get(f) for f in ("t", "leg", "symbol", "direction", "status")}, **res})
        seen.add((row["t"], row["leg"]))
        if res["r"] is not None:
            busy[k] = _utc(res["exit_time"])
    if new:
        with scores_path(bot_id).open("a", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in new)
    return len(new)


def verdict(r_values: list) -> dict:
    r = [float(x) for x in r_values if x is not None and math.isfinite(float(x))]
    n = len(r)
    out = {"n": n, "mean_r": None, "recent_r": None, "hit_rate": None, "state": "early", "text": f"Too early to say ({n} of {MIN_TRADES} results)."}
    if not n:
        return out
    s = pd.Series(r)
    out.update(mean_r=round(float(s.mean()), 3), recent_r=round(float(s.tail(MIN_TRADES).mean()), 3), hit_rate=round(float((s > 0).mean()) * 100, 1))
    if llr_path(r)["killed"]:
        out.update(state="faded", text="Faded: results no longer fit a +0.10R edge. Consider switching this strategy off.")
        return out
    if n < MIN_TRADES:
        return out
    earlier, recent = s.iloc[:-MIN_TRADES], s.tail(MIN_TRADES)
    se = float((earlier.var() / len(earlier) + recent.var() / len(recent)) ** 0.5) if len(earlier) >= MIN_TRADES else 0.0
    if se > 0 and (earlier.mean() - recent.mean()) / se >= 2.0:
        out.update(state="weakening", text="Weakening: the last 30 results are clearly worse than the ones before.")
    elif s.mean() <= 0:
        out.update(state="none", text="No edge shown so far.")
    else:
        out.update(state="holding", text="Holding up.")
    return out


def report(bot_id: str, trades: list) -> list:
    """One row per strategy and source: "signals" (every prediction) and "trades" (what the bot's own ledger booked)."""
    scores = [r for r in _read(scores_path(bot_id)) if r.get("r") is not None]
    out = []
    for source, rows, key in (("signals", scores, "r"), ("trades", trades, "r_multiple")):
        legs: dict = {}
        for r in rows:
            legs.setdefault(r.get("leg"), []).append(r.get(key))
        out += [{"leg": leg, "source": source, **verdict(v)} for leg, v in sorted(legs.items(), key=lambda kv: str(kv[0]))]
    skipped = [r["r"] for r in scores if r.get("status") in ("filtered", "held")]
    if skipped:
        out.append({"leg": "All skipped signals", "source": "signals", **verdict(skipped),
                    "text": "What the filters turned away. Above zero means they may be skipping good trades.", "state": "info"})
    return out
