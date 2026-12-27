"""The exam every idea takes. All numbers here come from the app's own execution engine."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import threading
import warnings
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from app.backtest.execution import run_execution
from app.backtest.risk import RiskConfig
from app.data.instrument_specs import apply_instrument_spec
from app.data.storage import get_app_base_dir
from app.discovery.rule_spec import build_plan, validate_spec
from app.discovery.runner import resample_ohlc, trade_r

ET = "America/New_York"
SEALED_FROM = "2025-09-01"          # same date the data pack seals
MIN_TRADES, MIN_SEALED_TRADES, MIN_SEALED_PF, LUCK_FLOOR = 100, 30, 1.15, 3.0
TIMEFRAMES = {"5m": "5min", "15m": "15min", "30m": "30min", "1h": "1h"}
MARKETS = {"NQ": ("NQ1!/futures_NQ.F_1m.parquet", "MNQ"), "ES": ("ES1!/futures_ES.F_1m.parquet", "MES"),
           "GC": ("GC1!/futures_GC.F_1m.parquet", "MGC")}
KINDS = ("ma_cross", "donchian_breakout", "rsi_reversion", "zscore_reversion", "momentum")   # per-bar rules; resting orders cannot be held to the session
TRIAL_FIELDS = ["when", "market", "timeframe", "kind", "params", "direction", "source", "idea", "trades", "win_rate", "mean_r",
                "t_stat", "luck_bar", "verdict", "why", "hash"]
_LOCK = threading.Lock()
_BARS: dict = {}


def home() -> Path:
    d = get_app_base_dir() / "data" / "trading_desk"
    d.mkdir(parents=True, exist_ok=True)
    return d


def data_path(market: str) -> Path:
    name = MARKETS[market][0]
    for base in (get_app_base_dir(), Path(__file__).resolve().parents[3]):
        p = base / "data" / "raw" / name
        if p.exists():
            return p
    raise FileNotFoundError(f"No 1-minute data for {market}: expected data/raw/{name}")


def load_bars(market: str, timeframe: str, *, fresh: bool = False) -> pd.DataFrame:
    """1-minute file -> bars of ``timeframe``. ``fresh`` re-reads the file (the skeptic does)."""
    key = (market, timeframe)
    if not fresh and key in _BARS:
        return _BARS[key]
    raw = pd.read_parquet(data_path(market))
    if "timestamp" not in raw.columns:
        raw = raw.rename(columns={"ts": "timestamp"})
    raw = raw[["timestamp", "open", "high", "low", "close", "volume"]]
    bars = resample_ohlc(raw, TIMEFRAMES[timeframe]).reset_index(drop=True)
    if not fresh:
        with _LOCK:
            if len(_BARS) >= 4:
                _BARS.pop(next(iter(_BARS)))
            _BARS[key] = bars
    return bars


def session_mask(bars: pd.DataFrame, timeframe: str) -> np.ndarray:
    """Bars on which a position may be held: the regular session, flat before the close."""
    ts = pd.to_datetime(bars["timestamp"], utc=True).dt.tz_convert(ET)
    mod = (ts.dt.hour * 60 + ts.dt.minute).to_numpy()
    width = {"5m": 5, "15m": 15, "30m": 30, "1h": 60}[timeframe]
    return (mod >= 570) & (mod + width < 960)


def split(bars: pd.DataFrame) -> tuple:
    ts = pd.to_datetime(bars["timestamp"], utc=True)
    cut = pd.Timestamp(SEALED_FROM, tz="UTC")
    return bars[ts < cut].reset_index(drop=True), bars[ts >= cut].reset_index(drop=True)


def risk_config(market: str, stressed: bool = False) -> RiskConfig:
    risk = RiskConfig(initial_balance=50_000.0, risk_mode="fixed", risk_value=500.0, max_trades_per_day=4)
    risk = apply_instrument_spec(risk, MARKETS[market][1])
    if stressed:
        risk.slippage_pips *= 2.0
        risk.commission_per_contract *= 1.5
        risk.commission_per_trade *= 1.5
    return risk


def trades_for(bars: pd.DataFrame, spec: dict, market: str, timeframe: str, stressed: bool = False) -> list:
    spec = validate_spec(spec)
    if spec["kind"] not in KINDS:
        raise ValueError(f"the desk does not test {spec['kind']} yet")
    plan = build_plan(bars, spec)
    signals = plan.signals.where(session_mask(bars, timeframe), 0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        trades, _ = run_execution(bars, signals, risk_config(market, stressed), stop_loss_pips=None, take_profit_pips=None,
                                  stop_loss_distance=plan.stop_loss_distance, take_profit_distance=plan.take_profit_distance)
    return trades


def score(trades: list) -> dict:
    r = np.array([x for x in (trade_r(t) for t in trades) if x is not None], dtype=float)
    if len(r) < 2:
        return {"trades": int(len(r)), "win_rate": 0.0, "mean_r": 0.0, "t_stat": 0.0, "profit_factor": 0.0, "total_r": 0.0,
                "max_dd_r": 0.0, "first_half": 0.0, "second_half": 0.0}
    sd = r.std(ddof=1)
    eq = np.r_[0.0, np.cumsum(r)]
    loss = -r[r < 0].sum()
    half = len(r) // 2
    return {"trades": int(len(r)), "win_rate": round(float((r > 0).mean()), 4), "mean_r": round(float(r.mean()), 4),
            "t_stat": round(float(r.mean() / sd * math.sqrt(len(r))), 2) if sd > 0 else 0.0,
            "profit_factor": round(float(r[r > 0].sum() / loss), 2) if loss > 0 else 99.0, "total_r": round(float(r.sum()), 1),
            "max_dd_r": round(float((np.maximum.accumulate(eq) - eq).max()), 1),
            "first_half": round(float(r[:half].mean()), 4), "second_half": round(float(r[half:].mean()), 4)}


def luck_bar(n_trials: int) -> float:
    """The t-statistic the best of ``n_trials`` useless rules would reach by chance, never below 3.0."""
    return round(max(LUCK_FLOOR, math.sqrt(2.0 * math.log(max(n_trials, 2)))), 2)


def spec_hash(market: str, timeframe: str, spec: dict) -> str:
    body = json.dumps([market, timeframe, validate_spec(spec)], sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


# ------------------------------------------------------------------------------------------------------------ the logbook
def read_trials() -> list:
    p = home() / "trials.csv"
    if not p.exists():
        return []
    with p.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def log_trial(row: dict) -> None:
    p = home() / "trials.csv"
    with _LOCK:
        new = not p.exists()
        with p.open("a", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=TRIAL_FIELDS, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow(row)


def _sealed_book() -> dict:
    p = home() / "sealed.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        raise RuntimeError(f"{p} is damaged. Restore or remove it before testing: a sealed result must not be run twice by accident.")


def _spend_seal(key: str, result: dict) -> None:
    with _LOCK:
        book = _sealed_book()
        book[key] = result
        tmp = home() / "sealed.json.tmp"
        tmp.write_text(json.dumps(book, indent=1), encoding="utf-8")
        tmp.replace(home() / "sealed.json")


# ------------------------------------------------------------------------------------------------------------ the exam
def causality_ok(bars: pd.DataFrame, spec: dict, market: str, timeframe: str, full: list) -> bool:
    """Cut the data at 70%: every trade finished before the cut must be identical. A difference means the rule saw the future."""
    cut = int(len(bars) * 0.7)
    short = trades_for(bars.iloc[:cut].reset_index(drop=True), spec, market, timeframe)
    limit = pd.Timestamp(bars["timestamp"].iloc[cut - 2])
    key = lambda ts: [(str(t.entry_time), str(t.exit_time), round(float(t.pnl), 2)) for t in ts if pd.Timestamp(t.exit_time) < limit]
    return key(short) == key(full)


def examine(market: str, timeframe: str, spec: dict, *, idea: str = "", source: str = "built-in") -> dict:
    """Practice window -> gates -> skeptic -> sealed window (once ever). Logs the try whether it passes or fails."""
    spec = validate_spec(spec)
    key = spec_hash(market, timeframe, spec)
    dev, sealed = split(load_bars(market, timeframe))
    trades = trades_for(dev, spec, market, timeframe)
    m = score(trades)
    n_trials = len({t["hash"] for t in read_trials()} | {key})
    bar = luck_bar(n_trials)
    why = []
    if m["trades"] < MIN_TRADES:
        why.append(f"only {m['trades']} trades (needs {MIN_TRADES})")
    if m["t_stat"] < bar:
        why.append(f"t-stat {m['t_stat']} is under the luck bar {bar}")
    if m["first_half"] <= 0 or m["second_half"] <= 0:
        why.append("one half of the data lost money")
    record = {"hash": key, "market": market, "timeframe": timeframe, "spec": spec, "idea": idea, "source": source,
              "practice": m, "luck_bar": bar, "stressed": None, "skeptic": None, "sealed": None}
    if not why:
        record["stressed"] = score(trades_for(dev, spec, market, timeframe, stressed=True))
        if record["stressed"]["mean_r"] <= 0:
            why.append("loses money with doubled slippage and higher fees")
    if not why:                                                  # the skeptic: from the file again, and no future
        again_bars, _ = split(load_bars(market, timeframe, fresh=True))
        again = trades_for(again_bars, spec, market, timeframe)
        same = score(again) == m
        causal = causality_ok(again_bars, spec, market, timeframe, again)
        record["skeptic"] = {"reproduced": same, "no_lookahead": causal}
        if not same:
            why.append("the skeptic could not reproduce the result")
        if not causal:
            why.append("the rule's past trades change when later data is added")
    if not why:
        spent = _sealed_book().get(key)
        if spent is None:
            spent = score(trades_for(sealed, spec, market, timeframe))
            spent["run_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            spent["from"], spent["to"] = str(sealed["timestamp"].iloc[0])[:10], str(sealed["timestamp"].iloc[-1])[:10]
            _spend_seal(key, spent)
        record["sealed"] = spent
        if spent["trades"] < MIN_SEALED_TRADES or spent["mean_r"] <= 0 or spent["profit_factor"] < MIN_SEALED_PF:
            why.append(f"sealed exam: {spent['trades']} trades, {spent['mean_r']:+.3f}R, profit factor {spent['profit_factor']}")
    record["verdict"] = "PASS" if not why else "REJECT"
    record["why"] = why
    log_trial({"when": datetime.now(timezone.utc).isoformat(timespec="seconds"), "market": market, "timeframe": timeframe,
               "kind": spec["kind"], "params": json.dumps(spec["params"]), "direction": spec["direction"], "source": source,
               "idea": idea[:200], "trades": m["trades"], "win_rate": m["win_rate"], "mean_r": m["mean_r"], "t_stat": m["t_stat"],
               "luck_bar": bar, "verdict": record["verdict"], "why": "; ".join(why), "hash": key})
    return record
