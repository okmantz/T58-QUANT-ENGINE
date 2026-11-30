"""Round 9: build day-record files for a bot (pick json) over the prereg size grid. Factory process (imports r6 -> T58_R6=1, full mats)."""
import sys, json, time
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
import r6, r9dp, numpy as np
GRID = [50, 75, 100, 125, 150, 200, 250, 300, 400, 500, 600]
OUT = "/mnt/project-files/t58-final-bots/round9/dp"

def load_pick(path):
    pk = json.load(open(path))
    return pk if "legs" in pk else list(pk.values())[0]

def build_grid(name, pk, grid=GRID, sub="base", day_mult=None):
    t = time.time(); bk = r6.bot_book(pk); tb = time.time() - t
    paths = []
    for r in grid:
        dp = r9dp.build(bk, float(r), day_mult=day_mult)
        p = f"{OUT}/{sub}/{name}_r{r}.npz"; r9dp.save(p, dp, name=name, risk=r); paths.append(p)
    return paths, tb, len(bk["day"])

if __name__ == "__main__":
    name, path = sys.argv[1], sys.argv[2]
    t = time.time(); ps, tb, n = build_grid(name, load_pick(path))
    print(json.dumps({"name": name, "book_trades": n, "book_secs": tb, "secs": time.time() - t, "paths": ps}))
