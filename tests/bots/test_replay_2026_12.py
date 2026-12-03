"""Replay accuracy, memory and speed work of 2026-12: ranged data reads, one clock for the demo account, incremental saves, cached reads."""
from __future__ import annotations

import time

import numpy as np
import pandas as pd
import pytest

from app.bots import runner, signals, store
from app.bots.engine import ET, BotEngine, session_day
from app.bots.models import BotConfig, BotRuntime
from app.bots.venues import PaperVenue
from app.demo_account import account as demo


@pytest.fixture(autouse=True)
def _isolated_demo(monkeypatch, tmp_path):
    monkeypatch.setattr(demo, "get_app_base_dir", lambda: tmp_path)
    demo._PARSED["key"] = None
    yield
    demo._PARSED["key"] = None


def _wait(bot_id: str, limit: float = 180.0) -> None:
    t0 = time.time()
    while runner.is_running(bot_id) and time.time() - t0 < limit:
        time.sleep(0.2)


# ------------------------------------------------------------------------------------------------------------------------------- data
def test_history_span_does_not_load_the_frame():
    runner.release_history()
    lo, hi = runner.history_span("NQ")
    assert "NQ" not in runner._DATA_CACHE
    assert lo < hi
    full = runner.load_history("NQ")
    assert (pd.Timestamp(full["timestamp"].iloc[0]), pd.Timestamp(full["timestamp"].iloc[-1])) == (lo, hi)
    runner.release_history()
    assert not runner._DATA_CACHE


def test_ranged_read_equals_slice_of_full_history():
    lo = runner.history_span("NQ")[1] - pd.Timedelta(days=10)
    part = runner.load_history_range("NQ", lo)
    full = runner.load_history("NQ")
    ref = runner._slice_time(full, lo, full["timestamp"].iloc[-1])
    runner.release_history()
    assert len(part) == len(ref) > 1000
    for c in ("timestamp", "open", "high", "low", "close", "volume"):
        assert np.array_equal(part[c].to_numpy(), ref[c].to_numpy())


def test_history_overview_reports_each_instrument():
    ov = runner.history_overview()
    assert set(ov) == {"NQ", "ES", "GC"} and all("to" in v for v in ov.values())


# ------------------------------------------------------------------------------------------------------------------------------ engine
def test_hour_cached_new_york_clock_matches_direct_conversion_across_dst():
    eng = BotEngine(BotConfig(name="t"), BotRuntime(status="running"), [], [], PaperVenue(), {})
    for start in ("2025-03-09 04:00", "2025-11-02 03:00", "2026-01-15 20:00", "2026-07-01 21:30"):
        for t in pd.date_range(pd.Timestamp(start, tz="UTC"), periods=600, freq="1min"):
            et, day = eng._et_and_day(t)
            assert et == t.tz_convert(ET) and day == session_day(t.tz_convert(ET)), t


def test_precomputed_signals_array_lookup(monkeypatch):
    idx = pd.date_range("2026-01-05 14:30", periods=10, freq="5min", tz="UTC")
    monkeypatch.setattr(signals, "_generate", lambda s, d: (idx, np.array([0, 1, 1, 0, -1, -1, 0, 1, 0, 0]), np.full(10, 4.0), np.full(10, np.nan)))
    src = signals.PrecomputedSignals(object(), None, 5, keep_from=idx[3] + pd.Timedelta(minutes=5))
    assert src.at(idx[0] + pd.Timedelta(minutes=5)) is None                   # warm-up row was dropped
    got = src.at(idx[4] + pd.Timedelta(minutes=5))
    assert got.sig == -1 and got.stop == 4.0 and np.isnan(got.tp)
    assert src.at(idx[4] + pd.Timedelta(minutes=2)) is None
    assert src.at(idx[9] + pd.Timedelta(minutes=5)).sig == 0
    assert src.at(idx[9] + pd.Timedelta(minutes=10)) is None


