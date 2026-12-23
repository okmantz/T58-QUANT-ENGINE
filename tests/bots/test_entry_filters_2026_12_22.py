"""The researched entry filters are applied at run time (app/bots/entry_filters.py)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.bots import entry_filters as EF
from app.bots import price_push
from app.bots.models import BotConfig, BotLeg
from app.bots.presets import preset_configs


def _series(pairs):
    return pd.Series([v for _, v in pairs], index=pd.to_datetime([d for d, _ in pairs]))


@pytest.fixture
def feeds(monkeypatch):
    days = pd.bdate_range("2026-12-01", "2026-12-18")
    data = {"VIX": pd.Series(np.linspace(20, 20, len(days)), index=days), "VIX3M": pd.Series(22.0, index=days), "TICK": pd.Series(-200.0, index=days)}
    monkeypatch.setattr(EF, "daily_series", lambda name: data[name])
    monkeypatch.setattr(EF, "refresh_cboe_in_background", lambda *a, **k: None)
    return data


def _leg(rule):
    return BotLeg("python/x.py", "L", "NQ", entry_filters=[rule])


T = pd.Timestamp("2026-12-21 15:00", tz="UTC")      # Monday 10:00 ET


def test_every_shipped_filter_is_on_its_leg():
    a, b, c = preset_configs()
    got = {lg.label: lg.entry_filters for lg in a.legs if lg.entry_filters}
    assert got["Context Drive Long"] == [["vix_chg5", "skip_low", 0.9581]]
    assert got["ORB15 compression NQ"] == [["tick_dir", "skip_low", -113.0]]
    assert got["ORB15 compression ES"] == [["va_dir", "skip_with", 1.0]]
    assert got["Open Drive"] == [["gap_abs", "skip_low", 0.1944]]
    assert {lg.label for lg in c.legs if lg.entry_filters} == {"Context Drive Long", "ORB15 compression NQ", "Open Drive"}
    again = BotConfig.from_dict(a.to_dict())
    assert [lg.entry_filters for lg in again.legs] == [lg.entry_filters for lg in a.legs]


def test_tick_is_signed_by_direction(feeds):
    f = EF.EntryFilters(live=True)
    leg = _leg(["tick_dir", "skip_low", -113.0])
    assert "tick_dir" in f.check(leg, 1, T)         # long after a -200 close: -200 <= -113
    assert f.check(leg, -1, T) is None              # short: +200


def test_vix_rules_use_the_prior_close_only(feeds):
    feeds["VIX"].loc[pd.Timestamp("2026-12-21")] = 99.0          # today's print must not be read
    f = EF.EntryFilters(live=True)
    assert f.check(_leg(["vix_term", "skip_low", 0.8354]), 1, T) is None          # 20 / 22 = 0.909
    assert "vix_chg5" in f.check(_leg(["vix_chg5", "skip_low", 1.0]), 1, T)       # flat: ratio 1.0


def test_missing_data_holds_a_live_bot_but_not_a_replay(feeds):
    late = pd.Timestamp("2027-01-11 15:00", tz="UTC")             # three weeks after the last value
    leg = _leg(["tick_dir", "skip_low", -113.0])
    assert "missing or old" in EF.EntryFilters(live=True).check(leg, -1, late)
    feeds["TICK"] = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    assert EF.EntryFilters(live=False).check(leg, -1, late) is None
    assert "cannot be checked" in EF.EntryFilters(live=True).check(leg, -1, late)


def _bars(sessions, open_today):
    rows = []
    for day, rng in sessions:
        t0 = pd.Timestamp(f"{day} 09:30", tz="America/New_York")
        for i in range(390):
            o = 100.0
            rows.append((t0 + pd.Timedelta(minutes=i), o, o + (rng / 2 if i == 5 else 0.25), o - (rng / 2 if i == 9 else 0.25), 100.0, 10.0))
    rows.append((pd.Timestamp("2026-12-21 09:30", tz="America/New_York"), open_today, open_today, open_today, open_today, 1.0))
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = df["timestamp"].dt.tz_convert("UTC")
    return df


def test_gap_and_value_area_from_bars():
    days = [d.strftime("%Y-%m-%d") for d in pd.bdate_range(end="2026-12-18", periods=16)]
    df = _bars([(d, 10.0) for d in days], open_today=101.5)          # 1.5 point gap on a 10 point ATR = 0.15
    f = EF.EntryFilters(live=True, windows=lambda s: df)
    assert "gap_abs" in f.check(_leg(["gap_abs", "skip_low", 0.1944]), 1, T)
    assert "va_dir" in f.check(_leg(["va_dir", "skip_with", 1.0]), 1, T)          # open above value, long
    assert f.check(_leg(["va_dir", "skip_with", 1.0]), -1, T) is None
    early = pd.Timestamp("2026-12-21 13:00", tz="UTC")                            # 08:00 ET: the research did not filter these
    assert f.check(_leg(["gap_abs", "skip_low", 0.1944]), 1, early) is None


def test_gap_with_too_little_history_holds_live():
    df = _bars([("2026-12-18", 10.0)], open_today=101.0)
    assert "cannot be checked" in EF.EntryFilters(live=True, windows=lambda s: df).check(_leg(["gap_abs", "skip_low", 0.1944]), 1, T)


def test_a_tradingview_daily_alert_feeds_tick(monkeypatch):
    got = []
    monkeypatch.setattr(EF, "record_daily", lambda feed, day, value: got.append((feed, day, value)))
    out = price_push.add_alert({"symbol": "USI:TICK", "interval": "1D", "time": "2026-12-18T14:30:00Z", "close": -305})
    assert out["symbol"] == "TICK" and got == [("TICK", "2026-12-18", -305.0)]
    with pytest.raises(ValueError):
        price_push.add_alert({"symbol": "TICK", "interval": "1", "time": "2026-12-18T14:30:00Z", "close": 1})
    with pytest.raises(ValueError):
        price_push.add_alert({"symbol": "VIX", "interval": "1D", "time": "2026-12-18T14:30:00Z", "close": -4})
