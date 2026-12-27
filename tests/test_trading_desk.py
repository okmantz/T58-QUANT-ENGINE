"""AI trading desk: the rules that keep a model from doing anything but propose and veto."""
import json

import numpy as np
import pandas as pd
import pytest

from app.ai import llm_client as llm
from app.ai.trading_desk import desk, exam, reviewer
from app.ai.trading_desk.riskwall import RiskWall


@pytest.fixture(autouse=True)
def _own_home(monkeypatch, tmp_path):
    monkeypatch.setattr(exam, "home", lambda: tmp_path)
    exam._BARS.clear()
    yield
    exam._BARS.clear()


def bars(n=6000, seed=1):
    rng = np.random.default_rng(seed)
    ts = pd.date_range("2025-03-03 14:30", periods=n * 8, freq="5min", tz="UTC")
    ts = ts[(ts.tz_convert(exam.ET).hour >= 10) & (ts.tz_convert(exam.ET).hour < 15)][:n]
    c = 20000 + np.cumsum(rng.normal(0, 8, n))
    o = np.r_[c[0], c[:-1]]
    return pd.DataFrame({"timestamp": ts, "open": o, "high": np.maximum(o, c) + 4, "low": np.minimum(o, c) - 4, "close": c,
                         "volume": 100.0})


def test_risk_wall_needs_a_stop_halves_stops_and_obeys_the_kill_switch(tmp_path):
    wall = RiskWall(50_000, 2_000, 200, tmp_path / "KILL")
    assert wall.check(None, 2.0)[0] == 0
    assert wall.check(10.0, 2.0)[0] == 10
    wall.book(-700)                                  # past a third of the loss limit: half size
    assert wall.check(10.0, 2.0)[0] == 5
    wall.book(-1300)                                 # at the loss limit: nothing, and it stays stopped
    assert wall.check(10.0, 2.0)[0] == 0
    wall.book(+5000)
    assert wall.check(10.0, 2.0)[0] == 0
    (tmp_path / "KILL").write_text("x")
    assert RiskWall(kill_file=tmp_path / "KILL").check(10.0, 2.0) == (0, "kill switch is on")


def test_luck_bar_starts_at_three_and_rises():
    assert exam.luck_bar(1) == 3.0 and exam.luck_bar(100) > 3.0 and exam.luck_bar(10_000) > exam.luck_bar(1000)


def test_every_try_is_logged_and_a_random_market_passes_nothing(monkeypatch):
    monkeypatch.setattr(exam, "load_bars", lambda m, tf, fresh=False: bars())
    run = desk.run_once({**desk.DEFAULTS, "timeframes": ["5m"], "ideas": 3}, research_client=llm.NullClient(),
                        coach_client=llm.NullClient())
    assert len(run["results"]) == 3 == len(exam.read_trials())
    assert not [r for r in run["results"] if r["verdict"] == "PASS"]


def test_model_ideas_are_validated_and_never_repeated():
    reply = json.dumps([{"timeframe": "15m", "kind": "donchian_breakout", "params": {"lookback": 40}},
                        {"timeframe": "15m", "kind": "donchian_breakout", "params": {"lookback": 40}},
                        {"timeframe": "1m", "kind": "donchian_breakout"}, {"timeframe": "5m", "kind": "rm -rf"}])
    ideas, note = desk.research({**desk.DEFAULTS, "ideas": 3}, llm.ScriptedClient(reply))
    assert [i["source"] for i in ideas] == ["model", "built-in", "built-in"] and "dropped" in note


@pytest.mark.parametrize("reply,allowed", [('{"decision":"TAKE","reason":"ok"}', True), ('{"decision":"SKIP","reason":"chop"}', False),
                                           ("buy more!", False), ('{"decision":"REVERSE"}', False)])
def test_reviewer_can_only_take_or_skip(reply, allowed):
    f = reviewer.ReviewFilter(llm.ScriptedClient(reply), lambda s: bars(120))
    leg = type("Leg", (), {"symbol": "MNQ", "label": "x"})()
    assert (f.check(leg, 1, None) is None) is allowed


def test_no_model_means_no_entry():
    f = reviewer.ReviewFilter(llm.NullClient(), lambda s: bars(120))
    assert f.check(type("Leg", (), {"symbol": "MNQ", "label": "x"})(), 1, None)


def test_model_sees_no_dates_or_raw_prices():
    ctx = json.dumps(reviewer.context(bars(120), 1))
    assert "2025" not in ctx and "200" not in ctx


def test_reviewer_never_sees_bars_after_the_entry():
    df = bars(400)
    at = df["timestamp"].iloc[200]
    seen = reviewer.closed_five_minute(df, at)
    assert len(seen) <= 200 and pd.to_datetime(seen["timestamp"], utc=True).max() < at


def test_replay_reports_what_the_veto_did(monkeypatch):
    data = bars(6000)
    data["timestamp"] = data["timestamp"] + pd.Timedelta(days=200)        # all inside the sealed window
    monkeypatch.setattr(exam, "load_bars", lambda m, tf, fresh=False: data)
    record = {"market": "NQ", "timeframe": "5m", "spec": {"kind": "donchian_breakout", "params": {}, "direction": "both"}}
    out = reviewer.replay(record, desk.DEFAULTS, client=llm.ScriptedClient('{"decision":"SKIP","reason":"no"}'), limit=10)
    assert out["skipped"] == len(out["rows"]) > 0 and out["taken"] == 0 and out["reviewed_r"] == 0
