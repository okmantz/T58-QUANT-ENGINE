"""Scorecards A / B / C (document section 10) and the per-objective T58 score.

Every gate returns PASS, FAIL, INSUFFICIENT or NA with the measured value, the threshold and a reason code.
VERDICT: any decisive FAIL -> FAIL (a failure beats missing evidence); else any INSUFFICIENT -> INSUFFICIENT EVIDENCE; else PASS.
A run below the document's Monte Carlo standard (effort that does not qualify) can never PASS: its passing gates become INSUFFICIENT.

T58 SCORE (0-100, one per objective). 55% hard-gate coverage (PASS=1, INSUFFICIENT=0.5, FAIL=0), 45% primary-metric strength
(A: ROES/6, B: ENP_H over account cost /6, C: OOS Calmar/3, each clipped to [0,1]). The verdict then caps the score:
FAIL <= 59, INSUFFICIENT EVIDENCE <= 74, PASS >= 75. The score ranks candidates inside a verdict; it never turns a FAIL into a pass.
"""
from __future__ import annotations

import math
from typing import Callable, Dict, List, Optional

from . import mathkit as M

PASS, FAIL, INSUF, NA = "PASS", "FAIL", "INSUFFICIENT", "NA"
V_PASS, V_FAIL, V_INSUF = "PASS", "FAIL", "INSUFFICIENT EVIDENCE"


def _g(gid: str, label: str, status: str, value=None, threshold=None, code: str = "", note: str = "", kind: str = "hard") -> dict:
    return {"id": gid, "label": label, "status": status, "value": value, "threshold": threshold, "code": code, "note": note, "kind": kind}


def _cmp(gid, label, value, op, thr, code, *, need_qual=True, qualifies=True, note="", fmt=None) -> dict:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return _g(gid, label, INSUF, None, thr, code + "_MISSING", note or "not measured")
    ok = (value >= thr) if op == ">=" else (value <= thr) if op == "<=" else (value > thr)
    if not ok:
        return _g(gid, label, FAIL, value, f"{op} {thr}", code, note)
    if need_qual and not qualifies:
        return _g(gid, label, INSUF, value, f"{op} {thr}", "EFFORT_BELOW_STANDARD", "meets the gate, but the simulation effort is below the document standard")
    return _g(gid, label, PASS, value, f"{op} {thr}", "", note)


def _verdict(gates: List[dict], disq: List[dict]) -> str:
    st = [g["status"] for g in gates if g["kind"] == "hard"]
    if FAIL in st or disq:
        return V_FAIL
    if INSUF in st:
        return V_INSUF
    return V_PASS


def _coverage(gates: List[dict]) -> float:
    hard = [g for g in gates if g["kind"] == "hard" and g["status"] != NA]
    if not hard:
        return 0.0
    return sum(1.0 if g["status"] == PASS else 0.5 if g["status"] == INSUF else 0.0 for g in hard) / len(hard)


def t58_score(gates: List[dict], primary_strength: float, verdict: str) -> int:
    raw = 100.0 * (0.55 * _coverage(gates) + 0.45 * max(0.0, min(1.0, primary_strength)))
    if verdict == V_FAIL:
        raw = min(raw, 59.0)
    elif verdict == V_INSUF:
        raw = min(raw, 74.0)
    else:
        raw = max(raw, 75.0)
    return int(round(raw))


def _holdout_ok(n_oos: Optional[int], n_total: Optional[int], min_frac: float, min_days: int):
    if not n_oos or not n_total:
        return None
    return (n_oos / n_total >= min_frac) and n_oos >= min_days


