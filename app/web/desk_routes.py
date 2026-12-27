"""Lifecycle endpoints (heartbeat, quit), the Agent Desk page and the Research ledger / closed-families page.

One Blueprint so server.py needs a single import + register line. Everything is local; nothing here starts a heavy job.
"""
from __future__ import annotations

from flask import Blueprint, jsonify, redirect, render_template, request

desk_bp = Blueprint("desk_extra", __name__)


# ---------------------------------------------------------------------------------------------------------------- lifecycle
@desk_bp.route("/api/heartbeat")
def heartbeat():
    """The open page pings this every 30 s. While pings arrive the app stays up; with no page open and no job running a packaged
    build exits by itself after ``T58_IDLE_EXIT_MIN`` minutes (default 20) instead of lingering in the background."""
    from app import lifecycle
    lifecycle.heartbeat()
    return jsonify({"ok": True, "idle_exit_min": lifecycle._idle_limit_s() / 60.0})


def _is_loopback() -> bool:
    return (request.remote_addr or "") in ("127.0.0.1", "::1", "::ffff:127.0.0.1")


@desk_bp.route("/api/quit", methods=["POST"])
def quit_app():
    """Close the app completely: stops the server, worker pools and every child process. Loopback only (a phone on the LAN cannot do this)."""
    if not _is_loopback():
        return jsonify({"ok": False, "error": "Quit is only available from this computer."}), 403
    import threading
    from app import lifecycle
    threading.Timer(0.4, lambda: lifecycle.shutdown("quit requested from the app")).start()
    return jsonify({"ok": True, "message": "T58 is closing. You can close this tab."})


# ------------------------------------------------------------------------------------------------------------------ desk
def _desk():
    from app.ai.agent_desk import Desk, default_roster
    return Desk(default_roster())


@desk_bp.route("/desk")
def desk_page():
    """The Agent Desk is a page of Strategy Library > Research now; the old address keeps working."""
    return redirect("/library/research?view=desk", code=302)


@desk_bp.route("/api/desk/board")
def desk_board():
    d = _desk()
    return jsonify({"ok": True, "board": d.board(), "n_artifacts": len(d.artifacts)})


@desk_bp.route("/api/desk/scout", methods=["POST"])
def desk_scout():
    """Ask the scout for leads: open, well-evidenced, under-tested families. Cheap (reads ledgers); starts no backtest."""
    from app.ai.agent_desk import Context
    from app.ai.agent_desk.agents import act_scout
    body = request.get_json(silent=True) or {}
    ctx = Context(candidate="", instrument=str(body.get("instrument", "")), timeframe=str(body.get("timeframe", "")))
    d = _desk()
    leads = act_scout(d, d.by_role["scout"].id, ctx, limit=int(body.get("limit", 5)))
    return jsonify({"ok": True, "leads": [{"id": a.id, "candidate": a.candidate, **a.body} for a in leads]})


# ------------------------------------------------------------------------------------------------------------------ research
@desk_bp.route("/research-ledger")
def research_ledger_page():
    """The Research Ledger is a page of Strategy Library > Research now; the old address keeps working."""
    return redirect("/library/research?view=ledger", code=302)


@desk_bp.route("/library/research")
def library_research_page():
    """Strategy Library > Research: the Agent Desk and the Research Ledger as two pages of one tab (?view=desk|ledger)."""
    from app.ai.agent_desk import ROLES, ROLE_ORDER
    from app.research_ledger import close_report, coverage_summary, grade_table, validate_coverage
    from app.research_ledger._store import read_rows
    view = "ledger" if request.args.get("view") == "ledger" else "desk"
    d = _desk()
    roles = [{"id": r, "title": ROLES[r].title, "purpose": ROLES[r].purpose, "makes": ROLES[r].makes, "reads": list(ROLES[r].reads),
              "agent": d.by_role[r].id} for r in ROLE_ORDER]
    try:
        report = close_report()
    except Exception:  # noqa: BLE001 -- the page is a report; a missing graveyard must not 500 it
        report = {"closed": [], "watch": [], "open": [], "counts": {}, "rows": [], "enabled": True}
    try:
        cov = coverage_summary()
    except Exception:  # noqa: BLE001
        cov = {"families": [], "never_tested": [], "thin_high_evidence": [], "instruments": [], "timeframes": [], "n_cells_observed": 0}
    try:
        check = validate_coverage()
    except Exception:  # noqa: BLE001
        check = None
    try:
        sources, queries = read_rows("sources")[-50:][::-1], read_rows("queries")[-50:][::-1]
    except Exception:  # noqa: BLE001
        sources, queries = [], []
    grades = grade_table()
    gmeta = {g["family"]: g for g in grades}
    cov_pct = {c.get("family"): c.get("pct") for c in (cov.get("families") or []) if isinstance(c, dict)}
    families = []
    for r in report.get("rows", []):
        g = gmeta.get(r["family"], {})
        families.append({"number": r["number"], "family": r["family"], "grade": r["grade"], "state": r["state"], "deaths": r["deaths"],
                         "required": r["required"], "near_misses": r["near_misses"], "reason": r.get("reason") or "",
                         "basis": g.get("basis", ""), "refs": g.get("refs", []), "group": g.get("group", ""),
                         "hypothesis": g.get("hypothesis", "") or "", "coverage": cov_pct.get(r["family"])})
    return render_template("research_hub.html", view=view, roles=roles, board=d.board(), n_artifacts=len(d.artifacts),
                           grades=grades, coverage=cov, closure=report, check=check, sources=sources, queries=queries, families=families)


