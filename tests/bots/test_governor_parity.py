"""The runtime governor must size exactly like the frozen research policy (research/t58_final_bots/engine/policy.py, and for round 9 the day-stop / day-lock
policy of research/t58_final_bots/round9).

``reference`` below is an independent transcription of that policy's ``Pol.__call__`` (without the Pro funded consistency guard and the
loss-streak term, which the shipped bots do not use in the evaluation). Random account states are sized by both; any drift fails.
The shipped round-9 policies (flat dollar risk, day stop, day lock) are checked, and so are the round-4 / round-6 policies they replaced, so the terms they
used (cushion cap, need taper, day room, drawdown throttle, one-micro floor) stay covered.
"""
from __future__ import annotations

import random
from datetime import date, timedelta

import pytest

from app.bots.presets import T58_POLICY, research_governor
from app.bots.risk_governor import AccountRulesLite, AccountState, decide_risk

MLL, TARGET, S0 = 2_000.0, 3_000.0, 50_000.0


# the frozen round-6 bot A and round-4 bot B policies (app/bots/presets.py before round 9); research_governor must still build them term for term
ROUND6_A = {"r_eval": 919.9999999999999, "f_cush": 0.4, "k_need": 1.0, "day_stop": 650, "fund_day_stop": 400, "r_fund": 300, "fund_day_cap": 500, "fund_f_cush": 0.3, "cons_k": 0.55,
            "cons_min": 300, "cons_g": 0.2, "cons_R": 2.5, "dd_lvl": 1200, "dd_k": 0.25, "cush_a": 0.5, "prog_b": -0.3, "pace_c": 0}
ROUND4_B = {"r_eval": 300, "f_cush": 0.4, "k_need": 1.0, "day_stop": 300, "fund_day_stop": 300, "r_fund": 250, "fund_day_cap": 200, "fund_f_cush": 0.3, "eval_day_cap": 1100,
            "dd_lvl": 400, "dd_k": 0.25, "floor_x": 3.0}
SOFT = 1_200.0


def reference(P: dict, st: AccountState, open_risk: float, w: float, micro: float | None) -> float:
    funded = st.phase == "funded"
    ds = P["fund_day_stop"] if funded and P.get("fund_day_stop") is not None else P["day_stop"]
    if st.day_pnl <= -ds:
        return 0.0
    cap = P.get("fund_day_cap") if funded else P.get("eval_day_cap")
    if cap is not None and st.day_pnl >= cap:
        return 0.0
    risk = (P.get("r_fund", P["r_eval"]) if funded else P["r_eval"]) * w
    cush = st.balance - st.floor - open_risk
    if not funded:
        if P.get("cush_a"):
            risk *= max(min((st.balance - st.floor) / MLL, 1.5), 0.0) ** P["cush_a"]
        if P.get("prog_b"):
            risk *= max(1.0 + P["prog_b"] * min(max((st.balance - S0) / TARGET, 0.0), 1.0), 0.1)
        if P.get("pace_c"):
            left = 1.0 - min(st.elapsed_days / 30.0, 0.95)
            need = min(max((S0 + TARGET - st.balance) / TARGET, 0.0), 1.0)
            risk *= min(max(need / left, 0.7), 1.5) ** P["pace_c"]
    if P.get("dd_lvl") is not None and st.eq_eod_peak - (st.balance + st.payouts_total) >= P["dd_lvl"]:
        risk *= P.get("dd_k", 0.5)
    if not funded and P.get("k_need") is not None:
        risk = min(risk, max((S0 + TARGET - st.balance) * P["k_need"], P.get("r_min", 150.0)))
    fc = P["fund_f_cush"] if funded and P.get("fund_f_cush") is not None else P.get("f_cush")
    if fc is not None:
        risk = min(risk, fc * cush)
    room = ds + st.day_pnl - open_risk
    if P.get("day_room", True):
        risk = min(risk, room, 0.9 * max(cush, 0.0))
    else:                                                # round 9: the day governor blocks new entries only; the runtime's own 0.9 caps still bound the trade
        risk = min(risk, 0.9 * max(cush, 0.0), 0.9 * max(SOFT + st.day_pnl - open_risk, 0.0))
    fl = P.get("floor_cush", 0.35)
    if fl is not None and micro and risk > 0 and risk < micro <= fl * cush and (micro <= room or not P.get("day_room", True)) \
            and (P.get("floor_x") is None or micro <= P["floor_x"] * risk):
        risk = micro
    return max(0.0, risk)


