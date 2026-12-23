"""Round-9 bots (2026-11-29): the shipped presets equal the research files, and the two strategy files the round added (or brought back) behave as specified.

* ``research/t58_final_bots/round9/BOT-x/params.json`` is the frozen research spec; ``app/bots/presets.py`` must carry the same legs, weights, order, sizes and day governors.
* ``TimeOfDayMomentum_NQ_1m_v1.py`` (leg TOD10_NQ) and ``ContextDriveLongBracket_NQ_1m_v1.py`` (leg CDLB_NQ) are checked on synthetic 1m bars: causal (cutting off later bars
  never changes an earlier signal), one trade a session, flat before 15:55 ET, and the stop / target distances the specification gives.
Whether the bots score as reported is tests/objective_engine/test_round9_bots_reproduce.py."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.bots.presets import LEG_FILES, PRESET_REV, T58_ENTRY_FILTERS, T58_PICKS, T58_POLICY, preset_configs

ROOT = Path(__file__).resolve().parents[2]
R9 = ROOT / "research" / "t58_final_bots" / "round9"


def _params(bot: str) -> dict:
    return json.loads((R9 / bot / "params.json").read_text())


def _load(name: str):
    path = ROOT / "strategies" / "python" / name
    spec = importlib.util.spec_from_file_location(path.stem, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ------------------------------------------------------------------------------------------------------------------ presets == research files
@pytest.mark.parametrize("bot,obj", [("BOT-A", "A"), ("BOT-B", "B")])
def test_a_and_b_presets_equal_the_research_params(bot, obj):
    P, pick = _params(bot), T58_PICKS[obj]
    sp = P["spec"]
    assert P["round"] == pick["round"] == 9 and P["source_candidate"].split("_")[0] == pick["cid"].split("_")[0] and P["objective"] == obj
    assert list(sp["legs"]) == sp["order"] == list(pick["legs"])                   # the order is the slot priority
    assert sp["legs"] == {k: float(v) for k, v in pick["legs"].items()}
    assert sp["max_open"] == pick["max_open"] and sp["one_per_inst"] == pick["spec"]["one_per_inst"]
    assert sp["day_stop"] == pick["spec"]["day_stop"] == T58_POLICY[obj]["day_stop"] and sp["day_lock"] == pick["spec"]["day_lock"]
    assert P["risk_usd_per_trade"] == T58_POLICY[obj]["r_eval"] == T58_POLICY[obj]["r_fund"] and P["cap_micros"] == pick["cap_micros"] == 40
    assert P["firm"] == pick["plan"] == "lucid_50k" and sp["filt"] is True
    assert {k: [list(x) for x in v] for k, v in P["fspec"].items()} == {k: [list(x) for x in v] for k, v in T58_ENTRY_FILTERS[obj].items()}
    cfg = next(c for c in preset_configs() if c.objective == obj)
    assert [lg.weight for lg in cfg.legs] == list(sp["legs"].values())
    assert cfg.max_open_positions == sp["max_open"] and cfg.max_trades_per_day == pick["spec"]["max_per_day"] == 6
    g = cfg.governor_cfg()
    assert g.base_risk_pct * 50_000 / 100 == P["risk_usd_per_trade"]
    assert g.day_stop_dollars == sp["day_stop"] and g.eval_day_cap_dollars == sp["day_lock"] == g.fund_day_cap_dollars


def test_c_preset_equals_the_research_params():
    P, pick = _params("BOT-C"), T58_PICKS["C"]
    sp = P["spec"]
    assert P["round"] == 9 and P["scale"] == pick["scale"] == 2.0 and P["K"] == sp["K"] == pick["K"] == 100_000 and P["cap_micros"] == pick["cap_micros"] == 400
    assert sp["max_open"] == pick["max_open"] == 50 and sp["max_per_day"] == pick["max_per_day"] == 50 and sp["one_per_inst"] is False and sp["night"] == [] and sp["tom"] == []
    legs = {k.split("|")[0]: w for k, w in sp["legs"]}
    assert legs == pick["legs"] and [k.split("|")[0] for k, _ in sp["legs"]] == list(pick["legs"])
    assert sorted(k.split("|")[0] for k, _ in sp["legs"] if k.endswith("|f")) == sorted(pick["filtered"])
    g = sp["g27"]
    assert g["w"] == pick["g27"]["w"] and g["params"] == pick["g27"]["params"]
    cfg = next(c for c in preset_configs() if c.objective == "NET")
    want = {LEG_FILES[k][1]: round(w * P["scale"], 6) for k, w in legs.items()}
    assert {lg.label: lg.weight for lg in cfg.legs if lg.kind != "gate27"} == want
    assert [lg.weight for lg in cfg.legs if lg.kind == "gate27"] == [round(g["w"][k] * P["scale"], 6) for k in ("ES", "GC")]
    gp = {"sma_window": g["params"]["sma"], "vol_window": g["params"]["vol"], "daily_vol_target_pct": g["params"]["tgt_pct"], "leverage_cap": g["params"]["lev"],
          "phase_in_days": g["params"]["phase"]}
    assert all(lg.params == gp for lg in cfg.legs if lg.kind == "gate27")
    assert cfg.account.size == P["K"]


def test_round9_legs_resolve_to_strategy_files_with_unique_labels():
    from app.bots.signals import resolve_strategy_path
    assert PRESET_REV == 10
    for k in ("TOD10_NQ", "CDLB_NQ"):
        assert resolve_strategy_path(LEG_FILES[k][0]).exists() and LEG_FILES[k][2] == "NQ"
    for c in preset_configs():
        labels = [lg.label for lg in c.legs]
        assert len(labels) == len(set(labels)), c.id
        assert c.governor_cfg().objective == c.objective


# ------------------------------------------------------------------------------------------------------------------ synthetic 1m bars
def _walk(days: int = 45, seed: int = 1) -> pd.DataFrame:
    """RTH 1m bars (09:30-15:59 ET, UTC stamps) of a noisy NQ-like random walk; the session's first 14 days only feed the ATR."""
    rng = np.random.default_rng(seed)
    rows, px = [], 15_000.0
    for d in pd.bdate_range("2024-01-02", periods=days):
        t0 = pd.Timestamp(d.date()).tz_localize("America/New_York") + pd.Timedelta(minutes=570)
        for k in range(390):
            o = px
            c = o + rng.normal(0, 2.0)
            rows.append(((t0 + pd.Timedelta(minutes=k)).tz_convert("UTC"), o, max(o, c) + abs(rng.normal(0, 1)), min(o, c) - abs(rng.normal(0, 1)), c, 10.0))
            px = c
    return pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])


