"""Rebuild a round-9 bot's day file from final/ROUND9/BOT-x/params.json and score it with the repo engine (full effort, full stream).
Usage (from code/):  T58_R6=1 python r9_reproduce.py BOT-A [v_f]   ->  /home/claude/r9tmp/repro_BOT-A.npz and repro_BOT-A.jsonl
Needs the repo checkout at /home/claude/r9repo (GitHub main d0ca80f) and the round 5-8 market mats."""
import sys, json, subprocess, os
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
import numpy as np, book, r9dp, r9c, r9_search as S, r9_jobs as J
bot = sys.argv[1]; v_f = float(sys.argv[2]) if len(sys.argv) > 2 else None
P = json.load(open(f"/mnt/project-files/t58-final-bots/final/ROUND9/{bot}/params.json")); sp = P["spec"]; ES = book.mats("ES")["days"]
os.makedirs("/home/claude/r9tmp", exist_ok=True); out = f"/home/claude/r9tmp/repro_{bot}.npz"
if P["objective"] in ("A", "B"):
    dp = r9dp.build_fast(r9dp.prep(S.book_of(sp), sessions=ES), float(P["risk_usd_per_trade"]), P["cap_micros"], day_stop=sp["day_stop"], day_lock=sp["day_lock"])
    job = {"obj": "AB", "v_f": v_f}
else:
    s = P["scale"]; dp = r9dp.build_fast(r9dp.prep(r9c.intraday_book(sp), sessions=ES), 1000.0 * s, P["cap_micros"], sleeves=r9c.sleeves(sp, s))
    job = {"obj": "C", "K": P["K"]}
r9dp.save(out, dp, bot=bot)
ref = np.load(f"/mnt/project-files/t58-final-bots/final/ROUND9/{bot}/daypaths.npz"); new = np.load(out)
print("matches shipped day file:", all(np.allclose(ref[k], new[k], equal_nan=True) for k in ("close", "high", "low", "maxdd", "cost")))
job.update({"path": out, "effort": "full", "seed": 2027, "n_trials": J.n_trials(), "keep_gates": True})
jf = out.replace(".npz", "_job.json"); json.dump([job], open(jf, "w"))
subprocess.run([sys.executable, "r9score.py", "batch", jf, out.replace(".npz", ".jsonl"), "1"], check=True)