def _plateau_gate(gid, plateau: Optional[dict]) -> dict:
    if plateau is None:
        return _g(gid, "Parameter plateau (+/-20%)", INSUF, None, ">= 0.8 x base", "PLATEAU_NOT_RUN", "run the plateau test on the strategy's key parameters")
    if plateau.get("status") == "PASS":
        return _g(gid, "Parameter plateau (+/-20%)", PASS, plateau.get("worst_ratio"), ">= 0.8 x base")
    if plateau.get("status") == "FAIL":
        return _g(gid, "Parameter plateau (+/-20%)", FAIL, plateau.get("worst_ratio"), ">= 0.8 x base", "PLATEAU", plateau.get("reason", ""))
    return _g(gid, "Parameter plateau (+/-20%)", INSUF, None, ">= 0.8 x base", "PLATEAU_INSUFFICIENT", plateau.get("reason", ""))


def _disq_common(flags: dict) -> List[dict]:
    out = []
    if flags.get("holdout_uses", 0) > 1:
        out.append({"code": "HOLDOUT_REUSED", "text": "The holdout was used more than once."})
    if flags.get("trial_log_complete") is False:
        out.append({"code": "TRIAL_LOG_INCOMPLETE", "text": "A parameter search was not logged."})
    return out


# =====================================================================================================================
# A
# =====================================================================================================================
def _a_core_gates(a: dict, firm, q: bool, pre: str = "") -> List[dict]:
    g = []
    floor = a["p_pass_floor"]
    lb = a.get("p_pass_lower")
    if lb is None and a.get("bounds_skipped"):
        g.append(_g("A1", "P_pass lower 95% bound", FAIL, None, f">= {floor:.1%}", "P_PASS_BELOW_FLOOR",
                    f"point estimate {a['p_pass']:.1%} is already below the floor", "hard"))
    else:
        g.append(_cmp("A1", "P_pass lower 95% bound", lb, ">=", round(floor, 4), "P_PASS_LOWER", qualifies=q,
                      note="floor = max(35%, 3 x C_attempt / V_f)"))
    g.append(_cmp("A2", "ROES", a["roes"], ">=", 3.0, "ROES_LOW", qualifies=q, note="P_pass x V_f / C_attempt"))
    if firm.daily_loss_limit:
        g.append(_cmp("A3", "P(daily-loss breach in evaluation)", a["p_daily_loss_breach"], "<=", 0.10, "DAILY_BREACH", qualifies=q))
        g.append(_cmp("A4", "DLX (q99 daily loss / limit)", a.get("dlx"), "<=", 0.8, "DLX_HIGH", need_qual=False))
    else:
        g.append(_g("A3", "P(daily-loss breach in evaluation)", NA, note="the firm has no daily loss limit"))
        g.append(_g("A4", "DLX (q99 daily loss / limit)", NA, note="the firm has no daily loss limit"))
    if firm.max_days:
        g.append(_cmp("A5", "P(timeout)", a["p_timeout"], "<=", 0.20, "TIMEOUT", qualifies=q))
    else:
        g.append(_g("A5", "P(timeout)", NA, note="the firm sets no time limit"))
    return g


