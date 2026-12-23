"""Signal desk: the page (/trading-bots/signal-desk), its JSON API, and the price-bar webhook.

Nothing here can send an order. See app/bots/signal_desk.py for how tickets and fills are booked, app/bots/price_push.py for the price feed.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from collections import deque

from flask import Blueprint, current_app, jsonify, render_template, request

from app.bots import learning, price_push, runner, signal_desk, store
from app.bots.metrics import compute_metrics
from app.bots.models import OBJECTIVE_NAMES, BotConfig, now_iso

signal_desk_bp = Blueprint("signal_desk", __name__)

_HITS: deque = deque()
_BAD: deque = deque()
RATE_PER_MINUTE = 240           # three instruments once a minute, plus re-sends
BAD_PER_MINUTE = 30             # wrong-token guesses


def _limited(window: deque, limit: int) -> bool:
    now = time.monotonic()
    while window and now - window[0] > 60:
        window.popleft()
    if len(window) >= limit:
        return True
    window.append(now)
    return False


def _err(message: str, code: int = 400):
    return jsonify({"ok": False, "error": message}), code


def _number(v):
    if v in (None, ""):
        return None
    try:
        x = float(str(v).replace(",", "").replace("$", ""))
    except ValueError:
        return float("nan")
    return x


# ------------------------------------------------------------------------------------------------------------------- price webhook
@signal_desk_bp.route("/webhook/tradingview/<token>/bars", methods=["POST"])
def bar_webhook(token: str):
    """Every outcome is written to the delivery log, so the Start Trading page can say why prices are not arriving."""
    import hmac
    host = (request.host or "").split(":")[0].lower()
    license_ok = current_app.config.get("t58_license_check", lambda: True)
    if not license_ok():
        price_push.record_delivery(False, host=host, note="T58 is not activated on this computer.")
        return _err("T58 is not activated on this machine.", 403)
    if not hmac.compare_digest(token.encode(), price_push.token().encode()):
        if _limited(_BAD, BAD_PER_MINUTE):
            return _err("Too many attempts.", 429)
        price_push.record_delivery(False, host=host, note="An alert used an old or mistyped webhook URL. Paste the URL shown on this page into the alert again.")
        return _err("Unknown webhook URL.", 404)
    if _limited(_HITS, RATE_PER_MINUTE):
        return _err("Too many alerts per minute.", 429)
    if (request.content_length or 0) > price_push.MAX_BODY:
        price_push.record_delivery(False, host=host, note="The alert message is too long. Use the T58 script or the message shown on this page.")
        return _err("Alert body too large.", 413)
    try:
        body = json.loads(request.get_data(cache=False)[: price_push.MAX_BODY].decode("utf-8"))
        if not isinstance(body, dict):
            raise ValueError("not a JSON object")
    except (ValueError, UnicodeDecodeError):
        price_push.record_delivery(False, host=host, note="An alert arrived but its message is not the T58 format (TradingView sent its own default "
                                                          "text). Use the T58 Price Feed script, or paste the message shown on this page.")
        return _err("The alert message is not JSON. Use the message shown on the Start Trading page.")
    if body.get("t58_test"):
        price_push.record_delivery(True, kind="test", host=host, note="Test from this page arrived.")
        return jsonify({"ok": True, "test": True})
    try:
        got = price_push.add_alert(body)
    except ValueError as exc:
        price_push.record_delivery(False, symbol=price_push.normalize_symbol(body.get("symbol")) or "", host=host, note=f"Alert refused: {exc}.")
        return _err(str(exc))
    price_push.record_delivery(True, symbol=got["symbol"], tf=got["tf"], bar_ts=got["ts"], host=host, note=f"{got['count']} bar(s)")
    return jsonify({"ok": True, **got})


# ------------------------------------------------------------------------------------------------------------------------ the page
@signal_desk_bp.route("/trading-bots/signal-desk")
def signal_desk_page():
    return render_template("signal_desk.html", active_page="signal_desk")


def _rule_sets() -> list:
    from app.prop.presets import PROP_FIRM_PRESETS
    rows = [{"key": p.key, "label": p.label, "size": p.account_size, "firm": p.firm} for p in PROP_FIRM_PRESETS]
    rows.sort(key=lambda r: (r["firm"] != "Alpha Futures", r["firm"], r["size"]))
    return rows


def _bot_view(rec: dict, tickets: list) -> dict:
    cfg, rt = rec["config"], rec["runtime"]
    desk = (cfg.get("account") or {}).get("venue") == "signal"
    state = rt.get("state") or {}
    out = {"id": cfg["id"], "name": cfg.get("name"), "objective": OBJECTIVE_NAMES.get(cfg.get("objective"), cfg.get("objective")),
           "desk": desk, "running": runner.is_running(cfg["id"]), "status": rt.get("status"),
           "message": rt.get("halted_reason") or rt.get("next_decision") or rt.get("message", ""),
           "data_status": rt.get("data_status", ""), "account": cfg.get("account"),
           "held": list(rt.get("held") or []) if runner.is_running(cfg["id"]) else [],
           "legs": [{"label": lg.get("label"), "symbol": lg.get("symbol"), "days": lg.get("lookback_days"), "kind": lg.get("kind")}
                    for lg in cfg.get("legs", [])]}
    if desk:
        start = float(state.get("start_balance") or cfg["account"].get("size") or 50_000)
        trades = signal_desk.overlay_trades(rec.get("trades", []), tickets)
        m = compute_metrics(trades, start)
        out["metrics"] = {k: m.get(k) for k in ("trades", "net_pnl", "win_rate", "profit_factor", "max_drawdown")}
        out["state"] = {k: state.get(k) for k in ("balance", "floor", "cushion", "day_pnl", "phase", "progress")}
        if state:
            out["state"]["cushion"] = float(state.get("balance", 0)) - float(state.get("floor", 0))
            out["state"]["day_pnl"] = float(state.get("balance", 0)) - float(state.get("day_start", state.get("balance", 0)))
        out["events"] = list(reversed(rec.get("events", [])))[:15]
    return out


def _with_live_price(tickets: list) -> list:
    """For a ticket still waiting for your entry: where the price is now and whether entering is still inside the plan."""
    prices: dict = {}
    for t in tickets:
        if t.get("status") != "live" or t.get("practice") or t.get("your_entry") is not None or t.get("your_pnl") is not None or t.get("skipped"):
            continue
        sym = t.get("symbol")
        if sym not in prices:
            prices[sym] = price_push.last_price(sym)
        got = prices[sym]
        late = bool(t.get("delay_minutes"))
        if got is None or got[1] > price_push.STALE_SECONDS + (price_push.MAX_DELAY_SECONDS if late else 0):
            t["entry_check"] = "unknown"
            continue
        last, d = got[0], int(t["direction"])
        t["last_price"] = round(last, 2)
        if d * (last - float(t["stop"])) <= 0:
            t["entry_check"] = "stopped"            # price already traded back to the stop: the idea is dead
        elif d * (last - float(t["chase_limit"])) > 0:
            t["entry_check"] = "late"
        else:
            t["entry_check"] = "delayed" if late else "ok"     # "ok" would claim the price is current
    return tickets


def _feed_status() -> dict:
    """Feed ages rounded to whole minutes once stale, so an idle desk answers "unchanged"."""
    out = price_push.status()
    for row in out.values():
        age = row.get("age_seconds")
        if age is not None:
            row["age_seconds"] = 0 if age < 90 else int(age // 60 * 60)
    return out


@signal_desk_bp.route("/trading-bots/api/desk")
def api_desk():
    tickets = signal_desk.list_tickets(limit=200)
    bots = [_bot_view(r, tickets) for r in store.read_bots()]
    from app.webhook_relay import config as relay_config
    public = relay_config.get_public_url()
    ready = bool(public) and not relay_config.check_public_url(public)[1]
    resp = jsonify({"ok": True, "bots": bots, "tickets": _with_live_price([t for t in tickets if not t.get("sync")][:60]),
                    "feed": {"status": _feed_status(), "market_open": price_push.market_open(),
                             "url": f"{public}/webhook/tradingview/{price_push.token()}/bars" if ready else "",
                             "message": price_push.PLAIN_MESSAGE},
                    "learning": learning.summary()})
    resp.headers["Cache-Control"] = "no-cache"
    resp.add_etag()
    return resp.make_conditional(request)           # unchanged answers 304 with no body: light on a phone


@signal_desk_bp.route("/trading-bots/api/desk/options")
def api_desk_options():
    accounts = []
    try:
        from app.live_deploy.live_settings import load_accounts
        accounts = [{"id": a.id, "name": a.nickname or a.id, "platform": a.platform} for a in load_accounts() if a.is_usable]
    except Exception:  # noqa: BLE001
        pass
    return jsonify({"ok": True, "rule_sets": _rule_sets(), "data_accounts": accounts})


@signal_desk_bp.route("/trading-bots/api/desk/setup", methods=["POST"])
def api_desk_setup():
    """Point a stopped bot at the signal desk. This starts a new run: the old run's trades belong to a different account."""
    b = request.get_json(silent=True) or {}
    bot_id = str(b.get("bot_id") or "")
    rec = store.get_bot(bot_id)
    if rec is None:
        return _err("Unknown bot.", 404)
    if runner.is_running(bot_id):
        return _err("Stop the bot before changing its setup.", 409)
    from app.prop.presets import get_preset
    try:
        preset = get_preset(str(b.get("preset_key") or ""))
    except Exception:  # noqa: BLE001
        return _err("Pick the account's plan.")
    size = float(preset.account_size)
    bal, floor = _number(b.get("balance")), _number(b.get("floor"))
    for label, v in (("balance", bal), ("loss floor", floor)):
        if v is not None and not (size * 0.5 <= v <= size * 3):
            return _err(f"The {label} does not look right for a ${size:,.0f} account.")
    if bal is not None and floor is not None and floor >= bal:
        return _err("The loss floor must be below the balance.")
    cfg = BotConfig.from_dict(rec["config"])
    a = cfg.account
    a.venue, a.preset_key, a.size = "signal", preset.key, size
    a.account_id = re.sub(r"[^A-Za-z0-9 #_.-]", "", str(b.get("account_label") or "")).strip()[:40] or f"desk-{bot_id}"
    a.balance_at_start, a.floor_at_start = float(bal or 0.0), float(floor or 0.0)
    a.stage = "funded" if b.get("stage") == "funded" else "evaluation"
    a.feed = str(b.get("feed") or "push")[:64]
    cfg.hedge_guard = True                       # opposite NQ / ES positions count as hedging at prop firms
    cfg.copier = []
    store.reset_bot(bot_id)
    store.update_bot(bot_id, lambda r: r.update(config=cfg.to_dict()))
    return jsonify({"ok": True})


