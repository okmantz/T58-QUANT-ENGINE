"""Round 9 scorer: runs the REPO's objective test engine (app/objective_engine at /home/claude/r9repo, commit d0ca80f) on day records written
by r9dp.py. Runs in its own process (the factory imports the older repo checkout). Nothing here changes the engine; it only builds the
DayPaths object, the firm profile (the repo's own lucid_50k / lucid_flex_50k presets) and calls run_objective_suite / size_sweep."""
import sys, json, math, time, ast
sys.path.insert(0, "/home/claude/r9repo")
import numpy as np, pandas as pd
from app.objective_engine.daypath import DayPaths
from app.objective_engine.firm import from_prop_rules
from app.objective_engine.suite import run_objective_suite
from app.objective_engine.jsonsafe import to_jsonable
from app.prop.presets import get_preset

def firm(key="lucid_50k", **kw):
    f = from_prop_rules(get_preset(key).to_prop_rules(), name=key)
    return f.with_(**kw) if kw else f

class _T:
    """One trade for the repo's rule replay (compliance.violation_counts reads entry_time, exit_time, contracts)."""
    __slots__ = ("entry_time", "exit_time", "contracts")
    def __init__(self, e, x, c): self.entry_time, self.exit_time, self.contracts = e, x, c


def load(path, firm_key="lucid_50k", replay=True):
    """Day records -> DayPaths. With trade times in the file, the firm's flat-by-close and contract-cap rules are replayed against the real
    trade list by the repo's own compliance.apply_firm_rules (10 micros = 1 mini contract), so B8 / A6 rate a real replay."""
    z = np.load(path, allow_pickle=False)
    dp = DayPaths(z["dates"].astype("datetime64[D]"), z["close"], z["high"], z["low"], z["maxdd"], z["n_trades"].astype(int), z["cost"],
                  z["violations"].astype(int), "bar_marked", z["t_pnl"], z["t_mae"], z["t_mfe"], z["t_cost"], z["t_day"].astype(int), {"builder": "r9dp"})
    dp.validate()
    if replay and "t_entry" in z.files:
        from app.objective_engine.compliance import apply_firm_rules
        tz = "America/New_York"
        en = pd.DatetimeIndex(z["t_entry"].astype("datetime64[ns]")).tz_localize(tz)
        ex = pd.DatetimeIndex(z["t_exit"].astype("datetime64[ns]")).tz_localize(tz)
        tr = [_T(a, b, n / 10.0) for a, b, n in zip(en, ex, z["t_n"].astype(float))]
        dp = apply_firm_rules(dp, tr, firm(firm_key))
    return dp


def summary(res):
    """The numbers the round-9 selection rules rank on (prereg section 3)."""
    o = {}
    if "A" in res:
        a = res["A"]["result"]; pp = a.get("p_pass") or 0.0
        o["A"] = {k: a.get(k) for k in ("p_pass", "p_pass_lower", "e_days_to_exit", "median_days_to_pass", "roes", "roes_lower", "dlx", "active_rate",
                                         "v_f", "p_pass_floor", "p_daily_loss_breach")}
        o["A"]["T_f"] = (a["e_days_to_exit"] / pp) if pp > 0 else None
        o["A"]["oos_ratio"] = (a.get("oos") or {}).get("ratio")
    if "B" in res:
        b = res["B"]["result"]
        o["B"] = {k: b.get(k) for k in ("enp_h", "enp_h_lower", "p_fp", "p_fp_lower", "S90", "s90_lower", "median_days_to_first_payout", "ruin_closed_form",
                                         "pf_net", "daily_mean", "daily_mean_lower90", "e_payouts_H", "enp_over_account_cost", "unsimulated_rules")}
        o["B"]["oos_enp_h"] = (b.get("oos") or {}).get("enp_h")
    if "C" in res:
        c = res["C"]["result"]; oo = c.get("oos") or {}; mc = c.get("mc") or {}
        o["C"] = {"oos_calmar": oo.get("calmar"), "oos_net": oo.get("net"), "oos_mdd": oo.get("mdd_dollars"), "dsr": (c.get("dsr") or {}).get("dsr"),
                  "mdd95_frac": mc.get("mdd95_frac"), "p_profit_1y": mc.get("p_profit_1y"), "net_profit": c.get("net_profit"), "pf_net": c.get("pf_net"),
                  "pf_net_2x": c.get("pf_net_2x"), "daily_mean_lower95": c.get("daily_mean_lower95"), "cagr": c.get("cagr"),
                  "wfe": (c.get("walk_forward") or {}).get("wfe"), "sharpe_oos": (oo.get("sharpe") or {}).get("sr_annual")}
    return to_jsonable(o)


