"""run_discovery: the Market Behavior Discovery Lab entry point."""
from __future__ import annotations

import time
from typing import Dict, Optional, Sequence

import numpy as np
import pandas as pd

from . import knowledge_base as KB
from .analysis import analyse_department, baselines, finalize
from .departments import DEPARTMENTS, LABELS, MECHANISM, NEEDS, collect
from .features import Prepared, prepare


def run_discovery(df: pd.DataFrame, instrument: str, *, departments: Sequence[str] = DEPARTMENTS, cost_points: float = 0.0, peer_df: Optional[pd.DataFrame] = None,
                  events: Optional[list] = None, seed: int = 7, record: bool = True, progress=None) -> dict:
    say = progress or (lambda s: None)
    P = prepare(df, instrument)
    if P.n_days < 120:
        raise ValueError(f"only {P.n_days} sessions: need at least 120 to discover anything (500+ to trust it)")
    peer = prepare(peer_df, "peer") if peer_df is not None else None
    say("extracting behaviours")
    ev = collect(P, departments, peer=peer, events=events)
    base = baselines(P)
    rows = []
    skipped = {}
    for d in departments:
        e = ev[d]
        if len(e) == 0:
            skipped[d] = ("needs " + NEEDS[d]) if d in NEEDS and ((d == "cross_market" and peer is None) or (d == "event" and not events)) else "no events found"
            continue
        say(f"analysing {LABELS[d]}")
        rows += analyse_department(P, e, cost_points=cost_points, base=base, seed=seed)
    findings = finalize(P, rows, seed=seed, cost_points=cost_points)
    for f in findings:
        f["mechanism"] = MECHANISM[f["dept"]]
    result = {"instrument": instrument, "n_sessions": P.n_days, "first": str(P.sessions.index.min().date()), "last": str(P.sessions.index.max().date()), "cost_points": cost_points,
              "family_size": len(findings) * 5, "findings": sorted(findings, key=lambda f: (["LEAD", "PROMISING", "WEAK", "UNDERPOWERED", "REJECTED"].index(f["verdict"]), f["q_value"])),
              "skipped_departments": skipped, "counts": {v: sum(1 for f in findings if f["verdict"] == v) for v in ("LEAD", "PROMISING", "WEAK", "UNDERPOWERED", "REJECTED")},
              "generated": time.time(), "seed": seed}
    if record:
        KB.record_run(result)
    return result
