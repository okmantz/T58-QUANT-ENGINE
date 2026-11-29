"""Closed-form formulas of the T58 Objective Performance Metrics document, section 8 (A1-A10, B1-B9, C1-C13) and 7.2.

Every function here is PURE (no I/O, no globals) and takes plain floats / numpy arrays. Closed forms are SCREENING approximations
(static buffer, Gaussian independent days, continuous monitoring): the Monte Carlo with the real rule engine decides, exactly as the
document says. ``tests/objective_engine/test_mathkit_pdf_examples.py`` reproduces every worked example in the document to its printed
precision, so a refactor that breaks a formula fails a test.

Units: dollars and dollars per DAY unless a name says otherwise. ``L`` is a POSITIVE average loss. ``T`` is the evaluation profit target
and ``D`` the drawdown buffer.
"""
from __future__ import annotations

import math
from typing import Iterable, Optional, Sequence

import numpy as np

EULER_GAMMA = 0.5772156649015329
TRADING_DAYS_PER_YEAR = 252
TRADING_DAYS_PER_MONTH = 21
Z_ONE_SIDED_95 = 1.6448536269514722
Z_ONE_SIDED_90 = 1.2815515655446004


# ------------------------------------------------------------------------------------------------------------- normal distribution
def norm_cdf(x: float) -> float:
    return 0.5 * math.erfc(-float(x) / math.sqrt(2.0))


