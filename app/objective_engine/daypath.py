"""The intraday path as a foundational data structure (document section 11, step 2).

For every SESSION day the engine stores four numbers, all in net dollars relative to the day's opening equity:

    close   end-of-day net P&L (after every cost)
    high    the highest bar-marked equity reached during the day   (>= max(0, close))
    low     the lowest bar-marked equity reached during the day    (<= min(0, close))
    maxdd   the deepest peak-to-trough fall INSIDE the day, the running peak starting at the open (>= -low)

These four are an exact summary for every rule the document needs: the daily-loss test uses ``low``; a static line uses ``low``; an
end-of-day trailing line uses the previous closes and ``low``; an INTRADAY trailing line is lifted by ``high`` and tested by both ``low``
and ``maxdd`` (a trade that runs +$600 and exits at +$100 still lifted the line by $600 -- that is the MFE leak). The bootstrap resamples
these day records, never a bare trade list (trades cluster inside a day, so resampling trades understates tail risk).

Marking rule (section 9.2, "worst case"): inside a bar the favourable extreme is taken BEFORE the adverse extreme, so a trailing line is
raised first and then tested; with only trade-level excursions the same order is applied to each trade. This can only make a trailing-
drawdown result look worse, never better. Path quality is recorded (``bar_marked`` > ``trade_excursion`` > ``closed_only``) and the
scorecards refuse to call an intraday-trailing or daily-loss result decisive when the path was only closed P&L.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

import numpy as np
import pandas as pd

QUALITY_ORDER = {"bar_marked": 3, "trade_excursion": 2, "closed_only": 1}


@dataclass
class DayPaths:
    dates: np.ndarray                  # datetime64[D], one per session (including sessions with no trade)
    close: np.ndarray
    high: np.ndarray
    low: np.ndarray
    maxdd: np.ndarray
    n_trades: np.ndarray               # int
    cost: np.ndarray                   # costs paid that day (already inside close / high / low), >= 0
    violations: np.ndarray             # int: rule breaches that day (contract cap, news window, flat-by-close)
    path_quality: str = "closed_only"
    # trade table (aligned arrays), used for diagnostics: MFE capture, streaks, trade-level expectancy, cost stress
    t_pnl: np.ndarray = field(default_factory=lambda: np.zeros(0))
    t_mae: np.ndarray = field(default_factory=lambda: np.zeros(0))
    t_mfe: np.ndarray = field(default_factory=lambda: np.zeros(0))
    t_cost: np.ndarray = field(default_factory=lambda: np.zeros(0))
    t_day: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=int))
    meta: dict = field(default_factory=dict)

    # ------------------------------------------------------------------------------------------------------------- basics
    @property
    def n_days(self) -> int:
        return int(self.close.shape[0])

    @property
    def n_active(self) -> int:
        return int((self.n_trades > 0).sum())

    @property
    def n_trade_total(self) -> int:
        return int(self.n_trades.sum())

    @property
    def active_rate(self) -> float:
        return self.n_active / self.n_days if self.n_days else 0.0

    def stats(self) -> dict:
        """mu_d, sigma_d (divisor n-1) of the daily net P&L, section 8.1."""
        n = self.n_days
        if n < 2:
            return {"mu_d": float(self.close.mean()) if n else 0.0, "sigma_d": 0.0, "n": n}
        return {"mu_d": float(self.close.mean()), "sigma_d": float(self.close.std(ddof=1)), "n": n}

    def daily_losses(self) -> np.ndarray:
        """Positive intraday-marked daily loss magnitude (the deepest dip below the open, section 8.2 A7: tested on the intraday low)."""
        return np.maximum(-self.low, 0.0)

    def validate(self, tol: float = 1e-6) -> None:
        if not (np.all(self.high >= np.maximum(0.0, self.close) - tol) and np.all(self.low <= np.minimum(0.0, self.close) + tol)):
            raise ValueError("day path invariant broken: high/low must bracket 0 and the close")
        if not np.all(self.maxdd >= -self.low - tol) or not np.all(self.maxdd <= (self.high - self.low) + tol):
            raise ValueError("day path invariant broken: maxdd must lie between -low and high-low")

    # ------------------------------------------------------------------------------------------------------------ transforms
    def take(self, idx: np.ndarray) -> "DayPaths":
        """Subset by day index (order kept). Trade table is re-indexed."""
        idx = np.asarray(idx, dtype=int)
        remap = -np.ones(self.n_days, dtype=int)
        remap[idx] = np.arange(idx.size)
        keep = remap[self.t_day] >= 0 if self.t_day.size else np.zeros(0, dtype=bool)
        return DayPaths(self.dates[idx], self.close[idx], self.high[idx], self.low[idx], self.maxdd[idx], self.n_trades[idx], self.cost[idx],
                        self.violations[idx], self.path_quality, self.t_pnl[keep], self.t_mae[keep], self.t_mfe[keep], self.t_cost[keep],
                        remap[self.t_day][keep], dict(self.meta))

    def slice(self, lo: int, hi: int) -> "DayPaths":
        return self.take(np.arange(max(0, lo), min(self.n_days, hi)))

    def scaled(self, k: float) -> "DayPaths":
        """Position size multiplied by ``k`` (contracts scale linearly; costs scale with contracts)."""
        k = float(k)
        return DayPaths(self.dates, self.close * k, self.high * k, self.low * k, self.maxdd * k, self.n_trades, self.cost * k, self.violations,
                        self.path_quality, self.t_pnl * k, self.t_mae * k, self.t_mfe * k, self.t_cost * k, self.t_day, dict(self.meta, size_multiplier=k * self.meta.get("size_multiplier", 1.0)))

    def with_cost_multiplier(self, m: float) -> "DayPaths":
        """Costs x ``m`` (cost stress, section 9.2). Day level and conservative for drawdown: the extra cost lowers the close and the low,
        leaves the high unchanged and widens the intraday drawdown by the same amount."""
        m = float(m)
        if abs(m - 1.0) < 1e-12:
            return self
        extra = (m - 1.0) * self.cost
        close = self.close - extra
        low = np.minimum(self.low - extra, np.minimum(0.0, close))
        high = np.maximum(self.high, np.maximum(0.0, close))
        maxdd = np.minimum(self.maxdd + extra, high - low)
        maxdd = np.maximum(maxdd, -low)
        t_extra = (m - 1.0) * self.t_cost
        return DayPaths(self.dates, close, high, low, maxdd, self.n_trades, self.cost * m, self.violations, self.path_quality,
                        self.t_pnl - t_extra, self.t_mae, self.t_mfe, self.t_cost * m, self.t_day, dict(self.meta, cost_multiplier=m * self.meta.get("cost_multiplier", 1.0)))

    def split_chronological(self, frac_holdout: float, embargo_days: int = 0) -> tuple:
        """Chronological split (never shuffled): the first (1 - frac) of the days is in-sample, the last ``frac`` the holdout, with an
        embargo of ``embargo_days`` removed from the END of the in-sample window so no position or feature spans the boundary (9.2)."""
        n = self.n_days
        cut = int(round(n * (1.0 - frac_holdout)))
        return self.slice(0, max(0, cut - int(embargo_days))), self.slice(cut, n)

    def daily_series(self) -> pd.Series:
        return pd.Series(self.close, index=pd.to_datetime(self.dates), name="net_pnl")

    def concat(self, other: "DayPaths") -> "DayPaths":
        off = self.n_days
        return DayPaths(np.concatenate([self.dates, other.dates]), np.concatenate([self.close, other.close]), np.concatenate([self.high, other.high]),
                        np.concatenate([self.low, other.low]), np.concatenate([self.maxdd, other.maxdd]), np.concatenate([self.n_trades, other.n_trades]),
                        np.concatenate([self.cost, other.cost]), np.concatenate([self.violations, other.violations]),
                        min((self.path_quality, other.path_quality), key=lambda q: QUALITY_ORDER[q]), np.concatenate([self.t_pnl, other.t_pnl]),
                        np.concatenate([self.t_mae, other.t_mae]), np.concatenate([self.t_mfe, other.t_mfe]), np.concatenate([self.t_cost, other.t_cost]),
                        np.concatenate([self.t_day, other.t_day + off]), dict(self.meta))

    def summary(self) -> dict:
        st = self.stats()
        return {"n_days": self.n_days, "n_active_days": self.n_active, "active_rate": self.active_rate, "n_trades": self.n_trade_total,
                "mu_d": st["mu_d"], "sigma_d": st["sigma_d"], "path_quality": self.path_quality,
                "first": str(self.dates[0])[:10] if self.n_days else None, "last": str(self.dates[-1])[:10] if self.n_days else None}


# ===================================================================================================================== builders
def _session_days(index, tz: str, roll_hour: int):
    from app.data.trading_day import trading_days
    return trading_days(pd.DatetimeIndex(index), tz=tz, roll_hour=roll_hour)


def _day_key(ts, tz: str, roll_hour: int) -> np.datetime64:
    from app.data.trading_day import trading_day
    return np.datetime64(pd.Timestamp(trading_day(pd.Timestamp(ts), tz=tz, roll_hour=roll_hour)), "D")


def _path_stats(points: np.ndarray) -> tuple:
    """high, low, maxdd of a day's point sequence that starts at 0 (the open). ``points`` EXCLUDES the leading 0."""
    if points.size == 0:
        return 0.0, 0.0, 0.0
    p = np.concatenate([[0.0], points])
    run = np.maximum.accumulate(p)
    return float(p.max()), float(p.min()), float((run - p).max())


