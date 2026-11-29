"""Convert a LEAD / PROMISING finding into a testable strategy specification (never into a claim of profit)."""
from __future__ import annotations

from typing import Optional

RULES = {
    "break_prior_high_follow": "Enter long at the close of the first 1-minute bar that closes above the prior session's RTH high.",
    "break_prior_low_follow": "Enter short at the close of the first 1-minute bar that closes below the prior session's RTH low.",
    "failed_break_prior_high_fade": "After price traded above the prior RTH high, enter short at the first close back below it (within 15 minutes of the break).",
    "failed_break_prior_low_fade": "After price traded below the prior RTH low, enter long at the first close back above it (within 15 minutes of the break).",
    "sweep_high_close_back_fade": "When a bar's high exceeds the prior 30-bar high but it closes back below it, enter short at that close.",
    "sweep_low_close_back_fade": "When a bar's low undercuts the prior 30-bar low but it closes back above it, enter long at that close.",
    "expansion_bar_up_follow": "In the lowest-20% volatility state, when a bar's range exceeds twice the 30-bar average and it closes up, enter long at that close.",
    "expansion_bar_down_follow": "In the lowest-20% volatility state, when a bar's range exceeds twice the 30-bar average and it closes down, enter short at that close.",
    "gap_up_follow": "If the RTH open gaps up by more than 0.3 ATR, enter long five minutes after the open.",
    "gap_up_fade": "If the RTH open gaps up by more than 0.3 ATR, enter short five minutes after the open.",
    "gap_down_follow": "If the RTH open gaps down by more than 0.3 ATR, enter short five minutes after the open.",
    "gap_down_fade": "If the RTH open gaps down by more than 0.3 ATR, enter long five minutes after the open.",
}


def to_strategy_spec(finding: dict, instrument: str) -> Optional[dict]:
    if finding["verdict"] not in ("LEAD", "PROMISING") or finding["kind"] != "drift":
        return None
    beh = finding["behavior"]
    rule = RULES.get(beh)
    if rule is None:
        if beh.startswith("slot_"):
            hhmm = beh.split("_")[1]
            side = "long" if (finding["discovery"]["mean"] or 0) > 0 else "short"
            rule = f"Enter {side} at the close of the 30-minute slot starting {hhmm[:2]}:{hhmm[2:]} (exchange time)."
        elif "_momentum" in beh or "_reversion" in beh:
            rule = f"After an extreme 30-minute move (top decile of its own history) trade per behaviour '{beh}' at the close of the move."
        else:
            rule = f"Trade the behaviour '{beh}' at the close of the bar where it is first observable."
    return {"name": f"{instrument}_{beh}", "instrument": instrument, "dept": finding["dept"], "behavior": beh, "rule": rule, "hold_minutes": finding["best_horizon_min"],
            "mechanism": finding["mechanism"], "evidence": {"verdict": finding["verdict"], "q": finding["q_value"], "event_days": finding["event_days"], "years_positive": finding["years_positive"]},
            "next_steps": ["Build the entry rule with a fixed time exit at the measured horizon.", "Add the stop and size from the objective's sizing sweep, never from this study.",
                           "Run the Objective Lab: the finding is a lead, not a strategy, until A, B or C qualifies it."],
            "warnings": ["Defined from the discovery window; the holdout must stay sealed until the strategy is final."]}