def scorecard_a(a: dict, firm, *, plateau: Optional[dict] = None, stress: Optional[dict] = None, flags: Optional[dict] = None) -> dict:
    flags = flags or {}
    q = bool(a["effort"]["qualifies"])
    gates = _a_core_gates(a, firm, q)
    replay = a.get("replay") or {}
    viol = a.get("rule_violation_days", 0) + int(replay.get("violations", 0) or 0)
    gates.append(_g("A6", "Rule compliance in replay", PASS if viol == 0 else FAIL, viol, "0 violations", "" if viol == 0 else "RULE_VIOLATION",
                    "a trade or day that the firm's contract/consistency rules would have voided"))
    gates.append(_cmp("A7", "Active days / sessions", a["active_rate"], ">=", 0.60, "ACTIVITY", need_qual=False))
    ok = a["n_days"] >= 250 and a["n_trades"] >= 250
    gates.append(_g("A8", "Sample size", PASS if ok else INSUF, f"{a['n_days']} days / {a['n_trades']} trades", ">= 250 days and >= 250 trades",
                    "" if ok else "SAMPLE_SMALL", "" if ok else "too little history to qualify; a short sample cannot FAIL a gate, it simply is not evidence"))
    o = a.get("oos")
    if o is None:
        gates.append(_g("A9", "Out-of-sample P_pass retention", INSUF, None, ">= 0.8 x in-sample", "NO_HOLDOUT", "no untouched holdout (>= 20% and >= 120 days)"))
    else:
        hold = _holdout_ok(o["n_days"], a["n_days"] + o["n_days"], 0.20, 120)
        if not hold:
            gates.append(_g("A9", "Out-of-sample P_pass retention", INSUF, o.get("ratio"), ">= 0.8 x in-sample", "HOLDOUT_SMALL", "holdout below 20% / 120 days"))
        else:
            gates.append(_cmp("A9", "Out-of-sample P_pass retention", o.get("ratio"), ">=", 0.8, "OOS_RETENTION", qualifies=q))
    gates.append(_cmp("A10", "Rolling-start pass rate", replay.get("pass_rate"), ">=", 0.30, "ROLLING_START", need_qual=False,
                      note=f"{replay.get('n_resolved', 0)} resolved starts" if replay else ""))
    gates.append(_plateau_gate("A11", plateau))
    if stress is None:
        gates.append(_g("A12", "Gates hold at 1.5x costs", INSUF, None, "A1-A5 at 1.5x", "STRESS_NOT_RUN", "run the cost-stress pass"))
    else:
        sg = _a_core_gates(stress, firm, bool(stress["effort"]["qualifies"]))
        bad = [x for x in sg if x["status"] == FAIL]
        unk = [x for x in sg if x["status"] == INSUF]
        gates.append(_g("A12", "Gates hold at 1.5x costs", FAIL if bad else (INSUF if unk else PASS), stress.get("p_pass"), "A1-A5 at 1.5x",
                        "COST_STRESS" if bad else "", ", ".join(x["id"] for x in bad) if bad else ""))
    disq = _disq_common(flags)
    if any(x["status"] == FAIL for x in gates if x["id"] == "A12"):
        disq.append({"code": "FAILS_UNDER_COST_STRESS", "text": "P_pass drops below its floor under 1.5x costs."})
    if viol:
        disq.append({"code": "RULE_VIOLATION", "text": "A rule violation occurred in replay."})
    verdict = _verdict(gates, disq)
    notes = []
    if a.get("p_pass") is not None and a.get("closed_form"):
        notes.append("Closed-form P_pass %.1f%% is a screening estimate; the rule-engine simulation decides." % (a["closed_form"]["p_pass"] * 100))
    if (a.get("diagnostics", {}).get("trades", {}).get("expectancy_net") or 0) <= 0:
        notes.append("Net expectancy <= 0: any pass is a variance-only pass.")
    rg = (a.get("regimes") or {}).get("rows") or []
    if rg:
        names = {0: "calm", 1: "middle", 2: "volatile"}
        notes.append("P_pass by volatility regime (%s): " % (a["regimes"].get("source") or "n/a") + ", ".join("%s %.0f%%" % (names.get(r["regime"], r["regime"]), r["p_pass"] * 100) for r in rg)
                     + ". Evaluations can start in any regime; this is reported, not gated.")
    strength = (a["roes"] / 6.0) if math.isfinite(a["roes"]) else 1.0
    return {"objective": "A", "name": "Evaluation Pass", "verdict": verdict, "score": t58_score(gates, strength, verdict), "gates": gates, "disqualifiers": disq,
            "primary": {"name": "ROES", "value": a["roes"]}, "rank_key": [a["roes"], -(a.get("median_days_to_pass") or 1e9)], "notes": notes,
            "headline": {"P_pass": a["p_pass"], "P_pass_LB": a.get("p_pass_lower"), "ROES": a["roes"], "C_pass": a["c_pass"], "median_days": a.get("median_days_to_pass"),
                         "P_daily_loss_breach": a.get("p_daily_loss_breach"), "DLX": a.get("dlx")}}


