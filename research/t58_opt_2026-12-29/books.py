"""One trade book per shipped leg: each leg run ALONE through the real bot engine over all bundled bars, at a fixed $1,000 risk a trade."""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
WORK = os.path.join(HERE, "work")                  # trade books and run outputs (not committed)
os.makedirs(os.path.join(WORK, "books"), exist_ok=True)

import os, sys, time, pickle
sys.path.insert(0, REPO)
import numpy as np, pandas as pd
from app.bots import entry_filters, runner
from app.bots.engine import BotEngine, rules_for_account
from app.bots.models import AccountLink, BotConfig, BotLeg, BotRuntime
from app.bots.venues import venue_for
from app.bots import presets as P

def run_legs(legs, max_open=1, start="2020-03-01", end="2027-01-01"):
    cfg = BotConfig(id="x", name="x", objective="NET", preset_key="profit", legs=legs, governor=P.net_governor().to_dict(),
                    max_open_positions=max_open, max_trades_per_day=50, account=AccountLink(venue="paper", account_id="x", size=100_000.0, broker_symbol="MNQ", preset_key=""))
    s, e = pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC")
    events, tables, trades = [], {}, []
    sources, bars = runner._build_sim_sources(cfg, s, e, events, tables)
    rt = BotRuntime()
    rules, mx, mm = rules_for_account(cfg.account, objective=cfg.objective)
    eng = BotEngine(cfg, rt, trades, events, venue_for(cfg.account), sources, rules=rules, max_minis=10_000, max_micros=100_000)
    eng.entry_filter = entry_filters.EntryFilters(live=False, tables=tables)
    eng.lazy_state = True
    rt.status = "running"
    for ts, d in runner._merged_bars(bars):
        eng.on_bars(ts, d)
        if rt.status != "running":
            break
    if eng.open_positions():
        eng.close_all("end")
    errs = [x for x in events if x["kind"] == "error"]
    return trades, rt.status, errs


def run_leg(key, filtered):
    path, label, sym, look, note = P.LEG_FILES[key]
    f = P._filters("A", key) if filtered else []
    return run_legs([BotLeg(path, label, sym, 1.0, 0, int(look), note, entry_filters=f)])


if __name__ == "__main__":
    os.makedirs(os.path.join(WORK, "books"), exist_ok=True)
    for spec in sys.argv[1:]:
        if spec == "G27":                       # the Gate 27 swing sleeve of bot C, run alone
            legs = P._gate27(0.216, 0, P.T58_PICKS["C"]["g27"]["params"])
            pickle.dump(run_legs(legs, 5)[0], open(os.path.join(WORK, "books", "G27_f.pkl"), "wb"))
            continue
        key, filt = spec.split(":")
        out = os.path.join(WORK, "books", f"{key}_{filt}.pkl")
        if os.path.exists(out):
            continue
        t = time.time()
        trades, status, errs = run_leg(key, filt == "f")
        pickle.dump(trades, open(out, "wb"))
        print(spec, len(trades), status, len(errs), round(time.time() - t, 1), "s", trades[0]["entry_time"] if trades else None, trades[-1]["entry_time"] if trades else None, flush=True)
        if trades:
            print("  keys", sorted(trades[0]))
