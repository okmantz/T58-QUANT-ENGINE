"""Live signals must be the backtest's signals: the exchange clock on live bars, enough real history, and hourly warm-up sessions."""
import time
from types import SimpleNamespace

import pandas as pd

from app.bots import free_feed, price_push, runner
from app.bots.models import BotConfig, BotLeg
from app.bots.signals import RollingSignals, with_clock
from app.data.session_clock import frame_exchange_time
from app.data.timeframe_resample import clear_resample_cache, resample_ohlcv


def _minutes(start: str, n: int) -> pd.DataFrame:
    ts = pd.date_range(start, periods=n, freq="1min", tz="UTC")
    return pd.DataFrame({"timestamp": ts, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1.0})


def test_live_bars_get_the_exchange_clock_and_loaded_history_is_left_alone():
    bare = _minutes("2026-12-01 18:00", 60)
    out = with_clock(bare, "NQ")
    assert out.attrs["exchange_timezone"] == "America/New_York" and out.attrs["source_timezone"] == "UTC"
    assert not bare.attrs                                              # the shared window is not touched
    assert resample_ohlcv(out, "15m")["exchange_time"].iloc[0].hour == 13          # 18:00 UTC is 13:00 in New York
    own = bare.copy()
    own.attrs["source_timezone"] = "UTC"
    assert with_clock(own, "NQ") is own


def test_the_resample_cache_never_mixes_a_clocked_and_a_bare_frame():
    clear_resample_cache()
    bare = _minutes("2026-12-01 18:00", 60)
    assert "exchange_time" not in resample_ohlcv(bare, "15m").columns
    assert "exchange_time" in resample_ohlcv(with_clock(bare, "NQ"), "15m").columns


def test_the_live_signal_source_hands_the_strategy_the_exchange_clock():
    seen = {}

    class Strategy:
        TIMEFRAME = "15m"

        def generate(self, df):
            seen["hours"] = set(frame_exchange_time(df).dt.hour)
            return SimpleNamespace(signals=pd.Series(0, index=df.index), stop_loss_distance=None, take_profit_distance=None)

    bars = _minutes("2026-12-01 18:00", 90)
    RollingSignals(Strategy(), 15, lambda: bars, symbol="NQ").at(bars["timestamp"].iloc[-1])
    assert seen["hours"] == {13, 14}


def _sessions(days: int) -> pd.DataFrame:
    """``days`` weekdays of complete regular-hours minutes (09:30-15:59 New York) plus the first bar of the next one."""
    parts = []
    for day in pd.bdate_range("2026-10-05", periods=days + 1):
        ts = pd.date_range(day + pd.Timedelta("09:30:00"), periods=390 if len(parts) < days else 1, freq="1min", tz="America/New_York").tz_convert("UTC")
        parts.append(pd.DataFrame({"timestamp": ts, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1.0}))
    return pd.concat(parts, ignore_index=True)


def test_a_strategy_waits_for_complete_days_of_real_minutes():
    leg = BotLeg(label="Open Drive", strategy="python/OpenDrive_NQ_5m_v1.py", symbol="NQ", lookback_days=10)
    cfg = BotConfig(legs=[leg])
    short, enough = _sessions(5), _sessions(14)
    assert runner.real_sessions(short) == 5 and runner.real_sessions(enough) == 14
    gate = runner._leg_gate(None, cfg, {"NQ": short}, history_matters=True)
    assert gate("Open Drive")[0] == 0.0 and "has 5" in gate("Open Drive")[1]
    assert runner._leg_gate(None, cfg, {"NQ": enough}, history_matters=True)("Open Drive")[0] > 0
    assert "Open Drive: not signalling" in runner.held_legs(cfg, {"NQ": short})[0]
    assert runner.held_legs(cfg, {"NQ": enough}) == []


def test_hourly_bars_become_regular_hours_sessions_and_other_spacings_are_refused():
    ts = pd.date_range("2026-11-02 00:00", periods=24 * 5, freq="1h", tz="America/New_York").tz_convert("UTC")
    hourly = pd.DataFrame({"timestamp": ts, "open": 10.0, "high": [50.0 if t.hour == 3 else 12.0 for t in ts.tz_convert("America/New_York")],
                           "low": 9.0, "close": 11.0, "volume": 1.0})
    got = runner._hourly_sessions(hourly)
    assert len(got) == 5 and set(got["high"]) == {12.0}                  # the overnight spike is outside regular hours
    assert not len(runner._hourly_sessions(_minutes("2026-11-02 00:00", 200)))


def test_free_history_loads_four_weeks_of_minutes_and_hourly_bars():
    asked = []

    def get(url, params):
        asked.append(params)
        step = {"1d": 86400, "60m": 3600, "1m": 60}[params["interval"]]
        end = int(params.get("period2", time.time())) // step * step
        times = [end - step * i for i in range(40, 0, -1)]
        return {"chart": {"result": [{"timestamp": times, "indicators": {"quote": [{
            "open": [5.0] * 40, "high": [6.0] * 40, "low": [4.0] * 40, "close": [5.0] * 40, "volume": [1] * 40}]}}]}}

    got = free_feed.load_history(("ES",), http_get=get)
    assert got["ES"]["hour"] > 0 and got["ES"]["minute"] == 200           # the newest week plus four older pieces
    older = [p for p in asked if "period1" in p]
    assert older and all(p["period2"] - p["period1"] <= 8 * 86400 for p in older)
    assert time.time() - min(p["period1"] for p in older) <= 30 * 86400
    assert len(price_push.PushFeed().fetch_completed_bars("ES", 60, 100)) > 0
