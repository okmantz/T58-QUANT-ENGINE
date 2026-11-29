"""Firm profile as DATA (document section 11, step 1; section 2 reference profile).

Every rule a prop firm enforces lives here in DOLLARS and trading days, so the simulators, the closed forms and the scorecards all read one
object. A rule change creates a NEW profile (``profile_id`` is a content hash), so a result can always be traced to the exact rules it was
measured under. The drawdown type is a REQUIRED input (document section 2: "never a default").

``from_prop_rules`` converts the app's existing percent-based ``PropRules`` into a profile so every strategy already in the app can be
scored under the three objectives without re-entering the firm's rules.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Optional

DRAWDOWN_TYPES = ("static", "eod_trailing", "intraday_trailing")


@dataclass(frozen=True)
class FirmProfile:
    # --- identity
    name: str
    drawdown_type: str                       # REQUIRED: static | eod_trailing | intraday_trailing
    # --- account (A0, T, D, L_d)
    start_balance: float = 50_000.0          # A0
    profit_target: float = 3_000.0           # T   (evaluation)
    drawdown: float = 2_000.0                # D   (distance from start / high-water mark to the loss line)
    daily_loss_limit: Optional[float] = 1_500.0   # L_d (None = firm has no daily limit)
    daily_loss_action: str = "fail"          # fail | lock_day (the firm only pauses trading instead of ending the account)
    trail_lock: bool = False                 # trailing line stops rising once it reaches ``trail_lock_level``
    trail_lock_level: float = 0.0            # relative to the start balance (0 = locks at the starting balance)
    target_basis: str = "close"              # close (end-of-day balance) | intraday (any equity touch)
    # --- evaluation rules
    min_trading_days: int = 5                # d_min  (days with at least one trade)
    max_days: Optional[int] = None           # d_max  (None = no time limit); counted in trading days
    consistency_cap: Optional[float] = 0.40  # c: largest day as a share of total profit at the pass (None = rule off)
    max_contracts: Optional[int] = None
    # --- costs
    eval_fee_fixed: float = 0.0              # C_fixed (one-off evaluation fee)
    monthly_fee: float = 150.0               # c_m
    activation_fee: float = 0.0
    reset_fee: float = 0.0
    funded_monthly_fee: float = 0.0
    funded_value: float = 2_000.0            # V_f  (expected net payouts of a funded account; take it from B's ENP_H once available)
    # --- funded / payout rules
    profit_split: float = 0.90               # s (trader share)
    withdrawal_fee: float = 25.0             # F_w
    payout_min_profit: float = 2_500.0       # P_th: profit above activation needed for eligibility
    payout_balance_floor: float = 500.0      # B_floor above the start balance the firm requires to remain
    payout_cap: Optional[float] = 2_000.0    # Cap per payout
    payout_cap_frac_of_profit: Optional[float] = None   # firms that cap a payout at a share of the profit made since the last payout (Topstep 50%)
    payout_winning_days: int = 5             # minimum winning days since the last payout
    payout_winning_day_min: float = 0.0      # a "winning day" must make at least this much
    payout_consistency_cap: Optional[float] = 0.40
    payout_min_days_between: int = 0         # d_elig between payouts (trading days)
    max_payouts: Optional[int] = None
    payout_nets_hwm: bool = False            # True: a withdrawal also lowers the trailing high-water mark (PropAccount netting)
    payout_pins_floor_to_lock: bool = False  # True: the first payout pins the trailing loss line at its lock level (Topstep, LucidFlex)
    payout_on_cycle_profit: bool = False     # True: a payout is limited to the profit made since the last payout ("5 days of $250" mode)
    news_window_rule: bool = False
    news_windows: str = ""                   # blackout windows, one per line: "HH:MM-HH:MM" or "FRI 19:55-21:05" (session time zone)
    flat_by_close: bool = True
    version: str = "1"
    notes: str = ""

    def __post_init__(self):
        if self.drawdown_type not in DRAWDOWN_TYPES:
            raise ValueError(f"drawdown_type is required and must be one of {DRAWDOWN_TYPES}, got {self.drawdown_type!r}")
        if self.daily_loss_action not in ("fail", "lock_day"):
            raise ValueError("daily_loss_action must be 'fail' or 'lock_day'")
        if self.target_basis not in ("close", "intraday"):
            raise ValueError("target_basis must be 'close' or 'intraday'")
        for f, v in (("profit_target", self.profit_target), ("drawdown", self.drawdown), ("start_balance", self.start_balance)):
            if not (v > 0):
                raise ValueError(f"{f} must be positive")
        if not (0 < self.profit_split <= 1):
            raise ValueError("profit_split is a fraction in (0, 1]")

    # ------------------------------------------------------------------------------------------------------------- derived
    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def profile_id(self) -> str:
        payload = json.dumps(self.to_dict(), sort_keys=True, default=str)
        return hashlib.sha256(payload.encode()).hexdigest()[:12]

    def with_(self, **kw) -> "FirmProfile":
        return replace(self, **kw)

    def attempt_cost(self, expected_days: float) -> float:
        from .mathkit import attempt_cost
        return attempt_cost(self.eval_fee_fixed, self.monthly_fee, expected_days)

    def account_cost(self, eval_cost_per_pass: float, funded_days: float = 0.0) -> float:
        """C_acct: everything paid to hold a funded account: the evaluation cost PER PASS, the activation fee and funded-phase fees."""
        return float(eval_cost_per_pass) + self.activation_fee + self.funded_monthly_fee * funded_days / 21.0

    def line_at_start(self) -> float:
        """The loss line relative to the start balance when the account begins (always -D)."""
        return -self.drawdown

    def describe(self) -> str:
        dd = {"static": "static", "eod_trailing": "end-of-day trailing", "intraday_trailing": "intraday trailing"}[self.drawdown_type]
        if self.trail_lock and self.drawdown_type != "static":
            dd += " (locks at start)"
        dl = f"${self.daily_loss_limit:,.0f} daily loss" if self.daily_loss_limit else "no daily loss limit"
        return (f"{self.name}: ${self.start_balance:,.0f} account, ${self.profit_target:,.0f} target, ${self.drawdown:,.0f} {dd} drawdown, {dl}, "
                f"{self.min_trading_days}+ trading days" + (f", {self.consistency_cap:.0%} consistency" if self.consistency_cap else ""))


# The document's reference firm (section 2). Illustrative only: replace it with the real firm's rules before trusting any number.
REFERENCE_FIRM = FirmProfile(
    name="Reference firm (document section 2)", drawdown_type="static", start_balance=50_000.0, profit_target=3_000.0, drawdown=2_000.0,
    daily_loss_limit=1_500.0, min_trading_days=5, max_days=None, consistency_cap=0.40, eval_fee_fixed=0.0, monthly_fee=150.0,
    funded_value=2_000.0, profit_split=0.90, withdrawal_fee=25.0, payout_min_profit=2_500.0, payout_balance_floor=500.0, payout_cap=2_000.0,
    payout_winning_days=5, payout_consistency_cap=0.40, notes="Illustrative values used in every example of the document.")


def _g(obj: Any, name: str, default=None):
    v = getattr(obj, name, default)
    return default if v is None else v


def from_prop_rules(rules: Any, *, name: str | None = None, funded_value: float | None = None, monthly_fee: float | None = None,
                    eval_fee: float | None = None, split: float | None = None, withdrawal_fee: float | None = None,
                    activation_fee: float | None = None) -> FirmProfile:
    """Convert the app's ``PropRules`` (percent based) to a dollar ``FirmProfile``.

    Mapping notes (each documented because a silent default here would silently change every result):
      * drawdown type: ``drawdown_type == "static"`` -> static; trailing -> intraday_trailing when the rules measure on floating / intrabar
        equity (``dd_basis == "floating"`` or ``drawdown_check_mode == "intrabar"``), else end-of-day trailing.
      * ``trailing_lock`` -> ``trail_lock``; the lock level is the start balance plus ``trailing_lock_offset_pct`` of it.
      * a withdrawal nets out of a trailing peak exactly as PropAccount does (``payout_nets_hwm``); a static line is unaffected.
      * ``payout_cap_pct`` caps a payout at that share of the profit since the last payout, together with ``payout_cap_dollars``.
      * fees: PropRules carries none, so they come from the arguments (or the preset's fee schedule when the caller passes them).
    """
    A0 = float(_g(rules, "account_size", 50_000.0))
    T = A0 * float(_g(rules, "evaluation_profit_target_pct", 6.0)) / 100.0
    D = A0 * float(_g(rules, "max_drawdown_pct", 4.0)) / 100.0
    dlp = _g(rules, "daily_loss_limit_pct", None)
    L_d = A0 * float(dlp) / 100.0 if dlp not in (None, 0) else None
    dd_type = str(_g(rules, "drawdown_type", "trailing"))
    basis = str(_g(rules, "dd_basis", "legacy"))
    mode = str(_g(rules, "drawdown_check_mode", "intrabar"))
    if dd_type == "static":
        t = "static"
    elif basis == "floating" or (basis in ("legacy", "realized") and mode == "intrabar" and basis != "eod"):
        t = "intraday_trailing"
    else:
        t = "eod_trailing"
    cons = _g(rules, "consistency_rule_pct", None)
    fcons = _g(rules, "funded_consistency_rule_pct", None)
    th = float(_g(rules, "payout_threshold_pct", 0.0)) / 100.0 * A0
    cap_d = _g(rules, "payout_cap_dollars", None)
    cap_pct = _g(rules, "payout_cap_pct", None)
    # PropRules.payout_cap_pct is a share of the PROFIT since the last payout (PropAccount._maybe_payout), NOT a share of the account; the dollar
    # cap is a second, independent limit. Both are applied (the payout is the smaller). Before 2026-11-28 a percent cap was converted to a
    # share of the account and ignored whenever a dollar cap existed, which overstated every capped payout.
    cap = float(cap_d) if cap_d is not None else None
    cap_frac = float(cap_pct) / 100.0 if cap_pct else None
    buf = float(_g(rules, "required_buffer_pct", 0.0)) / 100.0 * A0
    net_mode = str(_g(rules, "payout_rule_mode", "standard")) == "winning_days_net_positive"
    if net_mode:                                   # "5 days of $250, wins bigger than losses": no threshold and no buffer (PropAccount)
        th, buf = 0.0, 0.0
    lock_off = float(_g(rules, "trailing_lock_offset_pct", 0.0)) / 100.0 * A0
    windows = str(_g(rules, "news_blackout_windows", "") or "")
    vf = float(funded_value) if funded_value is not None else 2_000.0
    # fees: the repo's own fee table (app.prop.presets.FIRM_FEES) when the preset has a row; otherwise ASSUMED and said so in the profile notes
    fee_note = "fees: assumed (no fee row for this preset; pass eval_fee / monthly_fee for exact ROES)"
    pk = _g(rules, "preset_key", None)
    try:
        from app.prop.presets import get_fee_info
        fi = get_fee_info(str(pk)) if pk else None
    except Exception:
        fi = None
    if fi is not None and fi.challenge_price is not None:
        fee_note = f"fees: from the fee table for {pk} (checked {fi.date_checked})"
        if fi.monthly_subscription:
            monthly_fee = float(fi.challenge_price) if monthly_fee is None else monthly_fee
            eval_fee = 0.0 if eval_fee is None else eval_fee
        else:
            eval_fee = float(fi.challenge_price) if eval_fee is None else eval_fee
            monthly_fee = 0.0 if monthly_fee is None else monthly_fee
        activation_fee = float(fi.activation_fee) if activation_fee is None else activation_fee
        split = float(fi.profit_split_pct) / 100.0 if (split is None and fi.profit_split_pct) else split
    elif any(x is not None for x in (eval_fee, monthly_fee)):
        fee_note = "fees: supplied by the caller"
    return FirmProfile(
        name=name or str(_g(rules, "preset_key", "") or "Custom firm"), drawdown_type=t, start_balance=A0, profit_target=T, drawdown=D,
        daily_loss_limit=L_d, daily_loss_action=str(_g(rules, "daily_loss_action", "fail")), trail_lock=bool(_g(rules, "trailing_lock", False)),
        trail_lock_level=lock_off, min_trading_days=int(_g(rules, "min_trading_days", 0)),
        max_days=(int(round(float(_g(rules, "max_eval_calendar_days", 0)) * 5.0 / 7.0)) if _g(rules, "max_eval_calendar_days", None) else None),   # calendar -> trading days
        consistency_cap=(float(cons) / 100.0 if cons else None), eval_fee_fixed=float(eval_fee or 0.0),
        monthly_fee=float(monthly_fee if monthly_fee is not None else 150.0), activation_fee=float(activation_fee or 0.0),
        funded_value=vf, profit_split=float(split if split is not None else 0.90), withdrawal_fee=float(withdrawal_fee if withdrawal_fee is not None else 0.0),
        max_contracts=(int(_g(rules, "max_contracts", 0)) or None), news_windows=windows, news_window_rule=bool(windows.strip()),
        payout_min_profit=th, payout_balance_floor=buf, payout_cap=cap, payout_cap_frac_of_profit=cap_frac,
        payout_nets_hwm=(t != "static"), payout_pins_floor_to_lock=bool(_g(rules, "payout_pins_floor_to_lock", False)), payout_on_cycle_profit=net_mode,
        payout_winning_days=int(_g(rules, "winning_days_for_payout", 5)), payout_winning_day_min=float(_g(rules, "min_winning_day_profit", 0.0)),
        payout_consistency_cap=(float(fcons) / 100.0 if fcons else None),
        payout_min_days_between=int(_g(rules, "payout_frequency_days", 0)), max_payouts=_g(rules, "max_payouts", None),
        notes="converted from PropRules; " + fee_note)