def from_daily_pnl(daily: pd.Series | Sequence[float], dates=None, *, costs: Sequence[float] | None = None, n_trades: Sequence[int] | None = None) -> DayPaths:
    """Closed-P&L-only records (an imported curve). high/low are the closes' bracket with 0, so ``path_quality`` is ``closed_only`` and the
    scorecards will not treat an intraday-trailing or daily-loss verdict from it as decisive."""
    if isinstance(daily, pd.Series):
        vals = daily.to_numpy(dtype=float)
        dts = pd.DatetimeIndex(daily.index).normalize().to_numpy().astype("datetime64[D]")
    else:
        vals = np.asarray(daily, dtype=float)
        dts = (pd.DatetimeIndex(dates).normalize().to_numpy().astype("datetime64[D]") if dates is not None
               else (np.datetime64("2000-01-03") + np.arange(vals.size)).astype("datetime64[D]"))
    n = vals.size
    nt = np.asarray(n_trades if n_trades is not None else (vals != 0).astype(int), dtype=int)
    cost = np.asarray(costs if costs is not None else np.zeros(n), dtype=float)
    dp = DayPaths(dts, vals, np.maximum(vals, 0.0), np.minimum(vals, 0.0), np.maximum(-np.minimum(vals, 0.0), 0.0), nt, cost,
                  np.zeros(n, dtype=int), "closed_only", meta={"builder": "daily_pnl"})
    # a day that only closes down has maxdd = |close|; one that closes up has maxdd 0 (we cannot know the path)
    dp.maxdd = np.maximum(-dp.low, 0.0)
    dp.validate()
    return dp


