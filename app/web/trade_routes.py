"""Start Trading (/trade) and Live (/live): one page each for "get a bot running" and "watch it run".

These pages add no trading logic. Setting up and starting go through the same JSON endpoints as the Trading Bots and Signal desk
pages (so every safety check stays where it is); this module only gathers what the two pages need to draw.
"""
from __future__ import annotations

from flask import Blueprint, jsonify, render_template, request, session

from app.bots import price_push, runner, signal_desk, store
from app.bots.models import OBJECTIVE_NAMES
from app.web import bots_routes, signal_desk_routes

trade_bp = Blueprint("trade", __name__)

BLURBS = {"A": "Aims to pass a prop-firm evaluation in as few days as possible.",
          "B": "Smaller risk. Aims for steady days and payouts on a funded account.",
          "NET": "For your own money: no prop-firm rules, aims for the most net profit."}
SHORT = {"A": "Pass the evaluation", "B": "Get paid out", "NET": "Grow my own account"}


def _public_address() -> str:
    from app.webhook_relay import config as relay_config

    public = relay_config.get_public_url()
    return public if public and not relay_config.check_public_url(public)[1] else ""


def _feed() -> dict:
    public = _public_address()
    status = signal_desk_routes._feed_status()
    return {"url": f"{public}/webhook/tradingview/{price_push.token()}/bars" if public else "",
            "message": '{"symbol":"{{ticker}}","interval":"{{interval}}","time":"{{time}}","open":{{open}},"high":{{high}},'
                       '"low":{{low}},"close":{{close}},"volume":{{volume}}}',
            "received": sorted(s for s, row in status.items() if row.get("bars") and (row.get("age_seconds") or 0) <= price_push.STALE_SECONDS),
            "market_open": price_push.market_open()}


@trade_bp.route("/trade")
def trade_page():
    return render_template("trade.html", active_page="trade")


@trade_bp.route("/live")
def live_page():
    from app.web.network_info import lan_url, qr_code_data_uri, tailscale_url

    phone = lan_url().rstrip("/") + "/live"
    away = tailscale_url()                                   # None unless Tailscale is installed and signed in
    return render_template("live.html", active_page="live", phone_url=phone, phone_qr=qr_code_data_uri(phone),
                           away_url=away.rstrip("/") + "/live" if away else "")


@trade_bp.route("/trade/api/setup")
def api_setup():
    """Everything the three steps need, in one call."""
    from app.demo_account import get_mode
    from app.live_deploy.web_deploy_config import ENABLE_PHRASE, setup_checklist
    from app.prop.automation_policy import account_ban_reason

    bots = []
    for rec in store.read_bots():
        cfg = rec["config"]
        objective = cfg.get("objective")
        bots.append({"id": cfg["id"], "name": cfg.get("name"), "preset": bool(cfg.get("preset_key")), "objective": objective,
                     "goal": SHORT.get(objective, OBJECTIVE_NAMES.get(objective, objective)), "blurb": BLURBS.get(objective, ""),
                     "running": runner.is_running(cfg["id"]), "account": cfg.get("account") or {}, "n_trades": len(rec.get("trades", [])),
                     "symbols": runner.bot_symbols(bots_routes.BotConfig.from_dict(cfg))})
    accounts = []
    try:
        from app.live_deploy import connect_flow
        from app.live_deploy.live_settings import load_accounts
        for a in load_accounts():
            accounts.append({"id": a.id, "name": a.nickname or a.id, "platform": connect_flow.normalize_platform(a.platform),
                             "firm": a.firm_name, "live": connect_flow.account_is_live(a), "usable": bool(a.is_usable),
                             "banned": account_ban_reason(a.id) or ""})
    except Exception:  # noqa: BLE001 -- an unreadable credential store means "no saved accounts", not a broken page
        pass
    has_password, unlocked = bots_routes._auth_state()
    checks = setup_checklist(has_password, unlocked)
    for c in checks:
        if c["key"] == "unlock":
            c["href"] = "/lock?next=/trade"
    resp = jsonify({"ok": True, "mode": get_mode(), "bots": bots, "rule_sets": signal_desk_routes._rule_sets(), "accounts": accounts,
                    "checks": checks, "enable_phrase": ENABLE_PHRASE, "feed": _feed(), "public_url": _public_address(),
                    "local": request.remote_addr in ("127.0.0.1", "::1")})
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _positions(rec: dict) -> list:
    rt = rec["runtime"]
    state = rt.get("state") or {}
    rows = [rt.get("position")] + [ln.get("position") for ln in (state.get("lanes") or {}).values()] + list(state.get("swing_pos") or [])
    return [{"symbol": p.get("symbol"), "side": "long" if (p.get("direction") or 0) > 0 else "short", "qty": p.get("qty"),
             "micro": p.get("kind") == "micro", "entry": p.get("entry_price"), "stop": p.get("stop_price"), "target": p.get("tp_price"),
             "since": p.get("entry_time"), "strategy": p.get("leg")} for p in rows if p]