def run_job(a, cache={}):
    """One scoring job (dict, same keys as the CLI). Returns compact gates + summary."""
    key = (a["path"], a.get("firm", "lucid_50k"))
    if key not in cache:
        cache.clear(); cache[key] = load(a["path"], a.get("firm", "lucid_50k"))
    dp = cache[key]
    if a.get("k", 1.0) != 1.0: dp = dp.scaled(a["k"])
    dp = sel(dp, a.get("lo"), a.get("hi"))
    f = firm(a.get("firm", "lucid_50k"))
    vsrc = "from_B"
    if a.get("v_f") is not None:
        f = f.with_(funded_value=float(a["v_f"])); vsrc = "manual"
    t = time.time()
    res = run_objective_suite(dp, f, objectives=a.get("obj", "ABC"), effort=a.get("effort", "screening"), seed=a.get("seed", 7), K=a.get("K"),
                              v_f_source=vsrc, n_trials=a.get("n_trials"), market_close=market_close(), permutation_p=a.get("perm_p"),
                              trial_log_complete=True)
    o = compact(res); o["summary"] = summary(res); o["secs"] = time.time() - t; o["job"] = a
    o["meta"]["rule_violations"] = dp.meta.get("rule_violations")
    if a.get("full_out"): json.dump(to_jsonable(res), open(a["full_out"], "w"), default=str)
    for ob in ("A", "B", "C"):
        if ob in o: o[ob].pop("gates", None) if not a.get("keep_gates") else None
    return o


def _w(a):
    import os
    try:
        return run_job(a)
    except Exception as e:  # noqa: BLE001
        return {"job": a, "error": repr(e)}


def batch(jobs, out_path, procs=4):
    """Run jobs in a pool, one JSON line per job appended to out_path (jobs sorted by path so each worker reuses its loaded file)."""
    import multiprocessing as mp
    jobs = sorted(jobs, key=lambda j: j["path"])
    with mp.get_context("fork").Pool(procs) as pool, open(out_path, "a") as fh:
        for o in pool.imap_unordered(_w, jobs, chunksize=max(1, len(jobs) // (procs * 8) or 1)):
            fh.write(json.dumps(o, default=str) + "\n"); fh.flush()

def market_close():
    z = np.load("/mnt/project-files/t58-final-bots/round9/dp/es_close.npz")
    return pd.Series(z["close"], index=pd.to_datetime(z["dates"]))

def sel(dp, lo=None, hi=None):
    d = dp.dates; m = np.ones(d.size, bool)
    if lo: m &= d >= np.datetime64(lo)
    if hi: m &= d < np.datetime64(hi)
    return dp.take(np.flatnonzero(m))

def compact(res):
    out = {"meta": {k: res["meta"].get(k) for k in ("n_days", "n_trades", "path_quality", "regime_source", "disclosures")}}
    for o in ("A", "B", "C"):
        if o not in res: continue
        sc = res[o]["scorecard"]
        out[o] = {"verdict": sc["verdict"], "score": sc["score"], "headline": sc["headline"],
                  "fails": [g.get("id") + " " + str(g.get("label")) for g in sc.get("gates", []) if g.get("status") == "FAIL" and g.get("kind") == "hard"],
                  "insufficient": [g.get("id") for g in sc.get("gates", []) if g.get("status") == "INSUFFICIENT"],
                  "gates": sc.get("gates")}
    return to_jsonable(out)

if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "batch":
    import os
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    batch(json.load(open(sys.argv[2])), sys.argv[3], int(sys.argv[4]) if len(sys.argv) > 4 else 4)
elif __name__ == "__main__":
    a = json.loads(sys.argv[1])
    dp = load(a["path"])
    if a.get("k", 1.0) != 1.0: dp = dp.scaled(a["k"])
    dp = sel(dp, a.get("lo"), a.get("hi"))
    t = time.time()
    res = run_objective_suite(dp, firm(a.get("firm", "lucid_50k")), objectives=a.get("obj", "ABC"), effort=a.get("effort", "screening"),
                              seed=a.get("seed", 7), K=a.get("K"), n_trials=a.get("n_trials"), market_close=market_close(),
                              permutation_p=a.get("perm_p"), trial_log_complete=True)
    o = compact(res); o["secs"] = time.time() - t
    if a.get("out"): json.dump(o, open(a["out"], "w"), indent=1, default=str)
    if a.get("full_out"): json.dump(to_jsonable(res), open(a["full_out"], "w"), default=str)
    print(json.dumps({k: (v if k in ("secs", "meta") else {kk: v[kk] for kk in ("verdict", "score", "headline", "fails")}) for k, v in o.items()}, default=str)[:4000])
