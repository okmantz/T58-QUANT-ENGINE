"""Rule compliance replay (document sections 3 and 10.1: "A rule breach is a fail regardless of P&L", 100% rule compliance in replay).

The firm's non-P&L rules are replayed against the REAL trade list and written into ``DayPaths.violations`` (one count per session day):

  flat-by-close    a trade whose entry and exit fall in different SESSIONS was held through the session roll (overnight / weekend hold).
                   Counted on the exit day.
  contract cap     the number of contracts open at the same time exceeded ``firm.max_contracts`` after an entry. Counted on the entry day.
  news windows     an entry or an exit inside a blackout window (``firm.news_windows``: one ``HH:MM-HH:MM`` or ``FRI 19:55-21:05`` per line, read in
                   the session time zone, the same parser the live execution engine uses). Counted on the day of the offending fill.
  consistency      is a PASS condition of the evaluation / payout engines themselves (rules.py), not a day violation.

Before 2026-11-28 ``violations`` was always zero, so the A6 "rule compliance" gate could never fail. A firm whose rule is switched off (a
``None`` cap, ``flat_by_close=False``, no windows) contributes nothing.
"""
from __future__ import annotations

from typing import Any, Optional, Sequence

import numpy as np
import pandas as pd


def _session_day(ts, tz: str, roll_hour: int) -> np.datetime64:
    from app.data.trading_day import trading_day
    return np.datetime64(pd.Timestamp(trading_day(pd.Timestamp(ts), tz=tz, roll_hour=roll_hour)), "D")


def _local(ts, tz: str) -> pd.Timestamp:
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    return t.tz_convert(tz)


def violation_counts(trades: Sequence[Any], firm, dates: np.ndarray, *, tz: str = "America/Chicago", roll_hour: int = 17) -> tuple:
    """``(counts, detail)``: ``counts`` is an int array aligned to ``dates`` (session days, datetime64[D]); ``detail`` totals each rule."""
    n = len(dates)
    counts = np.zeros(n, dtype=int)
    detail = {"flat_by_close": 0, "max_contracts": 0, "news_windows": 0}
    if not trades or n == 0:
        return counts, detail
    dates = np.asarray(dates).astype("datetime64[D]")

    def put(day: np.datetime64) -> None:
        i = int(np.searchsorted(dates, day))
        i = min(max(i, 0), n - 1)
        counts[i] += 1

    # ---- flat-by-close: a position carried across the session roll
    if getattr(firm, "flat_by_close", False):
        for t in trades:
            ed, xd = _session_day(t.entry_time, tz, roll_hour), _session_day(t.exit_time, tz, roll_hour)
            if ed != xd:
                put(xd)
                detail["flat_by_close"] += 1
    # ---- contract cap: concurrent contracts after every entry
    cap = getattr(firm, "max_contracts", None)
    if cap:
        ev = []
        for t in trades:
            sz = float(getattr(t, "contracts", None) or getattr(t, "size", 1.0) or 1.0)
            ev.append((pd.Timestamp(t.entry_time).value, 1, sz, t))
            ev.append((pd.Timestamp(t.exit_time).value, 0, sz, t))
        ev.sort(key=lambda e: (e[0], e[1]))               # exits before entries at the same instant
        open_c = 0.0
        for _, kind, sz, t in ev:
            if kind == 0:
                open_c = max(0.0, open_c - sz)
            else:
                open_c += sz
                if open_c > cap + 1e-9:
                    put(_session_day(t.entry_time, tz, roll_hour))
                    detail["max_contracts"] += 1
    # ---- news blackout windows
    windows = _parse_windows(getattr(firm, "news_windows", ""))
    if windows:
        for t in trades:
            for ts in (t.entry_time, t.exit_time):
                lt = _local(ts, tz)
                if any(w.contains(lt) for w in windows):
                    put(_session_day(ts, tz, roll_hour))
                    detail["news_windows"] += 1
    return counts, detail


def _parse_windows(raw: str) -> list:
    if not raw:
        return []
    try:
        from app.live_deploy.execution_engine import parse_blackout_windows
        return parse_blackout_windows(raw)
    except Exception:  # noqa: BLE001 - the live engine module pulls broker adapters; fall back to a local copy of the same grammar
        import re
        from dataclasses import dataclass
        from datetime import time as dt_time
        names = {"MON": 0, "TUE": 1, "WED": 2, "THU": 3, "FRI": 4, "SAT": 5, "SUN": 6}
        rx = re.compile(r"^\s*(?:(MON|TUE|WED|THU|FRI|SAT|SUN)\s+)?(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$", re.IGNORECASE)

        @dataclass
        class _W:
            weekday: Optional[int]
            start: dt_time
            end: dt_time

            def contains(self, ts) -> bool:
                if self.weekday is not None and ts.weekday() != self.weekday:
                    return False
                t = ts.time()
                return (self.start <= t <= self.end) if self.start <= self.end else (t >= self.start or t <= self.end)

        out = []
        for line in raw.splitlines():
            m = rx.match(line)
            if m:
                d, sh, sm, eh, em = m.groups()
                out.append(_W(names.get(d.upper()) if d else None, dt_time(int(sh), int(sm)), dt_time(int(eh), int(em))))
        return out


def apply_firm_rules(days, trades: Sequence[Any], firm, *, tz: str = "America/Chicago", roll_hour: int = 17):
    """Return ``days`` with ``violations`` filled from the replay (and ``meta['rule_violations']`` holding the per-rule totals)."""
    counts, detail = violation_counts(trades, firm, days.dates, tz=tz, roll_hour=roll_hour)
    days.violations = counts
    days.meta = dict(days.meta, rule_violations=detail, rules_replayed=True)
    return days