def _trend(days: int = 260, seed: int = 3) -> pd.DataFrame:
    """A rising market: every session gaps up, drives up for 20 minutes, then drifts. Gives the Context Drive entries (daily 50/200 EMA context, gap alignment) something to take."""
    rng = np.random.default_rng(seed)
    rows, prev = [], 10_000.0
    for d in pd.bdate_range("2023-01-02", periods=days):
        t0 = pd.Timestamp(d.date()).tz_localize("America/New_York") + pd.Timedelta(minutes=570)
        px = prev + 15.0
        for k in range(390):
            step = 2.0 + rng.normal(0, 0.3) if k < 20 else rng.normal(0.02, 1.2)
            c = px + step
            rows.append(((t0 + pd.Timedelta(minutes=k)).tz_convert("UTC"), px, max(px, c) + abs(rng.normal(0, 0.4)), min(px, c) - abs(rng.normal(0, 0.4)), c, 50.0))
            px = c
        prev = px
    return pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])


def _local(df: pd.DataFrame) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(pd.to_datetime(df["timestamp"], utc=True)).tz_convert("America/New_York")


def _atr14(df: pd.DataFrame) -> dict:
    """date -> mean RTH range of the 14 sessions before it (an independent computation of the strategies' ATR14)."""
    loc = _local(df)
    g = pd.DataFrame({"d": loc.date, "h": df["high"].to_numpy(), "l": df["low"].to_numpy()}).groupby("d").agg(h=("h", "max"), l=("l", "min"))
    rng = (g["h"] - g["l"]).to_numpy()
    return {d: (rng[i - 14:i].mean() if i >= 14 else np.nan) for i, d in enumerate(g.index)}


def _starts(sig: np.ndarray) -> np.ndarray:
    return np.flatnonzero((sig != 0) & (np.r_[0, sig[:-1]] == 0))


def _assert_prefix_invariant(m, df, cuts):
    full = m.generate_signals(df)
    for cut in cuts:
        part = m.generate_signals(df.iloc[:cut].reset_index(drop=True))
        assert (part.values == full.values[:cut]).all(), f"signals changed when bars after {cut} were removed"
        for key in ("stop_loss_distance", "take_profit_distance"):
            a = np.nan_to_num(np.asarray(full.attrs[key], float)[:cut])
            b = np.nan_to_num(np.asarray(part.attrs[key], float))
            assert np.allclose(a, b), (key, cut)
    return full