# =====================================================================================================================
# B
# =====================================================================================================================
def _b_core_gates(b: dict, q: bool) -> List[dict]:
    g = []
    lb = b.get("p_fp_lower")
    g.append(_cmp("B1a", "P_FP (point)", b["p_fp"], ">=", 0.50, "P_FP_LOW", qualifies=q))
    if lb is None and b.get("bounds_skipped"):
        g.append(_g("B1b", "P_FP lower 95% bound", FAIL, None, ">= 40%", "P_FP_LB", "the point estimate is already below the bound"))
    else:
        g.append(_cmp("B1b", "P_FP lower 95% bound", lb, ">=", 0.40, "P_FP_LB", qualifies=q))
    g.append(_cmp("B2", "S(90)", b["S90"], ">=", 0.65, "S90_LOW", qualifies=q))
    g.append(_cmp("B3", "Ruin probability (post-payout buffer)", b["ruin_closed_form"], "<=", 0.25, "RUIN", need_qual=False,
                  note="exp(-2 mu D_post / sigma^2), D_post = 5th pct of simulated post-payout buffers"))
    c = b["c_acct"]
    g.append(_cmp("B4", "E[net payouts] / account cost", b["enp_h"] / c if c > 0 else math.inf, ">=", 2.0, "ENP_COST", qualifies=q, note="and NWP > 0"))
    nwp = b.get("nwp_per_payout") or 0.0
    g.append(_g("B4b", "Net withdrawable profit per payout", PASS if nwp > 0 else FAIL, nwp, "> 0", "" if nwp > 0 else "NWP_NONPOSITIVE"))
    g.append(_cmp("B5a", "DLX", b.get("dlx"), "<=", 0.6, "DLX_HIGH", need_qual=False))
    g.append(_cmp("B5b", "P(daily-loss breach in 90 days)", b["p_daily_loss_breach_90"], "<=", 0.15, "DAILY_BREACH_90", qualifies=q))
    return g


