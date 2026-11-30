"""Round 9: factory trade books -> bar-marked day records for the repo's objective test engine (app/objective_engine, commit d0ca80f).

No factory accounting changes. This module only READS a merged points book (book.merge / r6.bot_book) and the session minute mats, sizes each
trade at a FIXED dollar risk (the objective engine scores a fixed-size stream and sweeps the size per objective itself), and writes the four
day numbers the engine resamples (close, high, low, maxdd, all net dollars from the day's open) plus the trade table.

Sizing (same formula as firm.py R2/R6): micros n = floor(risk$ x w / (risk_pts x micro_pv + cost_per_micro)); a trade that would take the open
micros above ``cap_micros`` is cut to the room left (0 = skipped). Costs: cost_per_micro(inst, "base") = commission + 1 tick per side (the
document's starting default, section 9.2); the engine stresses them x1.5 (A, B) and x2 (C).

Marking (document 9.2 worst case, same order as daypath.from_bars): every minute a trade is open BEFORE its exit minute is marked at the
favourable extreme, then the adverse extreme, then the close; the exit minute books the realised net P&L. Entry price = the open of the entry
minute (the repo engine fills at the next bar's open). Some 15-minute and GC legs fill at fractional prices a few ticks off that open
(test_r9dp: 564 of 3,006 round-8 BOT-A trades), so the adverse mark is floored at the factory's recorded MAE.

``day_mult`` (optional {session day: k}) scales every trade of that day (a size rule known before the day starts, e.g. volatility scaling)."""
from __future__ import annotations
import numpy as np
import firm as F
import book

def path_stats_rows(P):
    """P: (nd, k) point sequences per day (excluding the leading 0) -> high, low, maxdd (the repo's _path_stats, vectorised)."""
    z = np.zeros((P.shape[0], 1)); Q = np.concatenate([z, P], 1)
    run = np.maximum.accumulate(Q, 1)
    return Q.max(1), Q.min(1), (run - Q).max(1)


