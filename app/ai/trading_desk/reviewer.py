"""A connected model as trade reviewer: it may TAKE or SKIP an entry the strategy already made. Nothing else.

It cannot originate a trade, flip a direction, move a stop or add size, so the worst it can do is skip. In bots it works on the
demo account, paper and the signal desk; it is never attached to a broker account. ``replay`` measures whether a model's skipping
actually helped, on paper, behind the Risk Wall.
"""
from __future__ import annotations

import json
import re

import numpy as np
import pandas as pd

from app.ai.trading_desk import exam, models
from app.ai.trading_desk.riskwall import RiskWall
from app.discovery.rule_spec import build_plan
from app.discovery.runner import resample_ohlc, trade_r

SYSTEM = ("You review one trade a tested strategy wants to take. You may only TAKE it or SKIP it. Skip only for a concrete reason in "
          'the data shown. Reply with JSON only: {"decision": "TAKE" or "SKIP", "reason": "one short sentence"}')
POINT_VALUE = {"NQ": 2.0, "ES": 5.0, "GC": 10.0}      # micro contracts


def parse(text: str) -> tuple:
    for m in re.finditer(r"\{[^{}]*\}", text or ""):
        try:
            v = json.loads(m.group(0))
        except ValueError:
            continue
        d = str(v.get("decision", "")).strip().upper()
        if d in ("TAKE", "SKIP"):
            return d, str(v.get("reason", ""))[:200]
    return None, "the model did not answer with TAKE or SKIP"


def context(bars: pd.DataFrame, direction: int) -> dict:
    """What the model sees: shape of the market only. No dates and no raw prices, so it cannot recall what happened next."""
    c, h, low = bars["close"].to_numpy(float)[-60:], bars["high"].to_numpy(float)[-60:], bars["low"].to_numpy(float)[-60:]
    atr = float(np.mean((h - low)[-14:])) or 1.0
    at = pd.Timestamp(bars["timestamp"].iloc[-1])
    at = (at.tz_localize("UTC") if at.tzinfo is None else at).tz_convert(exam.ET)
    return {"side": "long" if direction > 0 else "short", "weekday": at.day_name(), "new_york_time": at.strftime("%H:%M"),
            "last_12_closes_in_atr_from_now": [round(float((x - c[-1]) / atr), 1) for x in c[-12:]],
            "move_over_60_bars_in_atr": round(float((c[-1] - c[0]) / atr), 1),
            "position_in_60_bar_range_0_low_1_high": round(float((c[-1] - low.min()) / max(h.max() - low.min(), 1e-9)), 2),
            "recent_bar_size_vs_60_bar_average": round(float(np.mean((h - low)[-5:]) / (np.mean(h - low) or 1.0)), 2)}


def review(client, ctx: dict) -> tuple:
    text, why = models.ask(client, "Trade to review: " + json.dumps(ctx), SYSTEM)
    return parse(text) if text else (None, why[:200])


def closed_five_minute(df, until):
    """The bot's 1-minute window as 5-minute bars, using only what had closed by ``until`` (a replay holds later bars too)."""
    if df is None or not len(df):
        return None
    ts = pd.to_datetime(df["timestamp"], utc=True)
    if until is not None:
        end = pd.Timestamp(until)
        end = end.tz_localize("UTC") if end.tzinfo is None else end.tz_convert("UTC")
        df = df[ts < end]
    if not len(df):
        return None
    return resample_ohlc(df.tail(6000), "5min").reset_index(drop=True)


class ReviewFilter:
    """Sits in a bot's entry-filter slot (app.bots.engine). No clear answer = skip, the same rule as the other live filters."""

    def __init__(self, client, windows, inner=None, on_decision=None):
        self.client, self.windows, self.inner, self.on_decision = client, windows, inner, on_decision

    def check(self, leg, direction: int, entry_time) -> str | None:
        if self.inner is not None:
            why = self.inner.check(leg, direction, entry_time)
            if why is not None:
                return why
        df = closed_five_minute(self.windows(leg.symbol), entry_time)
        if df is None or len(df) < 60:
            return "AI reviewer: not enough bars to review"
        decision, reason = review(self.client, context(df.tail(60), direction))
        if self.on_decision is not None:
            self.on_decision(leg, decision, reason)
        if decision == "TAKE":
            return None
        return f"AI reviewer skipped: {reason}" if decision == "SKIP" else f"AI reviewer gave no answer ({reason})"


def attach_to_engine(eng, choice: str, windows) -> None:
    """Put the reviewer after whatever entry filters the bot already has."""
    from app.ai.trading_desk import desk
    client = models.client_for(choice, base_url=desk.settings()["base_url"])
    if hasattr(client, "timeout"):
        client.timeout = 45          # a slow model must not stall the bot's bar loop for minutes
    eng.entry_filter = ReviewFilter(client, windows, inner=eng.entry_filter,
                                    on_decision=lambda leg, d, why: eng._event("info", f"AI reviewer on {leg.label}: {d or 'no answer'}. {why}"))


def replay(record: dict, s: dict, *, client=None, limit: int = 40) -> dict:
    """The last ``limit`` sealed-window trades of an accepted rule: take them all, or let the model veto. Paper, behind the Risk Wall."""
    client = client or models.client_for(s["review_model"], base_url=s["base_url"])
    market, tf, spec = record["market"], record["timeframe"], record["spec"]
    _, bars = exam.split(exam.load_bars(market, tf))
    trades = exam.trades_for(bars, spec, market, tf)[-int(limit):]
    stops = build_plan(bars, spec).stop_loss_distance.to_numpy(float)
    times = pd.to_datetime(bars["timestamp"])
    kill = exam.home() / "KILL"
    walls = {k: RiskWall(s["account_size"], s["max_loss"], s["risk_per_trade"], kill) for k in ("all", "reviewed")}
    out = {"rows": [], "all_r": 0.0, "reviewed_r": 0.0, "taken": 0, "skipped": 0, "unanswered": 0}
    for t in trades:
        i = int(times.searchsorted(pd.Timestamp(t.entry_time))) - 1          # the closed bar that gave the signal
        if i < 60:
            continue
        r = trade_r(t)
        if r is None:
            continue
        direction = int(getattr(t, "direction", 1))
        decision, reason = review(client, context(bars.iloc[i - 59:i + 1], direction))
        if decision is None:
            out["unanswered"] += 1
            if out["unanswered"] >= 3 and not (out["taken"] or out["skipped"]):
                out["error"] = f"The review model is not answering: {reason}"
                return out
        row = {"time": str(t.entry_time)[:16], "side": "long" if direction > 0 else "short", "r": round(float(r), 2),
               "decision": decision or "NO ANSWER", "reason": reason, "blocked": ""}
        for name, wall in walls.items():
            if name == "reviewed" and decision != "TAKE":
                continue
            n, why = wall.check(float(stops[i]), POINT_VALUE[market])
            if n:
                wall.book(float(r) * n * float(stops[i]) * POINT_VALUE[market])
                out[name + "_r"] += float(r)
            elif name == "reviewed":
                row["blocked"] = why
        out["taken"] += decision == "TAKE"
        out["skipped"] += decision == "SKIP"
        out["rows"].append(row)
    out["all_r"], out["reviewed_r"] = round(out["all_r"], 2), round(out["reviewed_r"], 2)
    out["all_pnl"], out["reviewed_pnl"] = round(walls["all"].equity, 0), round(walls["reviewed"].equity, 0)
    return out
