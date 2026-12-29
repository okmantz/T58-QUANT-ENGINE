"""Run a whole book (several legs, one engine) through the real BotEngine; risk rules = research governor, no account halting."""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
WORK = os.path.join(HERE, "work")                  # trade books and run outputs (not committed)
os.makedirs(os.path.join(WORK, "books"), exist_ok=True)

import sys, pickle, json, time
sys.path.insert(0, REPO)
import pandas as pd
from app.bots import runner, entry_filters, presets as P
from app.bots.engine import BotEngine
from app.bots.models import BotConfig, BotRuntime
from app.bots.venues import PaperVenue
from app.bots.risk_governor import AccountRulesLite

def run(cfg, out):
    ev, tb, tr = [], {}, []
    src, bars = runner._build_sim_sources(cfg, pd.Timestamp("2020-03-01", tz="UTC"), pd.Timestamp("2026-02-28", tz="UTC"), ev, tb)
    cfg.account.venue = "paper"; cfg.account.preset_key = ""
    rt = BotRuntime()
    eng = BotEngine(cfg, rt, tr, ev, PaperVenue(), src, rules=AccountRulesLite.live_account(cfg.account.size), max_minis=4 if cfg.account.size < 1e5 else 40,
                    max_micros=40 if cfg.account.size < 1e5 else 400)
    eng.entry_filter = entry_filters.EntryFilters(live=False, tables=tb); eng.lazy_state = True; rt.status = "running"
    for ts, d in runner._merged_bars(bars):
        eng.on_bars(ts, d)
        if rt.status != "running":
            break
    eng.close_all("end")
    pickle.dump(tr, open(out, "wb"))
    print(out, len(tr), rt.status, sum(t["pnl"] for t in tr), [e for e in ev if e["kind"] == "error"][:2])

if __name__ == "__main__":
    cfg = next(c for c in P.preset_configs() if c.id == sys.argv[1])
    run(cfg, sys.argv[2])
