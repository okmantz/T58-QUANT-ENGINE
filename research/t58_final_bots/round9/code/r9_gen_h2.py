"""Round 9: 2026-03.. (H2) trades for the BOT_C repo legs, built exactly as data_h3_ports.py did for the port files: repo engine on the
combined new+old 1m file, entries before 2020-01-02 kept, prices shifted onto the adjusted basis. Writes <tag>__<inst>__h2.pkl only."""
import sys, pickle, json
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
import r6, data as D, book, data_h2 as H
info = json.load(open(D.WORK / "research/data_h2_info.json"))
SRC = "/home/claude/r9repo/strategies/python/"
J = [("LiquiditySweepReclaim_NQ_5m_v1", "NQ"), ("IndRuleA_NQ_30m_v1", "ES"), ("ORBCompression_ESNQ_15m_v1", "ES"), ("ORBCompression_ESNQ_15m_v1", "NQ")]
stem, inst = J[int(sys.argv[1])]
off = info[inst]["offset"]; p = H.combined(inst)
rows = book.gen(stem, inst, tag=f"{stem}_r9repo__cmb", src=SRC + stem + ".py", datafile=str(p))
keep = []
for r in rows:
    sd, _ = book._sess([r["entry"]])
    if sd[0] >= H.H2_FROM:
        r = dict(r); r.update(ep=r["ep"] + off, xp=r["xp"] + off, worst=r["worst"] + off); keep.append(r)
pickle.dump(keep, open(D.CACHE / "raw" / f"{stem}_r9repo__{inst}__h2.pkl", "wb"))
print(json.dumps({"stem": stem, "inst": inst, "h2_rows": len(keep), "all_rows": len(rows)}))
