"""Feed-loop pieces: history splice, poll timing, restart resume, reconcile of stops and orphans."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.bots import runner, store
from app.bots.runner import _next_poll_delay, splice_history
from tests.bots.test_live_engine import _engine, _open


def _bars(start, n, base=100.0, step=0.1):
    ts = pd.date_range(start, periods=n, freq="1min", tz="UTC")
    c = base + np.arange(n) * step
    return pd.DataFrame({"timestamp": ts, "open": c, "high": c + 0.2, "low": c - 0.2, "close": c, "volume": 1.0})


def test_splice_removes_the_contract_roll_offset_where_the_series_overlap():
    bundle = _bars("2026-11-20 00:00", 3000, base=100.0)
    live = _bars("2026-11-21 20:00", 600, base=100.0 + 60 * 0.1 * 0 + 3000 * 0 + 0.0)        # starts inside the bundle
    live[["open", "high", "low", "close"]] += 50.0                                              # the new contract trades 50 points higher
    # make the overlap consistent: live bars equal bundle + 50 on the shared minutes
    shared = bundle[bundle["timestamp"] >= live["timestamp"].iloc[0]].head(len(live)).reset_index(drop=True)
    for c in ("open", "high", "low", "close"):
        live.loc[: len(shared) - 1, c] = shared[c].to_numpy() + 50.0
    out, info = splice_history(bundle, live)
    assert info["source"] == "bundle+broker" and info["offset"] == pytest.approx(50.0)
    assert out["timestamp"].is_monotonic_increasing and out["timestamp"].is_unique
    seam = out[out["timestamp"] < live["timestamp"].iloc[0]]["close"].iloc[-1]
    assert abs(out[out["timestamp"] >= live["timestamp"].iloc[0]]["open"].iloc[0] - seam) < 1.0     # no fake gap at the seam


def test_splice_bridges_a_short_gap_with_the_seam_offset():
    bundle = _bars("2026-11-20 00:00", 1000, base=100.0)
    live = _bars("2026-11-22 00:00", 300, base=500.0)
    out, info = splice_history(bundle, live)
    assert info["source"] == "bundle+broker" and 0 < info["gap_days"] < 5
    i = out.index[out["timestamp"] == live["timestamp"].iloc[0]][0]
    assert abs(out["open"].iloc[i] - out["close"].iloc[i - 1]) < 1.0


def test_splice_ignores_a_bundle_that_ends_long_before_the_live_bars():
    bundle = _bars("2026-03-01 00:00", 1000)
    live = _bars("2026-12-01 00:00", 300, base=500.0)
    out, info = splice_history(bundle, live)
    assert info["source"] == "broker" and len(out) == 300


def test_poll_timing_aims_just_after_the_minute_boundary():
    assert _next_poll_delay(60 * 100 + 10, last_minute=100) == pytest.approx(53.0)      # waits for minute 101 + 3 s
    assert _next_poll_delay(60 * 101 + 3.5, last_minute=100) <= 5.0                      # the new bar should be there now: retry quickly


def _live_bot(bot_id="bot-pass"):
    store.list_bots()
    store.update_bot(bot_id, lambda r: r["config"]["account"].update(venue="broker", account_id="acct-1"))


def test_a_deliberate_stop_clears_the_resume_marker():
    _live_bot()
    store.update_bot("bot-pass", lambda r: r["runtime"].update(status="running", resume={"mode": "feed", "account_id": "acct-1"}))
    runner.stop_bot("bot-pass")
    rt = store.get_bot("bot-pass")["runtime"]
    assert rt["resume"] == {} and rt["status"] == "stopped"


def test_resume_fails_closed_when_deploy_live_is_off():
    _live_bot()
    store.update_bot("bot-pass", lambda r: r["runtime"].update(status="running", resume={"mode": "feed", "account_id": "acct-1"}))
    called = []
    out = runner.resume_bots(adapter_builder=lambda aid: called.append(aid), live_enabled=lambda: False)
    assert not called and "not enabled" in out["bot-pass"]
    rec = store.get_bot("bot-pass")
    assert rec["runtime"]["status"] == "stopped"


def test_resume_starts_the_feed_for_a_bot_that_was_running(monkeypatch):
    _live_bot()
    store.update_bot("bot-pass", lambda r: r["runtime"].update(status="running", resume={"mode": "feed", "account_id": "acct-1", "poll_seconds": 7.0}))
    started = {}
    monkeypatch.setattr(runner, "start_feed", lambda bid, adapter, **kw: started.update(bid=bid, adapter=adapter, **kw) or {"ok": True, "message": "ok"})
    out = runner.resume_bots(adapter_builder=lambda aid: "ADAPTER", live_enabled=lambda: True)
    assert out == {"bot-pass": "resumed"} and started["adapter"] == "ADAPTER" and started["live_ok"] and started["poll_seconds"] == 7.0


def test_resume_skips_halted_runs_and_bots_that_were_stopped_on_purpose():
    _live_bot()
    store.update_bot("bot-pass", lambda r: r["runtime"].update(status="halted", resume={"mode": "feed"}))
    assert runner.resume_bots(adapter_builder=lambda a: None, live_enabled=lambda: True) == {}
    store.update_bot("bot-pass", lambda r: r["runtime"].update(status="stopped", resume={}))
    assert runner.resume_bots(adapter_builder=lambda a: None, live_enabled=lambda: True) == {}


# ---------------------------------------------------------------------------------------------------------------------- reconcile
def test_reconcile_replaces_a_stop_that_vanished_at_the_broker():
    from app.bots.reconcile import reconcile
    eng, b, v = _engine()
    lane, p = _open(eng, v)
    b.positions[0].sl = 0.0                                             # the stop disappeared while the bot was down
    reconcile(eng, v)
    assert b.positions[0].sl == pytest.approx(p.stop_price) and lane.pos is not None


def test_reconcile_clears_a_position_that_was_closed_while_the_bot_was_down():
    from app.bots.reconcile import reconcile
    eng, b, v = _engine()
    lane, _ = _open(eng, v)
    b.positions.clear()
    reconcile(eng, v)
    assert lane.pos is None


def test_reconcile_keeps_everything_when_the_broker_cannot_be_read():
    from app.bots.reconcile import reconcile
    eng, b, v = _engine()
    lane, _ = _open(eng, v)
    b.unreadable = True
    reconcile(eng, v)
    assert lane.pos is not None                                         # unreadable is not flat


def test_reconcile_protects_an_orphan_that_has_no_stop():
    from app.bots.reconcile import reconcile
    from app.live_deploy.broker_base import OpenPosition
    eng, b, v = _engine()
    b.positions.append(OpenPosition(ticket="7", symbol="MNQZ6", direction=1, volume=3.0, open_price=20_000.0, sl=0.0, tp=0.0,
                                    open_time=pd.Timestamp("2026-12-02 15:00", tz="UTC"), profit=0.0))
    reconcile(eng, v)
    lane = eng.lanes[eng.primary]
    assert lane.pos is not None and b.positions[0].sl > 0                # adopted AND given a stop: never left naked
