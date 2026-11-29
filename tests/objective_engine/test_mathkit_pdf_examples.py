"""Every worked example in the T58 Objective Metrics document (sections 3, 7.2, 8, 10.4), reproduced to the printed precision."""
import math

import pytest

from app.objective_engine import mathkit as M

T, D = 3000.0, 2000.0


def test_normal_cdf_ppf_roundtrip():
    for p in (1e-9, 1e-4, 0.01, 0.1, 0.5, 0.9, 0.975, 0.99, 1 - 1e-9):
        assert M.norm_cdf(M.norm_ppf(p)) == pytest.approx(p, rel=1e-8, abs=1e-12)
    assert M.norm_ppf(0.975) == pytest.approx(1.959964, abs=1e-6)
    assert M.norm_ppf(0.95) == pytest.approx(1.644854, abs=1e-6)


# ---- A ---------------------------------------------------------------------------------------------------------------
def test_a1_zero_edge_baseline_is_40_percent():
    assert M.pass_probability_closed(0.0, 400.0, T, D) == pytest.approx(0.40)
    # D >= T: zero-edge strategy already clears 50%
    assert M.pass_probability_closed(0.0, 400.0, 2000.0, 3000.0) == pytest.approx(0.60)


def test_a1_sprinter_689():
    k = M.k_exponent(40, 400)
    assert k == pytest.approx(0.0005)
    assert k * D == pytest.approx(1.0) and k * (T + D) == pytest.approx(2.5)
    assert M.pass_probability_closed(40, 400, T, D) == pytest.approx(0.6886, abs=5e-4)


def test_a1_grinder_988():
    assert M.pass_probability_closed(25, 150, T, D) == pytest.approx(0.988, abs=1e-3)


def test_min_edge_table_section3():
    # P_pass 50% -> $13/day, 60% -> $27/day, 70% -> $42/day at sigma 400
    assert M.min_edge_for_target(0.40, 400, T, D) == 0.0
    assert M.min_edge_for_target(0.50, 400, T, D) == pytest.approx(13, abs=1.0)
    assert M.min_edge_for_target(0.60, 400, T, D) == pytest.approx(27, abs=1.0)
    assert M.min_edge_for_target(0.70, 400, T, D) == pytest.approx(42, abs=1.0)


def test_a2_expected_days_sprinter_361():
    assert M.expected_days_to_exit(40, 400, T, D) == pytest.approx(36.1, abs=0.1)
    assert M.expected_days_to_exit(0.0, 400, T, D) == pytest.approx(T * D / 400 ** 2)
    assert M.expected_days_to_exit(40, 400, T, D, d_min=60) == 60.0


def test_a2_grinder_118():
    assert M.expected_days_to_exit(25, 150, T, D) == pytest.approx(118, abs=1.0)


def test_a3_a4_a5():
    assert M.expectancy(0.5, 220, 180) == pytest.approx(20.0)
    rr = M.payoff_ratio(220, 180)
    assert rr == pytest.approx(1.2222, abs=1e-3)
    assert M.breakeven_win_rate(rr) == pytest.approx(0.45, abs=1e-3)
    pnls = [220.0] * 50 + [-180.0] * 50
    assert M.profit_factor(pnls) == pytest.approx(11000 / 9000)
    assert sum(pnls) == 2000


def test_a6_max_drawdown_example():
    r = M.max_drawdown([50000, 51200, 50500, 52000, 50900])
    assert r["mdd_dollars"] == 1100.0
    assert r["mdd_frac"] == pytest.approx(1100 / 52000, abs=1e-6)
    assert round(r["mdd_frac"] * 100, 1) == 2.1


def test_a7_daily_loss():
    assert M.daily_loss_breach_probability(0.01, 30) == pytest.approx(0.2603, abs=5e-4)
    assert M.daily_loss_breach_gaussian(1000, 400) == pytest.approx(0.0124, abs=5e-4)
    # DLX: q99 daily loss = 2.326*400 - 40 = 890 ; /1500 = 0.59
    assert M.dlx_gaussian(40, 400, 1500) == pytest.approx(0.59, abs=0.005)


def test_a8_mc_rate():
    r = M.mc_rate(6900, 10000)
    assert r["p"] == 0.69 and r["se"] == pytest.approx(0.0046, abs=1e-4) and r["sim_interval_95"] == pytest.approx(0.009, abs=1e-3)