def scorecard_b(b: dict, firm, *, folds: Optional[dict] = None, plateau: Optional[dict] = None, stress: Optional[dict] = None, flags: Optional[dict] = None) -> dict:
    flags = flags or {}
    q = bool(b["effort"]["qualifies"])
    gates = _b_core_gates(b, q)
    gates.append(_cmp("B6", "PF_net", b.get("pf_net"), ">=", 1.15, "PF_LOW", need_qual=False))
    gates.append(_cmp("B7", "Daily mean 90% lower bound", b.get("daily_mean_lower90"), ">", 0.0, "EDGE_LB", need_qual=False))
    # Document 7.1 (B, "Minimum expectancy"): the daily-mean bound AND E_net > 0.5 x cost per trade are both hard gates.
    if b.get("trade_level") is False:
        gates.append(_g("B7b", "E_net / cost per trade", INSUF, None, "> 0.5", "NO_TRADE_DATA", "a daily P&L series has no per-trade expectancy or cost; supply the trade list"))
    else:
        e_b, c_b = b.get("expectancy_net"), b.get("cost_per_trade") or 0.0
        gates.append(_cmp("B7b", "E_net / cost per trade", (e_b / c_b) if (c_b > 0 and e_b is not None) else (None if e_b is None else (math.inf if e_b > 0 else -1.0)),
                          ">", 0.5, "EXPECTANCY_VS_COST", need_qual=False))
    sim_ok = bool(b.get("eligibility_simulated")) and not b.get("unsimulated_rules")
    gates.append(_g("B8", "Payout eligibility fully simulated", PASS if sim_ok else FAIL, None, "all payout rules simulated",
                    "" if sim_ok else "UNSIMULATED_RULE", ", ".join(b.get("unsimulated_rules", []))))
    ok = b["n_days"] >= 500 and b["n_trades"] >= 300
    gates.append(_g("B9", "Sample size", PASS if ok else INSUF, f"{b['n_days']} days / {b['n_trades']} trades", ">= 500 days and >= 300 trades",
                    "" if ok else "SAMPLE_SMALL", "" if ok else "a short sample is not evidence"))
    o = b.get("oos")
    if o is None:
        gates.append(_g("B10", "OOS P_FP and S(90) retention", INSUF, None, ">= 0.8 x in-sample", "NO_HOLDOUT", "no untouched holdout (>= 25% and >= 150 days)"))
    elif not _holdout_ok(o["n_days"], b["n_days"] + o["n_days"], 0.25, 150):
        gates.append(_g("B10", "OOS P_FP and S(90) retention", INSUF, None, ">= 0.8 x in-sample", "HOLDOUT_SMALL", "holdout below 25% / 150 days"))
    else:
        w = min(o.get("ratio_p_fp") or 0.0, o.get("ratio_s90") or 0.0)
        gates.append(_cmp("B10", "OOS P_FP and S(90) retention", w, ">=", 0.8, "OOS_RETENTION", qualifies=q))
    if folds is None or folds.get("n_folds", 0) < 4:
        gates.append(_g("B11", "Walk-forward folds meeting the B gates", INSUF, None, ">= 70% of >= 4 folds", "FOLDS_FEW", "needs at least 4 folds with frozen parameters"))
    else:
        gates.append(_cmp("B11", "Walk-forward folds meeting the B gates", folds["share_meeting"], ">=", 0.70, "FOLDS", need_qual=False))
    vh = b.get("vol_halves")
    if not vh or len(vh) < 2:
        gates.append(_g("B12", "Both volatility halves hold P_FP >= 0.8 x base", INSUF, None, ">= 0.8 x base", "VOL_HALVES_MISSING"))
    else:
        w = min(h["p_fp"] for h in vh.values()) / b["p_fp"] if b["p_fp"] > 0 else 0.0
        gates.append(_cmp("B12", "Both volatility halves hold P_FP >= 0.8 x base", w, ">=", 0.8, "VOL_HALF", qualifies=q))
    gates.append(_plateau_gate("B13", plateau))
    if stress is None:
        gates.append(_g("B14", "Gates hold at 1.5x costs", INSUF, None, "B1-B5 at 1.5x", "STRESS_NOT_RUN"))
    else:
        sg = _b_core_gates(stress, bool(stress["effort"]["qualifies"]))
        bad = [x for x in sg if x["status"] == FAIL]
        unk = [x for x in sg if x["status"] == INSUF]
        gates.append(_g("B14", "Gates hold at 1.5x costs", FAIL if bad else (INSUF if unk else PASS), stress.get("p_fp"), "B1-B5 at 1.5x",
                        "COST_STRESS" if bad else "", ", ".join(x["id"] for x in bad)))
    disq = _disq_common(flags)
    if not sim_ok:
        disq.append({"code": "UNSIMULATED_RULE", "text": "Payouts depend on a rule the engine does not simulate."})
    if b["enp_h"] <= 0:
        disq.append({"code": "ENP_NONPOSITIVE", "text": "Expected net payouts are at or below zero after splits and fees."})
    verdict = _verdict(gates, disq)
    notes = []
    if b.get("p_fp_H") is not None and b["p_fp_H"] < b["p_fp"] - 0.05:
        notes.append("%.0f%% reach a first payout inside %d days (%.0f%% eventually): the payout is slower than the horizon rewards." % (b["p_fp_H"] * 100, b["H"], b["p_fp"] * 100))
    strength = (b["enp_h"] / b["c_acct"] / 6.0) if b["c_acct"] > 0 else 1.0
    return {"objective": "B", "name": "Funded Payout", "verdict": verdict, "score": t58_score(gates, strength, verdict), "gates": gates, "disqualifiers": disq,
            "primary": {"name": "ENP_H", "value": b["enp_h"]}, "rank_key": [b["enp_h"], b["S90"]], "notes": notes,
            "headline": {"P_FP": b["p_fp"], "P_FP_LB": b.get("p_fp_lower"), "S90": b["S90"], "ENP_H": b["enp_h"], "account_cost": b["c_acct"], "ruin": b["ruin_closed_form"]}}


