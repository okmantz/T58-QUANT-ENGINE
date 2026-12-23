"""The DTR strategy (causal, gives entry + stop + target) and a strategy's own break-even rule in the engine."""
from pathlib import Path

import numpy as np
import pandas as pd

from app.bots.builder import build_config, strategy_catalog
from app.bots.signals import load_strategy, _breakeven_at

REL = "python/DTR_NQ_3m_v1.py"


def _bars(n=12000, seed=4):
    r = np.random.default_rng(seed)
    ts = pd.date_range("2025-03-03 00:00", periods=n, freq="3min", tz="UTC")
    c = 20000 + np.cumsum(r.standard_t(3, n) * 6)
    o = np.r_[c[0], c[:-1]]
    w = np.abs(r.normal(0, 4, n))
    return pd.DataFrame({"timestamp": ts, "open": o, "high": np.maximum(o, c) + w, "low": np.minimum(o, c) - w, "close": c, "volume": 100.0})


def test_dtr_is_causal_and_every_signal_has_a_stop_and_target():
    mod = {}
    exec(Path("strategies", REL).read_text(), mod)
    df = _bars()
    full = mod["generate_signals"](df)
    at = np.flatnonzero(full.to_numpy())
    assert len(at), "the sample should produce signals"
    assert (full.attrs["stop_loss_distance"].to_numpy()[at] > 0).all()
    assert (full.attrs["take_profit_distance"].to_numpy()[at] > 0).all()
    for cut in (int(at[len(at) // 2]) + 1, len(df) - 500):
        part = mod["generate_signals"](df.iloc[:cut])
        pd.testing.assert_series_equal(part, full.iloc[:cut], check_names=False)


def test_dtr_is_offered_in_the_builder_with_its_honest_warning():
    assert _breakeven_at(load_strategy(REL)) == 0.5
    entry = next(r for r in strategy_catalog() if r["id"] == REL)
    assert entry["supported"]
    cfg, errors, warnings = build_config({"name": "DTR", "objective": "B", "strategies": [{"strategy": REL}]})
    assert cfg is not None, errors
    assert any("LOST money" in w for w in warnings)
