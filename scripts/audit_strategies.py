"""Run EVERY shipped strategy through the real backtester and the three-objective suite, and report what happened.

    python scripts/audit_strategies.py [--bars 120000] [--effort screening] [--firm apex_50k_eod] [--only NAME] [--json out.json]

For each file in strategies/{python,pinescript,mql5}: load it, backtest it on the repo's own futures data (NQ / ES / GC picked from the file name),
build the objective suite (document sections 7-10) and print one line: trades, the three verdicts and T58 scores. A strategy that crashes, loads
no data, or produces too few trades is reported as such -- nothing is skipped silently. Exit code 1 if any strategy CRASHED (a verdict of FAIL or
INSUFFICIENT EVIDENCE is a result, not a crash). Fixed seeds: the same command gives the same numbers.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DATA = {"NQ": ROOT / "data/raw/NQ1!/futures_NQ.F_1m.parquet", "ES": ROOT / "data/raw/ES1!/futures_ES.F_1m.parquet", "GC": ROOT / "data/raw/GC1!/futures_GC.F_1m.parquet"}
SYMBOL = {"NQ": "MNQ", "ES": "MES", "GC": "MGC"}      # priced on the micros: $250 of risk rounds a full-size contract down to zero


def _symbol_of(name: str) -> str:
    m = re.search(r"(NQ|ES|GC)", name)
    return m.group(1) if m else "NQ"


def _load_bars(sym: str, bars: int):
    """The app's standardized frame (integer index + ``timestamp`` column), exactly what every lab hands the backtester; last ``bars`` rows."""
    from app.data.importer import import_csv
    df = import_csv(str(DATA[sym])).dataframe
    if df is None:
        raise RuntimeError(f"could not import {DATA[sym]}")
    return df.iloc[-bars:].reset_index(drop=True) if bars and len(df) > bars else df


def _strategy_files():
    out = []
    for kind, pat in (("python", "*.py"), ("pinescript", "*.pine"), ("mql5", "*.mq5")):
        for p in sorted((ROOT / "strategies" / kind).glob(pat)):
            out.append((kind, p))
    return out


def run_one(kind: str, path: Path, *, bars: int, effort: str, firm_key: str) -> dict:
    from app.backtest.engine import run_backtest
    from app.backtest.risk import RiskConfig
    from app.data.instrument_specs import apply_instrument_spec
    from app.objective_engine.pipeline_hook import build_objective_suite
    from app.prop.presets import get_preset
    from app.strategy.library import StoredStrategy
    from app.strategy.library_loader import load_strategy_object
    from app.strategy.base import StrategyError

    row = {"strategy": path.name, "kind": kind}
    t0 = time.time()
    sym = _symbol_of(path.name)
    row["symbol"] = sym
    if not DATA[sym].exists():
        row.update(status="NO_DATA", note=f"{DATA[sym]} is missing")
        return row
    st = path.stat()
    stored = StoredStrategy(name=path.name, strategy_type=kind, path=path, size_bytes=st.st_size, modified=st.st_mtime)
    try:
        strat = load_strategy_object(stored)
    except StrategyError as exc:
        # A file the in-app parser cannot run (e.g. a TradingView-only port that reads VIX/TICK feeds) is reported with the parser's own message.
        row.update(status="UNSUPPORTED", note=str(exc).split("  (")[0][:160])
        return row
    df = _load_bars(sym, bars)
    rules = get_preset(firm_key).to_prop_rules()
    # $250 a trade is a normal prop size for an intraday strategy, but a daily-bar strategy's wide stop rounds a micro down to ZERO contracts.
    # Retry at larger fixed risk only when sizing (not the signal) is what blocked every entry, and say which risk was used.
    for risk_value in (250.0, 1000.0, 2500.0):
        risk = apply_instrument_spec(RiskConfig(initial_balance=float(rules.account_size), risk_mode="fixed", risk_value=risk_value), SYMBOL[sym])
        try:
            res = run_backtest(df, strat, risk, lookahead_check="skip")
        except StrategyError as exc:
            row.update(status="UNSUPPORTED", note=str(exc).split("  (")[0][:160])
            return row
        trades = list(res.trades)
        if trades or not any("rounded DOWN to 0" in str(w) for w in (res.warnings or [])):
            break
    row["risk_per_trade"] = risk_value
    row["trades"] = len(trades)
    row["bars"] = int(len(df))
    if len(trades) < 20:
        row.update(status="FEW_TRADES", note=f"{len(trades)} trades on {len(df):,} bars (needs >= 20 to score)")
        return row
    suite = build_objective_suite(trades, rules, df, strategy_key=path.name, effort=effort, seed=42, strategy=strat, risk=risk)
    if suite.get("error"):
        row.update(status="SUITE_ERROR", note=suite["error"])
        return row
    row["status"] = "OK"
    row["verdicts"] = suite["verdicts"]
    row["scores"] = {o: suite[o]["scorecard"]["score"] for o in ("A", "B", "C") if o in suite}
    row["best_fit"] = suite.get("best_fit")
    row["seconds"] = round(time.time() - t0, 1)
    return row


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bars", type=int, default=120_000, help="most recent 1-minute bars to test on (default 120000, ~85 sessions)")
    ap.add_argument("--effort", default="screening", choices=["screening", "fast", "standard", "full"])
    ap.add_argument("--firm", default="apex_50k_eod", help="firm preset key (see app/prop/presets.py)")
    ap.add_argument("--only", default="", help="substring of the strategy file name")
    ap.add_argument("--json", default="", help="write the full results to this file")
    a = ap.parse_args(argv)
    rows, crashed = [], 0
    for kind, p in _strategy_files():
        if a.only and a.only.lower() not in p.name.lower():
            continue
        try:
            r = run_one(kind, p, bars=a.bars, effort=a.effort, firm_key=a.firm)
        except Exception as exc:  # noqa: BLE001 - a crash is a finding, reported below
            crashed += 1
            r = {"strategy": p.name, "kind": kind, "status": "CRASH", "note": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc(limit=4)}
        rows.append(r)
        v = r.get("verdicts") or {}
        print(f"{r['status']:<12} {p.name[:44]:<44} trades={r.get('trades', '-'):>5} risk=${r.get('risk_per_trade', 0):>5.0f}  " + "  ".join(f"{o}={v[o][:4]}/{r['scores'][o]}" for o in v) + (f"  {r.get('note', '')}" if r["status"] != "OK" else ""))
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=2, default=str))
    ok = sum(1 for r in rows if r["status"] == "OK")
    uns = sum(1 for r in rows if r["status"] == "UNSUPPORTED")
    print(f"\n{len(rows)} strategies: {ok} scored, {crashed} crashed, {uns} unsupported by the in-app parser, {len(rows) - ok - crashed - uns} could not be scored (few trades / no data / suite error)")
    return 1 if crashed else 0


if __name__ == "__main__":
    raise SystemExit(main())
