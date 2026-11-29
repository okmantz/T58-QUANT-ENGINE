"""Rule engines for Objective A (evaluation) and Objective B (funded account with payouts).

Both run on DAY RECORDS (``daypath.DayPaths``) and are vectorised across paths. A "path" is a row of day indices into the record set: a
real historical sequence (replay) or a day-block bootstrap draw. The same engine runs both, as the document requires (section 11, step 4:
"Rule engine before Monte Carlo ... a large gap between the replay pass rate and the MC pass rate signals a model error").

Equity is measured RELATIVE to the start balance A0 (so the static loss line is ``-D``). Inside a day, with the day summary (close, high,
low, maxdd) relative to the day's opening equity ``e0``:

  static                 breach  e0 + low <= -D
  end-of-day trailing    line = max_closes - D (closes only) ;  breach  e0 + low <= line
  intraday trailing      line = max_intraday_high - D ;          breach  e0 + low <= hwm_prev - D   OR   maxdd >= D
  trailing + lock        the line stops rising at ``trail_lock_level`` (e.g. the start balance); for the intraday case the combined test
                         is applied conservatively (``maxdd >= D`` AND ``e0 + low <= lock``), which can only over-state a breach.

The intraday-trailing test is EXACT for the day summary: either the day's low reaches the line carried in from before the day, or the
day's own peak-to-trough fall is at least D (the line is lifted by the day's own peak and then tested).

Daily loss: ``low <= -L_d`` (equity measured from the day's open). ``daily_loss_action == "fail"`` ends the account; ``"lock_day"`` caps the
day's result at ``-L_d`` and trading resumes next session.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from .daypath import DayPaths
from .firm import FirmProfile

RUNNING, PASS, FAIL_DD, FAIL_DAILY, FAIL_TIMEOUT, CENSORED, FAIL_RULE, TRUNCATED = 0, 1, 2, 3, 4, 5, 6, 7
CODE_NAMES = {RUNNING: "running", PASS: "pass", FAIL_DD: "drawdown breach", FAIL_DAILY: "daily-loss breach", FAIL_TIMEOUT: "timeout",
              CENSORED: "unresolved at horizon", FAIL_RULE: "rule violation", TRUNCATED: "history ended"}


@dataclass
class EvalOutcome:
    code: np.ndarray                 # (P,) outcome code
    exit_day: np.ndarray             # (P,) number of sessions elapsed at exit (horizon for censored)
    exit_active_days: np.ndarray     # (P,) active days at exit
    daily_breach: np.ndarray         # (P,) bool: a daily-loss breach occurred at any point in the attempt
    touched_target: np.ndarray       # (P,) bool: the target level was reached at any point
    final_balance: np.ndarray        # (P,) relative balance at exit
    horizon: int = 0

    @property
    def n(self) -> int:
        return int(self.code.size)

    def valid_mask(self) -> np.ndarray:
        return self.code != TRUNCATED

    def rate(self, code: int) -> float:
        v = self.valid_mask()
        return float((self.code[v] == code).mean()) if v.any() else 0.0

    def summary(self) -> dict:
        v = self.valid_mask()
        n = int(v.sum())
        c = self.code[v]
        if n == 0:
            return {"n": 0}
        passed = c == PASS
        return {"n": n, "p_pass": float(passed.mean()), "p_fail_dd": float((c == FAIL_DD).mean()), "p_fail_daily": float((c == FAIL_DAILY).mean()),
                "p_timeout": float((c == FAIL_TIMEOUT).mean()), "p_rule": float((c == FAIL_RULE).mean()), "p_unresolved": float((c == CENSORED).mean()),
                "p_daily_breach": float(self.daily_breach[v].mean()), "e_days_to_exit": float(self.exit_day[v].mean()),
                "median_days_to_pass": float(np.median(self.exit_day[v][passed])) if passed.any() else float("nan"),
                "p_blocked_after_target": float((self.touched_target[v] & ~passed).mean())}


def _lock_level(firm: FirmProfile) -> float:
    return firm.trail_lock_level if firm.trail_lock else np.inf


def _breach(firm: FirmProfile, e0, hwm, low, maxdd, pinned=None) -> np.ndarray:
    """``pinned`` (funded accounts only): rows whose first payout pinned the trailing line at its lock level -- the line no longer trails."""
    D = firm.drawdown
    t = firm.drawdown_type
    lo_eq = e0 + low
    if t == "static":
        return lo_eq <= -D
    lock = _lock_level(firm)
    line_prev = np.minimum(hwm - D, lock) if np.isfinite(lock) else hwm - D
    has_pin = pinned is not None and bool(np.any(pinned))
    if has_pin:
        line_prev = np.where(pinned, float(firm.trail_lock_level), line_prev)
    if t == "eod_trailing":
        return lo_eq <= line_prev
    # intraday trailing
    b = lo_eq <= line_prev
    if np.isfinite(lock):
        own = (maxdd >= D) & (lo_eq <= lock)
    else:
        own = maxdd >= D
    b |= (own & ~pinned) if has_pin else own
    return b


def _new_hwm(firm: FirmProfile, hwm, e0, high, bal):
    if firm.drawdown_type == "static":
        return hwm
    if firm.drawdown_type == "eod_trailing":
        return np.maximum(hwm, bal)
    return np.maximum(hwm, e0 + high)


def simulate_evaluation(days: DayPaths, idx: np.ndarray, firm: FirmProfile, *, horizon: Optional[int] = None,
                        valid_len: Optional[np.ndarray] = None) -> EvalOutcome:
    """Run the evaluation for every row of ``idx`` ((P, L) day indices). ``horizon`` caps the path length (default ``idx.shape[1]``).
    ``valid_len`` (optional, (P,)) marks how many days of each row exist in the real history (rolling-start replay); a row that is still
    unresolved when its history ends is ``TRUNCATED`` and excluded from every rate."""
    idx = np.asarray(idx, dtype=np.int64)
    P, L = idx.shape
    H = int(min(horizon or L, L))
    code = np.zeros(P, dtype=np.int8)
    exit_day = np.full(P, H, dtype=np.int32)
    exit_active = np.zeros(P, dtype=np.int32)
    dbreach = np.zeros(P, dtype=bool)
    touched = np.zeros(P, dtype=bool)
    bal = np.zeros(P)
    hwm = np.zeros(P)
    best = np.full(P, -np.inf)
    active = np.zeros(P, dtype=np.int32)
    T = firm.profit_target
    Ld = firm.daily_loss_limit
    d_min = int(firm.min_trading_days or 0)
    cap = firm.consistency_cap
    final_bal = np.zeros(P)
    alive = np.ones(P, dtype=bool)
    close_a, high_a, low_a, mdd_a, ntr_a, vio_a = days.close, days.high, days.low, days.maxdd, days.n_trades, days.violations
    for t in range(H):
        act = np.nonzero(alive)[0]
        if act.size == 0:
            break
        di = idx[act, t]
        c = close_a[di].copy(); h = high_a[di]; lo = low_a[di].copy(); dd = mdd_a[di]; nt = ntr_a[di]; vi = vio_a[di]
        e0 = bal[act]
        hw = hwm[act]
        step = t + 1
        # --- history ended before the path resolved
        if valid_len is not None:
            over = step > valid_len[act]
            if over.any():
                k = act[over]
                code[k] = TRUNCATED; alive[k] = False; exit_day[k] = step - 1; final_bal[k] = bal[k]
                keep = ~over
                act, c, h, lo, dd, nt, vi, e0, hw = act[keep], c[keep], h[keep], lo[keep], dd[keep], nt[keep], vi[keep], e0[keep], hw[keep]
                if act.size == 0:
                    continue
        # --- rule violations (contract cap, news window, flat-by-close): a rule breach fails the attempt regardless of P&L
        vio = vi > 0
        # --- daily loss limit, measured on the day's intraday-marked equity from the day's open
        dl_hit = np.zeros(act.size, dtype=bool)
        if Ld is not None:
            dl_hit = lo <= -Ld
            if dl_hit.any():
                dbreach[act[dl_hit]] = True
            if firm.daily_loss_action == "lock_day":
                c = np.where(dl_hit, np.minimum(c, -Ld), c)
                c = np.where(dl_hit, -Ld, c)
                lo = np.where(dl_hit, np.minimum(lo, -Ld), lo)
        dd_hit = _breach(firm, e0, hw, lo, dd)
        fail_daily = dl_hit & (firm.daily_loss_action == "fail")
        fail_dd = dd_hit & ~fail_daily
        fail_rule = vio & ~fail_daily & ~fail_dd
        failed = fail_daily | fail_dd | fail_rule
        if failed.any():
            k = act[failed]
            code[k] = np.where(fail_daily[failed], FAIL_DAILY, np.where(fail_dd[failed], FAIL_DD, FAIL_RULE))
            exit_day[k] = step; alive[k] = False; final_bal[k] = bal[k] + np.minimum(c[failed], 0.0)
            exit_active[k] = active[k] + (nt[failed] > 0)
        ok = ~failed
        if not ok.any():
            continue
        k = act[ok]
        c, h, nt, e0, hw = c[ok], h[ok], nt[ok], e0[ok], hw[ok]
        newbal = e0 + c
        bal[k] = newbal
        hwm[k] = _new_hwm(firm, hw, e0, h, newbal)
        best[k] = np.maximum(best[k], c)
        active[k] += (nt > 0)
        # --- target, minimum days, consistency
        reached = (newbal >= T) if firm.target_basis == "close" else ((e0 + h) >= T)
        touched[k] |= reached
        okd = active[k] >= d_min
        if cap is not None:
            tot = np.maximum(newbal, 1e-9)
            okc = best[k] <= cap * tot
        else:
            okc = np.ones(k.size, dtype=bool)
        passed = reached & okd & okc
        if passed.any():
            kp = k[passed]
            code[kp] = PASS; exit_day[kp] = step; alive[kp] = False; final_bal[kp] = bal[kp]; exit_active[kp] = active[kp]
        # --- time limit (trading days)
        if firm.max_days is not None and step >= firm.max_days:
            still = alive[k]
            if still.any():
                kt = k[still]
                code[kt] = FAIL_TIMEOUT; exit_day[kt] = step; alive[kt] = False; final_bal[kt] = bal[kt]; exit_active[kt] = active[kt]
    rest = alive
    if rest.any():
        code[rest] = CENSORED; final_bal[rest] = bal[rest]; exit_active[rest] = active[rest]
        exit_day[rest] = H
    return EvalOutcome(code, exit_day, exit_active, dbreach, touched, final_bal, H)


# ======================================================================================================================== funded
@dataclass
class FundedOutcome:
    breach_day: np.ndarray           # (P,) 1-based session of the breach, or 0 when the account survived the horizon
    breach_kind: np.ndarray          # (P,) 0 none, 2 drawdown, 3 daily loss
    payout_day: np.ndarray           # (P, K) session of each payout, 0 = none
    payout_gross: np.ndarray         # (P, K)
    payout_nwp: np.ndarray           # (P, K) net cash to the trader
    buffer_after: np.ndarray         # (P, K) distance from the balance to the loss line right after the payout (nan when none)
    daily_breach: np.ndarray         # (P,) bool any daily-loss breach (even under lock_day)
    daily_breach_by_90: np.ndarray   # (P,) bool a daily-loss breach within the first 90 sessions
    horizon: int
    final_balance: np.ndarray
    win_days: np.ndarray             # (P,) number of winning days observed (diagnostic)

    @property
    def n(self) -> int:
        return int(self.breach_day.size)

    def survival(self, t: int) -> float:
        b = self.breach_day
        return float(((b == 0) | (b > t)).mean())

    def n_payouts(self, H: Optional[int] = None) -> np.ndarray:
        d = self.payout_day
        if H is None:
            return (d > 0).sum(axis=1)
        return ((d > 0) & (d <= H)).sum(axis=1)

    def enp(self, H: int) -> float:
        d = self.payout_day
        return float(np.where((d > 0) & (d <= H), self.payout_nwp, 0.0).sum(axis=1).mean())

    def p_payout(self, k: int = 1, H: Optional[int] = None) -> float:
        return float((self.n_payouts(H) >= k).mean())

    def summary(self, H: int = 120) -> dict:
        n1 = self.n_payouts(H)
        paid = self.payout_day[:, 0] > 0
        first_days = self.payout_day[paid, 0]
        return {"n": self.n, "horizon": self.horizon, "p_first_payout": float(paid.mean()), "p_first_payout_H": self.p_payout(1, H),
                "p_two_plus_H": self.p_payout(2, H), "enp_H": self.enp(H), "S30": self.survival(30), "S60": self.survival(60), "S90": self.survival(90),
                "survival_horizon": self.survival(self.horizon), "median_days_to_first_payout": float(np.median(first_days)) if first_days.size else float("nan"),
                "e_payouts_H": float(n1.mean()), "p_daily_breach_90": float(self.daily_breach_by_90.mean())}


def simulate_funded(days: DayPaths, idx: np.ndarray, firm: FirmProfile, *, horizon: Optional[int] = None, max_payouts_recorded: int = 12) -> FundedOutcome:
    """Funded account from activation: loss line from the firm's drawdown type, daily limit, payouts under the firm's payout rules, and the
    SHRINKING BUFFER after every withdrawal (a withdrawal lowers the balance while a static / locked line stays put)."""
    idx = np.asarray(idx, dtype=np.int64)
    P, L = idx.shape
    H = int(min(horizon or L, L))
    K = int(max_payouts_recorded if firm.max_payouts is None else min(max_payouts_recorded, firm.max_payouts))
    breach_day = np.zeros(P, dtype=np.int32); breach_kind = np.zeros(P, dtype=np.int8)
    payout_day = np.zeros((P, K), dtype=np.int32); payout_gross = np.zeros((P, K)); payout_nwp = np.zeros((P, K)); buffer_after = np.full((P, K), np.nan)
    dbreach = np.zeros(P, dtype=bool); dbreach90 = np.zeros(P, dtype=bool)
    bal = np.zeros(P); hwm = np.zeros(P)
    cyc_profit = np.zeros(P); cyc_best = np.full(P, -np.inf); cyc_wins = np.zeros(P, dtype=np.int32); cyc_days = np.zeros(P, dtype=np.int32)
    npay = np.zeros(P, dtype=np.int32); win_days = np.zeros(P, dtype=np.int32)
    alive = np.ones(P, dtype=bool)
    pinned = np.zeros(P, dtype=bool)
    Ld = firm.daily_loss_limit
    floor = firm.payout_balance_floor; Pth = firm.payout_min_profit; cap = firm.payout_cap
    s = firm.profit_split; Fw = firm.withdrawal_fee
    close_a, high_a, low_a, mdd_a, ntr_a, vio_a = days.close, days.high, days.low, days.maxdd, days.n_trades, days.violations
    lock = _lock_level(firm)
    for t in range(H):
        act = np.nonzero(alive)[0]
        if act.size == 0:
            break
        di = idx[act, t]
        c = close_a[di].copy(); h = high_a[di]; lo = low_a[di].copy(); dd = mdd_a[di]; nt = ntr_a[di]; vi = vio_a[di]
        e0 = bal[act]; hw = hwm[act]
        step = t + 1
        dl_hit = np.zeros(act.size, dtype=bool)
        if Ld is not None:
            dl_hit = lo <= -Ld
            if dl_hit.any():
                dbreach[act[dl_hit]] = True
                if step <= 90:
                    dbreach90[act[dl_hit]] = True
            if firm.daily_loss_action == "lock_day":
                c = np.where(dl_hit, -Ld, c); lo = np.where(dl_hit, np.minimum(lo, -Ld), lo)
        dd_hit = _breach(firm, e0, hw, lo, dd, pinned[act])
        fail_daily = dl_hit & (firm.daily_loss_action == "fail")
        fail_dd = dd_hit & ~fail_daily
        fail_rule = (vi > 0) & ~fail_daily & ~fail_dd
        failed = fail_daily | fail_dd | fail_rule
        if failed.any():
            k = act[failed]
            breach_day[k] = step
            breach_kind[k] = np.where(fail_daily[failed], 3, 2)
            alive[k] = False
        ok = ~failed
        if not ok.any():
            continue
        k = act[ok]
        c, h, nt, e0, hw = c[ok], h[ok], nt[ok], e0[ok], hw[ok]
        newbal = e0 + c
        bal[k] = newbal
        hwm[k] = _new_hwm(firm, hw, e0, h, newbal)
        # --- payout cycle bookkeeping
        cyc_profit[k] += c
        cyc_best[k] = np.maximum(cyc_best[k], c)
        wd = c >= max(firm.payout_winning_day_min, 1e-9)
        cyc_wins[k] += wd
        win_days[k] += wd
        cyc_days[k] += 1
        # --- eligibility (every rule the firm sets must hold; a rule the engine does not simulate would void the payout)
        b = bal[k]
        elig = (b >= Pth) & ((b - floor) > 0) & (cyc_wins[k] >= firm.payout_winning_days) & (cyc_days[k] >= max(firm.payout_min_days_between, 1))
        if firm.payout_consistency_cap is not None:
            elig &= (cyc_profit[k] > 0) & (cyc_best[k] <= firm.payout_consistency_cap * np.maximum(cyc_profit[k], 1e-9))
        else:
            elig &= cyc_profit[k] > 0
        if firm.max_payouts is not None:
            elig &= npay[k] < firm.max_payouts
        elig &= npay[k] < K
        if elig.any():
            ke = k[elig]
            be = bal[ke]
            gross = np.maximum(be - floor, 0.0)
            if cap is not None:
                gross = np.minimum(gross, cap)
            if firm.payout_cap_frac_of_profit:           # "at most X% of the profit made since the last payout"
                gross = np.minimum(gross, firm.payout_cap_frac_of_profit * np.maximum(cyc_profit[ke], 0.0))
            if firm.payout_on_cycle_profit:              # "5 days of $250" mode: a payout never exceeds the cycle's net profit
                gross = np.minimum(gross, np.maximum(cyc_profit[ke], 0.0))
            nwp = s * gross - Fw
            pay = nwp > 0
            if pay.any():
                kp = ke[pay]; g = gross[pay]; nn = nwp[pay]
                j = npay[kp]
                payout_day[kp, j] = step; payout_gross[kp, j] = g; payout_nwp[kp, j] = nn
                bal[kp] -= g
                if firm.payout_nets_hwm and firm.drawdown_type != "static":
                    hwm[kp] -= g
                if firm.payout_pins_floor_to_lock and firm.drawdown_type != "static":
                    pinned[kp] = True
                # buffer right after the payout: distance from the new balance down to the loss line
                if firm.drawdown_type == "static":
                    line = -firm.drawdown
                else:
                    line = np.minimum(hwm[kp] - firm.drawdown, lock) if np.isfinite(lock) else hwm[kp] - firm.drawdown
                    line = np.where(pinned[kp], float(firm.trail_lock_level), line)
                buffer_after[kp, j] = bal[kp] - line
                npay[kp] += 1
                cyc_profit[kp] = 0.0; cyc_best[kp] = -np.inf; cyc_wins[kp] = 0; cyc_days[kp] = 0
    return FundedOutcome(breach_day, breach_kind, payout_day, payout_gross, payout_nwp, buffer_after, dbreach, dbreach90, H, bal, win_days)


def replay_start_indices(n_days: int, length: int, stride: int = 1) -> tuple:
    """Rolling-start replay (document 9.2): an evaluation started on EVERY historical day with frozen parameters. Returns ``(idx, valid_len)``;
    rows whose real history is shorter than ``length`` are padded with the last real day and carry ``valid_len`` so the engine can mark them
    TRUNCATED when still unresolved."""
    starts = np.arange(0, n_days, stride)
    idx = starts[:, None] + np.arange(length)[None, :]
    valid = np.minimum(length, n_days - starts)
    idx = np.minimum(idx, n_days - 1)
    return idx, valid
