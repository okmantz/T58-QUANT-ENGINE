"""Round 9 objective-C bots: intraday legs (fixed % of K risked per trade) + sleeves held across sessions (r9sleeve). Factory process."""
import sys, json, time
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
import numpy as np
import r6, book, legs as LG, r9dp, r9sleeve as SV
SRC = "/home/claude/r9repo/strategies/python/"
EXTRA = {"LSR_NQ": ("LiquiditySweepReclaim_NQ_5m_v1", "NQ"), "IRA_ES": ("IndRuleA_NQ_30m_v1", "ES"),
         "ORBC15_ES": ("ORBCompression_ESNQ_15m_v1", "ES"), "ORBC15_NQ": ("ORBCompression_ESNQ_15m_v1", "NQ")}
_L = {}
def leg(k):
    if k not in _L:
        import r9legs as RL
        if k.endswith("|f"):                       # round-6 prior-day entry filter (final/BOT-A/params_r6.json fspec), same as the A/B search
            base = k[:-2]; fs = json.load(open("/mnt/project-files/t58-final-bots/final/BOT-A/params_r6.json"))["fspec"]
            _L[k] = r6.fapply(leg(base), fs[base]); return _L[k]
        if k in RL.GRID:
            _L[k] = RL.get(k)
        elif k in EXTRA:
            stem, inst = EXTRA[k]; _L[k] = book.points(book.gen(stem, inst, src=SRC + stem + ".py", tag=stem + "_r9repo"), inst, name=k)
        else:
            _L[k] = r6.S.leg(k, False)
    return _L[k]

BOTC = {"legs": [("CDL_ES", 0.35), ("IR_NQ", 1.18), ("OD_NQ", 0.31), ("LSR_NQ", 0.20), ("CDL_NQ", 0.20), ("IRA_ES", 0.14), ("ORBC15_ES", 0.64), ("ORBC15_NQ", 0.32)],
        "max_open": 3, "max_per_day": 20, "one_per_inst": True,
        "g27": {"params": dict(sma=150, vol=40, tgt_pct=1.0, lev=5.0, phase=3), "w": {"ES": 0.16, "GC": 0.28}}, "K": 100_000.0}

_SL = {}
def sleeves(spec, scale=1.0):
    out = []; K = spec.get("K", 100_000.0)
    g = spec.get("g27")
    if g:
        w = {k: v * scale for k, v in g["w"].items()}
        for inst in g["w"]:
            key = ("g27", inst, repr(g["params"]), repr(sorted(w.items())), K)
            if key not in _SL:
                pos = SV.gate27_pos(inst, K=K, legs=tuple(g["w"]), w=w, **g["params"])
                d = book.mats(inst)["days"]
                _SL[key] = SV.marks(inst, pos, split="month", month_of=d.astype("datetime64[M]").astype(int))
            out.append(_SL[key])
    for s in spec.get("night", []):          # {"inst", "risk", "gate", "sma", "dow"}
        key = ("night", repr(sorted(s.items())), scale)
        if key not in _SL:
            _SL[key] = SV.marks(s["inst"], SV.overnight_pos(s["inst"], s["risk"] * scale, s.get("gate", True), s.get("sma", 210), dow=s.get("dow")))
        out.append(_SL[key])
    for s in spec.get("tom", []):            # {"inst", "risk", "before", "after", "gate"}
        key = ("tom", repr(sorted(s.items())), scale)
        if key not in _SL:
            _SL[key] = SV.marks(s["inst"], SV.tom_pos(s["inst"], s["risk"] * scale, s.get("before", 1), s.get("after", 3), s.get("gate", False)))
        out.append(_SL[key])
    return out

def intraday_book(spec):
    parts = [(leg(k), w, j) for j, (k, w) in enumerate(spec["legs"]) if w > 0]
    if not parts: return None
    return book.merge(parts, max_open=spec["max_open"], max_per_day=spec.get("max_per_day", 20), one_per_inst=spec.get("one_per_inst", True),
                      hedge_guard=spec.get("hedge_guard", False))

def build(spec, scale=1.0, cap_micros=400, P=None):
    K = spec.get("K", 100_000.0)
    if P is None:
        bk = intraday_book(spec); P = r9dp.prep(bk) if bk is not None else None
    sl = sleeves(spec, scale)
    if P is None:
        raise ValueError("need at least one intraday leg (the day grid comes from the intraday prep)")
    return r9dp.build_fast(P, K / 100.0 * scale, cap_micros, sleeves=sl), P

if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "/mnt/project-files/t58-final-bots/round9/dp/base"
    P = None
    for sc in (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0):
        t = time.time(); dp, P = build(BOTC, sc, P=P)
        r9dp.save(f"{out}/BOTC_s{int(sc*100)}.npz", dp, name="BOTC", scale=sc)
        print(sc, round(time.time() - t, 1), float(dp["close"].sum()), len(dp["t_pnl"]), flush=True)