# =====================================================================================================================
# C
# =====================================================================================================================
def _c_core_gates(c: dict, q: bool) -> List[dict]:
    g = []
    cost = c.get("cost_per_trade") or 0.0
    e = c.get("expectancy_net_per_trade")
    g.append(_cmp("C1a", "Daily mean 95% lower bound", c.get("daily_mean_lower95"), ">", 0.0, "EDGE_LB", need_qual=False))
    if c.get("n_trades", 0) == 0:
        g.append(_g("C1b", "E_net / cost per trade", INSUF, None, "> 1.0", "NO_TRADE_DATA", "a daily P&L series has no per-trade expectancy or cost; supply the trade list"))
    else:
        g.append(_cmp("C1b", "E_net / cost per trade", (e / cost) if (cost > 0 and e is not None) else (None if e is None else (math.inf if e > 0 else -1.0)), ">", 1.0,
                      "EXPECTANCY_VS_COST", need_qual=False))
    g.append(_cmp("C2a", "PF_net", c.get("pf_net"), ">=", 1.30, "PF_LOW", need_qual=False))
    g.append(_cmp("C2b", "PF at 2x costs", c.get("pf_net_2x"), ">=", 1.05, "PF_2X", need_qual=False))
    g.append(_cmp("C6", "MC 95th pct max drawdown / K", c["mc"]["mdd95_frac"], "<=", 0.20, "MDD95", qualifies=q))
    g.append(_cmp("C7", "OOS Calmar", c["oos"]["calmar"], ">=", 1.0, "OOS_CALMAR", need_qual=False))
    g.append(_cmp("C11", "P(1-year net profit > 0)", c["mc"]["p_profit_1y"], ">=", 0.90, "P_PROFIT_1Y", qualifies=q))
    return g