@signal_desk_bp.route("/trading-bots/api/desk/start", methods=["POST"])
def api_desk_start():
    bot_id = str((request.get_json(silent=True) or {}).get("bot_id") or "")
    rec = store.get_bot(bot_id)
    if rec is None:
        return _err("Unknown bot.", 404)
    cfg = BotConfig.from_dict(rec["config"])
    if cfg.account.venue != "signal":
        return _err("Set this bot up on the signal desk first.", 409)
    if cfg.account.feed == "delayed":
        missing = []
    elif (cfg.account.feed or "push") == "push":
        feed = price_push.status()
        need = sorted({lg.symbol for lg in cfg.legs if lg.kind != "gate27"})
        prim = cfg.legs[0].symbol
        if not feed.get(prim, {}).get("bars"):
            return jsonify({"ok": False, "can_practice": True,
                            "error": f"No {prim} prices have arrived yet. Set up the TradingView alert (Price feed, below), wait for one bar, then press Start."}), 409
        missing = [s for s in need if not feed.get(s, {}).get("bars")]
        late = price_push.feed_delay(prim)
        if price_push.market_open() and (feed[prim]["age_seconds"] or 0) > price_push.STALE_SECONDS and not late:
            return _err(f"The newest {prim} bar is {feed[prim]['age_seconds']}s old. Check that the TradingView alert is still active.", 409)
    else:
        missing = []
    rt = rec["runtime"]
    if rt.get("status") == "halted" and (rt.get("state") or {}).get("phase") not in ("breached", "passed"):
        def clear(r):                                # halted by an outage or an error, the account itself is fine: carry on with the same run
            r["runtime"].update(status="stopped", halted_reason="")
        store.update_bot(bot_id, clear)
    signal_desk.settle_stopped(bot_id)
    try:
        adapter = runner.desk_feed(cfg)
    except Exception as exc:  # noqa: BLE001
        return _err(f"Could not connect the price source: {exc}", 502)
    res = runner.start_feed(bot_id, adapter, live_ok=False, poll_seconds=5.0)
    if not res.get("ok"):
        return _err(res.get("message", "Could not start."), 409)
    note = f" No prices yet for {', '.join(missing)}: strategies on it wait." if missing else ""
    if cfg.account.feed == "delayed":
        return jsonify({"ok": True, "message": "PRACTICE mode running on delayed prices. Do not trade these signals."})
    if (cfg.account.feed or "push") == "push" and price_push.feed_delay(cfg.legs[0].symbol):
        note += " Your prices are arriving late, so signals are marked DELAYED: check the live price before you enter."
    return jsonify({"ok": True, "message": "Signal desk running." + note})