def norm_ppf(p: float) -> float:
    """Inverse normal CDF (Acklam's rational approximation plus one Halley refinement: error < 1e-12 on (1e-12, 1 - 1e-12))."""
    p = float(p)
    if not (0.0 < p < 1.0):
        if p == 0.0:
            return -math.inf
        if p == 1.0:
            return math.inf
        raise ValueError("p must lie in [0, 1]")
    a = (-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00)
    b = (-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01, -1.328068155288572e+01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00)
    plow = 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        x = (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    elif p <= 1 - plow:
        q = p - 0.5
        r = q * q
        x = (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
    else:
        q = math.sqrt(-2 * math.log(1 - p))
        x = -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    e = norm_cdf(x) - p
    u = e * math.sqrt(2 * math.pi) * math.exp(x * x / 2)
    return x - u / (1 + x * u / 2)


def _norm_cdf_arr(x: np.ndarray) -> np.ndarray:
    from math import erf
    return 0.5 * (1.0 + np.vectorize(erf)(np.asarray(x, dtype=float) / math.sqrt(2.0)))


# ------------------------------------------------------------------------------------------------------------------- Objective A
def k_exponent(mu_d: float, sigma_d: float) -> float:
    """k = 2 mu / sigma^2 (1/dollar), section 8.1."""
    return 2.0 * float(mu_d) / (float(sigma_d) ** 2) if sigma_d > 0 else 0.0


def pass_probability_closed(mu_d: float, sigma_d: float, T: float, D: float) -> float:
    """A1: P_pass = (1 - e^{-kD}) / (1 - e^{-k(T+D)}); the zero-drift limit is D / (T + D). Static buffer, Gaussian days."""
    if T <= 0 or D <= 0:
        raise ValueError("T and D must be positive")
    if sigma_d <= 0:
        return 1.0 if mu_d > 0 else (D / (T + D) if mu_d == 0 else 0.0)
    k = k_exponent(mu_d, sigma_d)
    if abs(k) * (T + D) < 1e-9:
        return D / (T + D)
    # numerically safe for large |k|: rewrite with expm1
    num = -math.expm1(-k * D)
    den = -math.expm1(-k * (T + D))
    if den == 0.0:
        return D / (T + D)
    return max(0.0, min(1.0, num / den))


def expected_days_to_exit(mu_d: float, sigma_d: float, T: float, D: float, d_min: int = 0) -> float:
    """A2: E[tau] = (P T - (1-P) D) / mu ; zero drift T D / sigma^2 ; days to pass = max(tau, d_min)."""
    if sigma_d <= 0 and mu_d == 0:
        return math.inf
    p = pass_probability_closed(mu_d, sigma_d, T, D)
    if abs(mu_d) < 1e-12:
        tau = T * D / (sigma_d ** 2)
    else:
        tau = (p * T - (1.0 - p) * D) / mu_d
    return max(float(tau), float(d_min))


def expectancy(W: float, G: float, L: float) -> float:
    """A3: E = W G - (1 - W) L (G, L NET of costs, L positive)."""
    return W * G - (1.0 - W) * L


def payoff_ratio(G: float, L: float) -> float:
    return G / L if L > 0 else math.inf


def breakeven_win_rate(RR: float) -> float:
    """A4: W_BE = 1 / (1 + RR)."""
    return 1.0 / (1.0 + RR)


def profit_factor(net_pnls: Iterable[float]) -> float:
    """A5: sum of net wins / |sum of net losses|. inf when there are wins and no losses, 0 when there are no wins."""
    a = np.asarray(list(net_pnls), dtype=float)
    gp = float(a[a > 0].sum())
    gl = float(-a[a < 0].sum())
    if gl == 0.0:
        return math.inf if gp > 0 else 0.0
    return gp / gl


def max_drawdown(equity: Sequence[float]) -> dict:
    """A6 / C6: max peak-to-trough on a bar-marked equity path. Returns dollars and a fraction of the peak."""
    e = np.asarray(equity, dtype=float)
    if e.size == 0:
        return {"mdd_dollars": 0.0, "mdd_frac": 0.0, "peak_index": 0, "trough_index": 0}
    peak = np.maximum.accumulate(e)
    dd = peak - e
    i = int(np.argmax(dd))
    j = int(np.argmax(e[: i + 1])) if i >= 0 else 0
    frac = np.where(peak > 0, dd / np.where(peak > 0, peak, 1.0), 0.0)
    return {"mdd_dollars": float(dd.max()), "mdd_frac": float(frac.max()), "peak_index": j, "trough_index": i}


def daily_loss_breach_probability(p_day: float, n_days: int) -> float:
    """A7: P_DLL = 1 - (1 - p_day)^n_days."""
    return 1.0 - (1.0 - float(p_day)) ** int(n_days)


def daily_loss_breach_gaussian(L_d: float, sigma_d: float, mu_d: float = 0.0) -> float:
    """A7 sanity check: p_day ~ 2 Phi(-L_d / sigma_d) (zero-mean, continuous-monitoring reflection bound)."""
    if sigma_d <= 0:
        return 0.0
    return 2.0 * norm_cdf(-float(L_d) / float(sigma_d))


def dlx(daily_losses: Sequence[float], L_d: float, q: float = 0.99) -> float:
    """A7: DLX = q99(daily intraday-marked loss) / L_d. ``daily_losses`` are POSITIVE loss magnitudes (0 on up days)."""
    a = np.asarray(daily_losses, dtype=float)
    if a.size == 0 or L_d <= 0:
        return 0.0
    return float(np.quantile(np.maximum(a, 0.0), q)) / float(L_d)


def dlx_gaussian(mu_d: float, sigma_d: float, L_d: float, q: float = 0.99) -> float:
    """DLX under a Gaussian day: (z_q sigma - mu) / L_d."""
    return (norm_ppf(q) * sigma_d - mu_d) / L_d


def mc_rate(successes: int, paths: int) -> dict:
    """A8: p-hat and its simulation standard error (noise only, never an interval for the strategy's true edge)."""
    p = successes / paths if paths else 0.0
    se = math.sqrt(p * (1 - p) / paths) if paths else 0.0
    return {"p": p, "se": se, "sim_interval_95": 1.96 * se}


def attempt_cost(C_fixed: float, c_m: float, expected_days: float) -> float:
    """A9: C_attempt = C_fixed + c_m * E[tau] / 21 (monthly fee accrues on trading days)."""
    return float(C_fixed) + float(c_m) * float(expected_days) / TRADING_DAYS_PER_MONTH


def roes(p_pass: float, V_f: float, C_fixed: float, c_m: float, expected_days: float) -> dict:
    """A9: ROES = P_pass V_f / C_attempt and C_pass = C_attempt / P_pass."""
    c_att = attempt_cost(C_fixed, c_m, expected_days)
    r = (p_pass * V_f / c_att) if c_att > 0 else math.inf
    c_pass = (c_att / p_pass) if p_pass > 0 else math.inf
    return {"roes": r, "c_attempt": c_att, "c_pass": c_pass}


def average_win_streak(is_win: Sequence[bool]) -> float:
    """A10: winning trades / winning runs (an unbroken sequence of wins is one run)."""
    w = np.asarray(list(is_win), dtype=bool)
    if not w.any():
        return 0.0
    runs = int(w[0]) + int(np.sum(w[1:] & ~w[:-1]))
    return float(w.sum()) / runs


def expected_win_streak_iid(W: float) -> float:
    return 1.0 / (1.0 - W) if W < 1 else math.inf


def mfe_capture(win_pnls: Sequence[float], win_mfes: Sequence[float]) -> float:
    """A10: sum(realised wins) / sum(MFE of those wins)."""
    p = float(np.sum(win_pnls))
    m = float(np.sum(win_mfes))
    return p / m if m > 0 else 0.0


def min_edge_for_target(p_target: float, sigma_d: float, T: float, D: float) -> float:
    """The smallest daily edge mu with closed-form P_pass >= p_target (section 3 table). Bisection; 0 when p_target <= D/(T+D)."""
    base = D / (T + D)
    if p_target <= base:
        return 0.0
    lo, hi = 0.0, 10.0 * sigma_d
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if pass_probability_closed(mid, sigma_d, T, D) >= p_target:
            hi = mid
        else:
            lo = mid
    return hi


def pass_floor(C_attempt: float, V_f: float, M: float = 3.0, base: float = 0.35) -> float:
    """7.2: P_pass lower bound >= max(0.35, M * C_attempt / V_f)."""
    return max(base, M * C_attempt / V_f) if V_f > 0 else 1.0


def daily_breach_cap(P_max: float, n_days: int) -> float:
    """7.2: p_day,max = 1 - (1 - P_max)^(1/n)."""
    return 1.0 - (1.0 - P_max) ** (1.0 / n_days)


def live_interval_halfwidth(p: float, n: int, z: float = 1.96) -> float:
    """Section 11 item 10: 20 live attempts give ~ +/-22 points on a 50% rate."""
    return z * math.sqrt(p * (1 - p) / n)


# ------------------------------------------------------------------------------------------------------------------- Objective B
def first_payout_probability_closed(mu_d: float, sigma_d: float, D: float, P_th: float) -> float:
    """B1: P_FP ~ (1 - e^{-kD}) / (1 - e^{-k(P_th + D)}) (balance threshold only; the MC adds day counts and consistency)."""
    return pass_probability_closed(mu_d, sigma_d, P_th, D)


def expected_days_first_payout(mu_d: float, sigma_d: float, D: float, P_th: float, d_elig: int = 0) -> float:
    """B2: E[tau_FP] = (P_FP P_th - (1 - P_FP) D) / mu ; days to payout = max(tau, d_elig). Expected days to exit by payout OR breach."""
    return expected_days_to_exit(mu_d, sigma_d, P_th, D, d_min=d_elig)


def net_withdrawable_profit(balance: float, balance_floor: float, cap: Optional[float], split: float, withdrawal_fee: float) -> dict:
    """B3: NWP = s * min(max(0, B - B_floor), Cap) - F_w. ``split`` is a fraction (0.9). Returns gross withdrawal and net cash."""
    eligible = max(0.0, float(balance) - float(balance_floor))
    gross = min(eligible, float(cap)) if cap is not None else eligible
    nwp = float(split) * gross - float(withdrawal_fee) if gross > 0 else 0.0
    return {"eligible": eligible, "gross_withdrawal": gross, "nwp": nwp}


def payout_buffer_after(buffer_before: float, gross_withdrawal: float) -> float:
    """B3 'Buffer effect': with a locked loss line a payout lowers the buffer by the amount withdrawn."""
    return float(buffer_before) - float(gross_withdrawal)


def survival_closed(t: float, mu_d: float, sigma_d: float, D: float) -> float:
    """B4: S(t) = Phi((D + mu t)/(sigma sqrt t)) - e^{-kD} Phi((mu t - D)/(sigma sqrt t)); static buffer, t in trading days."""
    if t <= 0:
        return 1.0
    if sigma_d <= 0:
        return 1.0 if mu_d * t > -D else 0.0
    k = k_exponent(mu_d, sigma_d)
    st = sigma_d * math.sqrt(t)
    a = norm_cdf((D + mu_d * t) / st)
    b = norm_cdf((mu_d * t - D) / st)
    # e^{-kD} can overflow for very negative drift; the product with Phi(...) -> 0 there, so clamp the exponent
    ex = math.exp(min(-k * D, 700.0))
    return max(0.0, min(1.0, a - ex * b))


def payout_cycle_probabilities(p_fp: float, p_c: float, cycles: int) -> dict:
    """B6: P_j = P_FP p_c^{j-1}; E[N] = P_FP (1 - p_c^J) / (1 - p_c)."""
    probs = [p_fp * (p_c ** (j - 1)) for j in range(1, cycles + 1)]
    en = p_fp * (1 - p_c ** cycles) / (1 - p_c) if p_c != 1 else p_fp * cycles
    return {"p_j": probs, "expected_payouts": en}


def payout_frequency_per_month(expected_payouts_in_horizon: float, horizon_days: float) -> float:
    """B6: f = E[N_H] / (H / 21)."""
    return expected_payouts_in_horizon / (horizon_days / TRADING_DAYS_PER_MONTH)


def risk_adjusted_return_b(expected_net_payouts: float, account_cost: float) -> float:
    """B7: RAR_B = (E[sum NWP_H] - C_acct) / C_acct."""
    return (expected_net_payouts - account_cost) / account_cost if account_cost > 0 else math.inf


def ruin_probability(mu_d: float, sigma_d: float, D_post: float) -> float:
    """B9: R = exp(-2 mu D_post / sigma^2), valid for mu > 0 over an unlimited horizon; 1.0 when mu <= 0."""
    if mu_d <= 0:
        return 1.0
    if sigma_d <= 0:
        return 0.0
    return math.exp(-2.0 * mu_d * D_post / (sigma_d ** 2))


def ruin_cap_product(R_max: float) -> float:
    """7.2: (mu/sigma)(D_post/sigma) >= ln(1/R_max)/2  (0.69 for R_max = 25%)."""
    return math.log(1.0 / R_max) / 2.0


# ------------------------------------------------------------------------------------------------------------------- Objective C
def net_profit(gross: Sequence[float], commission: Sequence[float], fees: Sequence[float], slippage: Sequence[float]) -> float:
    """C1: NP = sum(g - comm - fee - slip)."""
    return float(np.sum(gross) - np.sum(commission) - np.sum(fees) - np.sum(slippage))


def stressed_profit_factor(gross_profit: float, gross_loss: float, avg_cost: float, n_wins: int, n_losses: int, m: float) -> float:
    """C3: PF(m) = (GP - (m-1) c N_w) / (GL + (m-1) c N_l); GP, GL net (GL positive)."""
    num = gross_profit - (m - 1.0) * avg_cost * n_wins
    den = gross_loss + (m - 1.0) * avg_cost * n_losses
    if den <= 0:
        return math.inf if num > 0 else 0.0
    return num / den


def sharpe_daily(daily_returns: Sequence[float], rf_daily: float = 0.0) -> float:
    a = np.asarray(daily_returns, dtype=float)
    if a.size < 2:
        return 0.0
    s = float(a.std(ddof=1))
    return float((a.mean() - rf_daily) / s) if s > 0 else 0.0


def annualize_sharpe(sr_daily: float) -> float:
    return sr_daily * math.sqrt(TRADING_DAYS_PER_YEAR)


def sharpe_t_stat(sr_daily: float, n_days: int) -> float:
    """C4: t = SR_d sqrt(n)."""
    return sr_daily * math.sqrt(n_days)


def min_days_for_sharpe(sr_daily: float, z: float = Z_ONE_SIDED_95) -> float:
    """C4 / 7.2: n_min = (z / SR_d)^2  (z = 1.645; SR_d = 0.10 -> 271 days)."""
    if sr_daily <= 0:
        return math.inf
    return (z / sr_daily) ** 2


def sortino(returns: Sequence[float], mar: float = 0.0, annualize: bool = False) -> float:
    """C5: (mean - MAR) / DD, DD = sqrt(mean(min(0, r - MAR)^2)) over ALL n observations."""
    a = np.asarray(returns, dtype=float)
    if a.size == 0:
        return 0.0
    dd = math.sqrt(float(np.mean(np.minimum(0.0, a - mar) ** 2)))
    if dd == 0:
        return math.inf if a.mean() > mar else 0.0
    s = (float(a.mean()) - mar) / dd
    return s * math.sqrt(TRADING_DAYS_PER_YEAR) if annualize else s


def cagr(equity_end: float, equity_start: float, n_days: int) -> float:
    """C8: (E_end/E_start)^(252/n) - 1."""
    if equity_start <= 0 or n_days <= 0 or equity_end <= 0:
        return -1.0 if equity_end <= 0 else 0.0
    return (equity_end / equity_start) ** (TRADING_DAYS_PER_YEAR / n_days) - 1.0


def return_on_capital(np_dollars: float, K: float, n_days: int) -> float:
    """C9: RoC = NP / K * 252 / n_days."""
    return np_dollars / K * (TRADING_DAYS_PER_YEAR / n_days) if K > 0 and n_days > 0 else 0.0


def recovery_factor(np_dollars: float, mdd_dollars: float) -> float:
    """C10: NP / MDD$ (equals Calmar on a one-year window)."""
    return np_dollars / mdd_dollars if mdd_dollars > 0 else (math.inf if np_dollars > 0 else 0.0)


def calmar(annualized_net_return: float, mdd_frac: float) -> float:
    """C7: annualized net return / MDD, same window and units (both fractions of capital)."""
    if mdd_frac <= 0:
        return math.inf if annualized_net_return > 0 else 0.0
    return annualized_net_return / mdd_frac


def expected_max_sharpe(n_trials: int, sr_var: float) -> float:
    """SR_0 of the Deflated Sharpe: sqrt(V) [ (1-g) Phi^-1(1 - 1/N) + g Phi^-1(1 - 1/(N e)) ]. N <= 1 -> 0 (no deflation)."""
    n = int(n_trials)
    if n <= 1:
        return 0.0
    sd = math.sqrt(max(sr_var, 0.0))
    return sd * ((1.0 - EULER_GAMMA) * norm_ppf(1.0 - 1.0 / n) + EULER_GAMMA * norm_ppf(1.0 - 1.0 / (n * math.e)))


def deflated_sharpe(sr_hat: float, T_obs: int, skew: float, kurt: float, n_trials: int, sr_var: float) -> dict:
    """C11 (Bailey & Lopez de Prado 2014). ``sr_hat`` is the DAILY Sharpe, ``kurt`` the raw kurtosis (3 for a normal), ``sr_var`` the
    variance of the trials' Sharpe ratios. Returns DSR (a probability), SR_0 and the z statistic."""
    sr0 = expected_max_sharpe(n_trials, sr_var)
    denom_sq = 1.0 - skew * sr_hat + (kurt - 1.0) / 4.0 * sr_hat ** 2
    if T_obs < 2 or denom_sq <= 0:
        return {"dsr": 0.0, "sr0": sr0, "z": float("nan"), "n_trials": int(n_trials)}
    z = (sr_hat - sr0) * math.sqrt(T_obs - 1) / math.sqrt(denom_sq)
    return {"dsr": norm_cdf(z), "sr0": sr0, "z": z, "n_trials": int(n_trials)}


def probabilistic_sharpe(sr_hat: float, T_obs: int, skew: float, kurt: float, sr_benchmark: float = 0.0) -> float:
    """PSR: DSR with SR_0 = benchmark (N = 1)."""
    denom_sq = 1.0 - skew * sr_hat + (kurt - 1.0) / 4.0 * sr_hat ** 2
    if T_obs < 2 or denom_sq <= 0:
        return 0.0
    return norm_cdf((sr_hat - sr_benchmark) * math.sqrt(T_obs - 1) / math.sqrt(denom_sq))


def walk_forward_efficiency(oos_annual_return: float, is_annual_return: float) -> float:
    """C12: WFE = annualised OOS net return / annualised IS net return."""
    if is_annual_return <= 0:
        return 0.0
    return oos_annual_return / is_annual_return


def exposure(bars_in_position: float, total_bars: float) -> float:
    """C13: bars in a position / total bars."""
    return bars_in_position / total_bars if total_bars else 0.0


def positive_month_share(monthly_net: Sequence[float]) -> float:
    a = np.asarray(monthly_net, dtype=float)
    return float((a > 0).mean()) if a.size else 0.0


def skew_kurtosis(x: Sequence[float]) -> tuple:
    """Sample skewness and RAW kurtosis (normal = 3) of a series."""
    a = np.asarray(x, dtype=float)
    if a.size < 4:
        return 0.0, 3.0
    m = a.mean()
    s = a.std(ddof=0)
    if s == 0:
        return 0.0, 3.0
    z = (a - m) / s
    return float(np.mean(z ** 3)), float(np.mean(z ** 4))


def min_days_required(objective: str, sr_daily: Optional[float] = None) -> int:
    """Section 7.1 minimum trading days: A 250, B 500, C max(750, (1.645/SR_d)^2)."""
    o = str(objective).upper()
    if o == "A":
        return 250
    if o == "B":
        return 500
    n = 750
    if sr_daily and sr_daily > 0:
        n = max(n, math.ceil(min_days_for_sharpe(sr_daily)))
    return int(n)


MIN_TRADES = {"A": 250, "B": 300, "C": 500}
COST_STRESS = {"A": 1.5, "B": 1.5, "C": 2.0}
