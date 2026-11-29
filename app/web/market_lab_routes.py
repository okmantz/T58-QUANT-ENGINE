"""Market Behavior Discovery Lab: page + JSON API (runs in a background job; the page polls).

GET  /market-lab                       the page
POST /api/market-lab/run               {dataset, peer_dataset?, departments[], cost_points} -> {job_id}
GET  /api/market-lab/job/<id>          {done, log, result|error}
GET  /api/market-lab/knowledge         the permanent knowledge base summary
POST /api/market-lab/spec              {finding} -> a strategy specification (leads only)
"""
from __future__ import annotations

import threading

from flask import Blueprint, jsonify, render_template, request

from app.objective_engine.jsonsafe import to_jsonable

market_lab_bp = Blueprint("market_lab", __name__)


def _load(name: str):
    from app.data.importer import import_csv
    from app.data.storage import resolve_stored_dataset
    path = resolve_stored_dataset(name)
    if path is None:
        raise ValueError(f"unknown dataset {name!r}")
    res = import_csv(str(path), historical_complete=True)
    if not res.is_valid:
        raise ValueError(f"could not read {name!r}")
    return res.dataframe


def _worker(job_id: str, dataset: str, peer: str | None, depts, cost_points: float):
    from app.market_lab.lab import run_discovery
    from app.web.job_manager import JOB_MANAGER
    try:
        JOB_MANAGER.log(job_id, f"Loading {dataset}...")
        df = _load(dataset)
        peer_df = _load(peer) if peer else None
        inst = dataset.split("/")[0].split(".")[0]
        res = run_discovery(df, inst, departments=depts, cost_points=cost_points, peer_df=peer_df, progress=lambda m: JOB_MANAGER.log(job_id, m))
        JOB_MANAGER.finish(job_id, result=to_jsonable(res))
    except Exception as exc:  # noqa: BLE001
        JOB_MANAGER.fail(job_id, str(exc))


@market_lab_bp.route("/market-lab")
def page():
    from app.data.storage import list_stored_datasets
    from app.market_lab.departments import DEPARTMENTS, LABELS, MECHANISM, NEEDS
    return render_template("market_lab.html", active_page="market_lab", datasets=[d.name for d in list_stored_datasets()],
                           depts=[{"key": d, "label": LABELS[d], "mechanism": MECHANISM[d], "needs": NEEDS.get(d)} for d in DEPARTMENTS])


@market_lab_bp.route("/api/market-lab/run", methods=["POST"])
def run():
    from app.market_lab.departments import DEPARTMENTS
    from app.web.job_manager import JOB_MANAGER
    b = request.get_json(silent=True) or request.form
    dataset = (b.get("dataset") or "").strip()
    if not dataset:
        return jsonify({"ok": False, "error": "Choose a dataset."}), 400
    depts = b.get("departments") or list(DEPARTMENTS)
    if isinstance(depts, str):
        depts = [depts]
    depts = [d for d in depts if d in DEPARTMENTS]
    if not depts:
        return jsonify({"ok": False, "error": "Choose at least one department."}), 400
    try:
        cost = max(0.0, float(b.get("cost_points") or 0.0))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Cost must be a number (points per round trip)."}), 400
    job_id = JOB_MANAGER.create(tool="Market Behavior Discovery", page_template="/market-lab?job={job_id}")
    threading.Thread(target=_worker, args=(job_id, dataset, (b.get("peer_dataset") or None), depts, cost), daemon=True).start()
    return jsonify({"ok": True, "job_id": job_id})


@market_lab_bp.route("/api/market-lab/job/<job_id>")
def job(job_id):
    from app.web.job_manager import JOB_MANAGER
    j = JOB_MANAGER.get(job_id)
    if j is None:
        return jsonify({"ok": False, "error": "unknown job"}), 404
    return jsonify({"ok": True, "done": bool(j.get("done")), "log": j.get("log", [])[-12:], "error": j.get("error"), "result": j.get("result")})


@market_lab_bp.route("/api/market-lab/knowledge")
def knowledge():
    from app.market_lab import knowledge_base as KB
    s = KB.summary()
    slim = lambda rs: [{"instrument": r["instrument"], "behavior": r["behavior"], "dept": r["dept"], **{k: r["latest"].get(k) for k in ("verdict", "q_value", "best_horizon_min", "event_days")}} for r in rs]
    return jsonify(to_jsonable({"n_records": s["n_records"], "n_runs": s["n_runs"], "leads": slim(s["leads"]), "promising": slim(s["promising"]), "rejected": len(s["rejected"]),
                                "unexplored": s["unexplored"][:40]}))


@market_lab_bp.route("/api/market-lab/spec", methods=["POST"])
def spec():
    from app.market_lab.hypothesis import to_strategy_spec
    b = request.get_json(silent=True) or {}
    f, inst = b.get("finding"), b.get("instrument", "")
    if not isinstance(f, dict) or "verdict" not in f:
        return jsonify({"ok": False, "error": "send the finding object"}), 400
    sp = to_strategy_spec(f, inst)
    if sp is None:
        return jsonify({"ok": False, "error": "Only a LEAD or PROMISING drift finding becomes a strategy specification."}), 400
    return jsonify({"ok": True, "spec": sp})
