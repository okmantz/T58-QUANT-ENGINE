"""Re-audit 2026-12-03 fixes: account-wide contract cap, real loss floor at start, outage flatten-and-wait, daily warm-up extension."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.bots import runner
from app.bots.models import BotConfig, BotLeg, OpenPos
from app.bots.venues import mini_factor
from tests.bots.test_live_engine import _engine, _open


# ------------------------------------------------------------------------------------------------- item 5: account-wide contract cap
def test_mini_factor_counts_a_micro_as_a_tenth():
    assert mini_factor("MNQZ6") == pytest.approx(0.1) and mini_factor("MES") == pytest.approx(0.1) and mini_factor("MGCG7") == pytest.approx(0.1)
    assert mini_factor("NQZ6") == 1.0 and mini_factor("ES") == 1.0


def test_an_entry_is_cut_to_what_the_account_still_has_room_for():
    eng, b, v = _engine()
    _open(eng, v, qty=36)                                             # 36 micros = 3.6 minis held at the broker
    kind, n, why = eng._fit_contract_cap("mini", 2, eng.lanes["ES"])
    assert kind == "micro" and n == 4 and "limit" in why            # 0.4 minis left = 4 micros


def test_an_entry_is_refused_when_the_account_is_full():
    eng, b, v = _engine()
    _open(eng, v, qty=40)
    kind, n, why = eng._fit_contract_cap("micro", 5, None)
    assert n == 0 and "limit" in why


def test_positions_held_outside_the_bot_count_too():
    eng, b, v = _engine()
    b.place_market_order("ESZ6", 1, 3)                                # 3 ES minis opened by hand or by another bot
    assert eng._fit_contract_cap("mini", 2, None)[:2] == ("mini", 1)


def test_an_unreadable_broker_blocks_new_entries_rather_than_guessing():
    eng, b, v = _engine()
    b.unreadable = True
    assert eng._fit_contract_cap("micro", 1, None)[1] == 0


def test_room_is_unchanged_when_the_account_is_flat():
    eng, b, v = _engine()
    assert eng._fit_contract_cap("mini", 2, None) == ("mini", 2, "")


# ------------------------------------------------------------------------------------------------- item 6: the real loss floor
def test_the_floor_is_raised_from_the_broker_balance_on_an_account_that_already_made_money():
    eng, b, v = _engine()
    b.balance = 51_200.0
    ev = []
    runner.sync_account_floor(eng, eng.cfg, ev)
    assert eng.acct.floor == pytest.approx(49_200.0) and eng.acct.eod_high >= 51_200.0
    assert "Loss floor set" in ev[-1]["text"]


def test_the_floor_typed_in_by_the_user_wins_when_it_is_higher():
    eng, b, v = _engine()
    b.balance = 50_400.0
    eng.cfg.account.floor_at_start = 49_100.0                        # the account peaked higher earlier; the firm's floor trailed up to here
    runner.sync_account_floor(eng, eng.cfg, [])
    assert eng.acct.floor == pytest.approx(49_100.0)


def test_the_floor_never_passes_the_lock_level_and_never_moves_down():
    eng, b, v = _engine()
    b.balance = 53_500.0
    runner.sync_account_floor(eng, eng.cfg, [])
    lock = eng.acct.start_balance + eng.rules.lock_floor_offset
    assert eng.acct.floor == pytest.approx(lock)
    b.balance = 49_000.0
    runner.sync_account_floor(eng, eng.cfg, [])
    assert eng.acct.floor == pytest.approx(lock)


# ------------------------------------------------------------------------------------------------- item 7: an outage is not final
def test_an_outage_flattens_without_halting():
    eng, b, v = _engine()
    lane, _ = _open(eng, v)
    runner._flatten_for_outage(eng, "price feed down 300s")
    assert lane.pos is None and not b.positions and eng.rt.status == "running" and eng.trades[-1]["reason"].startswith("price feed down")


def test_halt_on_outage_is_opt_in():
    assert BotConfig().halt_on_data_outage is False


# ------------------------------------------------------------------------------------------------- item 3: warm-up from daily bars
def _daily(n, end="2026-11-27", base=20_000.0):
    days = pd.bdate_range(end=end, periods=n)
    c = base + np.cumsum(np.sin(np.arange(n) / 7.0) * 20.0)
    return pd.DataFrame({"timestamp": pd.DatetimeIndex(days).tz_localize("UTC"), "open": c - 5, "high": c + 60, "low": c - 60, "close": c, "volume": 0.0})


def test_stub_sessions_carry_the_rth_open_range_and_close_and_stop_before_the_real_bars():
    d = _daily(30)
    st = runner.daily_stub_sessions(d, pd.Timestamp("2026-11-20 14:30", tz="UTC"), range_ratio=0.5, offset=10.0)
    assert len(st) % 2 == 0 and st["timestamp"].is_monotonic_increasing
    loc = st["timestamp"].dt.tz_convert("America/New_York")
    assert set(zip(loc.dt.hour, loc.dt.minute)) == {(9, 30), (15, 59)}
    assert loc.iloc[-1].date() < pd.Timestamp("2026-11-20").date()
    first = st.iloc[0]
    src = d.iloc[0]
    assert first["open"] == pytest.approx(src["open"] + 10.0)
    assert first["high"] - first["low"] == pytest.approx(60.0)                                   # the 120-point daily range shrunk by half


def test_the_warm_window_is_extended_from_the_continuous_contract(monkeypatch):
    minute = pd.date_range("2026-11-02 14:30", periods=60 * 24 * 20, freq="1min", tz="UTC")
    c = 20_000 + np.arange(len(minute)) * 0.001
    one_min = pd.DataFrame({"timestamp": minute, "open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1.0})
    asked = []

    class Ad:
        def fetch_completed_bars(self, sym, tf, n):
            asked.append((sym, tf))
            if tf == 1440:
                return _daily(400, end="2026-11-27") if sym.startswith("@") else pd.DataFrame()
            return one_min.tail(n).reset_index(drop=True)

    monkeypatch.setattr(runner, "load_history", lambda s: (_ for _ in ()).throw(FileNotFoundError("none")))
    cfg = BotConfig(legs=[BotLeg("python/ContextDriveLong_NQ_1m_v2.py", "CDL", "NQ", lookback_days=500)])
    ev: list = []
    w = runner._warm_window(Ad(), cfg, "NQ", 500, ev)
    assert ("@MNQ", 1440) in asked
    days = (w["timestamp"].iloc[-1] - w["timestamp"].iloc[0]).days
    assert days > 450 and w["timestamp"].is_monotonic_increasing
    assert any("extended with" in e["text"] for e in ev)


def test_continuous_symbols_are_never_resolved_to_a_dated_contract():
    from app.live_deploy.broker_tradovate import TradovateBrokerAdapter
    a = TradovateBrokerAdapter("u", "p", "a", "s", "1", "s")
    assert a.resolve_symbol("@MNQ") == "@MNQ"


@pytest.mark.slow
@pytest.mark.parametrize("sym,strat,look", [("NQ", "python/ContextDriveLong_NQ_1m_v2.py", 500), ("GC", "python/PriorDayBreak_GC_1m_v1.py", 200)])
def test_long_lookback_legs_signal_like_the_full_history_when_warmed_from_daily_bars(sym, strat, look):
    """Real bundled data: the last 30 days of signals from (50 days of 1-minute bars + daily stubs) equal the signals from the full 1-minute history."""
    from app.bots.engine import ET
    from app.bots.signals import _generate, load_strategy
    try:
        full = runner.load_history_range(sym, None)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no bundled {sym} history: {exc}")
    full = full[["timestamp", "open", "high", "low", "close", "volume"]]
    end = full["timestamp"].iloc[-1]
    truth = full[full["timestamp"] >= end - pd.Timedelta(days=look + 2)].reset_index(drop=True)
    st = load_strategy(strat)
    it, sig_t, *_ = _generate(st, truth)
    win = truth[truth["timestamp"] >= end - pd.Timedelta(days=50)].reset_index(drop=True)
    day = (full["timestamp"].dt.tz_convert(ET) + pd.Timedelta(hours=6)).dt.strftime("%Y-%m-%d")
    g = full.assign(day=day).groupby("day")
    daily = pd.DataFrame({"timestamp": pd.to_datetime(g.size().index).tz_localize("UTC"), "open": g["open"].first().values, "high": g["high"].max().values,
                          "low": g["low"].min().values, "close": g["close"].last().values + 40.0, "volume": 0.0})
    daily[["open", "high", "low"]] += 40.0                            # the continuous contract trades at another level

    class Ad:
        def fetch_completed_bars(self, s, tf, n):
            return daily.tail(n).reset_index(drop=True)
    cfg = BotConfig(legs=[BotLeg(strat, "L", sym, lookback_days=look)])
    cfg.account.broker_symbol = {"NQ": "MNQ", "GC": "MGC"}[sym]
    ext = runner._extend_with_daily(Ad(), cfg, sym, win, look, [])
    il, sig_l, *_ = _generate(st, ext)
    lo = end - pd.Timedelta(days=30)
    a = pd.Series(sig_t, index=it)
    b = pd.Series(sig_l, index=il)
    a, b = a[a.index >= lo], b[b.index >= lo]
    j = pd.concat([a, b], axis=1, join="inner")
    assert (j.iloc[:, 0] != 0).sum() > 0                               # the leg trades in this stretch
    assert (j.iloc[:, 0] != j.iloc[:, 1]).sum() == 0


# ------------------------------------------------------------------------------------------------- item 9: sizing in micros
def test_micro_sizing_tracks_the_dollar_risk_instead_of_rounding_down_to_a_mini():
    from app.bots.risk_governor import contracts_for_risk
    assert contracts_for_risk(450.0, 15.0, 20.0, 2.0, 4, 40) == ("mini", 1)                       # old behaviour: $300 at risk
    assert contracts_for_risk(450.0, 15.0, 20.0, 2.0, 4, 40, prefer_micros=True) == ("micro", 15)  # $450 at risk
    assert contracts_for_risk(400.0, 20.0, 20.0, 2.0, 4, 40, prefer_micros=True) == ("mini", 1)    # 10 micros = 1 mini, same exposure
    assert contracts_for_risk(5_000.0, 10.0, 20.0, 2.0, 4, 40, prefer_micros=True) == ("mini", 4)  # capped: 40 micros = 4 minis
    assert contracts_for_risk(10.0, 15.0, 20.0, 2.0, 4, 40, prefer_micros=True)[1] == 0


# ------------------------------------------------------------------------------------------------- research hedge guard (book.merge hedge_guard)
def test_the_hedge_guard_blocks_an_es_entry_against_an_open_opposite_nq_position():
    from app.bots import presets
    assert presets.preset_configs()[0].hedge_guard and presets.preset_configs()[1].hedge_guard and not presets.preset_configs()[2].hedge_guard
    eng, b, v = _engine()
    _open(eng, v)                                                     # long NQ
    from app.bots.signals import LegSignal
    es_leg = next(lg for lg in eng.cfg.legs if lg.symbol == "ES")
    lane = eng.lanes["ES"]
    eng._lane = lane
    lane.prev_sig[es_leg.label] = 0
    t = pd.Timestamp("2026-12-02 15:30", tz="UTC")
    eng._decide({es_leg.label: LegSignal(-1, 8.0, 16.0, t)}, t.tz_convert("America/New_York"), t)
    assert lane.pos is None and lane.pending is None and "Hedge guard" in eng.rt.next_decision


def test_a_recipe_refresh_keeps_the_users_broker_account_and_followers():
    from app.bots import store
    store.list_bots()
    def wire(r):
        r["config"]["preset_rev"] = 0
        r["config"]["account"].update(venue="broker", account_id="acct-9", floor_at_start=48_700.0)
        r["config"]["copier"] = [{"account_id": "f-1", "size_mode": "fixed", "size_value": 1}]
        r["runtime"]["status"] = "stopped"
    store.update_bot("bot-pass", wire)
    rec = store.get_bot("bot-pass")
    assert rec["config"]["preset_rev"] == __import__("app.bots.presets", fromlist=["x"]).PRESET_REV
    assert rec["config"]["account"]["venue"] == "broker" and rec["config"]["account"]["account_id"] == "acct-9"
    assert rec["config"]["account"]["floor_at_start"] == 48_700.0 and rec["config"]["copier"][0]["account_id"] == "f-1"
    assert rec["config"]["hedge_guard"] is True