def _mode(account: dict) -> str:
    venue = account.get("venue")
    if venue == "broker":
        return "live"
    if venue == "signal":
        return "practice" if account.get("feed") == "delayed" else "signal"
    return "replay"


@trade_bp.route("/live/api")
def api_live():
    """What the Live page shows, on the computer and the phone alike. Unchanged since the last request answers 304 with no body."""
    bots, recent = [], []
    for rec in store.read_bots():
        cfg, rt = rec["config"], rec["runtime"]
        running = runner.is_running(cfg["id"])
        if not running and not rec.get("trades") and rt.get("status") not in ("halted",):
            continue
        account = cfg.get("account") or {}
        state = rt.get("state") or {}
        start = float(state.get("start_balance") or account.get("size") or 50_000.0)
        trades = bots_routes._ledger(rec)
        m = bots_routes._metrics_for(cfg["id"], trades, start)
        balance = float(state.get("balance", start))
        mode = _mode(account)
        bots.append({"id": cfg["id"], "name": cfg.get("name"), "mode": mode, "running": running, "status": rt.get("status"),
                     "message": rt.get("halted_reason") or rt.get("next_decision") or rt.get("message", ""),
                     "data_status": rt.get("data_status", ""), "held": rt.get("held") or [] if running else [], "balance": round(balance, 2), "phase": state.get("phase"),
                     "day_pnl": round(balance - float(state.get("day_start", balance)), 2),
                     "cushion": round(balance - float(state["floor"]), 2) if state.get("floor") else None,
                     "net_pnl": m.get("net_pnl"), "trades": m.get("trades"), "win_rate": m.get("win_rate"),
                     "max_drawdown": m.get("max_drawdown"), "equity": (m.get("equity") or [])[-60:], "positions": _positions(rec)})
        recent += [{"bot": cfg.get("name"), "mode": mode, "symbol": t.get("symbol"), "side": t.get("side"), "qty": t.get("qty"),
                    "pnl": t.get("pnl"), "time": t.get("exit_time"), "reason": t.get("reason")} for t in trades[-25:]]
    # running first, then real money before practice
    order = {"live": 0, "signal": 1, "practice": 2, "replay": 3}
    bots.sort(key=lambda b: (not b["running"], order.get(b["mode"], 9), str(b["name"])))
    recent.sort(key=lambda t: str(t.get("time") or ""), reverse=True)
    tickets = [t for t in signal_desk.list_tickets(limit=60) if not t.get("sync")
               and (t.get("status") == "closing" or (t.get("status") == "live" and not t.get("skipped") and t.get("your_pnl") is None))]
    return bots_routes._live_json({"ok": True, "bots": bots, "recent": recent[:25],
                                   "tickets": signal_desk_routes._with_live_price(tickets)})