def _naive_utc(x: pd.DatetimeIndex) -> np.ndarray:
    """UTC wall-clock datetime64 values of a (possibly tz-aware) DatetimeIndex, without the deprecated ``DatetimeIndex.values``."""
    return x.tz_convert("UTC").tz_localize(None).to_numpy() if x.tz is not None else x.to_numpy()


def _trade_arrays(trades: Sequence[Any]) -> dict:
    from app.prop.excursions import trade_excursions
    ex = trade_excursions(list(trades))
    n = len(trades)
    pnl = np.array([float(getattr(t, "pnl", 0.0) or 0.0) for t in trades], dtype=float)
    cost = np.array([float(getattr(t, "commission", 0.0) or 0.0) for t in trades], dtype=float)
    ent = pd.DatetimeIndex([pd.Timestamp(getattr(t, "entry_time")) for t in trades]) if n else pd.DatetimeIndex([])
    exi = pd.DatetimeIndex([pd.Timestamp(getattr(t, "exit_time")) for t in trades]) if n else pd.DatetimeIndex([])
    return {"pnl": pnl, "cost": cost, "mae": np.array(ex.mae, dtype=float), "mfe": np.array(ex.mfe, dtype=float), "entry": ent, "exit": exi,
            "measured": ex.measured_fraction, "n": n}


