"""``TimeOfDayMomentum_NQ_1m_v1.py`` (leg TOD10_NQ) against the research factory it was ported from.

The factory (research/t58_final_bots/engine/factory.py, ``fam_tod`` with sig_m=990, hold_to=1314, sm=0.2, thr=0, mode="rth") builds its trade list from session matrices of the
repo's own NQ history. The strategy file, run on the same bars, must pick the same sessions and the same direction, with a stop within a few ticks of the factory's. It may
differ only where the factory used hindsight (it drops sessions that end up under 80% complete, e.g. exchange holidays and halts; the file cannot know that in advance).
The comparison runs in a subprocess so the factory's top-level module names (data, book, factory) never enter this test process."""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NQ = ROOT / "data" / "raw" / "NQ1!" / "futures_NQ.F_1m.parquet"

SCRIPT = textwrap.dedent('''
    import importlib.util, json, os, sys
    sys.path.insert(0, "research/t58_final_bots/engine"); sys.path.insert(0, ".")
    import numpy as np, pandas as pd
    import data as D, factory as F
    d = D._build("NQ"); keep = d["days"] < D.HOLD_FROM
    import pickle
    pickle.dump({k: (v[keep] if isinstance(v, np.ndarray) and len(v) == len(d["days"]) else v) for k, v in d.items()}, open(os.path.join(os.environ["T58_CACHE"], "mat_NQ_dev.pkl"), "wb"), protocol=4)
    b = F.fam_tod("NQ", sig_m=990, hold_to=1314, sm=0.2, mode="rth", thr=0.0)
    from app.data.importer import import_csv
    df = import_csv("data/raw/NQ1!/futures_NQ.F_1m.parquet").dataframe
    df = df[df["timestamp"] < pd.Timestamp("2025-09-01", tz="UTC")].reset_index(drop=True)
    spec = importlib.util.spec_from_file_location("tod", "strategies/python/TimeOfDayMomentum_NQ_1m_v1.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    sig = m.generate_signals(df); sv = sig.values; st = np.asarray(sig.attrs["stop_loss_distance"], float)
    loc = pd.DatetimeIndex(pd.to_datetime(df["timestamp"], utc=True)).tz_convert("America/New_York")
    mod = (loc.hour * 60 + loc.minute).to_numpy(); cal = loc.tz_localize(None).normalize()
    sday = pd.DatetimeIndex(np.where(mod >= 1080, cal + pd.Timedelta(days=1), cal)).values.astype("datetime64[D]")
    starts = np.flatnonzero((sv != 0) & (np.r_[0, sv[:-1]] == 0))
    port = pd.DataFrame({"day": sday[starts], "dir": sv[starts], "stop": st[starts]})
    fac = pd.DataFrame({"day": b["day"], "dir": b["dir"], "risk": b["risk_pts"]})
    j = port.merge(fac, on="day", how="outer", suffixes=("_port", "_fac"), indicator=True)
    both = j[j["_merge"] == "both"]
    print(json.dumps({"port": len(port), "factory": len(fac), "both": len(both), "port_only": int((j["_merge"] == "left_only").sum()),
                      "factory_only": int((j["_merge"] == "right_only").sum()), "dir_agree": float((both["dir_port"] == both["dir_fac"]).mean()),
                      "stop_diff_median": float((both["stop"] - both["risk"]).abs().median()), "stop_diff_p95": float((both["stop"] - both["risk"]).abs().quantile(0.95))}))
''')


@pytest.mark.skipif(not NQ.exists(), reason="the NQ 1-minute history is not in this checkout")
def test_time_of_day_momentum_port_matches_the_factory(tmp_path):
    env = {**__import__("os").environ, "T58_REPO": ".", "T58_CACHE": str(tmp_path)}
    out = subprocess.run([sys.executable, "-I", "-c", SCRIPT], cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stderr[-3000:]
    r = json.loads(out.stdout.strip().splitlines()[-1])
    assert r["factory"] > 1_200 and r["port"] > 1_200
    assert r["both"] / r["factory"] >= 0.99                       # at least 99% of the factory's sessions are traded by the file
    assert r["dir_agree"] == 1.0                                  # and in the same direction, every time
    assert r["port_only"] / r["port"] <= 0.05                     # extra trades only on holiday / halted sessions the factory dropped by hindsight
    assert r["stop_diff_median"] <= 0.5 and r["stop_diff_p95"] <= 3.0      # stop 0.2 ATR from the fill vs from the decision close: a tick or two
