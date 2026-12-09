"""2026-12-08: TradingView alerts fired while the app waited in silence. Every delivery is now recorded and explained, late prices
cannot open trades, gaps repair themselves, and signals are emailed to the sign-in address."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pandas as pd
import pytest

from app.bots import price_push, runner, signal_desk
from app.web import server as server_module
from app.web import signal_alerts, trade_routes
from app.web.server import app


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    from app.licensing import client as lic
    from app.web import notifications
    from app.webhook_relay import config as relay_config

    for mod in (price_push, signal_alerts, notifications):
        monkeypatch.setattr(mod, "get_app_base_dir", lambda: tmp_path)
    monkeypatch.setattr(relay_config, "_dir", lambda: tmp_path)
    monkeypatch.setattr(trade_routes, "_public_address", lambda: "https://abc.ts.net")
    monkeypatch.setattr(price_push, "market_open", lambda *a, **k: True)
    monkeypatch.setattr(lic, "load_state", lambda: lic.LicenseState())
    monkeypatch.delenv("T58_PUBLIC_URL", raising=False)
    server_module._license_ok_cached = True


@pytest.fixture
def client():
    app.config["TESTING"] = True
    return app.test_client()


def _bar(age_min=0, symbol="MNQ1!", **kw):
    t = (int(time.time()) // 60 - 1 - age_min) * 60
    out = {"symbol": symbol, "interval": "1", "time": t * 1000, "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 3}
    out.update(kw)
    return out


def _post(client, body, token=None, suffix="/bars"):
    return client.post(f"/webhook/tradingview/{token or price_push.token()}{suffix}", content_type="text/plain",
                       data=body if isinstance(body, str) else json.dumps(body), headers={"Host": "abc.ts.net"})


def _guide(symbols=("NQ",)):
    return trade_routes.feed_guide(list(symbols))


# ------------------------------------------------------------------------------------------------------------ what the page says
def test_nothing_yet_asks_for_the_link_test_then_the_alert(client):
    assert "Test the link" in _guide()["next"]
    assert _post(client, {"t58_test": True}).get_json()["ok"]
    assert "add the alert" in _guide()["next"]


def test_a_live_alert_is_reported_live(client):
    assert _post(client, _bar()).status_code == 200
    g = _guide()
    assert g["level"] == "ok" and g["symbols"][0]["state"] == "live"


def test_delayed_exchange_data_is_named_instead_of_waiting_forever(client):
    assert _post(client, _bar(age_min=10)).status_code == 200
    g = _guide()
    assert g["symbols"][0]["state"] == "delayed" and "real-time CME" in g["next"] and "minutes late" in g["next"] and 600 <= g["symbols"][0]["lag"] < 660


def test_the_default_tradingview_message_is_explained(client):
    assert _post(client, "MNQ1! Crossing 25,000.00").status_code == 400
    assert "default" in _guide()["next"] and _guide()["level"] == "bad"


def test_a_wrong_chart_interval_is_explained(client):
    _post(client, _bar(interval="5"))
    assert "1-minute" in _guide()["next"]


def test_a_url_pasted_without_bars_still_works(client):
    assert _post(client, _bar(), suffix="").get_json()["symbol"] == "NQ"


def test_an_old_url_is_reported(client):
    assert _post(client, _bar(), token="not-the-token").status_code == 404
    assert "old or mistyped" in _guide()["next"]


def test_missing_symbols_are_named(client):
    _post(client, _bar())
    assert "MES1!" in _guide(("NQ", "ES"))["next"]


def test_a_changed_tunnel_address_is_noticed(client):
    price_push.record_delivery(True, symbol="NQ", bar_ts=int(time.time()) - 2000, host="old.lhr.life", at=time.time() - 1940)
    assert "address changed" in _guide()["next"]


# ----------------------------------------------------------------------------------------------------------------- the message
def test_one_message_with_many_bars_fills_every_one(client):
    t = (int(time.time()) // 60 - 1) * 1000 * 60
    bars = [[t - 60000 * i, 100, 101, 99, 100.5, 7] for i in range(14, -1, -1)]
    got = _post(client, {"symbol": "MES1!", "interval": "1", "bars": bars}).get_json()
    assert got["count"] == 15 and price_push.status()["ES"]["bars"] == 15


def test_a_late_bar_fills_the_hole_in_the_window():
    ts = pd.date_range("2026-12-07 15:00", periods=5, freq="1min", tz="UTC")
    full = pd.DataFrame({"timestamp": ts, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 1})
    holed = full.drop(index=2).reset_index(drop=True)
    out = runner.merge_pushed_bars(holed, full, cap=100)
    assert list(out["timestamp"]) == list(ts)
    assert runner.merge_pushed_bars(out, full, cap=100) is out


def test_an_old_bar_cannot_open_a_trade():
    eng = SimpleNamespace(no_entries_before=None)
    now = time.time()
    fresh, old = pd.Timestamp(now - 70, unit="s", tz="UTC"), pd.Timestamp(now - 600, unit="s", tz="UTC")
    assert runner.hold_late_entry(eng, fresh, now) is False and eng.no_entries_before is None
    assert runner.hold_late_entry(eng, old, now) is True and eng.no_entries_before == old


# ---------------------------------------------------------------------------------------------------------------- signal email
def _signal():
    return signal_desk.entry_message({"direction": -1, "qty": 2, "contract": "MNQ", "model_entry": 25000.0, "stop": 25025.0, "target": 24950.0,
                                      "chase_limit": 24993.75, "stop_points": 25.0, "target_points": 50.0, "risk": 100.0})


def test_a_signal_reads_at_a_glance():
    subject, body = _signal()
    assert subject.startswith("SELL 2 MNQ @ 25,000.00 | stop 25,025.00 | target 24,950.00")
    assert body.split("\n")[0] == "SELL 2 MNQ"


def test_signals_go_to_the_sign_in_address(monkeypatch):
    from app.licensing import client as lic
    sent = {}
    monkeypatch.setattr(lic, "load_state", lambda: lic.LicenseState(email="me@gmail.com", license_key="T58-X"))
    monkeypatch.setattr(signal_alerts, "_send_smtp", lambda s, to, subject, text: sent.update(to=to, subject=subject) or ", ".join(to))
    assert signal_alerts.save_app_password("abcd efgh ijkl mnop")["ok"]
    out = signal_alerts.send_email(*_signal())
    assert out["ok"] and out["via"] == "smtp" and sent["to"] == ["me@gmail.com"]
    assert signal_alerts.status()["last"]["ok"]


def test_without_a_mailbox_the_relay_is_used_and_failures_are_remembered(monkeypatch):
    monkeypatch.setattr(signal_alerts, "_relay", lambda: {"url": "x", "license_key": "k", "email": "me@x.com", "device_id": "d"})

    def down(r, subject, text):
        raise RuntimeError(signal_alerts._RELAY_OFF)

    monkeypatch.setattr(signal_alerts, "_send_relay", down)
    out = signal_alerts.send_email("BUY", "BUY 1 MNQ")
    assert not out["ok"] and out["via"] == "relay" and "app password" in signal_alerts.status()["last"]["note"]


def test_no_route_says_what_to_do():
    assert signal_alerts.send_email("BUY", "BUY")["note"]


# ------------------------------------------------------------------------------------------------------------------- the page
def test_one_strategy_can_be_connected_by_itself(client, monkeypatch, tmp_path):
    from app.bots import store
    from app.web import server

    monkeypatch.setattr(store, "get_app_base_dir", lambda: tmp_path)
    monkeypatch.setattr(server, "_csrf_check", lambda: None, raising=False)
    app.config["WTF_CSRF_ENABLED"] = False
    page = client.get("/trade").get_data(as_text=True)
    token = page.split('var CSRF = "')[1].split('"')[0]
    setup = client.get("/trade/api/setup").get_json()
    sid = next(r["id"] for r in setup["strategies"] if not r["experimental"])
    head = {"X-CSRF-Token": token}
    first = client.post("/trade/api/strategy-bot", json={"strategy": sid}, headers=head).get_json()
    again = client.post("/trade/api/strategy-bot", json={"strategy": sid}, headers=head).get_json()
    assert first["ok"] and again["bot_id"] == first["bot_id"]
    assert "Send me signals" in page and "Trade for real" in page and "Do this next" in page and "T58 Price Feed" in page


# ------------------------------------------------------------------------------------------------------------- signal accuracy
@pytest.mark.parametrize("path,tf", [("python/OpenDrive_NQ_5m_v1.py", 5), ("python/ContextDriveLong_NQ_1m_v2.py", 1)])
def test_live_entries_fire_on_the_same_bar_as_the_backtest(path, tf):
    """These two only mark a signal when the next bar exists, which live it never does: they used to fire one bar late."""
    import numpy as np

    from app.bots.signals import PrecomputedSignals, RollingSignals, load_strategy, with_clock

    lo = pd.Timestamp("2024-09-01", tz="UTC")
    full = runner.load_history_range("NQ", lo)
    if full is None or len(full) < 10_000:
        pytest.skip("no NQ history in this checkout")
    full = full.assign(timestamp=pd.to_datetime(full["timestamp"], utc=True))
    full = full[full["timestamp"] < pd.Timestamp("2026-01-01", tz="UTC")].reset_index(drop=True)
    strat = load_strategy(path)
    back = PrecomputedSignals(strat, with_clock(full, "NQ"), tf)
    closes = pd.to_datetime(back._ns, utc=True)
    entries = np.where((back._sig != 0) & (back._sig != np.r_[0, back._sig[:-1]]))[0][-3:]
    assert len(entries) == 3
    for i in entries:
        known = full.iloc[: int(full["timestamp"].searchsorted(closes[i]))]          # only what had closed at that moment
        got = RollingSignals(strat, tf, lambda: known, symbol="NQ").at(closes[i])
        assert got is not None and got.sig == int(back._sig[i]), str(closes[i])


def test_the_placeholder_bar_carries_no_new_prices():
    from app.bots.signals import closed_bars_plus_next

    ts = pd.date_range("2026-12-07 15:00", periods=4, freq="1min", tz="UTC")
    df = pd.DataFrame({"timestamp": ts, "open": 1.0, "high": 2.0, "low": 0.5, "close": [1.0, 1.1, 1.2, 9.0], "volume": 5})
    out = closed_bars_plus_next(df, ts[3], 5)               # the 15:03 bar has not closed yet at 15:03:00
    assert len(out) == 3 + 5 and out["timestamp"].iloc[3] == ts[3]
    assert set(out.iloc[3:]["close"]) == {1.2} and out["volume"].iloc[3:].sum() == 0


def test_signal_prices_are_real_ticks():
    assert signal_desk.on_tick("NQ", 25021.875, toward=1) == 25021.75          # a buy limit is never worse than computed
    assert signal_desk.on_tick("NQ", 25021.875, toward=-1) == 25022.0
    assert signal_desk.on_tick("GC", 3700.04) == 3700.0