def build(bk, risk_usd=100.0, cap_micros=40, cost="base", sessions=None, day_mult=None, ep_mode="open", return_trades=False):
    insts = sorted(set(bk["inst"].tolist())) if len(bk["day"]) else []
    M = {i: book.mats(i) for i in insts}
    if sessions is None:
        allds = [M[i]["days"] for i in insts]
        sessions = np.unique(np.concatenate(allds)) if allds else np.zeros(0, "datetime64[D]")
    sessions = np.asarray(sessions, "datetime64[D]")
    nd, NM = sessions.size, book.D.NMIN
    fav = np.zeros((nd, NM)); adv = np.zeros((nd, NM)); clm = np.zeros((nd, NM)); real = np.zeros((nd, NM))
    ntr = np.zeros(nd, int); cday = np.zeros(nd)
    n_t = len(bk["day"])
    t_pnl = np.zeros(n_t); t_mae = np.zeros(n_t); t_mfe = np.zeros(n_t); t_cost = np.zeros(n_t); t_day = np.zeros(n_t, int); t_n = np.zeros(n_t, int)
    keep = np.zeros(n_t, bool)
    open_ = []                                                     # (exit datetime, micros)
    cpm = {i: F.cost_per_micro(i, cost) for i in insts}
    order = np.argsort(bk["entry"], kind="stable")
    for k in order:
        inst = bk["inst"][k]; m = M[inst]; sd = bk["day"][k]
        di = int(np.searchsorted(m["days"], sd)); si = int(np.searchsorted(sessions, sd))
        if di >= len(m["days"]) or m["days"][di] != sd or si >= nd or sessions[si] != sd:
            continue
        base = sd.astype("datetime64[m]") - np.timedelta64(360, "m")
        me = int((bk["entry"][k] - base) / np.timedelta64(1, "m")); mx = int((bk["exit"][k] - base) / np.timedelta64(1, "m")) - 1
        mx = max(min(mx, NM - 1), me)
        t = bk["entry"][k]
        open_ = [x for x in open_ if x[0] > t]
        room = cap_micros - sum(x[1] for x in open_)
        mult = 1.0 if day_mult is None else float(day_mult.get(sd, 1.0))
        rp = float(bk["risk_pts"][k]); pv = F.PVM[inst]
        n = int(np.floor(risk_usd * float(bk["w"][k]) * mult / (rp * pv + cpm[inst]))) if rp > 0 else 0
        n = max(0, min(n, room))
        if n <= 0:
            continue
        d = int(bk["dir"][k]); ep = m["O"][di, me]
        seg = slice(me, mx)                                        # minutes open before the exit minute
        if mx > me:
            hi, lo, cl = m["H"][di, seg], m["L"][di, seg], m["C"][di, seg]
            f = (hi - ep) if d > 0 else (ep - lo); a = (lo - ep) if d > 0 else (ep - hi); c = d * (cl - ep)
            a = np.maximum(a, -float(bk["mae_pts"][k]))          # never deeper than the factory's own MAE (fractional fills, see test_r9dp)
            c = np.maximum(c, a)
            fav[si, seg] += f * n * pv; adv[si, seg] += a * n * pv; clm[si, seg] += c * n * pv
        cost_t = n * cpm[inst]
        pnl = float(bk["pts"][k]) * n * pv - cost_t
        real[si, mx] += pnl
        ntr[si] += 1; cday[si] += cost_t
        hi2 = m["H"][di, me:mx + 1]; lo2 = m["L"][di, me:mx + 1]
        mfe_pts = max(float((hi2.max() - ep) if d > 0 else (ep - lo2.min())), 0.0)
        t_pnl[k] = pnl; t_mae[k] = -float(bk["mae_pts"][k]) * n * pv; t_mfe[k] = mfe_pts * n * pv; t_cost[k] = cost_t; t_day[k] = si; t_n[k] = n
        keep[k] = True
        open_.append((bk["exit"][k], n))
    R = np.cumsum(real, 1)
    # before the first trade of a day every mark is 0, so the sequences start at the open as the repo's builder does
    P = np.empty((nd, 3 * NM)); P[:, 0::3] = R + fav; P[:, 1::3] = R + adv; P[:, 2::3] = R + clm
    high, low, maxdd = path_stats_rows(P)
    close = R[:, -1]
    high = np.maximum(high, np.maximum(close, 0)); low = np.minimum(low, np.minimum(close, 0))
    maxdd = np.maximum(np.minimum(maxdd, high - low), -low)
    ks = np.flatnonzero(keep); ks = ks[np.argsort(bk["entry"][ks], kind="stable")]
    out = dict(dates=sessions, close=close, high=high, low=low, maxdd=maxdd, n_trades=ntr, cost=cday, violations=np.zeros(nd, int),
               t_pnl=t_pnl[ks], t_mae=t_mae[ks], t_mfe=t_mfe[ks], t_cost=t_cost[ks], t_day=t_day[ks])
    # trade times (ET, naive, minute) and size in micros: the scorer replays the firm's non-P&L rules (repo compliance.apply_firm_rules)
    out["t_entry"] = bk["entry"][ks].astype("datetime64[m]"); out["t_exit"] = bk["exit"][ks].astype("datetime64[m]"); out["t_n"] = t_n[ks]
    if return_trades:
        out["t_idx"] = ks
    return out


def save(path, dp, **meta):
    np.savez_compressed(path, **dp, meta=np.array([repr(meta)]))


