"""Round 9 parameter-plateau inputs (engine plateau.py rules: +/-20% one at a time + two-parameter corners), measured on the DEV window
at screening effort so the check reads no holdout day. Step 1 (factory process): build the neighbour day files. Step 2: r9score batch.
Step 3: `python r9_plateau.py eval jobs.json res.jsonl OBJ` applies the engine's own plateau_test to the measured metrics."""
import sys, json, itertools
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
STEP = 0.2
def points(base, keys):
    pts = [("base", dict(base))]
    for k in keys:
        for f in (-STEP, STEP):
            p = dict(base); p[k] = round(base[k] * (1 + f)); pts.append((f"{k}{f:+.1f}", p))
    for a, b in itertools.combinations(keys[:4], 2):
        for fa, fb in itertools.product((-STEP, STEP), repeat=2):
            p = dict(base); p[a] = round(base[a] * (1 + fa)); p[b] = round(base[b] * (1 + fb)); pts.append((f"{a}{fa:+.1f}_{b}{fb:+.1f}", p))
    return pts
if __name__ == "__main__" and sys.argv[1] == "build":
    import book, r9_search as S, r9_jobs as J, r9_build as RB, r9dp
    spec = json.load(open(sys.argv[2])); out = sys.argv[3]; ES = book.mats("ES")["days"]; jobs = []; rows = []
    for name, d in spec.items():               # d: {"cand": spec or null, "pick": params path or null, "base": {...}, "keys": [...], "v_f": x}
        for lab, p in points(d["base"], d["keys"]):
            cid = f"PL-{name}-{lab}"
            if d.get("cand"):
                c = dict(d["cand"]); c.update({k: v for k, v in p.items() if k != "risk"})
                (_, path), = S.build_files(cid, c, [p["risk"]], ES)
            else:
                bk = RB.r6.bot_book(RB.load_pick(d["pick"])); dp = r9dp.build(bk, float(p["risk"])); path = f"/home/claude/r9tmp/{cid}.npz"; r9dp.save(path, dp, cid=cid)
            rows.append(("plateau", cid, p["risk"], "dev", "")); jobs.append({"path": path, "obj": "AB", "effort": "screening", "seed": 7, "hi": J.DEV_HI,
                                                                             "v_f": d.get("v_f"), "cid": cid, "name": name, "lab": lab, "params": p})
    J.log_trials(rows); nt = J.n_trials()
    for j in jobs: j["n_trials"] = nt
    json.dump(jobs, open(out, "w")); print(len(jobs))
if __name__ == "__main__" and sys.argv[1] == "eval":
    sys.path.insert(0, "/home/claude/r9repo")
    from app.objective_engine.plateau import plateau_test
    import r9_jobs as J
    jobs = json.load(open(sys.argv[2])); obj = sys.argv[4]; key = {"A": "p_pass", "B": "enp_h"}[obj]
    res = {r["job"]["path"]: r for r in J.read(sys.argv[3]) if "error" not in r}
    by = {}
    for j in jobs:
        r = res.get(j["path"]); by.setdefault(j["name"], {})[json.dumps(j["params"], sort_keys=True)] = (r["summary"][obj][key] if r else float("nan"))
    for name, m in by.items():
        base = next(json.loads(k) for k in m if all(True for _ in [0]))
        bj = next(j for j in jobs if j["name"] == name and j["lab"] == "base"); keys = [k for k in bj["params"] if any(jj["lab"].startswith(k) for jj in jobs if jj["name"] == name)]
        def fn(p, m=m): return m[json.dumps({k: (round(v) if isinstance(v, float) else v) for k, v in p.items()}, sort_keys=True)]
        out = plateau_test(fn, bj["params"], keys=keys)
        print(name, obj, out["status"], "worst_ratio", round(out.get("worst_ratio", float("nan")), 3), "corner_share", out.get("corner_share_ok"))