def scorecard_c(c: dict, *, plateau: Optional[dict] = None, stress: Optional[dict] = None, flags: Optional[dict] = None) -> dict:
    flags = flags or {}
    q = bool(c["effort"]["qualifies"]) and c["mc"]["paths"] >= 5000
    gates = _c_core_gates(c, q)
    n_min = c.get("n_min_days")
    need = max(750, int(math.ceil(n_min)) if n_min else 750)
    ok = c["n_days_total"] >= need and c["n_trades"] >= 500
    gates.append(_g("C3", "Sample size", PASS if ok else INSUF, f"{c['n_days_total']} days / {c['n_trades']} trades",
                    f">= {need} days and >= 500 trades", "" if ok else "SAMPLE_SMALL",
                    "" if ok else "the claimed Sharpe cannot be told apart from luck on this much data (n_min = %s)" % (("%d" % n_min) if n_min else "n/a")))
    ds = c["dsr"]
    if flags.get("trial_log_complete") is None and c["dsr"].get("n_trials", 1) <= 1:
        gates.append(_g("C4", "Deflated Sharpe ratio", INSUF, ds.get("dsr"), ">= 0.95", "DSR_N1", "N = 1 is only valid when exactly one idea was ever tried; log every variant"))
    else:
        gates.append(_cmp("C4", "Deflated Sharpe ratio", ds.get("dsr"), ">=", 0.95, "DSR_LOW", need_qual=False, note=f"N = {ds.get('n_trials')}"))
    pp = c.get("permutation_p")
    gates.append(_cmp("C5", "Permutation p-value", pp, "<=", 0.05, "PERMUTATION", need_qual=False) if pp is not None else
                 _g("C5", "Permutation p-value", INSUF, None, "<= 0.05", "PERMUTATION_NOT_RUN", "run the random-timing test"))
    hold = _holdout_ok(c["n_days_oos"], c["n_days_total"], 0.30, 252)
    r = c["oos"].get("sharpe_ratio_vs_is")
    if not hold:
        gates.append(_g("C9", "OOS Sharpe retention", INSUF, r, ">= 0.5 x in-sample", "HOLDOUT_SMALL", "holdout below 30% / 1 year"))
    else:
        gates.append(_cmp("C9", "OOS Sharpe retention", r, ">=", 0.5, "OOS_SHARPE", need_qual=False))
    c8 = c["q99_daily_loss_over_budget"]
    gates.append(_cmp("C8", "q99 daily loss / drawdown budget", c8, "<=", 0.25, "DAILY_TAIL", need_qual=False))
    wf = c["walk_forward"]
    if wf["n_folds"] < 6:
        gates.append(_g("C10", "Walk-forward (WFE, folds)", INSUF, wf.get("wfe"), ">= 6 folds, WFE >= 0.5", "FOLDS_FEW", "needs >= 6 folds"))
    else:
        bad = []
        if wf["wfe"] is None or wf["wfe"] < 0.5: bad.append("WFE")
        if wf["share_profitable"] < 0.70: bad.append("profitable folds")
        if wf["max_fold_dd_ratio"] > 1.5: bad.append("fold drawdown")
        gates.append(_g("C10", "Walk-forward (WFE, folds)", FAIL if bad else PASS, wf["wfe"], "WFE >= 0.5, >= 70% profitable, no fold DD > 1.5x",
                        "WALK_FORWARD" if bad else "", ", ".join(bad)))
    rg = c["regimes"]
    if not rg.get("available"):
        gates.append(_g("C12", "Net profit in >= 2 of 3 volatility regimes", INSUF, None, ">= 2 of 3", "REGIMES_MISSING"))
    else:
        gates.append(_g("C12", "Net profit in >= 2 of 3 volatility regimes", PASS if rg["n_profitable"] >= 2 else FAIL, rg["n_profitable"], ">= 2 of 3",
                        "" if rg["n_profitable"] >= 2 else "REGIME_CONCENTRATION"))
    gates.append(_plateau_gate("C13", plateau))
    if stress is None:
        gates.append(_g("C14", "Gates hold at 2x costs", INSUF, None, "C1, C2, C6, C7, C11 at 2x", "STRESS_NOT_RUN"))
    else:
        sg = _c_core_gates(stress, bool(stress["effort"]["qualifies"]) and stress["mc"]["paths"] >= 5000)
        sg = [x for x in sg if x["id"] not in ("C2a", "C2b")]
        bad = [x for x in sg if x["status"] == FAIL]
        unk = [x for x in sg if x["status"] == INSUF]
        gates.append(_g("C14", "Gates hold at 2x costs", FAIL if bad else (INSUF if unk else PASS), stress.get("daily_mean_lower95"), "C1, C6, C7, C11 at 2x",
                        "COST_STRESS" if bad else "", ", ".join(x["id"] for x in bad)))
    disq = _disq_common(flags)
    if c.get("n_trades", 0) > 0 and (c.get("cost_per_trade") or 0.0) <= 0 and not flags.get("zero_cost_confirmed"):
        disq.append({"code": "ZERO_COST", "text": "The result assumes zero or unstated costs; C needs a profit that survives modeled slippage and commission."})
    if rg.get("available") and rg["n_usable"] >= 2 and rg["n_profitable"] <= 1:
        disq.append({"code": "ONE_REGIME", "text": "The edge is confined to one regime."})
    verdict = _verdict(gates, disq)
    strength = (c["oos"]["calmar"] / 3.0)
    return {"objective": "C", "name": "Net Profit", "verdict": verdict, "score": t58_score(gates, strength, verdict), "gates": gates, "disqualifiers": disq,
            "primary": {"name": "OOS Calmar", "value": c["oos"]["calmar"]}, "rank_key": [c["oos"]["calmar"], ds.get("dsr") or 0.0], "notes": list(c.get("notes", [])),
            "headline": {"OOS_Calmar": c["oos"]["calmar"], "DSR": ds.get("dsr"), "Sharpe": c["sharpe_is"]["sr_annual"], "MDD95_frac": c["mc"]["mdd95_frac"], "net": c["net_profit"]}}