# ---------------------------------------------------------------- fast path (round 9 search): same accounting as build(), vectorised marks
def prep(bk, cost="base", sessions=None):
    """Everything in build() that does not depend on the size: per-trade unit marks (one micro) and their flat minute indices."""
    insts = sorted(set(bk["inst"].tolist())) if len(bk["day"]) else []
    M = {i: book.mats(i) for i in insts}
    if sessions is None:
        allds = [M[i]["days"] for i in insts]
        sessions = np.unique(np.concatenate(allds)) if allds else np.zeros(0, "datetime64[D]")
    sessions = np.asarray(sessions, "datetime64[D]")
    nd, NM = sessions.size, book.D.NMIN
    cpm = {i: F.cost_per_micro(i, cost) for i in insts}
    order = np.argsort(bk["entry"], kind="stable")
    rows = []                                                       # per kept trade: k, si, mx, unit pnl, cost/micro, unit mfe, mae, denom, w
    idx, uf, ua, uc, owner = [], [], [], [], []
    for k in order:
        inst = bk["inst"][k]; m = M[inst]; sd = bk["day"][k]
        di = int(np.searchsorted(m["days"], sd)); si = int(np.searchsorted(sessions, sd))
        if di >= len(m["days"]) or m["days"][di] != sd or si >= nd or sessions[si] != sd:
            continue
        base = sd.astype("datetime64[m]") - np.timedelta64(360, "m")
        me = int((bk["entry"][k] - base) / np.timedelta64(1, "m")); mx = int((bk["exit"][k] - base) / np.timedelta64(1, "m")) - 1
        mx = max(min(mx, NM - 1), me)
        rp = float(bk["risk_pts"][k]); pv = F.PVM[inst]
        if not rp > 0:
            continue
        d = int(bk["dir"][k]); ep = m["O"][di, me]
        j = len(rows)
        if mx > me:
            hi, lo, cl = m["H"][di, me:mx], m["L"][di, me:mx], m["C"][di, me:mx]
            f = (hi - ep) if d > 0 else (ep - lo); a = (lo - ep) if d > 0 else (ep - hi); c = d * (cl - ep)
            a = np.maximum(a, -float(bk["mae_pts"][k])); c = np.maximum(c, a)
            idx.append(si * NM + np.arange(me, mx)); uf.append(f * pv); ua.append(a * pv); uc.append(c * pv); owner.append(np.full(mx - me, j))
        hi2 = m["H"][di, me:mx + 1]; lo2 = m["L"][di, me:mx + 1]
        mfe_pts = max(float((hi2.max() - ep) if d > 0 else (ep - lo2.min())), 0.0)
        rows.append((k, si, mx, float(bk["pts"][k]) * pv, cpm[inst], mfe_pts * pv, float(bk["mae_pts"][k]) * pv, rp * pv + cpm[inst], float(bk["w"][k])))
    R = np.array(rows, dtype=float).reshape(-1, 9)
    cat = (lambda L, dt=float: np.concatenate(L).astype(dt) if L else np.zeros(0, dt))
    return dict(sessions=sessions, nd=nd, NM=NM, R=R, k=R[:, 0].astype(int), si=R[:, 1].astype(int), mx=R[:, 2].astype(int),
                entry=bk["entry"][R[:, 0].astype(int)], exit=bk["exit"][R[:, 0].astype(int)], day=bk["day"][R[:, 0].astype(int)],
                idx=cat(idx, np.int64), uf=cat(uf), ua=cat(ua), uc=cat(uc), owner=cat(owner, np.int64))


def sizes(P, risk_usd, cap_micros=40, day_mult=None, day_stop=None, day_lock=None):
    """Micros per prepared trade (0 = skipped) with the open cap and optional day governors (no new entry once the day's REALISED net P&L
    is <= -day_stop or >= day_lock; open trades run to their own exits)."""
    R = P["R"]; nt = R.shape[0]; n = np.zeros(nt, int)
    ent, ex, day = P["entry"], P["exit"], P["day"]
    open_ = []; cur = None; closed = []
    for j in range(nt):
        t = ent[j]
        open_ = [x for x in open_ if x[0] > t]
        if day_stop is not None or day_lock is not None:
            if day[j] != cur: cur = day[j]; closed = []
            real = sum(p for (x, p) in closed if x <= t)
            if (day_stop is not None and real <= -day_stop) or (day_lock is not None and real >= day_lock):
                continue
        room = cap_micros - sum(x[1] for x in open_)
        mult = 1.0 if day_mult is None else float(day_mult.get(day[j], 1.0))
        q = int(np.floor(risk_usd * R[j, 8] * mult / R[j, 7]))
        q = max(0, min(q, room))
        if q <= 0: continue
        n[j] = q; open_.append((ex[j], q))
        if day_stop is not None or day_lock is not None:
            closed.append((ex[j], q * (R[j, 3] - R[j, 4])))
    return n


