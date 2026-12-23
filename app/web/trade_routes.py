"""Start Trading (/trade) and Live (/live): one page each for "get a bot running" and "watch it run".

These pages add no trading logic. Setting up and starting go through the same JSON endpoints as the Trading Bots and Signal desk
pages (so every safety check stays where it is); this module only gathers what the two pages need to draw.
"""
from __future__ import annotations

import json
import time

from flask import Blueprint, jsonify, render_template, request, session

from app.bots import builder, price_push, runner, signal_desk, store
from app.bots.models import OBJECTIVE_NAMES
from app.web import bots_routes, signal_alerts, signal_desk_routes

trade_bp = Blueprint("trade", __name__)

BLURBS = {"A": "Aims to pass a prop-firm evaluation in as few days as possible.",
          "B": "Smaller risk. Aims for steady days and payouts on a funded account.",
          "NET": "For your own money: no prop-firm rules, aims for the most net profit."}
SHORT = {"A": "Pass the evaluation", "B": "Get paid out", "NET": "Grow my own account"}


def _public_address() -> str:
    from app.webhook_relay import config as relay_config

    public = relay_config.get_public_url()
    return public if public and not relay_config.check_public_url(public)[1] else ""


def _ago(seconds) -> str:
    s = int(seconds or 0)
    return f"{s} seconds" if s < 90 else f"{round(s / 60)} minutes" if s < 5400 else f"{round(s / 3600)} hours"


def _test_passed(host: str) -> bool:
    got = price_push.last_delivery(ok=True, kind="test")
    return bool(got and host and got["host"] == host)


def feed_guide(symbols: list, *, now: float | None = None) -> dict:
    """Where the price feed stands and the ONE thing to do next. ``level``: "todo", "bad", "wait" or "ok"."""
    from urllib.parse import urlsplit

    now = time.time() if now is None else now
    public = _public_address()
    host = (urlsplit(public).hostname or "").lower() if public else ""
    rows = [{**price_push.symbol_health(s, now=now), "chart": price_push.CHART.get(s, s)} for s in symbols]
    refused = price_push.last_delivery(ok=False)
    accepted = price_push.last_delivery(ok=True)
    if refused and (now - refused["at"] > 900 or (accepted and accepted["at"] >= refused["at"])):
        refused = None
    market = price_push.market_open()
    out = {"symbols": rows, "tested": _test_passed(host), "refused": refused["note"] if refused else "", "level": "todo"}
    names = lambda picked: ", ".join(r["chart"] for r in picked)      # noqa: E731

    def say(level: str, text: str) -> dict:
        out.update(level=level, next=text)
        return out

    if not public:
        return say("todo", "Part A: press one of the three buttons to connect this computer to the internet.")
    if refused:
        return say("bad", out["refused"])
    delayed = [r for r in rows if r["state"] == "delayed"]
    too_late = [r for r in delayed if r["lag"] > price_push.MAX_DELAY_SECONDS]
    if too_late:
        return say("bad", f"TradingView is sending {names(too_late)} prices {_ago(max(r['lag'] for r in too_late))} late, so no signal can be trusted. "
                          "Your TradingView account has delayed exchange data. In TradingView, add the real-time CME Group market data "
                          "(it includes CME and COMEX), then restart the alerts. If you already pay for it, check this computer's clock.")
    moved = [r for r in rows if r["state"] == "stopped" and r["host"] and r["host"] != host]
    if moved:
        return say("bad", f"Your internet address changed, so TradingView is still sending to the old one. Open each alert ({names(moved)}), "
                          "Notifications tab, and paste the new Webhook URL from Part C.")
    missing = [r for r in rows if r["state"] == "none"]
    stopped = [r for r in rows if r["state"] == "stopped"]
    if not market and (missing or stopped):
        extra = f" You still need an alert for {names(missing)}." if missing else ""
        return say("wait", "The market is closed, so TradingView has no new bars to send. It reopens Sunday 5:00 PM and weekdays "
                           "6:00 PM New York time." + extra)
    if stopped:
        return say("bad", f"No price from {names(stopped)} for {_ago(max(r['ago'] for r in stopped))}. In TradingView open the Alerts list: "
                          "the alert must show Active. Keep this computer awake and the tunnel running.")
    if missing and len(missing) == len(rows):
        if not out["tested"]:
            return say("todo", "Part B: press Test the link.")
        return say("todo", f"Part C: add the alert in TradingView for {names(missing)}. The first price arrives when the current minute closes. "
                           "If nothing shows after 2 minutes, open the alert's log in TradingView and check the Webhook URL box is ticked.")
    if missing:
        return say("todo", f"Almost there. Add the same alert for {names(missing)}.")
    if delayed:
        out["delayed"] = True
        return say("ok", f"TradingView is sending {names(delayed)} prices {_ago(max(r['lag'] for r in delayed))} late. Signals are on and marked DELAYED: "
                         "check the live price on your platform before you enter. For on-time signals, add the real-time CME Group market data "
                         "in TradingView (it includes CME and COMEX), then restart the alerts.")
    return say("ok", "Prices are live.")


