"""Regression (2026-11-29): the app's standardized bar frame has an integer index and a ``timestamp`` COLUMN.

The objective engine read timestamps from the index. With the real frame the session calendar raised, the market-regime closes were dated
1970 and the permutation test returned nothing; ``build_objective_suite`` swallowed all of it, so real Test Engine runs lost their A/B/C
verdicts (or ran on corrupt regimes) while every synthetic-frame test stayed green.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.objective_engine.adapters import ensure_time_index, sessions_from_bars
from app.objective_engine.permutation import permutation_test
from app.objective_engine.pipeline_hook import _market_daily_close, build_objective_suite
from app.prop.simulator import PropRules

from tests.objective_engine.test_audit_fixes import _trades


def _bars(n_days=330, seed=5):
    """Minute bars shaped exactly like app.data.importer's output: RangeIndex + a tz-aware ``timestamp`` column."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2023-01-02", periods=n_days, tz="UTC")
    stamps = np.concatenate([(d + pd.Timedelta(hours=13) + pd.to_timedelta(np.arange(0, 600, 5), unit="min")).to_numpy() for d in days])
    close = 4000.0 + np.cumsum(rng.normal(0, 1.2, len(stamps)))
    return pd.DataFrame({"timestamp": pd.DatetimeIndex(stamps), "open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 100})


def test_ensure_time_index_handles_both_shapes_without_copying_data():
    raw = _bars(5)
    t = ensure_time_index(raw)
    assert isinstance(t.index, pd.DatetimeIndex) and t.index[0] == raw["timestamp"].iloc[0]
    assert ensure_time_index(t) is t                                    # already time-indexed: same object
    assert ensure_time_index(None) is None
    with pytest.raises(ValueError):
        ensure_time_index(pd.DataFrame({"close": [1.0, 2.0]}))


def test_sessions_and_market_closes_are_identical_for_both_frame_shapes():
    raw = _bars(60)
    idx = raw.set_index(pd.DatetimeIndex(raw["timestamp"]))
    assert (sessions_from_bars(raw) == sessions_from_bars(idx)).all()
    a, b = _market_daily_close(raw), _market_daily_close(idx)
    assert a is not None and a.index.min().year == 2023                  # was 1970 with the integer index
    pd.testing.assert_series_equal(a, b)


def test_permutation_test_accepts_the_raw_frame_and_matches_the_indexed_one():
    raw = _bars(120)
    trades = _trades(n_days=100, per_day=2)
    r1 = permutation_test(trades, raw, point_value=50.0, n_perm=200, seed=1)
    r2 = permutation_test(trades, raw.set_index(pd.DatetimeIndex(raw["timestamp"])), point_value=50.0, n_perm=200, seed=1)
    assert r1["p"] is not None and r1["p"] == r2["p"]


def test_build_objective_suite_scores_a_run_whose_bars_are_the_raw_standardized_frame():
    raw = _bars(330)
    trades = _trades(n_days=300, per_day=2, mu=40.0)
    out = build_objective_suite(trades, PropRules(), raw, strategy_key="idx-regression", effort="screening", seed=3)
    assert not out.get("error"), out.get("error")
    assert set(out["verdicts"]) == {"A", "B", "C"}
    assert out["meta"]["regime_source"] == "market"                      # real market volatility regimes, not the strategy-P&L fallback
