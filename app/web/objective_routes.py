"""Objective Lab: measure any strategy against Objectives A, B and C (the PDF scorecards) from an uploaded P&L file.

GET  /objective-lab                 the page
POST /api/objectives/run            multipart/form-data or JSON -> three scorecards (+ HTML fragment)
POST /api/objectives/size           same form -> the best position size for each objective (document section 11, step 6)
GET  /api/objectives/standard       the qualification table (thresholds the scorecards enforce)
GET  /api/objectives/firms          the verified firm presets as editable profiles (firm_preset=<key> on a POST starts from one)
"""
from __future__ import annotations

import io

import numpy as np
import pandas as pd
from flask import Blueprint, jsonify, render_template, request

from app.objective_engine.adapters import days_from_daily_pnl
from app.objective_engine.daypath import from_trades
from app.objective_engine.firm import REFERENCE_FIRM, FirmProfile
from app.objective_engine.jsonsafe import to_jsonable
from app.objective_engine.report import sizing_html, suite_dict, suite_html
from app.objective_engine.sizing import size_sweep
from app.objective_engine.suite import run_objective_suite

objective_bp = Blueprint("objective_lab", __name__)
MAX_ROWS = 200_000
_FIRM_FIELDS = {"name": str, "drawdown_type": str, "start_balance": float, "profit_target": float, "drawdown": float, "daily_loss_limit": float, "min_trading_days": int,
                "max_days": int, "eval_fee_fixed": float, "monthly_fee": float, "activation_fee": float, "funded_monthly_fee": float, "funded_value": float,
                "profit_split": float, "withdrawal_fee": float, "payout_min_profit": float, "payout_balance_floor": float, "payout_cap": float,
                "payout_winning_days": int, "payout_winning_day_min": float, "consistency_cap": float, "payout_consistency_cap": float}


class _T:  # lightweight trade record for uploaded CSVs
    def __init__(self, entry_time, exit_time, pnl, commission=0.0):
        self.entry_time, self.exit_time, self.pnl, self.commission = entry_time, exit_time, pnl, commission
        self.direction, self.size = 1, 1.0
        self.worst_price = self.best_price = self.entry_price = self.exit_price = None


def _base_firm(key):
    """The reference firm, or one of the app's verified prop-firm presets (46 of them) converted to a FirmProfile."""
    if not key:
        return REFERENCE_FIRM
    from app.objective_engine.firm import from_prop_rules
    from app.prop.presets import get_preset
    try:
        return from_prop_rules(get_preset(str(key)).to_prop_rules(), name=str(key))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"unknown firm preset {key!r}") from exc


def _firm_from(form) -> FirmProfile:
    base = _base_firm(form.get("firm_preset"))
    kw = {}
    for k, cast in _FIRM_FIELDS.items():
        v = form.get(k)
        if v in (None, ""):
            continue
        try:
            kw[k] = cast(v)
        except (TypeError, ValueError):
            raise ValueError(f"firm field {k!r} must be a number" if cast is not str else f"bad {k}")
    return base.with_(**kw) if kw else base


