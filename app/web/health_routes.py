"""Data sources page and the strategy scorecard (predictions that came true, edge fading)."""
from __future__ import annotations

from flask import Blueprint, redirect, render_template, request

from app.bots import scorecard, store
from app.data import sources_hub

health_bp = Blueprint("health", __name__)


@health_bp.route("/data-sources")
def data_sources():
    sources_hub.refresh_in_background()                 # anything not tried for 20 hours
    rows = sources_hub.health()
    groups: dict = {}
    for r in rows:
        groups.setdefault(r["group"], []).append(r)
    return render_template("data_sources.html", active_page="data_sources", groups=groups, live=sources_hub.live_feed_health(), vendors=sources_hub.vendor_health(),
                           counts={s: sum(r["state"] == s for r in rows) for s in ("ok", "stale", "failing", "never")},
                           refreshing=sources_hub.is_refreshing())


@health_bp.route("/data-sources/refresh", methods=["POST"])
def data_sources_refresh():
    one = request.form.get("id", "")
    sources_hub.refresh_in_background(stale_after_s=0.0, ids=[one] if one else None)
    return redirect("/data-sources")


@health_bp.route("/scorecard")
def scorecard_page():
    bots = []
    for rec in store.read_bots():
        rows = scorecard.report(rec["config"]["id"], rec.get("trades") or [])
        if rows:
            bots.append({"name": rec["config"].get("name"), "rows": rows})
    return render_template("scorecard.html", active_page="scorecard", bots=bots)
