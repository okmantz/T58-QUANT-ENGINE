"""Round 9 local refinement on dev: a grid around one search winner (governors, two leg weights, finer sizes). Logged as trials."""
import sys, json, itertools, copy
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
import book, r9_search as S, r9_jobs as J
def run(tag, base, grid, sizes, effort, v_f=None):
    ES = book.mats("ES")["days"]; cands = {}; jobs = []; rows = []; keys = list(grid)
    for i, vals in enumerate(itertools.product(*[grid[k] for k in keys])):
        c = copy.deepcopy(base)
        for k, v in zip(keys, vals):
            if k.startswith("w:"):
                leg = k[2:]
                if v: c["legs"][leg] = v
                else: c["legs"].pop(leg, None)
                c["order"] = [x for x in c["order"] if x in c["legs"]] + [x for x in c["legs"] if x not in c["order"]]
            else: c[k] = v
        cid = f"{tag}-{i:04d}"; cands[cid] = c
        for r, p in S.build_files(cid, c, sizes, ES):
            rows.append(("refine_" + tag, cid, r, "dev", ""))
            jobs.append({"path": p, "obj": "AB", "effort": effort, "seed": 11, "hi": J.DEV_HI, "v_f": v_f, "cid": cid, "risk": r})
    J.log_trials(rows); nt = J.n_trials()
    for j in jobs: j["n_trials"] = nt
    json.dump(cands, open(f"{J.R9}/cands_{tag}.json", "w")); json.dump(jobs, open(f"{J.R9}/jobs_{tag}.json", "w"))
    print(json.dumps({"cands": len(cands), "jobs": len(jobs)}))
if __name__ == "__main__":
    spec = json.load(open(sys.argv[1])); run(spec["tag"], spec["base"], spec["grid"], spec["sizes"], spec["effort"], spec.get("v_f"))