def _after_record(ticket: dict) -> None:
    """Book a finished result everywhere it belongs: the bot's account, the learning memory and the Trading Journal."""
    if ticket.get("practice"):                      # a practice fill teaches nothing and is not a trade
        if not runner.is_running(ticket["bot_id"]):
            signal_desk.settle_stopped(ticket["bot_id"])
        return
    try:
        learning.record_ticket(ticket)
    except Exception:  # noqa: BLE001
        pass
    bot_id = ticket["bot_id"]
    if not runner.is_running(bot_id):               # a running bot picks it up within seconds by itself
        signal_desk.settle_stopped(bot_id)
    if ticket.get("model_closed") and ticket.get("your_pnl") is not None:
        rec = store.get_bot(bot_id)
        if rec:
            try:
                from app.journal.capture import capture_bot_trades
                capture_bot_trades(rec["config"], [r for r in rec["trades"] if r.get("ticket") == ticket["id"]], mode="signal desk")
            except Exception:  # noqa: BLE001
                pass


@signal_desk_bp.route("/trading-bots/api/desk/ticket/<ticket_id>", methods=["POST"])
def api_desk_ticket(ticket_id):
    b = request.get_json(silent=True) or {}
    price, pnl, qty = _number(b.get("price")), _number(b.get("pnl")), _number(b.get("qty"))
    if any(x is not None and x != x for x in (price, pnl, qty)):
        return _err("That is not a number.")
    if qty is not None and not 1 <= qty <= 500:
        return _err("Quantity looks wrong.")
    res = signal_desk.record(ticket_id, str(b.get("action") or ""), price=price, qty=None if qty is None else int(qty), pnl=pnl)
    if not res.get("ok"):
        return _err(res.get("error", "Could not save."), 409)
    _after_record(res["ticket"])
    return jsonify({"ok": True, "ticket": signal_desk.get_ticket(ticket_id)})