def _read_pnl(file_bytes: bytes):
    df = pd.read_csv(io.BytesIO(file_bytes), nrows=MAX_ROWS + 1)
    if len(df) > MAX_ROWS:
        raise ValueError(f"file has more than {MAX_ROWS:,} rows")
    cols = {c.strip().lower(): c for c in df.columns}
    pnl_c = next((cols[k] for k in ("net_pnl", "pnl", "profit", "net", "p&l") if k in cols), None)
    if pnl_c is None:
        raise ValueError("no P&L column found (expected one of: pnl, net_pnl, profit)")
    pnl = pd.to_numeric(df[pnl_c], errors="coerce")
    if pnl.isna().any():
        raise ValueError("the P&L column contains non-numeric values")
    ex = next((cols[k] for k in ("exit_time", "exit", "close_time", "date", "day", "datetime", "time") if k in cols), None)
    if ex is None:
        raise ValueError("no date column found (expected exit_time or date)")
    exit_t = pd.to_datetime(df[ex], errors="coerce", utc=True, format="mixed")
    if exit_t.isna().any():
        raise ValueError("the date column contains unreadable dates")
    en = next((cols[k] for k in ("entry_time", "entry", "open_time") if k in cols), None)
    cm = next((cols[k] for k in ("commission", "cost", "fees") if k in cols), None)
    if en is not None:   # a trade list
        entry_t = pd.to_datetime(df[en], errors="coerce", utc=True, format="mixed")
        comm = pd.to_numeric(df[cm], errors="coerce").fillna(0.0) if cm else pd.Series(0.0, index=df.index)
        trades = [_T(a, b, float(p), float(c)) for a, b, p, c in zip(entry_t, exit_t, pnl, comm)]
        return "trades", from_trades(trades, tz="UTC", roll_hour=0)
    s = pd.Series(pnl.to_numpy(), index=exit_t.dt.tz_localize(None).dt.normalize()).groupby(level=0).sum()
    return "daily", days_from_daily_pnl(s.to_numpy(), s.index.to_numpy().astype("datetime64[D]"))


@objective_bp.route("/objective-lab")
def page():
    return render_template("objective_lab.html", active_page="objective_lab", firm=REFERENCE_FIRM.to_dict())


@objective_bp.route("/api/objectives/firms")
def firms():
    """Every verified prop-firm preset as an editable profile, so the page can fill the rule fields in one click."""
    from app.prop.presets import list_presets
    out = []
    for p in list_presets():
        try:
            prof = _base_firm(p.key).to_dict()
        except ValueError:
            continue
        out.append({"key": p.key, "firm": p.firm, "label": p.label, "profile": {k: prof.get(k) for k in _FIRM_FIELDS}})
    return jsonify({"ok": True, "firms": out, "reference": {k: REFERENCE_FIRM.to_dict().get(k) for k in _FIRM_FIELDS}})


@objective_bp.route("/api/objectives/standard")
def standard():
    from app.objectives import PDF_STANDARD
    return jsonify(PDF_STANDARD)


def _parse_request():
    """(kind, days, firm, K, seed) from the posted form, or raises ValueError with a message safe to show the user."""
    f = request.files.get("file")
    if f is None:
        raise ValueError("Attach a CSV of trades (entry_time, exit_time, pnl, commission) or daily P&L (date, pnl).")
    kind, days = _read_pnl(f.read())
    firm = _firm_from(request.form)
    if days.n_days < 60:
        raise ValueError(f"Only {days.n_days} trading days found; at least 60 are needed to measure anything (250-750 to qualify).")
    K = float(request.form.get("capital") or firm.start_balance)
    seed = int(request.form.get("seed", 7) or 7)
    return kind, days, firm, K, seed


@objective_bp.route("/api/objectives/run", methods=["POST"])
def run():
    try:
        kind, days, firm, K, seed = _parse_request()
        effort = request.form.get("effort", "fast")
        if effort not in ("screening", "fast", "standard", "full"):
            effort = "fast"
        n_trials = max(1, int(request.form.get("n_trials", 1) or 1))
        res = run_objective_suite(days, firm, effort=effort, seed=seed, K=K, n_trials=n_trials)
        res["meta"]["input_kind"] = kind
        out = to_jsonable({"ok": True, "report": suite_dict(res), "best_fit": res["best_fit"]})
        out["html"] = suite_html(res)
        return jsonify(out)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "error": f"The measurement failed: {exc}"}), 500


@objective_bp.route("/api/objectives/size", methods=["POST"])
def size():
    """Per-objective position size (document section 11, step 6): the size each objective would run the same strategy at."""
    try:
        kind, days, firm, K, seed = _parse_request()
        peak = float(request.form.get("peak_contracts") or 1.0)
        res = size_sweep(days, firm, K=K, peak_contracts=max(peak, 0.01), seed=seed, paths=1500)
        out = to_jsonable({"ok": True, "sizing": res})
        out["html"] = sizing_html(res)
        return jsonify(out)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "error": f"The size sweep failed: {exc}"}), 500
