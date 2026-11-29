"""One-page objective report: a dict for the API and a self-contained HTML fragment (no external assets) for the app and the exported reports."""
from __future__ import annotations

import html
from typing import Optional

LETTER = {"A": "A", "B": "B", "C": "C", "NET": "C"}
NAME = {"A": "Evaluation Pass", "B": "Funded Payout", "C": "Net Profit"}
CODE_TEXT = {
    "EFFORT_BELOW_STANDARD": "Meets the gate, but the simulation ran below the document's Monte Carlo standard (10,000 paths, 200x2,000 bootstrap).",
    "NO_HOLDOUT": "No untouched holdout was supplied.", "HOLDOUT_SMALL": "The holdout is smaller than the minimum.", "SAMPLE_SMALL": "Not enough history to qualify.",
    "PLATEAU_NOT_RUN": "The +/-20% parameter plateau test has not been run.", "STRESS_NOT_RUN": "The cost-stress pass has not been run.",
    "PERMUTATION_NOT_RUN": "The random-timing permutation test has not been run.", "NO_TRADE_DATA": "Needs the trade list, not just daily P&L.",
    "DSR_N1": "N = 1 trial is only valid if exactly one idea was ever tried.", "FOLDS_FEW": "Not enough walk-forward folds.", "REGIMES_MISSING": "No volatility-regime labels.",
}
_COL = {"PASS": "#1f9d6b", "FAIL": "#d64550", "INSUFFICIENT": "#c28a1a", "NA": "#7b8794", "INSUFFICIENT EVIDENCE": "#c28a1a"}


def _fmt(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (int, float)):
        if abs(v) >= 1000:
            return f"{v:,.0f}"
        return f"{v:.3f}".rstrip("0").rstrip(".") if abs(v) < 10 else f"{v:.1f}"
    return str(v)


def objective_dict(card: dict) -> dict:
    fails = [g for g in card["gates"] if g["status"] == "FAIL"]
    insuf = [g for g in card["gates"] if g["status"] == "INSUFFICIENT"]
    return {"objective": card["objective"], "name": card["name"], "verdict": card["verdict"], "score": card["score"], "primary": card["primary"],
            "headline": card["headline"], "failing": [{"id": g["id"], "label": g["label"], "value": g["value"], "threshold": g["threshold"], "code": g["code"]} for g in fails],
            "missing_evidence": [{"id": g["id"], "label": g["label"], "code": g["code"], "why": CODE_TEXT.get(g["code"].replace("_MISSING", ""), g["note"])} for g in insuf],
            "disqualifiers": card["disqualifiers"], "notes": card["notes"]}


def suite_dict(suite: dict) -> dict:
    return {"meta": {k: suite["meta"].get(k) for k in ("effort", "seed", "firm_profile_id", "path_quality", "n_days", "n_trades", "disclosures", "holdout_source")},
            "objectives": {o: objective_dict(suite[o]["scorecard"]) for o in ("A", "B", "C") if o in suite}, "best_fit": suite.get("best_fit")}


def card_html(card: dict) -> str:
    c = _COL.get(card["verdict"], "#7b8794")
    rows = []
    for g in card["gates"]:
        col = _COL.get(g["status"], "#7b8794")
        why = CODE_TEXT.get(g["code"].replace("_MISSING", ""), g["note"] or "")
        rows.append(f"<tr><td><span class='ob-dot' style='background:{col}'></span>{html.escape(g['label'])}</td><td>{html.escape(_fmt(g['value']))}</td>"
                    f"<td>{html.escape(str(g['threshold'] if g['threshold'] is not None else ''))}</td><td title='{html.escape(why)}'>{g['status'].title()}</td></tr>")
    dq = "".join(f"<li><b>{html.escape(d['code'])}</b> {html.escape(d['text'])}</li>" for d in card["disqualifiers"])
    notes = "".join(f"<li>{html.escape(n)}</li>" for n in card["notes"])
    hl = " &middot; ".join(f"{html.escape(k)} {html.escape(_fmt(v))}" for k, v in card["headline"].items() if v is not None)
    return (f"<section class='ob-card'><header><div><div class='ob-k'>Objective {card['objective']}</div><h3>{html.escape(card['name'])}</h3></div>"
            f"<div class='ob-score' style='border-color:{c};color:{c}'><b>{card['score']}</b><small>T58</small></div></header>"
            f"<div class='ob-verdict' style='color:{c}'>{html.escape(card['verdict'])}</div><p class='ob-hl'>{hl}</p>"
            f"<div class='ob-tw'><table class='ob-t'><thead><tr><th>Gate</th><th>Measured</th><th>Required</th><th></th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
            f"{('<ul class=ob-dq>' + dq + '</ul>') if dq else ''}{('<ul class=ob-notes>' + notes + '</ul>') if notes else ''}</section>")


