"""Data-source parsers, source health states, signal scoring and the edge verdict."""
import pandas as pd

from app.bots import scorecard
from app.data import macro_data as md
from app.data import sources_hub as hub


def test_first_releases_are_dated_by_publication_day():
    s = hub.parse_first_releases({"observations": [
        {"date": "2026-10-01", "realtime_start": "2026-11-06", "value": "100"},
        {"date": "2026-11-01", "realtime_start": "2026-12-04", "value": "101"},
        {"date": "2026-09-01", "realtime_start": "2026-11-06", "value": "99"},
        {"date": "2026-08-01", "realtime_start": "2026-09-05", "value": "."}]})
    assert list(s.index.strftime("%Y-%m-%d")) == ["2026-11-06", "2026-12-04"] and list(s) == [100.0, 101.0]


def test_every_indicator_feed_with_a_cboe_name_has_a_url():
    assert {"VVIX", "SKEW"} <= set(md.CBOE_URLS)


def test_source_health_states(monkeypatch, tmp_path):
    monkeypatch.setattr(md, "MACRO_DIR", tmp_path)
    hub._record("cboe_VIX", attempted=1.0, ok=1.0, error="", rows=5, last="2026-12-22")
    hub._record("cboe_VXN", attempted=1.0, ok=1.0, error="", rows=5, last="2026-11-01")
    hub._record("cboe_GVZ", attempted=1.0, error="HTTPError: 404")
    rows = {r["id"]: r["state"] for r in hub.health(pd.Timestamp("2026-12-23"))}
    assert (rows["cboe_VIX"], rows["cboe_VXN"], rows["cboe_GVZ"], rows["cboe_OVX"]) == ("ok", "stale", "failing", "never")


def _bars(prices):
    ts = pd.date_range("2026-12-01 15:00", periods=len(prices), freq="1min", tz="UTC")
    return pd.DataFrame({"timestamp": ts, "high": [p + 1 for p in prices], "low": [p - 1 for p in prices], "close": prices})


ROW = {"t": "2026-12-01T15:01:00+00:00", "direction": 1, "stop_points": 10.0, "target_points": 20.0}


def test_signal_scoring_target_stop_and_open():
    assert scorecard.score_signal(ROW, _bars([100, 105, 121]))["r"] == 2.0
    assert scorecard.score_signal(ROW, _bars([100, 95, 89]))["r"] == -1.0
    assert scorecard.score_signal(ROW, _bars([100, 101, 102])) is None
    both = _bars([100, 100])
    both.loc[1, ["high", "low"]] = [130, 80]
    assert scorecard.score_signal(ROW, both)["outcome"] == "stop"              # both touched: the worse one


def test_edge_verdict():
    assert scorecard.verdict([1.0] * 5)["state"] == "early"
    assert scorecard.verdict([-1.0] * 60)["state"] == "faded"
    assert scorecard.verdict([2.0, -1.0] * 30)["state"] == "holding"