@signal_desk_bp.route("/trading-bots/api/desk/sync", methods=["POST"])
def api_desk_sync():
    """"Match my account": set the bot's balance (and floor) to what the firm's dashboard shows now."""
    b = request.get_json(silent=True) or {}
    bot_id = str(b.get("bot_id") or "")
    rec = store.get_bot(bot_id)
    if rec is None or rec["config"].get("account", {}).get("venue") != "signal":
        return _err("Unknown signal-desk bot.", 404)
    size = float(rec["config"]["account"].get("size") or 50_000)
    bal, floor = _number(b.get("balance")), _number(b.get("floor"))
    if bal is None or not size * 0.5 <= bal <= size * 3 or (floor is not None and not (size * 0.5 <= floor < bal)):
        return _err("Enter the balance (and, if you like, the loss floor) shown on your firm's dashboard.")
    state = rec["runtime"].get("state") or {}
    if not state:
        def fn(r):
            r["config"]["account"]["balance_at_start"] = bal
            if floor is not None:
                r["config"]["account"]["floor_at_start"] = floor
        store.update_bot(bot_id, fn)
        return jsonify({"ok": True})
    t = {"id": uuid.uuid4().hex[:12], "bot_id": bot_id, "bot_name": rec["config"].get("name"), "created": now_iso(), "status": "done",
         "sync": True, "contract": "Account", "symbol": "", "direction": 0, "model_closed": True, "model_pnl": 0.0,
         "your_pnl": round(bal - float(state.get("balance", bal)), 2), "skipped": False, "applied": False, "day": "earlier",
         "set_floor": floor}
    with store._Tx() as cx:
        signal_desk._put(cx, t)
    if not runner.is_running(bot_id):
        signal_desk.settle_stopped(bot_id)
    return jsonify({"ok": True})


@signal_desk_bp.route("/trading-bots/api/desk/history", methods=["POST"])
def api_desk_history():
    """Upload a chart export (1-minute or daily CSV) to warm up the strategies."""
    f = request.files.get("file")
    if f is None:
        return _err("Choose a CSV file.")
    raw = f.read(40_000_000)
    try:
        got = price_push.import_csv_text(request.form.get("symbol", ""), raw.decode("utf-8", errors="replace"))
    except ValueError as exc:
        return _err(str(exc))
    return jsonify({"ok": True, **got})


@signal_desk_bp.route("/trading-bots/api/desk/auto-history", methods=["POST"])
def api_desk_auto_history():
    """Warm up the strategies from the free source: no key, no CSV export. Real TradingView bars already stored are kept."""
    from app.bots import free_feed
    got = free_feed.load_history()
    failed = [f"{s}: {r['error']}" for s, r in got.items() if "error" in r]
    if len(failed) == len(got):
        return _err("Could not load history. " + failed[0], 502)
    added = {s: r for s, r in got.items() if "error" not in r}
    return jsonify({"ok": True, "added": added, "message": "History loaded for " + ", ".join(added) + (". Failed: " + "; ".join(failed) if failed else ".")})


@signal_desk_bp.route("/trading-bots/api/desk/new-url", methods=["POST"])
def api_desk_new_url():
    price_push.new_token()
    return jsonify({"ok": True})