def build_fast(P, risk_usd=100.0, cap_micros=40, n=None, sleeves=(), **gov):
    """``sleeves``: r9sleeve.marks() outputs (positions held across sessions), added to the day marks and the trade table."""
    if n is None: n = sizes(P, risk_usd, cap_micros, **gov)
    nd, NM, R = P["nd"], P["NM"], P["R"]
    w = n[P["owner"]].astype(float) if P["owner"].size else np.zeros(0)
    fav = np.bincount(P["idx"], P["uf"] * w, nd * NM).reshape(nd, NM)
    adv = np.bincount(P["idx"], P["ua"] * w, nd * NM).reshape(nd, NM)
    clm = np.bincount(P["idx"], P["uc"] * w, nd * NM).reshape(nd, NM)
    pnl = n * (R[:, 3] - R[:, 4]); cst = n * R[:, 4]
    real = np.bincount(P["si"] * NM + P["mx"], pnl, nd * NM).reshape(nd, NM)
    keep = n > 0
    ntr = np.bincount(P["si"][keep], minlength=nd); cday = np.bincount(P["si"], cst, nd)
    Rc = np.cumsum(real, 1)
    extra = []
    for sv in sleeves:                                              # map the sleeve's session rows onto this file's sessions
        j = np.searchsorted(P["sessions"], sv["days"]); ok = (j < nd) & (P["sessions"][np.minimum(j, nd - 1)] == sv["days"])
        Rc[j[ok]] += sv["clm"][ok]; fav[j[ok]] += sv["fav"][ok] - sv["clm"][ok]; adv[j[ok]] += sv["adv"][ok] - sv["clm"][ok]
        cday = cday.copy(); np.add.at(cday, j[ok], sv["cost"][ok])
        t = sv["trades"]; tj = j[t["day"]]; tok = ok[t["day"]]
        extra.append((t, tj, tok))
    Q = np.empty((nd, 3 * NM)); Q[:, 0::3] = Rc + fav; Q[:, 1::3] = Rc + adv; Q[:, 2::3] = Rc + clm
    high, low, maxdd = path_stats_rows(Q)
    close = Rc[:, -1]
    high = np.maximum(high, np.maximum(close, 0)); low = np.minimum(low, np.minimum(close, 0))
    maxdd = np.maximum(np.minimum(maxdd, high - low), -low)
    ks = np.flatnonzero(keep)
    out = dict(dates=P["sessions"], close=close, high=high, low=low, maxdd=maxdd, n_trades=ntr, cost=cday, violations=np.zeros(nd, int),
               t_pnl=pnl[ks], t_mae=-n[ks] * R[ks, 6], t_mfe=n[ks] * R[ks, 5], t_cost=cst[ks], t_day=P["si"][ks],
               t_entry=P["entry"][ks].astype("datetime64[m]"), t_exit=P["exit"][ks].astype("datetime64[m]"), t_n=n[ks])
    if extra:                                                       # sleeve trades have no intraday times: the file then carries no rule replay
        for t, tj, tok in extra:
            out["t_pnl"] = np.r_[out["t_pnl"], t["pnl"][tok]]; out["t_mae"] = np.r_[out["t_mae"], t["mae"][tok]]
            out["t_mfe"] = np.r_[out["t_mfe"], t["mfe"][tok]]; out["t_cost"] = np.r_[out["t_cost"], t["cost"][tok]]
            out["t_day"] = np.r_[out["t_day"], tj[tok]]
            np.add.at(out["n_trades"], tj[tok], 1)
        o = np.argsort(out["t_day"], kind="stable")
        for k in ("t_pnl", "t_mae", "t_mfe", "t_cost", "t_day"): out[k] = out[k][o]
        for k in ("t_entry", "t_exit", "t_n"): out.pop(k)
    return out