def from_trades(trades: Sequence[Any], *, sessions: Sequence | None = None, tz: str = "America/Chicago", roll_hour: int = 17,
                extra_cost_per_trade: float = 0.0) -> DayPaths:
    """Day records from a trade list with per-trade MAE / MFE (``trade_excursion`` quality) or, when the trades carry none, closed P&L
    (``closed_only``). Overlapping trades stack their excursions (the worst case: everything open is at its extreme together).

    ``sessions`` is every session date in the tested window (including days the strategy did not trade): the document counts inactive days
    (active-day rate, minimum-days, exposure). When omitted, weekdays between the first and last trade are used and ``meta['sessions_derived']``
    is set so the report can disclose it."""
    ta = _trade_arrays(trades)
    n = ta["n"]
    sess_derived = sessions is None
    if n == 0:
        if sessions is None:
            raise ValueError("no trades and no sessions: nothing to build")
        s = np.array(sorted({np.datetime64(pd.Timestamp(x).normalize(), "D") for x in sessions}))
        z = np.zeros(s.size)
        return DayPaths(s, z, z.copy(), z.copy(), z.copy(), np.zeros(s.size, dtype=int), z.copy(), np.zeros(s.size, dtype=int), "closed_only", meta={"builder": "trades", "sessions_derived": False})
    pnl = ta["pnl"] - extra_cost_per_trade
    cost = ta["cost"] + extra_cost_per_trade
    exit_days = np.array([_day_key(t, tz, roll_hour) for t in ta["exit"]])
    entry_days = np.array([_day_key(t, tz, roll_hour) for t in ta["entry"]])
    if sessions is None:
        lo, hi = exit_days.min(), exit_days.max()
        sess = pd.bdate_range(pd.Timestamp(lo), pd.Timestamp(hi)).to_numpy().astype("datetime64[D]")
    else:
        sess = np.array(sorted({np.datetime64(pd.Timestamp(x).normalize(), "D") for x in sessions}))
    sess = np.array(sorted(set(sess.tolist()) | set(exit_days.tolist()))).astype("datetime64[D]")
    nd = sess.size
    day_idx = np.searchsorted(sess, exit_days)
    measured = ta["measured"]
    quality = "trade_excursion" if measured >= 0.95 else "closed_only"
    close = np.zeros(nd); high = np.zeros(nd); low = np.zeros(nd); maxdd = np.zeros(nd); ntr = np.zeros(nd, dtype=int); cday = np.zeros(nd)
    order = np.argsort(_naive_utc(ta["entry"]), kind="stable")
    by_day: dict = {}
    for i in order:
        by_day.setdefault(int(day_idx[i]), []).append(int(i))
    overnight = int((entry_days != exit_days).sum())
    for d, idxs in by_day.items():
        # event sweep inside the day: entries and exits ordered by time (exits before entries at equal time)
        ev = []
        for i in idxs:
            ev.append((ta["entry"][i].value, 1, i))
            ev.append((ta["exit"][i].value, 0, i))
        ev.sort(key=lambda e: (e[0], e[1]))
        R = 0.0
        open_mae: dict = {}
        open_mfe: dict = {}
        pts: list = []
        for _, kind, i in ev:
            if kind == 1:
                open_mae[i] = min(ta["mae"][i], 0.0)
                open_mfe[i] = max(ta["mfe"][i], 0.0)
                # worst case while open: favourable extreme first (lifts a trailing line), then adverse, all open trades together
                pts.append(R + sum(open_mfe.values()))
                pts.append(R + sum(open_mae.values()))
            else:
                if i in open_mae:
                    # excursion of a trade that opened on an earlier day is attributed to its exit day
                    pass
                else:
                    open_mae[i] = min(ta["mae"][i], 0.0)
                    open_mfe[i] = max(ta["mfe"][i], 0.0)
                    pts.append(R + sum(open_mfe.values()))
                    pts.append(R + sum(open_mae.values()))
                R += pnl[i]
                open_mae.pop(i, None)
                open_mfe.pop(i, None)
                pts.append(R)
        arr = np.array(pts, dtype=float)
        h, lo_, dd = _path_stats(arr)
        close[d] = R
        high[d] = max(h, R, 0.0)
        low[d] = min(lo_, R, 0.0)
        maxdd[d] = max(dd, -low[d])
        ntr[d] = len(idxs)
        cday[d] = float(cost[idxs].sum())
    dp = DayPaths(sess, close, high, low, maxdd, ntr, cday, np.zeros(nd, dtype=int), quality, pnl, ta["mae"], ta["mfe"], cost, day_idx,
                  {"builder": "trades", "sessions_derived": sess_derived, "excursion_measured_fraction": measured, "overnight_trades": overnight})
    dp.maxdd = np.minimum(dp.maxdd, dp.high - dp.low)
    dp.maxdd = np.maximum(dp.maxdd, -dp.low)
    dp.validate()
    return dp


