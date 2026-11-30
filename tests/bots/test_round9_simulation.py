"""Each shipped round-9 bot runs end to end through the runtime engine on the repo's real 1-minute NQ / ES / GC history: no error events, every leg's strategy file loads and
produces signals, trades are booked with the governor's dollar risk, and nothing is risked beyond the research size ($450 for A, $250 for B, scale x $1,000 a weight unit for C)."""
from __future__ import annotations

import math
import time

import pytest

from app.bots import runner, store
from app.bots.presets import T58_POLICY

# C's largest single risk: Ind Rule at weight 2.0 on the $100,000 base = $2,000
RISK_CAP = {"bot-pass": T58_POLICY["A"]["r_eval"], "bot-payout": T58_POLICY["B"]["r_eval"], "bot-profit": 2_000.0}


@pytest.mark.parametrize("bid", ["bot-pass", "bot-payout", "bot-profit"])
def test_shipped_bot_runs_through_the_runtime_on_real_data(bid):
    store.list_bots()
    assert runner.start_simulation(bid, months=4, speed="instant")["ok"]
    t0 = time.time()
    while runner.is_running(bid) and time.time() - t0 < 300:
        time.sleep(0.25)
    rec = store.get_bot(bid)
    assert not runner.is_running(bid), "the simulation did not finish in 300 s"
    assert rec["runtime"]["status"] in ("stopped", "halted", "complete") and rec["runtime"]["replay_cursor"]
    assert not [e for e in rec["events"] if e["kind"] == "error"], [e for e in rec["events"] if e["kind"] == "error"]
    trades = rec["trades"]
    assert len(trades) >= 20, "four months of NQ / ES history should give a bot at least 20 trades"
    legs = {lg["label"] for lg in rec["config"]["legs"]}
    for t in trades:
        swing = t["leg"].startswith("Gate 27")                 # the monthly swing legs carry no stop, so they book no per-trade risk
        assert t["leg"] in legs and t["qty"] >= 1 and math.isfinite(t["pnl"]) and (t["risk"] == 0 if swing else 0 < t["risk"] <= RISK_CAP[bid] + 1e-6), t
        assert t["entry_time"] < t["exit_time"] or t["entry_time"] == t["exit_time"]
    assert len({t["leg"] for t in trades}) >= 3, "the book should be trading several of its legs"