def random_state(rng: random.Random, funded: bool) -> AccountState:
    st = AccountState.fresh(AccountRulesLite(account_size=S0, profit_target=TARGET, loss_limit=MLL, soft_daily_limit=SOFT), phase="funded" if funded else "evaluation")
    st.floor = S0 - MLL + rng.choice([0, 0, 150, 400])
    st.balance = st.floor + rng.uniform(5, 3_400)
    st.day_start = st.balance - rng.uniform(-700, 700)
    st.start_day = "2025-03-03"
    st.day = (date(2025, 3, 3) + timedelta(days=rng.randint(0, 40))).isoformat()
    st.payouts_total = rng.choice([0.0, 0.0, 500.0, 1_500.0])
    st.eq_eod_peak = st.balance + st.payouts_total + rng.choice([0.0, 100.0, 450.0, 900.0, 1_500.0])
    return st


POLICIES = {"A-round9": ("A", T58_POLICY["A"]), "B-round9": ("B", T58_POLICY["B"]), "A-round6": ("A", ROUND6_A), "B-round4": ("B", ROUND4_B)}


@pytest.mark.parametrize("name", sorted(POLICIES))
@pytest.mark.parametrize("funded", [False, True])
@pytest.mark.parametrize("pace", [0.0, 0.6])
def test_runtime_governor_equals_the_research_policy(name, funded, pace):
    obj, base = POLICIES[name]
    P = dict(base, pace_c=pace)
    cfg = research_governor(obj, P)
    rng = random.Random(f"{name}{funded}{pace}")
    sized = skipped = 0
    for _ in range(3_000):
        st = random_state(rng, funded)
        open_risk, w, micro = rng.choice([0.0, 0.0, 200.0, 600.0]), rng.choice([0.25, 0.5, 1.0, 1.0]), rng.choice([None, 18.0, 60.0, 140.0, 320.0])
        want = reference(P, st, open_risk, w, micro)
        got = decide_risk(st, cfg, open_risk=open_risk, weight=w, micro_risk=micro)
        if want >= cfg.min_risk_dollars:
            assert got.allow and got.risk_dollars == pytest.approx(want, rel=1e-9, abs=1e-6), (name, funded, st.balance, st.floor, st.day_pnl, open_risk, w, micro, got)
            sized += 1
        else:
            assert not got.allow, (name, funded, want, got)
            skipped += 1
    assert sized > 300 and skipped > 20, "the random states must exercise both outcomes"


def test_round9_policies_are_flat_dollar_risk_with_day_stop_and_lock():
    """BOT-A: $450 a trade, funded or not, day stop $450. BOT-B: $250, day stop $450, stand down once the day is up $800."""
    for obj, risk, lock in (("A", 450.0, None), ("B", 250.0, 800.0)):
        cfg = research_governor(obj)
        assert (cfg.day_stop_dollars, cfg.fund_day_stop_dollars, cfg.eval_day_cap_dollars, cfg.fund_day_cap_dollars) == (450, 450, lock, lock)
        assert cfg.funded_mult == 1.0 and cfg.cushion_risk_frac is None and cfg.need_risk_mult is None and cfg.day_room is False and cfg.micro_floor_cush is None
        for phase in ("evaluation", "funded"):
            st = AccountState.fresh(AccountRulesLite(account_size=S0, profit_target=TARGET, loss_limit=MLL, soft_daily_limit=SOFT), phase=phase)
            d = decide_risk(st, cfg)
            assert d.allow and d.risk_dollars == pytest.approx(risk), (obj, phase)
            st.balance, st.day_start = st.day_start - 449.0, st.day_start
            assert decide_risk(st, cfg).allow                                   # $449 down: still trading
            st.balance = st.day_start - 450.0
            down = decide_risk(st, cfg)
            assert not down.allow and "day stop" in down.reason, (obj, phase)
            st.balance = st.day_start + 799.0
            assert decide_risk(st, cfg).allow
            st.balance = st.day_start + 800.0
            up = decide_risk(st, cfg)
            assert (not up.allow and "day cap" in up.reason) if lock else up.allow, (obj, phase)


def test_old_configs_keep_their_old_sizing():
    """A GovernorConfig that sets none of the research terms behaves exactly as before the port (day stop 40% of the soft limit, 0.9 caps)."""
    from app.bots.risk_governor import GovernorConfig
    st = AccountState.fresh()
    cfg = GovernorConfig(objective="A", base_risk_pct=1.0)
    d = decide_risk(st, cfg)
    assert d.allow and d.risk_dollars == pytest.approx(500.0)
    st.balance, st.day_start = st.day_start - 500.0, st.day_start
    assert not decide_risk(st, cfg).allow           # down $500 > 40% of $1,200