_STRIP_KEYS = {
    "A": (("P_pass_LB", "P_pass lower bound", "pct"), ("ROES", "ROES", "num"), ("P_daily_loss_breach", "P(daily-loss breach)", "pct"), ("median_days", "Median days to pass", "num"), ("DLX", "DLX", "num")),
    "B": (("P_FP_LB", "P_FP lower bound", "pct"), ("S90", "S(90)", "pct"), ("ruin", "Ruin (post-payout)", "pct"), ("ENP_H", "ENP_H $", "usd"), ("account_cost", "Account cost $", "usd")),
    "C": (("OOS_Calmar", "OOS Calmar", "num"), ("DSR", "Deflated Sharpe", "num"), ("MDD95_frac", "MC 95th pct drawdown", "pct"), ("Sharpe", "Sharpe", "num"), ("net", "Net profit $", "usd")),
}


def _fmt_kind(v, kind: str) -> str:
    if v is None or (isinstance(v, float) and v != v):
        return "-"
    if kind == "pct":
        return f"{v * 100:.1f}%"
    if kind == "usd":
        return f"${v:,.0f}"
    return _fmt(v)


def _reason_codes(card: dict, limit: int = 3) -> list:
    """The gates that decided the verdict: failing first, then missing evidence (document 11 step 8: 'reason codes naming the gate that decided it')."""
    fails = [g for g in card["gates"] if g["status"] == "FAIL"]
    insuf = [g for g in card["gates"] if g["status"] == "INSUFFICIENT"]
    out = [(g["id"], g["code"] or g["label"]) for g in fails] + [(g["id"], g["code"] or g["label"]) for g in insuf]
    out += [("DQ", d["code"]) for d in card.get("disqualifiers", [])]
    return out[:limit]


def verdict_strip_html(suite: dict) -> str:
    """One glance: three verdicts side by side, each with the few numbers that decided it and the reason codes (document section 11, step 8)."""
    tiles = []
    for o in ("A", "B", "C"):
        if o not in suite:
            continue
        card = suite[o]["scorecard"]
        col = _COL.get(card["verdict"], "#7b8794")
        nums = "".join(f"<div><span>{html.escape(lbl)}</span><b>{html.escape(_fmt_kind(card['headline'].get(k), kind))}</b></div>" for k, lbl, kind in _STRIP_KEYS[o])
        codes = "".join(f"<em>{html.escape(str(gid))}: {html.escape(str(c))}</em>" for gid, c in _reason_codes(card))
        tiles.append(f"<div class='ob-tile' style='--vc:{col}'><div class='ob-tile-h'><span class='ob-k'>Objective {o} &middot; {html.escape(card['name'])}</span>"
                     f"<b class='ob-vd'>{html.escape(card['verdict'])}</b></div><div class='ob-sc'>{card['score']}<small>/100 T58</small></div>"
                     f"<div class='ob-nums'>{nums}</div><div class='ob-codes'>{codes or '<em>All hard gates passed</em>'}</div></div>")
    return f"<div class='ob-strip'>{''.join(tiles)}</div>"