def test_a9_roes_sprinter_53():
    out = M.roes(0.6886, 2000, 0, 150, 36.1)
    assert round(out["roes"], 1) == 5.3
    assert out["c_attempt"] == pytest.approx(258, abs=1.0)
    assert out["roes"] == pytest.approx(5.3, abs=0.05)
    assert out["c_pass"] == pytest.approx(374, abs=2.0)


def test_a9_roes_grinder_24():
    # full-precision chain (the document prints 118 days / ROES 2.4 / $840 / $850 after rounding)
    p = M.pass_probability_closed(25, 150, T, D)
    out = M.roes(p, 2000, 0, 150, M.expected_days_to_exit(25, 150, T, D))
    assert out["c_attempt"] == pytest.approx(840, abs=1.0)
    assert out["c_pass"] == pytest.approx(850, abs=1.0)
    assert round(out["roes"], 1) == 2.4 and out["roes"] < 3.0


def test_a10_streak_and_mfe_capture():
    seq = [True, True, False, True, True, True, False, False, True, False]   # W W L W W W L L W L
    assert M.average_win_streak(seq) == pytest.approx(2.0)
    assert M.mfe_capture([450, 300, 250], [600, 400, 500]) == pytest.approx(1000 / 1500)
    assert M.expected_win_streak_iid(0.5) == pytest.approx(2.0)


def test_section_7_2_thresholds():
    assert M.pass_floor(258, 2000) == pytest.approx(0.387, abs=1e-3)           # max(0.35, 3*258/2000)
    assert M.pass_floor(100, 2000) == 0.35
    assert M.daily_breach_cap(0.10, 20) == pytest.approx(0.0053, abs=1e-4)
    assert M.daily_breach_cap(0.15, 90) == pytest.approx(0.0018, abs=1e-4)
    assert M.ruin_cap_product(0.25) == pytest.approx(0.693, abs=1e-3)
    assert M.live_interval_halfwidth(0.5, 20) == pytest.approx(0.219, abs=2e-3)


# ---- B ---------------------------------------------------------------------------------------------------------------
def test_b1_b2_grinder_first_payout():
    p = M.first_payout_probability_closed(25, 150, D, 2500)
    assert p == pytest.approx(0.988, abs=1e-3)
    assert M.expected_days_first_payout(25, 150, D, 2500) == pytest.approx(97.9, abs=0.5)


def test_b3_nwp_example():
    r = M.net_withdrawable_profit(53400, 50500, 2000, 0.90, 25)
    assert r["eligible"] == 2900 and r["gross_withdrawal"] == 2000 and r["nwp"] == pytest.approx(1775.0)
    assert M.payout_buffer_after(4500, 2000) == 2500
    assert M.net_withdrawable_profit(50100, 50500, 2000, 0.9, 25)["nwp"] == 0.0


def test_b4_survival_table():
    assert M.survival_closed(30, 40, 400, D) == pytest.approx(0.796, abs=2e-3)
    assert M.survival_closed(60, 40, 400, D) == pytest.approx(0.719, abs=2e-3)
    assert M.survival_closed(90, 40, 400, D) == pytest.approx(0.686, abs=2e-3)
    assert M.survival_closed(30, 25, 150, D) == pytest.approx(0.999, abs=2e-3)
    assert M.survival_closed(60, 25, 150, D) == pytest.approx(0.995, abs=2e-3)
    assert M.survival_closed(90, 25, 150, D) == pytest.approx(0.992, abs=2e-3)


def test_b6_cycle_example():
    r = M.payout_cycle_probabilities(0.55, 0.70, 5)
    assert r["expected_payouts"] == pytest.approx(1.53, abs=0.01)
    assert r["expected_payouts"] * 1775 == pytest.approx(2707, abs=15)
    assert M.payout_frequency_per_month(1.53, 120) == pytest.approx(0.27, abs=0.005)


def test_b7_rar():
    assert M.risk_adjusted_return_b(2707, 1200) == pytest.approx(1.26, abs=0.01)