# ------------------------------------------------------------------------------------------------------------------ TOD10_NQ
def test_time_of_day_momentum_follows_the_first_hour_and_stops_at_a_fifth_of_atr():
    m = _load("TimeOfDayMomentum_NQ_1m_v1.py")
    df = _walk()
    # cuts before, on and after the 10:29 decision bar of a trading day, and late in a held position
    full = _assert_prefix_invariant(m, df, (700, 14 * 390 + 60, 14 * 390 + 59 + 61, 16 * 390 + 200, 20 * 390 + 389, len(df) - 7))
    sig, loc = full.values, _local(df)
    stop = np.asarray(full.attrs["stop_loss_distance"], float)
    atr = _atr14(df)
    days = sorted(set(loc.date))
    starts = _starts(sig)
    assert len(starts) == len(days) - 14                                               # every session after the 14-session warm-up trades (a zero first-hour move has probability 0)
    assert len(set(loc[starts].date)) == len(starts)                                   # one trade a session
    assert not np.isfinite(stop[sig == 0]).any() and np.isfinite(stop[sig != 0]).all()
    for i in starts:
        d = loc[i].date()
        day = np.flatnonzero(loc.date == d)
        mod = loc[day].hour * 60 + loc[day].minute
        assert mod[day == i][0] == 629                                                  # decided on the close of the 10:29 bar, filled at the 10:30 open
        rows = day[sig[day] != 0]
        assert (sig[rows] == sig[i]).all() and mod[np.isin(day, rows)].max() == 953    # the last held bar is 15:53, so the engine exits at the 15:55 open at the latest
        want = np.sign(df["close"].to_numpy()[i] - df["open"].to_numpy()[day[0]])
        assert sig[i] == want, d
        assert stop[i] == pytest.approx(0.2 * atr[d])
    assert (sig[: 14 * 390] == 0).all()                                                 # no trade until 14 prior sessions give an ATR


def test_time_of_day_momentum_and_bracket_are_flat_on_tiny_data():
    ts = pd.date_range("2026-01-05 14:30", periods=400, freq="1min", tz="UTC")
    px = 100 + np.cumsum(np.random.default_rng(0).normal(0, 0.1, len(ts)))
    df = pd.DataFrame({"timestamp": ts, "open": px, "high": px + 0.1, "low": px - 0.1, "close": px, "volume": 1.0})
    for name in ("TimeOfDayMomentum_NQ_1m_v1.py", "ContextDriveLongBracket_NQ_1m_v1.py"):
        s = _load(name).generate_signals(df)
        assert len(s) == len(df) and (s == 0).all()


def test_time_of_day_momentum_skips_a_thin_session():
    m = _load("TimeOfDayMomentum_NQ_1m_v1.py")
    df = _walk(days=20)
    loc = _local(df)
    last = loc.date == sorted(set(loc.date))[-1]
    thin = df[~(last & (((loc.hour * 60 + loc.minute) >= 585) & ((loc.hour * 60 + loc.minute) < 625)))].reset_index(drop=True)      # 40 minutes of the last session's morning missing
    assert (m.generate_signals(thin).values[-(390 - 40):] == 0).all()                 # fewer than 80% of the bars to the decision bar: no entry on a feed gap


# ------------------------------------------------------------------------------------------------------------------ CDLB_NQ
def test_context_drive_long_bracket_is_long_only_with_a_three_r_target_and_causal():
    m = _load("ContextDriveLongBracket_NQ_1m_v1.py")
    df = _trend()
    full = _assert_prefix_invariant(m, df, (50_000, 230 * 390 + 40, 231 * 390 + 200, len(df) - 3))
    sig, loc = full.values, _local(df)
    sl, tp = np.asarray(full.attrs["stop_loss_distance"], float), np.asarray(full.attrs["take_profit_distance"], float)
    starts = _starts(sig)
    assert len(starts) > 20 and set(np.unique(sig)) == {0, 1}                           # long only
    assert (sig[: 200 * 390] == 0).all()                                                # the daily 50/200 EMA context needs 200 prior sessions
    row = sig != 0
    assert np.allclose(tp[row], 3.0 * sl[row]) and np.isfinite(sl[row]).all()           # target = 3 x the stop on every held row
    atr = _atr14(df)
    for i in starts:
        assert sl[i] == pytest.approx(0.2 * atr[loc[i].date()])                         # stop = 0.2 x ATR14
        assert (loc[i].hour * 60 + loc[i].minute) - 570 + 1 in (15, 30, 45, 90, 120, 180)      # decided at the close of a decision minute
    mod = (loc.hour * 60 + loc.minute).to_numpy()
    assert (mod[row] < 570 + 384).all()                                                 # flat by 15:54: the engine exits at the 15:55 open
