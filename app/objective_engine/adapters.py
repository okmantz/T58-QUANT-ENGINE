"""Adapters from the app's own objects to the objective engine: trades -> DayPaths, PropRules -> FirmProfile, a BacktestResult-like -> DayPaths."""
from __future__ import annotations

from typing import Any, Optional, Sequence

import numpy as np
import pandas as pd

from .daypath import DayPaths, from_bars, from_daily_pnl, from_trades
from .firm import FirmProfile, REFERENCE_FIRM, from_prop_rules


def ensure_time_index(bars: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
    """The app's standardized bar frame (app.data.importer) has an integer index and a ``timestamp`` COLUMN; the objective engine reads timestamps
    from the INDEX. Returns the same frame when it is already time-indexed, otherwise a view indexed by ``timestamp`` (UTC when naive). Before
    2026-11-29 the engine assumed a DatetimeIndex: with the real frame the session calendar raised, the market-regime closes came out dated 1970
    and the permutation test returned nothing, and the pipeline hook swallowed all of it."""
    if bars is None or isinstance(bars.index, pd.DatetimeIndex):
        return bars
    if "timestamp" in bars.columns:
        ts = pd.to_datetime(bars["timestamp"], utc=True)
        return bars.set_axis(pd.DatetimeIndex(ts), axis=0)          # shallow: a 2-million-row frame is not copied
    raise ValueError("bar frame has neither a DatetimeIndex nor a 'timestamp' column")


def sessions_from_bars(bars: pd.DataFrame, tz: str = "America/Chicago", roll_hour: int = 17) -> np.ndarray:
    """Every futures session date present in a bar frame (shifted so the 17:00 roll opens the next session)."""
    idx = ensure_time_index(bars).index
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    loc = idx.tz_convert(tz)
    shifted = loc + pd.to_timedelta((loc.hour >= roll_hour).astype(int), unit="D")
    days = pd.DatetimeIndex(shifted.normalize().tz_localize(None).unique())
    days = days[days.day_of_week < 5]
    return days.sort_values().to_numpy().astype("datetime64[D]")


def days_from_trades(trades: Sequence[Any], *, bars: Optional[pd.DataFrame] = None, sessions: Optional[Sequence] = None, extra_cost_per_trade: float = 0.0,
                     tz: str = "America/Chicago", roll_hour: int = 17, firm: Optional[FirmProfile] = None) -> DayPaths:
    """Day records from the app's Trade list. Passing ``bars`` (or ``sessions``) gives the exact tested session calendar. Passing ``firm`` replays
    the firm's non-P&L rules (flat-by-close, contract cap, news windows) against the trades and records them in ``violations``."""
    if sessions is None and bars is not None:
        sessions = sessions_from_bars(bars, tz, roll_hour)
    dp = from_trades(trades, sessions=sessions, tz=tz, roll_hour=roll_hour, extra_cost_per_trade=extra_cost_per_trade)
    if firm is not None:
        from .compliance import apply_firm_rules
        apply_firm_rules(dp, list(trades), firm, tz=tz, roll_hour=roll_hour)
    return dp


def days_from_result(result: Any, *, bars: Optional[pd.DataFrame] = None, **kw) -> DayPaths:
    """Accepts a backtest result with ``.trades`` (or a dict with ``trades``)."""
    trades = getattr(result, "trades", None)
    if trades is None and isinstance(result, dict):
        trades = result.get("trades")
    if trades is None:
        raise ValueError("result has no trades")
    return days_from_trades(trades, bars=bars, **kw)


def days_from_daily_pnl(pnl: Sequence[float], dates: Sequence) -> DayPaths:
    return from_daily_pnl(np.asarray(pnl, dtype=float), dates=np.asarray(dates, dtype="datetime64[D]"))


def firm_from_rules(rules: Any, **fees) -> FirmProfile:
    return from_prop_rules(rules, **fees)


__all__ = ["ensure_time_index", "days_from_trades", "days_from_result", "days_from_daily_pnl", "firm_from_rules", "sessions_from_bars", "REFERENCE_FIRM", "FirmProfile"]