def _feed(symbols: list | None = None) -> dict:
    public = _public_address()
    guide = feed_guide(symbols or ["NQ"])
    return {"url": f"{public}/webhook/tradingview/{price_push.token()}/bars" if public else "",
            "message": price_push.PLAIN_MESSAGE, "script": price_push.PINE_SCRIPT,
            "received": sorted(s for s in price_push.ROOTS if price_push.symbol_health(s)["state"] == "live"),
            "market_open": price_push.market_open(), "guide": guide}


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
    picked = request.args.get("bot")
    wanted = next((b["symbols"] for b in bots if b["id"] == picked), None)
    resp = jsonify({"ok": True, "mode": get_mode(), "bots": bots, "rule_sets": signal_desk_routes._rule_sets(), "accounts": accounts,
                    "checks": checks, "enable_phrase": ENABLE_PHRASE, "feed": _feed(wanted), "public_url": _public_address(),
                    "email": signal_alerts.status(), "strategies": _strategies(),
                    "local": request.remote_addr in ("127.0.0.1", "::1")})
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _strategies() -> list:
    """Single strategies that can be connected on their own."""
    try:
        return [{"id": r["id"], "label": r["label"], "instrument": r["instrument"], "timeframe": r["timeframe"], "experimental": r["experimental"]}
                for r in builder.strategy_catalog() if r["supported"]]
    except Exception:  # noqa: BLE001 -- an unreadable library file must not break the page
        return []


@trade_bp.route("/trade/api/strategy-bot", methods=["POST"])
def api_strategy_bot():
    """Connect ONE strategy: reuse the bot that already follows exactly it, or make one."""
    body = request.get_json(silent=True) or {}
    sid = str(body.get("strategy") or "")
    entry = next((r for r in builder.strategy_catalog() if r["id"] == sid), None)
    if entry is None:
        return jsonify({"ok": False, "error": "That strategy is not in the library."}), 404
    for rec in store.read_bots():
        cfg = rec["config"]
        if not cfg.get("preset_key") and [lg.get("strategy") for lg in cfg.get("legs", [])] == [sid]:
            return jsonify({"ok": True, "bot_id": cfg["id"], "warnings": []})
    cfg, errors, warnings = builder.build_config({"name": f"{entry['label']} only"[:60], "objective": "A" if body.get("goal") == "A" else "B",
                                                  "strategies": [{"strategy": sid}]})
    if cfg is None:
        return jsonify({"ok": False, "error": errors[0]}), 400
    store.create_bot(cfg)
    return jsonify({"ok": True, "bot_id": cfg.id, "warnings": warnings})


@trade_bp.route("/trade/api/test-link", methods=["POST"])
def api_test_link():
    """Send a harmless test alert to our own public address, along the same road TradingView takes."""
    import requests

    public = _public_address()
    if not public:
        return jsonify({"ok": False, "error": "Connect this computer to the internet first (Part A)."}), 400
    try:
        r = requests.post(f"{public}/webhook/tradingview/{price_push.token()}/bars", data=json.dumps({"t58_test": True}),
                          headers={"Content-Type": "text/plain"}, timeout=12)
        got = r.json()
    except (requests.RequestException, ValueError):
        got, r = None, None
    if not got or not got.get("ok"):
        why = (got or {}).get("error") or "the address did not answer"
        return jsonify({"ok": False, "error": f"The test did not get through: {why}. A new address can take a minute; "
                                              "if it keeps failing, stop the tunnel and start it again."}), 502
    return jsonify({"ok": True, "message": "The link works: a test alert went out over the internet and came back to this app."})


@trade_bp.route("/trade/api/email", methods=["POST"])
def api_email():
    """``action``: "test" (send a sample signal now), "password" (set up your own mailbox), "on" / "off"."""
    body = request.get_json(silent=True) or {}
    action = body.get("action")
    if action in ("on", "off"):
        signal_alerts.set_enabled(action == "on")
        return jsonify({"ok": True})
    if action == "password":
        out = signal_alerts.save_app_password(body.get("password"))
        if not out["ok"]:
            return jsonify(out), 400
    elif action != "test":
        return jsonify({"ok": False, "error": "Unknown action."}), 400
    sample = signal_desk.entry_message({"direction": 1, "qty": 2, "contract": "MNQ", "model_entry": 25000.0, "stop": 24975.0,
                                        "target": 25050.0, "chase_limit": 25006.25, "stop_points": 25.0, "target_points": 50.0, "risk": 100.0})
    sent = signal_alerts.send_email("T58 | TEST (not a real trade): " + sample[0], sample[1] + "\nThis is a test. Do not place it.")
    return jsonify({"ok": sent["ok"], "message": f"Test signal sent to {sent['to']}. Check your inbox and spam folder." if sent["ok"] else "",
                    "error": "" if sent["ok"] else sent["note"]}), (200 if sent["ok"] else 502)


def _positions(rec: dict) -> list:
    rt = rec["runtime"]
    state = rt.get("state") or {}
    rows = [rt.get("position")] + [ln.get("position") for ln in (state.get("lanes") or {}).values()] + list(state.get("swing_pos") or [])
    return [{"symbol": p.get("symbol"), "side": "long" if (p.get("direction") or 0) > 0 else "short", "qty": p.get("qty"),
             "micro": p.get("kind") == "micro", "entry": p.get("entry_price"), "stop": p.get("stop_price"), "target": p.get("tp_price"),
             "since": p.get("entry_time"), "strategy": p.get("leg")} for p in rows if p]


def _mode(account: dict) -> str:
    venue = account.get("venue")
    if venue in ("broker", "traderspost"):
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
