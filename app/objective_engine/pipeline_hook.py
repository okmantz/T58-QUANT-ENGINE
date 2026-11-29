"""Attach the three-objective measurement to a Test Engine (full pipeline) run.

Called from ``run_full_pipeline`` after the final backtest. It never blocks a run: any failure is returned as ``{"error": ...}`` and logged.
HOLDOUT: when the pipeline kept a development/holdout split, the objective suite is developed on the trades of the DEVELOPMENT window and
judged on the pipeline's own UNSEEN trades; otherwise it falls back to a chronological split and says so.
"""
from __future__ import annotations

import traceback
from typing import Any, Callable, Optional

import numpy as np

from .adapters import days_from_trades, ensure_time_index, firm_from_rules
from .jsonsafe import to_jsonable
from .suite import run_objective_suite
from .report import suite_dict, suite_html
from .vault import open_holdout, record_trials, trial_count


def _entry_ts(t):
    import pandas as pd
    ts = pd.Timestamp(t.entry_time)
    return ts.tz_convert("UTC").tz_localize(None) if ts.tzinfo is not None else ts


def _point_value(trades, prop_rules=None, strategy=None) -> Optional[float]:
    """Dollars per point per contract, implied by the trades themselves: gross P&L = size x signed points x point value (median over trades)."""
    for src in (prop_rules, strategy):
        for attr in ("point_value", "dollars_per_point", "multiplier"):
            v = getattr(src, attr, None) if src is not None else None
            if isinstance(v, (int, float)) and v > 0:
                return float(v)
    vals = []
    for t in trades:
        try:
            d = float(getattr(t, "direction", 1) or 1)
            pts = d * (float(t.exit_price) - float(t.entry_price)) * float(t.size)
            if abs(pts) > 1e-9:
                v = (float(t.pnl) + float(getattr(t, "commission", 0.0) or 0.0)) / pts
                if v > 0:
                    vals.append(v)
        except Exception:  # noqa: BLE001
            continue
    return float(np.median(vals)) if len(vals) >= 10 else None


def _market_daily_close(df):
    """One close per session (Chicago 17:00 roll) from the bar frame, for MARKET volatility regimes (document 9.2)."""
    try:
        import pandas as pd
        df = ensure_time_index(df)
        idx = pd.DatetimeIndex(df.index)
        idx = idx.tz_convert("America/Chicago") if idx.tz is not None else idx.tz_localize("UTC").tz_convert("America/Chicago")
        sess = (idx + pd.Timedelta(hours=7)).normalize()          # 17:00 local -> next session date
        s = pd.Series(df["close"].to_numpy(dtype=float), index=sess.tz_localize(None))
        return s.groupby(level=0).last()
    except Exception:  # noqa: BLE001
        return None


def _permutation_p(trades, bars, prop_rules, strategy, seed, log) -> Optional[float]:
    pv = _point_value(trades, prop_rules, strategy)
    if pv is None or bars is None or len(trades) < 20:
        return None
    try:
        from .permutation import permutation_test
        r = permutation_test(list(trades), bars, point_value=pv, n_perm=1000, seed=seed)
        log(f"  Permutation test p={r.get('p')}")
        return r.get("p")
    except Exception as exc:  # noqa: BLE001
        log(f"  Permutation test skipped: {exc}")
        return None


def _plateau_callbacks(strategy, df, risk, adaptive_risk, prop_rules, firm, log, max_keys: int = 6):
    """``(plateau_metric, base_params, keys)`` built from the app's own genome adapter: each neighbour is a real re-backtest scored by the SAME
    objective fitness. ``(None, None, None)`` when the strategy has no tunable numeric genes."""
    if strategy is None or df is None or risk is None:
        return None, None, None
    try:
        from app.optimize.refinement import _build_adapter
        from app.backtest.engine import run_backtest
        from .fitness import objective_fitness
        genes, build = _build_adapter(strategy, None)
        if not genes:
            return None, None, None
        genes = list(genes)
        labels = [g.label for g in genes]
        base = {g.label: float(g.base_value) for g in genes}
        keys = [g.label for g in genes if g.base_value][:max_keys]

        def metric(obj: str, params: dict) -> float:
            genome = []
            for g in genes:
                v = float(params.get(g.label, g.base_value))
                v = min(max(v, g.lo), g.hi)
                genome.append(int(round(v)) if g.is_int else v)
            bt = run_backtest(df, build(genome), risk, adaptive_risk, compute_stats=False)
            f = objective_fitness(bt.trades, prop_rules, obj)
            return float(f) if f is not None and np.isfinite(f) else -1e9

        return metric, base, keys
    except Exception as exc:  # noqa: BLE001
        log(f"  Plateau callbacks unavailable: {exc}")
        return None, None, None