def from_bars(trades: Sequence[Any], bars: pd.DataFrame, *, point_value: float, tz: str = "America/Chicago", roll_hour: int = 17,
              extra_cost_per_trade: float = 0.0, time_col: str | None = None) -> DayPaths:
    """BAR-MARKED day records (``bar_marked`` quality): every minute of every open trade is marked at its adverse AND favourable extreme.

    ``bars`` needs open/high/low/close and a DatetimeIndex (or a ``ts`` / ``timestamp`` column). ``point_value`` is dollars per 1.0 price
    unit per contract (ES 50, NQ 20, GC 100); the trade's ``size`` is in contracts. Costs are inside ``Trade.pnl``; the unrealised mark
    excludes them (they are paid at the exit, which is when the realised balance drops by the full net P&L)."""
    b = bars
    if not isinstance(b.index, pd.DatetimeIndex):
        col = time_col or next((c for c in ("ts", "timestamp", "time", "datetime") if c in b.columns), None)
        if col is None:
            raise ValueError("bars need a DatetimeIndex or a ts/timestamp column")
        b = b.set_index(pd.DatetimeIndex(pd.to_datetime(b[col])))
    idx = b.index
    sess_all = np.array([np.datetime64(d, "D") for d in _session_days(idx, tz, roll_hour)])
    hi_p = b["high"].to_numpy(dtype=float); lo_p = b["low"].to_numpy(dtype=float); cl_p = b["close"].to_numpy(dtype=float)
    nb = len(b)
    adverse = np.zeros(nb); fav = np.zeros(nb); mark_close = np.zeros(nb)       # summed unrealised across concurrent trades, per bar
    realised_step = np.zeros(nb)                                                   # P&L realised at the bar a trade exits
    ta = _trade_arrays(trades)
    pnl = ta["pnl"] - extra_cost_per_trade
    cost = ta["cost"] + extra_cost_per_trade
    ntr_bar = np.zeros(nb, dtype=int)
    cost_bar = np.zeros(nb)
    iv = _naive_utc(idx)
    ent_i = np.searchsorted(iv, _naive_utc(ta["entry"]))
    exi_i = np.searchsorted(iv, _naive_utc(ta["exit"]))
    for k, t in enumerate(trades):
        e, x = int(ent_i[k]), int(exi_i[k])
        e = min(max(e, 0), nb - 1); x = min(max(x, e), nb - 1)
        d = float(getattr(t, "direction", 1) or 1); sz = float(getattr(t, "size", 1.0) or 1.0); ep = float(getattr(t, "entry_price", cl_p[e]))
        seg = slice(e, x + 1)
        a = np.where(d > 0, lo_p[seg], hi_p[seg]); f = np.where(d > 0, hi_p[seg], lo_p[seg])
        adverse[seg] += (a - ep) * d * sz * point_value
        fav[seg] += (f - ep) * d * sz * point_value
        mark_close[seg] += (cl_p[seg] - ep) * d * sz * point_value
        realised_step[x] += pnl[k]
        ntr_bar[x] += 1
        cost_bar[x] += cost[k]
        # at the exit bar the position is gone: the realised P&L replaces its open mark; remove its mark on the exit bar
        adverse[x] -= (float(a[-1]) - ep) * d * sz * point_value
        fav[x] -= (float(f[-1]) - ep) * d * sz * point_value
        mark_close[x] -= (cl_p[x] - ep) * d * sz * point_value
    sess_unique, day_of_bar = np.unique(sess_all, return_inverse=True)
    nd = sess_unique.size
    close = np.zeros(nd); high = np.zeros(nd); low = np.zeros(nd); maxdd = np.zeros(nd); ntr = np.zeros(nd, dtype=int); cday = np.zeros(nd)
    bounds = np.searchsorted(day_of_bar, np.arange(nd + 1))
    for d in range(nd):
        s, e = bounds[d], bounds[d + 1]
        if e <= s:
            continue
        r = np.cumsum(realised_step[s:e])
        # worst case inside a bar: favourable first, then adverse, then the bar's closing mark
        pts = np.empty(3 * (e - s)); pts[0::3] = r + fav[s:e]; pts[1::3] = r + adverse[s:e]; pts[2::3] = r + mark_close[s:e]
        h, lo_, dd = _path_stats(pts)
        close[d] = r[-1] + mark_close[e - 1]
        high[d] = max(h, close[d], 0.0); low[d] = min(lo_, close[d], 0.0); maxdd[d] = max(dd, -low[d])
        ntr[d] = int(ntr_bar[s:e].sum()); cday[d] = float(cost_bar[s:e].sum())
    maxdd = np.minimum(maxdd, high - low); maxdd = np.maximum(maxdd, -low)
    exit_day = np.searchsorted(sess_unique, np.array([np.datetime64(d, "D") for d in _session_days(idx[np.clip(exi_i, 0, nb - 1)], tz, roll_hour)])) if len(trades) else np.zeros(0, dtype=int)
    dp = DayPaths(sess_unique, close, high, low, maxdd, ntr, cday, np.zeros(nd, dtype=int), "bar_marked", pnl, ta["mae"], ta["mfe"], cost, exit_day,
                  {"builder": "bars", "sessions_derived": False, "bars": nb})
    dp.validate()
    return dp


def worst_case_paths_note(dp: DayPaths) -> Optional[str]:
    """A plain sentence the report shows when the path is not bar-marked (the document: closed-only drawdown 'understates risk')."""
    if dp.path_quality == "bar_marked":
        return None
    if dp.path_quality == "trade_excursion":
        return "Drawdown uses each trade's own MAE/MFE with the worst-case order (favourable extreme first), not minute bars."
    return "Only closed P&L was available: intraday drawdown and daily-loss results are optimistic and are not treated as decisive."