def test_b9_ruin():
    assert M.ruin_probability(40, 400, 2000) == pytest.approx(math.exp(-1), abs=1e-6)
    assert M.ruin_probability(25, 150, 2000) == pytest.approx(0.012, abs=1e-3)
    assert M.ruin_probability(-5, 150, 2000) == 1.0


# ---- C ---------------------------------------------------------------------------------------------------------------
def test_c1_net_profit():
    assert M.net_profit([12400], [540], [60], [1200]) == pytest.approx(10600)


def test_c3_stressed_pf():
    assert M.stressed_profit_factor(25000, 14400, 0, 60, 60, 1) == pytest.approx(1.736, abs=1e-3)
    assert M.stressed_profit_factor(25000, 14400, 15, 60, 60, 2) == pytest.approx(24100 / 15300, abs=1e-6)
    assert round(M.stressed_profit_factor(25000, 14400, 15, 60, 60, 2), 2) == 1.58


def test_c4_sharpe():
    sr_d = 0.0005 / 0.005
    assert sr_d == pytest.approx(0.10)
    assert M.annualize_sharpe(sr_d) == pytest.approx(1.587, abs=2e-3)
    assert M.sharpe_t_stat(sr_d, 250) == pytest.approx(1.58, abs=0.01)
    assert M.min_days_for_sharpe(0.10) == pytest.approx(270.6, abs=0.2)
    assert math.ceil(M.min_days_for_sharpe(0.10)) == 271
    assert math.ceil(M.min_days_for_sharpe(1.0 / math.sqrt(252))) in (682, 683)    # SR_d=0.063 -> 682


def test_c5_sortino():
    r = [0.010, -0.005, 0.008, -0.010, 0.002]
    assert M.sortino(r) == pytest.approx(0.20, abs=0.005)
    assert M.sortino(r, annualize=True) == pytest.approx(3.17, abs=0.06)


def test_c6_c7_c8_c9_c10():
    r = M.max_drawdown([100000, 130000, 104000, 150000, 127500])
    assert r["mdd_frac"] == pytest.approx(0.20)
    assert M.calmar(0.212, 0.07) == pytest.approx(3.03, abs=0.01)
    assert M.cagr(148000, 100000, 378) == pytest.approx(0.299, abs=1e-3)
    assert M.return_on_capital(10600, 50000, 252) == pytest.approx(0.212)
    assert M.recovery_factor(10600, 3500) == pytest.approx(3.03, abs=0.01)


def test_c11_dsr_example():
    out = M.deflated_sharpe(0.10, 750, -0.5, 6.0, 100, 0.03 ** 2)
    assert out["sr0"] == pytest.approx(0.076, abs=1e-3)
    assert out["z"] == pytest.approx(0.64, abs=0.02)
    assert out["dsr"] == pytest.approx(0.74, abs=0.01)
    assert out["dsr"] < 0.95
    # N = 1 means no deflation
    assert M.deflated_sharpe(0.10, 750, 0.0, 3.0, 1, 1e-4)["sr0"] == 0.0


def test_c12_c13():
    assert M.walk_forward_efficiency(0.16, 0.28) == pytest.approx(0.571, abs=1e-3)
    assert M.exposure(1260, 6300) == pytest.approx(0.20)
    assert M.positive_month_share([1] * 9 + [-1] * 3) == pytest.approx(0.75)


def test_min_days_required_table():
    assert M.min_days_required("A") == 250 and M.min_days_required("B") == 500
    assert M.min_days_required("C") == 750
    assert M.min_days_required("C", sr_daily=0.05) == 1083      # (1.645/0.05)^2 = 1082.4 -> 1083


def test_scorecard_a_sprinter_vs_grinder_closed_form():
    # 10.4: A verdict differs only through ROES (Sprinter 5.3 pass, Grinder 2.4 fail) although the Grinder's P_pass is near certain
    sp = M.roes(M.pass_probability_closed(40, 400, T, D), 2000, 0, 150, M.expected_days_to_exit(40, 400, T, D))
    gr = M.roes(M.pass_probability_closed(25, 150, T, D), 2000, 0, 150, M.expected_days_to_exit(25, 150, T, D))
    assert sp["roes"] >= 3.0 > gr["roes"]
    # B: ruin gate
    assert M.ruin_probability(40, 400, D) > 0.25 > M.ruin_probability(25, 150, D)
