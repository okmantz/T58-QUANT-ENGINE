"""Round 9 new intraday legs (additive; built with the factory's own feats / _emit / simulate, so fills, stops and targets follow the same rules).

H9-1  TODG  intraday momentum (Gao, Han, Li and Zhou 2018, "Market intraday momentum"): the return from the prior RTH close to ``sig_m``
            sets the direction of a trade entered at the open of ``ent_m`` and held to ``hold_to``; stop ``sm`` x ATR from the entry bar's
            previous close; optional |return| >= thr x ATR. ES and NQ.
H9-4  TOMR  turn of the month, RTH only: long at the open of ``ent_m`` on the last ``before`` sessions of a month and the first ``after``
            of the next, out at ``hold_to``, stop ``sm`` x ATR.
Minutes are counted from 18:00 ET (930 = 09:30, 960 = 10:00, 1290 = 15:30, 1314 = 15:54, 1319 = 15:59).
"""
from __future__ import annotations
import numpy as np
import factory as F

PFX = "R9"


def fam_todg(inst, sig_m=960, ent_m=1290, hold_to=1319, sm=0.3, thr=0.0, ref="pdc", sealed=False):
    f = F.feats(inst, sealed); M = f["M"]; C = M["C"]
    base = f["pdc"] if ref == "pdc" else M["O"][:, F.RTH_OPEN]
    r = (C[:, sig_m - 1] - base) / f["atr"]
    dd = np.where(r > thr, 1, np.where(r < -thr, -1, 0))
    dd = np.nan_to_num(dd).astype(np.int64)
    mm = np.full(f["nd"], ent_m - 1, np.int64)
    st = C[:, ent_m - 1] - dd * sm * f["atr"]
    return F._emit(f, inst, mm, dd, st, np.nan, hold_to, f"TODG_{ref}_{sig_m}_{ent_m}_{hold_to}_s{sm}_t{thr}@{inst}")


def fam_tomr(inst, before=1, after=3, ent_m=930, hold_to=1314, sm=0.5, sealed=False):
    f = F.feats(inst, sealed); M = f["M"]; d = M["days"]; nd = f["nd"]
    mon = d.astype("datetime64[M]"); newm = np.r_[True, mon[1:] != mon[:-1]]
    starts = np.flatnonzero(newm); ends = np.r_[starts[1:], nd]
    k_fw = np.zeros(nd, int); k_bw = np.zeros(nd, int)
    for a, b in zip(starts, ends):
        k_fw[a:b] = np.arange(1, b - a + 1); k_bw[a:b] = -np.arange(b - a, 0, -1)
    on = (k_fw <= after) | (k_bw >= -before)
    on[ends[-1] - 1] = on[ends[-1] - 1] and k_fw[ends[-1] - 1] <= after     # the last month in the data has no known end: only its first days
    dd = on.astype(np.int64)
    mm = np.full(nd, ent_m - 1, np.int64)
    st = M["C"][:, ent_m - 1] - sm * f["atr"]
    return F._emit(f, inst, mm, dd, st, np.nan, hold_to, f"TOMR_b{before}_a{after}_{ent_m}_s{sm}@{inst}")


# pre-registered grids (logged as trials when built)
GRID = {}
for inst in ("ES", "NQ"):
    for sig in (960, 990):
        for sm in (0.3, 0.5):
            for thr in (0.0, 0.25):
                GRID[f"TODG_{inst}_{sig}_{sm}_{thr}"] = (fam_todg, dict(sig_m=sig, ent_m=1290, hold_to=1319, sm=sm, thr=thr), inst)
    for b, a in ((1, 3), (1, 2), (2, 3)):
        for sm in (0.5, 1.0):
            GRID[f"TOMR_{inst}_{b}{a}_{sm}"] = (fam_tomr, dict(before=b, after=a, sm=sm), inst)


def get(key):
    fn, kw, inst = GRID[key]
    b = fn(inst, **kw)
    if b is not None: b["leg"] = np.array([key] * len(b["day"]))
    return b
