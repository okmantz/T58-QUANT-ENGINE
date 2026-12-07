"""Free warm-up history / practice mode, the "is it still enterable" check, the act-now banner and the broker-bot alerts."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pandas as pd
import pytest

from app.bots import free_feed, price_push, runner, signal_desk
from app.bots.models import AccountLink, BotConfig
from app.bots.venues import OpenPos


@pytest.fixture(autouse=True)
def _isolated_bars(monkeypatch, tmp_path):
    monkeypatch.setattr(price_push, "get_app_base_dir", lambda: tmp_path)


def _chart(times, price=100.0):
    n = len(times)
    return {"chart": {"result": [{"timestamp": times, "indicators": {"quote": [{
        "open": [price] * n, "high": [price + 1] * n, "low": [price - 1] * n, "close": [price] * n, "volume": [5] * n}]}}]}}


def _fake_get(url, params):
    now = int(time.time()) // 60 * 60
    step = 86400 if params["interval"] == "1d" else 60
    return _chart([now - step * i for i in range(30, 0, -1)])


def test_parse_drops_empty_rows_and_rejects_junk():
    payload = _chart([60, 120])
    payload["chart"]["result"][0]["indicators"]["quote"][0]["close"][1] = None
    assert len(free_feed.parse_chart(payload)) == 1
    with pytest.raises(free_feed.FreeDataError):
        free_feed.parse_chart({"chart": {"result": None}})


def test_free_history_never_overwrites_a_real_bar():
    t = int(time.time()) // 60 * 60 - 600
    price_push.add_history("NQ", 1, pd.DataFrame({"timestamp": [pd.Timestamp(t, unit="s", tz="UTC")], "open": [7.0], "high": [8.0],
                                                  "low": [6.0], "close": [7.0], "volume": [1.0]}))
    got = free_feed.load_history(("NQ",), http_get=_fake_get)
    assert got["NQ"]["daily"] > 0 and got["NQ"]["minute"] == 29
    bars = price_push.PushFeed().fetch_completed_bars("NQ", 1, 100) if not price_push.market_open() else None
    if bars is not None:
        assert 7.0 in set(bars["close"])


def test_one_symbol_failing_is_reported_not_raised():
    def boom(url, params):
        raise free_feed.FreeDataError("HTTP 429")

    assert free_feed.load_history(("NQ", "ES"), http_get=boom) == {"NQ": {"error": "HTTP 429"}, "ES": {"error": "HTTP 429"}}


def test_practice_feed_has_no_order_methods_and_is_the_delayed_choice():
    feed = runner.desk_feed(BotConfig(account=AccountLink(venue="signal", feed="delayed")))
    assert feed.delayed and not any(hasattr(feed, n) for n in ("place_market_order", "close_all", "close_position"))


def _open_ticket(practice=False):
    v = signal_desk.SignalVenue("bot-pass", "Pass", "A1", notify=False, practice=practice)
    pos = OpenPos(leg="ORB NQ", symbol="NQ", direction=1, kind="micro", qty=2, entry_price=20000.0, entry_time=pd.Timestamp.now(tz="UTC").isoformat(),
                  stop_points=20.0, stop_price=19980.0, tp_price=None, risk_dollars=80.0, mult=2.0)
    ok, _price, _ticket, why = v.open(pos)
    assert ok, why
    return v, pos


def test_pending_banner_ignores_practice_tickets():
    _open_ticket(practice=True)
    assert signal_desk.pending_summary()["count"] == 0
    _open_ticket(practice=False)
    s = signal_desk.pending_summary()
    assert s["count"] == 1 and s["line"].startswith("BUY 2 MNQ")


@pytest.mark.parametrize("last,expected", [(20000.0, "ok"), (20500.0, "late"), (19970.0, "stopped")])
def test_a_waiting_ticket_says_whether_to_still_enter(monkeypatch, last, expected):
    from app.web.signal_desk_routes import _with_live_price
    _open_ticket()
    monkeypatch.setattr(price_push, "last_price", lambda _s: (last, 5))
    assert _with_live_price(signal_desk.list_tickets())[0]["entry_check"] == expected


def test_a_stale_price_is_not_called_still_good(monkeypatch):
    from app.web.signal_desk_routes import _with_live_price
    _open_ticket()
    monkeypatch.setattr(price_push, "last_price", lambda _s: (20000.0, 3600))
    assert _with_live_price(signal_desk.list_tickets())[0]["entry_check"] == "unknown"


def test_broker_bot_alerts_once_per_entry_and_exit(monkeypatch):
    sent = []
    from app.web import notifications
    monkeypatch.setattr(notifications, "send_alert", lambda title, text: sent.append(title))
    held = []
    eng = SimpleNamespace(open_positions=lambda: list(held))
    trades = [{"leg": "old", "entry_time": "a", "exit_time": "b", "pnl": 1.0}]
    alerts = runner.TradeAlerts(BotConfig(name="A"), eng, trades)
    alerts.check()
    assert sent == []
    held.append(SimpleNamespace(symbol="NQ", leg="ORB", entry_time="t1", direction=1, qty=1, kind="micro", entry_price=1.0, stop_price=0.5))
    alerts.check()
    alerts.check()
    held.clear()
    trades.append({"leg": "ORB", "entry_time": "t1", "exit_time": "t2", "pnl": 25.0, "side": "long", "exit": 2.0})
    alerts.check()
    alerts.check()
    assert sent == ["A: BOT ENTERED", "A: BOT EXITED"]


def test_alerts_setting_survives_a_round_trip():
    assert BotConfig.from_dict(BotConfig(alerts=True).to_dict()).alerts is True
    assert BotConfig.from_dict({}).alerts is False


def test_practice_mode_runs_a_shipped_bot_end_to_end_without_any_setup(monkeypatch):
    """No broker, no TradingView: the desk bot arms on the free (delayed) source, books nothing real and stops cleanly."""
    from app.bots import store

    def get(url, params):
        daily = params["interval"] == "1d"
        step, n = (86400, 500) if daily else (60, 6000)
        now = int(time.time()) // step * step - 600
        times = [now - step * i for i in range(n, 0, -1)]
        return _chart(times, price=20000.0)

    monkeypatch.setattr(free_feed, "_http_get", get)
    monkeypatch.setattr(free_feed, "_cache", {})
    rec = store.get_bot("bot-pass")
    cfg = BotConfig.from_dict(rec["config"])
    cfg.account = AccountLink(venue="signal", preset_key="alpha_zero_50k", size=50_000, account_id="practice", feed="delayed")
    store.reset_bot("bot-pass")
    store.update_bot("bot-pass", lambda r: r.update(config=cfg.to_dict()))
    res = runner.start_feed("bot-pass", runner.desk_feed(cfg), live_ok=False, poll_seconds=1.0)
    assert res["ok"], res
    try:
        deadline = time.time() + 60
        while time.time() < deadline:
            rt = store.get_bot("bot-pass")["runtime"]
            if rt.get("last_poll") or rt.get("status") == "halted":
                break
            time.sleep(0.5)
        rt = store.get_bot("bot-pass")["runtime"]
        assert rt["status"] == "running" and rt["data_status"] == "ok", (rt["status"], rt.get("message"))
    finally:
        runner.stop_bot("bot-pass")
        store.reset_bot("bot-pass")
