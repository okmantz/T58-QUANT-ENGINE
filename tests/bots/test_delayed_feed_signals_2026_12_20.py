"""2026-12-20: a TradingView account without real-time CME data sends every bar about 10 minutes late. That used to be treated as a dead
feed, so a desk bot never signalled. It now signals, and every ticket says it is delayed and what price range still makes it worth taking."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pandas as pd
import pytest

from app.bots import price_push, runner, signal_desk, store
from app.bots.engine import BotEngine
from app.bots.models import AccountLink, BotConfig
from app.bots.signals import LegSignal


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(price_push, "get_app_base_dir", lambda: tmp_path)
    monkeypatch.setattr(price_push, "market_open", lambda *a, **k: True)
    monkeypatch.setattr(signal_desk, "_notify", lambda *a: None)


def _alert(ts: int, close: float = 20000.0) -> None:
    got = price_push.add_alert({"symbol": "MNQ1!", "interval": "1", "time": ts * 1000, "open": close, "high": close + 2,
                                "low": close - 2, "close": close, "volume": 5})
    price_push.record_delivery(True, symbol=got["symbol"], tf=1, bar_ts=got["ts"])


def _minute(minutes_ago: int) -> int:
    return (int(time.time()) // 60 - minutes_ago) * 60


def test_delayed_alerts_are_usable_but_a_stopped_or_very_late_feed_is_not():
    _alert(_minute(10))
    assert 500 <= price_push.feed_delay("NQ") <= 700
    feed = price_push.PushFeed()
    assert len(feed.fetch_completed_bars("NQ", 1, 10)) == 1 and feed.delay_seconds() >= 500
    assert price_push.feed_delay("NQ", now=time.time() + 600) == 0          # the alerts stopped arriving
    _alert(_minute(45))
    assert price_push.feed_delay("NQ") == 0                                 # too far behind to act on


def test_an_on_time_feed_has_no_delay():
    _alert(_minute(1))
    feed = price_push.PushFeed()
    feed.fetch_completed_bars("NQ", 1, 10)
    assert price_push.feed_delay("NQ") == 0 and feed.delay_seconds() == 0


def test_a_steady_delay_still_allows_entries_but_catch_up_bars_do_not():
    eng = SimpleNamespace(no_entries_before=None, _entries_allowed=lambda et: True)
    now = time.time()
    usual, catch_up = pd.Timestamp(now - 660, unit="s", tz="UTC"), pd.Timestamp(now - 1500, unit="s", tz="UTC")
    assert runner.hold_late_entry(eng, usual, now, 600) is False
    assert runner.hold_late_entry(eng, catch_up, now, 600) is True
    eng._entries_allowed = lambda et: False                                  # the wall clock is past the flatten
    assert runner.hold_late_entry(eng, usual, now, 600) is True


def test_the_message_says_delayed_and_gives_the_entry_range():
    t = {"direction": -1, "qty": 2, "contract": "MNQ", "model_entry": 20000.0, "stop": 20040.0, "chase_limit": 19990.0,
         "stop_points": 40.0, "target": 19920.0, "target_points": 80.0, "risk": 160.0, "delay_minutes": 10}
    subject, body = signal_desk.entry_message(t)
    assert subject.startswith("DELAYED 10m") and "SELL 2 MNQ" in subject
    assert "between 19,990.00 and 20,040.00" in body and "STOP" in body and "TARGET" in body


class _FlatThenLong:
    """Flat on the first new bar, long from the second."""
    tf = 1

    def __init__(self, *a, **k):
        self.calls = 0

    def at(self, bar_end):
        self.calls += 1
        return LegSignal(sig=0 if self.calls == 1 else 1, stop=20.0, tp=40.0, bar_close=bar_end)


def test_a_desk_bot_on_a_delayed_feed_writes_a_ticket(monkeypatch):
    monkeypatch.setattr(runner, "RollingSignals", _FlatThenLong)
    monkeypatch.setattr(runner, "strategy_timeframe_minutes", lambda s: 1)
    monkeypatch.setattr(runner, "_leg_gate", lambda *a, **k: (lambda label: (1.0, "")))
    monkeypatch.setattr(BotEngine, "_entries_allowed", lambda self, et: True)
    monkeypatch.setattr(BotEngine, "on_clock", lambda self, now: None)
    for k in range(40, 12, -1):
        _alert(_minute(k))

    rec = store.get_bot("bot-pass")
    cfg = BotConfig.from_dict(rec["config"])
    cfg.account = AccountLink(venue="signal", preset_key="alpha_zero_50k", size=50_000, account_id="desk", feed="push")
    cfg.legs = [lg for lg in cfg.legs if lg.symbol == "NQ" and lg.kind != "gate27"][:1]
    cfg.legs[0].entry_filters = []          # about the ticket, not today's VIX (tests/bots/test_entry_filters_2026_12_22.py)
    store.reset_bot("bot-pass")
    store.update_bot("bot-pass", lambda r: r.update(config=cfg.to_dict()))
    res = runner.start_feed("bot-pass", runner.desk_feed(cfg), live_ok=False, poll_seconds=1.0)
    assert res["ok"], res
    try:
        def wait(pred):
            end = time.time() + 30
            while time.time() < end and not pred():
                time.sleep(0.2)
            return pred()

        assert wait(lambda: store.get_bot("bot-pass")["runtime"].get("last_poll")), store.get_bot("bot-pass")["runtime"]
        _alert(_minute(12))
        time.sleep(2.5)
        _alert(_minute(11))
        assert wait(lambda: signal_desk.list_tickets("bot-pass")), store.get_bot("bot-pass")
        t = signal_desk.list_tickets("bot-pass")[0]
        assert t["side"] == "long" and 9 <= t["delay_minutes"] <= 12 and not t["practice"]
        assert t["stop"] < t["model_entry"] < t["target"]
        assert signal_desk.pending_summary()["line"].startswith("DELAYED")
    finally:
        runner.stop_bot("bot-pass")
        store.reset_bot("bot-pass")
        signal_desk.delete_bot_tickets("bot-pass")