# ------------------------------------------------------------------------------------------------------------------------------- store
def test_incremental_save_matches_a_full_rewrite():
    store.list_bots()
    rec = store.get_bot("bot-pass")
    trades = [{"n": i, "pnl": float(i), "leg": "x"} for i in range(1, 6)]
    rt = BotRuntime.from_dict(rec["runtime"])
    rt.trades_total = 5
    store.save_progress("bot-pass", rt.to_dict(), trades, [{"t": "a", "kind": "info", "text": "1"}], new_trades=0)      # unknown ledger: written whole
    assert [t["n"] for t in store.get_bot("bot-pass")["trades"]] == [1, 2, 3, 4, 5]
    trades.append({"n": 6, "pnl": 6.0, "leg": "x"})
    store.save_progress("bot-pass", rt.to_dict(), trades, [], new_trades=1)                                           # appended
    assert [t["n"] for t in store.get_bot("bot-pass")["trades"]] == [1, 2, 3, 4, 5, 6]
    store.save_progress("bot-pass", rt.to_dict(), trades[:3], [], new_trades=0)                                       # a shorter ledger replaces it
    assert [t["n"] for t in store.get_bot("bot-pass")["trades"]] == [1, 2, 3]


def test_read_cache_follows_writes():
    store.list_bots()
    a = store.read_bots()
    assert store.read_bots() is a                                            # nothing changed: the same objects
    store.update_bot("bot-pass", lambda r: r["config"].update(name="Renamed"))
    assert store.read_bot("bot-pass")["config"]["name"] == "Renamed"


# --------------------------------------------------------------------------------------------------------------------------- demo account
def test_demo_trim_keeps_payout_cycle_start_aligned():
    a = demo.load()
    a.trades = [{"n": i + 1, "pnl": 1.0, "day": "2026-01-01"} for i in range(demo.MAX_TRADES + 10)]
    a.cycle_from = demo.MAX_TRADES
    demo._save(a)
    b = demo.load()
    assert len(b.trades) == demo.MAX_TRADES and b.cycle_from == demo.MAX_TRADES - 10


def test_demo_load_sees_a_changed_file_and_returns_independent_objects():
    a = demo.load()
    a.balance = 51_000.0
    demo._save(a)
    x, y = demo.load(), demo.load()
    assert x.balance == 51_000.0 and x is not y and x.trades is not y.trades
    x.trades.append({"n": 1})
    assert demo.load().trades == []


def test_trade_numbers_keep_counting_after_the_ledger_is_full():
    demo.reset()
    row = demo.record_trade(5.0, closed_at="2026-01-02T15:00:00+00:00", day="2026-01-02")
    row2 = demo.record_trade(5.0, closed_at="2026-01-02T16:00:00+00:00", day="2026-01-02")
    assert (row["n"], row2["n"]) == (1, 2)


# --------------------------------------------------------------------------------------------------------------------------- start rules
def test_replay_that_reached_the_end_can_be_run_again():
    store.list_bots()
    cfg = BotConfig.from_dict(store.get_bot("bot-pass")["config"])
    _lo, hi = runner.bot_span(cfg)
    store.update_bot("bot-pass", lambda r: r["runtime"].update(replay_cursor=hi.isoformat(), status="stopped"))
    res = runner.start_simulation("bot-pass", months=0.25, speed="instant")
    assert not res["ok"] and "Replay again" in res["message"]
    assert runner.replay_state(cfg, BotRuntime.from_dict(store.get_bot("bot-pass")["runtime"]))["at_end"]
    res = runner.start_simulation("bot-pass", months=0.25, speed="instant", fresh=True)
    assert res["ok"], res
    _wait("bot-pass")
    assert store.get_bot("bot-pass")["runtime"]["replay_cursor"]


def test_replay_that_starts_before_the_demo_accounts_clock_restarts_the_account():
    store.list_bots()
    a = demo.load()
    a.day, a.balance = "2099-01-01", 49_100.0
    demo._save(a)
    attempt = a.attempt
    res = runner.start_simulation("bot-pass", months=0.25, speed="instant", fresh=True)
    assert res["ok"], res
    _wait("bot-pass")
    assert demo.load().attempt == attempt + 1
    assert any("restarted" in e["text"] for e in store.get_bot("bot-pass")["events"])


def test_only_one_replay_may_use_the_demo_account_at_a_time(monkeypatch):
    store.list_bots()

    class Alive:
        def is_alive(self):
            return True

    store.update_bot("bot-payout", lambda r: r["runtime"].update(mode="simulation"))
    monkeypatch.setitem(runner._THREADS, "bot-payout", Alive())
    res = runner.start_simulation("bot-pass", months=0.25, speed="instant")
    assert not res["ok"] and "replaying on the T58 demo account" in res["message"]
