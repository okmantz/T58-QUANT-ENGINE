"""Trade- and day-level DIAGNOSTICS shared by the three evaluators (never gates on their own, except where a scorecard says so)."""
from __future__ import annotations

import math
from typing import Optional

import numpy as np

from . import mathkit as M
from .daypath import DayPaths


def trade_stats(dp: DayPaths) -> dict:
    p = dp.t_pnl
    n = int(p.size)
    if n == 0:
        # No trade list (a daily P&L series): profit factor is computed on DAYS and flagged so reports do not call it a trade statistic.
        d = dp.close
        if d.size == 0:
            return {"n_trades": 0}
        gp, gl = float(d[d > 0].sum()), float(-d[d < 0].sum())
        pf = (gp / gl) if gl > 0 else (math.inf if gp > 0 else 0.0)
        return {"n_trades": 0, "level": "day", "profit_factor_net": pf, "pf_net_1.5x": pf, "pf_net_2x": pf, "gross_profit": gp, "gross_loss": gl,
                "cost_per_trade": 0.0, "net_profit": float(d.sum())}
    wins = p > 0
    losses = p < 0
    nw, nl = int(wins.sum()), int(losses.sum())
    G = float(p[wins].mean()) if nw else 0.0
    L = float(-p[losses].mean()) if nl else 0.0
    W = nw / n
    gp = float(p[wins].sum())
    gl = float(-p[losses].sum())
    c_avg = float(dp.t_cost.mean()) if dp.t_cost.size else 0.0
    rr = M.payoff_ratio(G, L)
    out = {"n_trades": n, "win_rate": W, "avg_win": G, "avg_loss": L, "payoff_ratio": rr if math.isfinite(rr) else None,
           "breakeven_win_rate": M.breakeven_win_rate(rr) if math.isfinite(rr) and rr > 0 else None, "expectancy_net": float(p.mean()),
           "expectancy_formula": M.expectancy(W, G, L), "profit_factor_net": M.profit_factor(p) if (nw or nl) else 0.0, "gross_profit": gp, "gross_loss": gl,
           "cost_per_trade": c_avg, "total_cost": float(dp.t_cost.sum()), "n_wins": nw, "n_losses": nl,
           "avg_win_streak": M.average_win_streak(wins), "net_profit": float(p.sum())}
    if dp.t_mfe.size == n and nw:
        out["mfe_capture"] = M.mfe_capture(p[wins], np.maximum(dp.t_mfe[wins], p[wins]))
    if dp.t_mae.size == n:
        out["mae_p50"] = float(np.quantile(dp.t_mae, 0.5)); out["mae_p95"] = float(np.quantile(dp.t_mae, 0.05))   # mae <= 0: 5th pct is the worst
    # stressed profit factor at 1.5x / 2x (document C3)
    for m in (1.5, 2.0):
        out[f"pf_net_{m:g}x"] = M.stressed_profit_factor(gp, gl, c_avg, nw, nl, m)
    return out


def day_stats(dp: DayPaths, firm=None) -> dict:
    st = dp.stats()
    mu, sd = st["mu_d"], st["sigma_d"]
    out = {"n_days": dp.n_days, "n_active_days": dp.n_active, "active_rate": dp.active_rate, "mu_d": mu, "sigma_d": sd,
           "sharpe_daily": (mu / sd) if sd > 0 else 0.0, "best_day": float(dp.close.max()) if dp.n_days else 0.0,
           "worst_day": float(dp.close.min()) if dp.n_days else 0.0, "worst_intraday_dip": float(dp.low.min()) if dp.n_days else 0.0,
           "trades_per_active_day": (dp.n_trade_total / dp.n_active) if dp.n_active else 0.0}
    tot = float(dp.close.sum())
    out["net_profit"] = tot
    out["best_day_share"] = (out["best_day"] / tot) if tot > 0 else None
    if firm is not None and firm.daily_loss_limit:
        out["dlx"] = M.dlx(dp.daily_losses(), firm.daily_loss_limit)
        out["p_day_breach"] = float((dp.low <= -firm.daily_loss_limit).mean()) if dp.n_days else 0.0
    # worst monthly loss and positive-month share (return stability)
    try:
        import pandas as pd
        s = dp.daily_series()
        mon = s.groupby([s.index.year, s.index.month]).sum()
        out["worst_month"] = float(mon.min()) if len(mon) else 0.0
        out["positive_month_share"] = float((mon > 0).mean()) if len(mon) else 0.0
        out["n_months"] = int(len(mon))
    except Exception:  # noqa: BLE001
        pass
    return out


def equity_path_mdd(dp: DayPaths, closed_only: bool = False) -> dict:
    """Intraday-marked maximum drawdown of the REAL sequence, in dollars: the deepest fall from any prior equity peak (peaks include the
    intraday highs; troughs the intraday lows and the within-day falls)."""
    n = dp.n_days
    if n == 0:
        return {"mdd_dollars": 0.0, "peak_to_trough_closed": 0.0}
    e0 = np.concatenate([[0.0], np.cumsum(dp.close)[:-1]])
    if closed_only:
        eq = np.cumsum(dp.close)
        peak = np.maximum.accumulate(np.concatenate([[0.0], eq]))[1:]
        return {"mdd_dollars": float((peak - eq).max()), "peak_to_trough_closed": float((peak - eq).max())}
    peak_prev = np.maximum.accumulate(np.concatenate([[0.0], e0 + dp.high]))[:-1]       # peak before each day starts
    dd_vs_prev = peak_prev - (e0 + dp.low)
    dd = np.maximum(dd_vs_prev, dp.maxdd)
    eq = np.cumsum(dp.close)
    pk = np.maximum.accumulate(np.concatenate([[0.0], eq]))[1:]
    return {"mdd_dollars": float(max(dd.max(), 0.0)), "peak_to_trough_closed": float((pk - eq).max())}


def mc_path_mdd(dp: DayPaths, idx: np.ndarray) -> np.ndarray:
    """Per-path intraday-marked max drawdown ($) for a matrix of day indices: vectorised across paths."""
    P, L = idx.shape
    e = np.zeros(P)
    peak = np.zeros(P)
    mdd = np.zeros(P)
    close, high, low, mdd_d = dp.close, dp.high, dp.low, dp.maxdd
    for t in range(L):
        d = idx[:, t]
        dd_prev = peak - (e + low[d])
        mdd = np.maximum(mdd, np.maximum(dd_prev, mdd_d[d]))
        peak = np.maximum(peak, e + high[d])
        e = e + close[d]
        peak = np.maximum(peak, e)
    return mdd


def skew_kurt(dp: DayPaths) -> tuple:
    return M.skew_kurtosis(dp.close)