@desk_bp.route("/api/research-ledger/reopen", methods=["POST"])
def research_reopen():
    from app.research_ledger import reopen_family
    b = request.get_json(silent=True) or {}
    try:
        res = reopen_family(str(b.get("family", "")), reason=str(b.get("reason", "")), what_changed=str(b.get("what_changed", "")))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "result": res if isinstance(res, dict) else str(res)})


@desk_bp.route("/api/research-ledger/close", methods=["POST"])
def research_close():
    """Close a family by hand (a written reason of 10+ characters is required)."""
    from app.research_ledger.closure import close_family
    b = request.get_json(silent=True) or {}
    try:
        res = close_family(str(b.get("family", "")), reason=str(b.get("reason", "")))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "result": res if isinstance(res, dict) else str(res)})


# ------------------------------------------------------------------------------------------------------------- AI trading desk
def _local_only():
    """Changing models, runs and bot reviewers is for the computer running T58; other devices can only look."""
    return None if _is_loopback() else (jsonify({"ok": False, "error": "Do this on the computer running T58."}), 403)


@desk_bp.route("/ai-desk")
def ai_desk_page():
    from app.ai.trading_desk import desk, exam
    from app.bots import store
    runs = desk.last_runs(1)
    bots = [{"id": b["config"]["id"], "name": b["config"]["name"], "venue": b["config"].get("account", {}).get("venue", "demo"),
             "reviewer": b["config"].get("ai_reviewer", "")} for b in store.list_bots()]
    return render_template("ai_desk.html", s=desk.settings(), run=runs[0] if runs else None, passed=desk.passed(),
                           markets=list(exam.MARKETS), timeframes=list(exam.TIMEFRAMES), trials=exam.read_trials()[::-1][:40],
                           bots=bots, kill=(exam.home() / "KILL").exists(), sealed_from=exam.SEALED_FROM)


@desk_bp.route("/api/ai-desk/status")
def ai_desk_status():
    from app.ai.trading_desk import desk
    return jsonify({"ok": True, **desk.STATE})


@desk_bp.route("/api/ai-desk/<action>", methods=["POST"])
def ai_desk_action(action):
    denied = _local_only()
    if denied:
        return denied
    from app.ai.trading_desk import desk, exam, models, reviewer
    body = request.get_json(silent=True) or {}
    try:
        if action == "settings":
            return jsonify({"ok": True, "settings": desk.save_settings(body)})
        if action == "run":
            return jsonify({"ok": desk.start_run(), "error": "The desk is already running."})
        if action == "test-model":
            return jsonify(models.test(str(body.get("choice", "auto")), str(body.get("base_url", ""))))
        if action == "kill":
            f = exam.home() / "KILL"
            if body.get("on"):
                f.write_text("kill switch\n", encoding="utf-8")
            else:
                f.unlink(missing_ok=True)
            return jsonify({"ok": True, "on": f.exists()})
        if action == "replay":
            record = next((r for r in desk.passed() + [x for run in desk.last_runs(20) for x in run["results"]]
                           if r["hash"] == body.get("hash")), None)
            if record is None:
                return jsonify({"ok": False, "error": "That rule is not on record."}), 404
            return jsonify({"ok": True, **reviewer.replay(record, desk.settings(), limit=max(5, min(100, int(body.get("limit", 40)))))})
        if action == "bot-reviewer":
            from app.bots import store
            choice = str(body.get("choice", "")).strip()[:120]
            rec = store.update_bot(str(body.get("bot_id", "")), lambda r: r["config"].__setitem__("ai_reviewer", choice))
            return jsonify({"ok": rec is not None, "error": "" if rec else "Bot not found."})
    except (ValueError, TypeError, OSError, RuntimeError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": False, "error": "Unknown action."}), 404


desk_bp.record_once(lambda _state: __import__("app.ai.trading_desk.desk", fromlist=["start_scheduler"]).start_scheduler())