OB_CSS = (
    "<style>"
    ".ob-strip,.ob-wrap{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));margin-bottom:16px}"
    ".ob-tile,.ob-card{border:1px solid var(--border-light,#2a3242);border-radius:16px;padding:16px;background:var(--panel-2,#10141c);color:var(--text,#e7ebf2)}"
    ".ob-tile{border-top:3px solid var(--vc);display:flex;flex-direction:column;gap:10px}.ob-tile-h{display:flex;justify-content:space-between;align-items:baseline;gap:8px;flex-wrap:wrap}"
    ".ob-vd{color:var(--vc);font-size:13px;letter-spacing:.04em}.ob-sc{font-size:38px;font-weight:800;line-height:1;color:var(--vc)}.ob-sc small{font-size:11px;font-weight:600;color:var(--text-muted,#b9c2d2);margin-left:6px}"
    ".ob-nums{display:grid;grid-template-columns:1fr 1fr;gap:8px 14px}.ob-nums div{display:flex;flex-direction:column}.ob-nums span{font-size:11px;color:var(--text-muted,#b9c2d2)}.ob-nums b{font-size:15px}"
    ".ob-codes{display:flex;flex-wrap:wrap;gap:6px}.ob-codes em{font-style:normal;font-size:11px;padding:3px 8px;border-radius:999px;background:rgba(127,140,155,.16);color:var(--text-muted,#b9c2d2)}"
    ".ob-card header{display:flex;justify-content:space-between;align-items:center}.ob-k{font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--text-muted,#b9c2d2)}"
    ".ob-card h3{margin:2px 0 0;font-size:18px}.ob-score{border:2px solid;border-radius:50%;width:56px;height:56px;display:flex;flex-direction:column;align-items:center;justify-content:center}"
    ".ob-score small{font-size:9px}.ob-verdict{font-weight:700;margin:8px 0}.ob-hl{color:var(--text-muted,#b9c2d2);font-size:13px}"
    ".ob-tw{overflow-x:auto}.ob-t{width:100%;border-collapse:collapse;font-size:13px}.ob-t td,.ob-t th{padding:6px;border-top:1px solid var(--border,#1c2230);text-align:left;vertical-align:top}"
    ".ob-t th{color:var(--text-muted,#b9c2d2);font-weight:600}.ob-dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}"
    ".ob-dq{color:var(--coral,#ff6f6f);font-size:13px}.ob-notes{color:var(--text-muted,#b9c2d2);font-size:12.5px}"
    ".ob-disc{background:rgba(240,180,41,.1);border:1px solid rgba(240,180,41,.35);border-radius:12px;padding:10px 14px 10px 30px;font-size:13px;margin-bottom:14px;color:var(--text,#e7ebf2)}"
    ".sz-row.best td{background:rgba(53,224,176,.1);font-weight:700}.sz-row.bad td{color:var(--text-muted,#b9c2d2)}.sz-pick{font-size:28px;font-weight:800;color:var(--teal,#35e0b0)}"
    "</style>"
)


def suite_html(suite: dict) -> str:
    cards = "".join(card_html(suite[o]["scorecard"]) for o in ("A", "B", "C") if o in suite)
    disc = "".join(f"<li>{html.escape(d)}</li>" for d in suite["meta"].get("disclosures", []))
    return OB_CSS + (f"<ul class='ob-disc'>{disc}</ul>" if disc else "") + verdict_strip_html(suite) + f"<div class='ob-wrap'>{cards}</div>"


_SZ_COLS = {
    "A": (("p_pass", "P_pass", "pct"), ("roes", "ROES", "num"), ("p_daily_breach", "P(daily breach)", "pct"), ("dlx", "DLX", "num")),
    "B": (("p_fp", "P_FP", "pct"), ("s90", "S(90)", "pct"), ("ruin", "Ruin", "pct"), ("enp_h", "ENP_H", "usd")),
    "C": (("mdd95_frac", "MC95 drawdown / K", "pct"), ("q99_over_budget", "q99 loss / budget", "pct"), ("net_profit", "Net profit", "usd")),
}


def sizing_html(sw: dict) -> str:
    """The per-objective size sweep (document section 11, step 6): the chosen size for each objective and the grid behind it."""
    blocks = []
    for o in ("A", "B", "C"):
        if o not in sw:
            continue
        r = sw[o]
        pick = f"{r['best_size']:.2f}&times;" if r.get("best_size") else "none"
        cols = _SZ_COLS[o]
        head = "".join(f"<th>{html.escape(lbl)}</th>" for _, lbl, _ in cols)
        body = []
        for row in r["rows"]:
            cls = "best" if r.get("best_size") is not None and abs(row["size"] - r["best_size"]) < 1e-9 else ("" if row["feasible"] else "bad")
            cells = "".join(f"<td>{html.escape(_fmt_kind(row.get(k), kind))}</td>" for k, _, kind in cols)
            why = html.escape("; ".join(row["fails"])) if row["fails"] else "ok"
            body.append(f"<tr class='sz-row {cls}'><td>{row['size']:.2f}&times;</td>{cells}<td>{why}</td></tr>")
        notes = "".join(f"<li>{html.escape(n)}</li>" for n in r.get("notes", []))
        blocks.append(f"<section class='ob-card'><div class='ob-k'>Objective {o} &middot; {html.escape(NAME[o])}</div><div class='sz-pick'>{pick}</div>"
                      f"<p class='ob-hl'>{html.escape(r['rule'])}</p><div class='ob-tw'><table class='ob-t'><thead><tr><th>Size</th>{head}<th>Gates</th></tr></thead>"
                      f"<tbody>{''.join(body)}</tbody></table></div><ul class='ob-notes'>{notes}</ul></section>")
    lesson = sw.get("meta", {}).get("lesson")
    return OB_CSS + (f"<ul class='ob-disc'><li>{html.escape(lesson)}</li></ul>" if lesson else "") + f"<div class='ob-wrap'>{''.join(blocks)}</div>"
