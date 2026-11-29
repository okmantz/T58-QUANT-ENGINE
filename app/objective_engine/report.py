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
            f"<table class='ob-t'><thead><tr><th>Gate</th><th>Measured</th><th>Required</th><th></th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
            f"{('<ul class=ob-dq>' + dq + '</ul>') if dq else ''}{('<ul class=ob-notes>' + notes + '</ul>') if notes else ''}</section>")


def suite_html(suite: dict) -> str:
    cards = "".join(card_html(suite[o]["scorecard"]) for o in ("A", "B", "C") if o in suite)
    disc = "".join(f"<li>{html.escape(d)}</li>" for d in suite["meta"].get("disclosures", []))
    css = ("<style>.ob-wrap{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(320px,1fr))}.ob-card{border:1px solid #e3e8ee;border-radius:14px;padding:16px;background:#fff}"
           ".ob-card header{display:flex;justify-content:space-between;align-items:center}.ob-k{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#7b8794}"
           ".ob-card h3{margin:2px 0 0;font-size:18px}.ob-score{border:2px solid;border-radius:50%;width:56px;height:56px;display:flex;flex-direction:column;align-items:center;justify-content:center}"
           ".ob-score small{font-size:9px}.ob-verdict{font-weight:700;margin:8px 0}.ob-hl{color:#52606d;font-size:13px}.ob-t{width:100%;border-collapse:collapse;font-size:13px}"
           ".ob-t td,.ob-t th{padding:5px 6px;border-top:1px solid #eef1f5;text-align:left}.ob-dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}"
           ".ob-dq{color:#d64550;font-size:13px}.ob-notes{color:#52606d;font-size:12.5px}.ob-disc{background:#fff8e6;border:1px solid #f3dca0;border-radius:10px;padding:10px 14px;font-size:13px;margin-bottom:12px}</style>")
    return css + (f"<ul class='ob-disc'>{disc}</ul>" if disc else "") + f"<div class='ob-wrap'>{cards}</div>"