def build_objective_suite(trades, prop_rules, df, *, dev_df=None, unseen_trades=None, strategy_key: str = "unnamed", effort: str = "standard", seed: int = 42,
                          objectives=("A", "B", "C"), firm=None, K: Optional[float] = None, log: Callable[[str], None] = lambda s: None,
                          fee_args: Optional[dict] = None, strategy=None, risk=None, adaptive_risk=None) -> dict:
    try:
        firm = firm or firm_from_rules(prop_rules, **(fee_args or {}))
        if len(trades) < 20:
            return {"error": "fewer than 20 trades", "verdicts": {}}
        holdout = None
        dev_trades = list(trades)
        uses = 0
        tdf, tdev = ensure_time_index(df), ensure_time_index(dev_df)     # time-indexed views for the calendar / cut logic; strategies re-run on the raw frames
        if tdev is not None and tdf is not None and unseen_trades is not None and len(unseen_trades) >= 30 and len(tdev) < len(tdf):
            cut = tdev.index[-1]
            import pandas as pd
            cut_naive = pd.Timestamp(cut).tz_convert("UTC").tz_localize(None) if pd.Timestamp(cut).tzinfo is not None else pd.Timestamp(cut)
            dev_trades = [t for t in trades if _entry_ts(t) <= cut_naive]
            dev_days = days_from_trades(dev_trades, bars=tdev, firm=firm)
            hold_bars = tdf.loc[tdf.index > cut]
            holdout = days_from_trades(list(unseen_trades), bars=hold_bars, firm=firm)
            uses = open_holdout(strategy_key, "ABC", holdout.dates)["uses"]
            days = dev_days
        else:
            days = days_from_trades(dev_trades, bars=tdf, firm=firm)
        tc = trial_count(strategy_key)
        perm_bars = dev_df if (dev_df is not None and holdout is not None) else df
        perm_p = _permutation_p(dev_trades, perm_bars, prop_rules, strategy, seed, log)
        pl_metric, pl_base, pl_keys = _plateau_callbacks(strategy, dev_df if (dev_df is not None and holdout is not None) else df, risk, adaptive_risk, prop_rules, firm, log) \
            if effort in ("standard", "full") else (None, None, None)
        res = run_objective_suite(days, firm, objectives=objectives, effort=effort, seed=seed, K=K, n_trials=tc["n"], trial_log_complete=(tc["complete"] or None),
                                  holdout=holdout, holdout_uses=max(0, uses - 1), permutation_p=perm_p, plateau_metric=pl_metric, base_params=pl_base,
                                  plateau_keys=pl_keys, market_close=_market_daily_close(df), progress=log)
        res["meta"]["holdout_source"] = "pipeline_unseen_window" if holdout is not None else "chronological_split_of_available_history"
        res["meta"]["trial_count"] = tc
        res["verdicts"] = {o: res[o]["scorecard"]["verdict"] for o in objectives if o in res}
        out = to_jsonable(res)
        out["report"] = suite_dict(res)
        out["report"] = to_jsonable(out["report"])
        out["html"] = suite_html(res)
        return out
    except Exception as exc:  # noqa: BLE001 - informational layer
        log(f"  Objective suite skipped: {exc}")
        return {"error": str(exc), "trace": traceback.format_exc(limit=3), "verdicts": {}}


def headline_for(suite: dict, objective_key: str) -> dict:
    """The T58 score and verdict that headline a run: the objective the run was started for (A / B / NET->C), else the best-fitting one."""
    if not suite or suite.get("error"):
        return {}
    k = {"NET": "C"}.get(objective_key, objective_key)
    if k not in ("A", "B", "C") or k not in suite:
        bf = suite.get("best_fit") or {}
        k = bf.get("objective")
    if not k or k not in suite:
        return {}
    sc = suite[k]["scorecard"]
    return {"objective": k, "verdict": sc["verdict"], "score": sc["score"], "primary": sc["primary"]}
