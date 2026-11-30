"""Round 9: positions held ACROSS sessions (Gate 27, overnight drift, turn of the month) as minute-level marks for the objective engine.

A sleeve is a matrix ``pos[i, m]`` of micro contracts held during bar m of session i (bar m runs from the close of bar m-1 to its own close;
bar 0's previous close is the last bar of the previous session). Accounting (additive, nothing in the factory or the engine changes):
  P&L of a bar   pos x (C[i, m] - previous close) x micro point value, on the back-adjusted 1m closes (so contract rolls add no P&L).
  marks          worst case inside the bar, as in r9dp: favourable extreme, then adverse extreme, then the close.
  costs          every change of position pays half the round-turn cost per micro (commission + 1 tick a side = firm.cost_per_micro "base"),
                 booked on that bar; a held position pays one round turn per micro on each roll day (ES / NQ: the second Thursday of
                 Mar, Jun, Sep, Dec; GC: the 20th, or the next session, of Jan, Mar, May, Jul, Sep, Nov), booked at the session's first bar.
  trades         for the engine's trade table a held position is cut into trades: Gate 27 by calendar month, the others at every exit.
Notional for Gate 27 sizing uses the back-adjusted close as the price level (the mats carry no unadjusted series): a documented approximation.
"""
from __future__ import annotations
import numpy as np
import firm as F
import book

NM = book.D.NMIN


def roll_days(days, inst):
    d = days.astype("datetime64[D]")
    y = d.astype("datetime64[Y]").astype(int) + 1970; mo = d.astype("datetime64[M]").astype(int) % 12 + 1
    dom = (d - d.astype("datetime64[M]")).astype(int) + 1
    wd = (d.astype("datetime64[D]").view("int64") - 4) % 7          # 0 = Monday
    out = np.zeros(d.size, bool)
    if inst in ("ES", "NQ"):
        for yy in np.unique(y):
            for mm in (3, 6, 9, 12):
                sel = np.flatnonzero((y == yy) & (mo == mm) & (wd == 3))
                if sel.size >= 2: out[sel[1]] = True
    else:
        for yy in np.unique(y):
            for mm in (1, 3, 5, 7, 9, 11):
                sel = np.flatnonzero((y == yy) & (mo == mm) & (dom >= 20))
                if sel.size: out[sel[0]] = True
    return out


def marks(inst, pos, cost="base", split="exit", month_of=None):
    """-> dict(fav, adv, clm: (nd, NM) session-cumulative $ marks; cost (nd,); trades: pnl, mae, mfe, cost, day)."""
    m = book.mats(inst); O, H, L, C = m["O"], m["H"], m["L"], m["C"]; nd = C.shape[0]; pv = F.PVM[inst]; cpm = F.cost_per_micro(inst, cost)
    pos = np.asarray(pos, float)
    prevC = np.empty_like(C); prevC[:, 1:] = C[:, :-1]; prevC[0, 0] = O[0, 0]; prevC[1:, 0] = C[:-1, -1]
    prevpos = np.empty_like(pos); prevpos[:, 1:] = pos[:, :-1]; prevpos[0, 0] = 0.0; prevpos[1:, 0] = pos[:-1, -1]
    bar = pos * (C - prevC) * pv
    cst = np.abs(pos - prevpos) * cpm / 2.0
    rd = roll_days(m["days"], inst)
    cst[rd, 0] += np.abs(prevpos[rd, 0]) * cpm
    net = bar - cst
    cum = np.cumsum(net, 1)
    before = cum - net                                               # cumulative up to the previous bar
    up = np.where(pos > 0, H - prevC, prevC - L) * np.abs(pos) * pv  # favourable move inside the bar vs the previous close
    dn = np.where(pos > 0, L - prevC, prevC - H) * np.abs(pos) * pv
    fav = before - cst + up                                          # up >= bar >= dn by construction (H >= C >= L)
    adv = before - cst + dn
    clm = cum
    # ---- trades
    flat = pos.ravel(); pflat = prevpos.ravel()
    held = (flat != 0) | (pflat != 0)
    seg_start = (pflat == 0) & (flat != 0)
    if split == "month" and month_of is not None:
        mo = np.repeat(month_of, NM)
        newm = np.r_[True, mo[1:] != mo[:-1]]
        seg_start |= newm & (flat != 0)
    sid = np.cumsum(seg_start) * held                               # 0 = not in a trade; a closing bar (pos 0, prev != 0) stays in its trade
    # a closing bar with pos 0 must belong to the trade that ended: its sid is cumsum value (unchanged), held is True -> ok
    ids = np.flatnonzero(sid)
    tr = dict(pnl=np.zeros(0), mae=np.zeros(0), mfe=np.zeros(0), cost=np.zeros(0), day=np.zeros(0, int), n=np.zeros(0, int))
    if ids.size:
        s = sid[ids]; nflat = net.ravel()[ids]; cflat = cst.ravel()[ids]
        k = np.unique(s); first = np.searchsorted(s, k); last = np.r_[first[1:], s.size] - 1
        pnl = np.add.reduceat(nflat, first); cc = np.add.reduceat(cflat, first)
        run = np.cumsum(nflat); base = np.r_[0.0, run][first]
        rel = run - np.repeat(base, np.diff(np.r_[first, s.size]))
        lowx = rel - nflat + dn.ravel()[ids]; highx = rel - nflat + up.ravel()[ids]
        mae = np.minimum.reduceat(np.minimum(rel, lowx), first); mfe = np.maximum.reduceat(np.maximum(rel, highx), first)
        tr = dict(pnl=pnl, mae=np.minimum(mae, 0.0), mfe=np.maximum(mfe, 0.0), cost=cc, day=ids[last] // NM,
                  n=np.maximum.reduceat(np.abs(flat[ids]), first).astype(int))
    return dict(days=m["days"], fav=fav, adv=adv, clm=clm, cost=cst.sum(1), trades=tr, nd=nd)


def session_closes(inst):
    m = book.mats(inst); return m["days"], m["C"][:, -1].copy()


# --------------------------------------------------------------------------------------------------------- Gate 27 (repo app/bots/gate27.py)
def gate27_qty(inst, K=100_000.0, sma=210, vol=60, tgt_pct=0.5, lev=5.0, phase=3, legs=("ES", "GC"), ensemble=None, w=1.0):
    """Micro quantities, the repo's backtest_basket loop (compound=False, whole contracts, round to nearest) on session closes over the union
    calendar of the legs. Returns q[i] = micros of ``inst`` held during its own session i."""
    ser = {k: session_closes(k) for k in legs}
    first = max(ser[k][0][0] for k in legs)                         # the repo's basket: union calendar from the day every leg has history
    idx = np.unique(np.concatenate([ser[k][0] for k in legs])); idx = idx[idx >= first]
    px = {k: _ffill_on(ser[k][0], ser[k][1], idx) for k in legs}
    nd = idx.size; month = idx.astype("datetime64[M]")
    pvm = {k: F.PVM[k] for k in legs}
    qty = {k: 0.0 for k in legs}; start_n = {k: 0.0 for k in legs}; target = {k: 0.0 for k in legs}; step = phase
    out = np.zeros(nd)
    for i in range(nd):
        if i > 0 and month[i] != month[i - 1]:
            sigs = {}
            for k in legs:
                c = px[k][:i]; c = c[np.isfinite(c)]
                need = max(sma if ensemble is None else max(ensemble), vol + 1)
                if c.size < need: sigs[k] = None; continue
                r = c[-vol:] / c[-vol - 1:-1] - 1.0; v = float(np.std(r, ddof=1))
                if ensemble is None: g = 1.0 if c[-1] > c[-sma:].mean() else 0.0
                else: g = float(np.mean([c[-1] > c[-s:].mean() for s in ensemble]))
                sigs[k] = (g, v)
            longs = [k for k, s in sigs.items() if s and s[0] > 0 and s[1] > 1e-9]
            budget = K * tgt_pct / 100.0; kk = budget / np.sqrt(len(longs)) if longs else 0.0
            wl = {k: (w.get(k, 1.0) if isinstance(w, dict) else w) for k in legs}       # leg weight = multiple of its share (BOT_C: ES .16, GC .28)
            new = {k: (kk * wl[k] * s[0] / s[1] if (s and s[0] > 0 and s[1] > 1e-9) else 0.0) for k, s in sigs.items() if s is not None}
            gross = sum(new.values()); cap = K * lev
            if gross > cap > 0: new = {k: v * cap / gross for k, v in new.items()}
            for k in legs:
                start_n[k] = qty[k] * px[k][i - 1] * pvm[k]
                target[k] = new.get(k, target[k])
            step = 0
        if step < phase:
            step += 1
            for k in legs:
                want = start_n[k] + (target[k] - start_n[k]) * min(step, phase) / phase
                unit = px[k][i] * pvm[k]
                qty[k] = float(max(0, int(np.floor(want / unit + 0.5)))) if unit > 0 and want > 0 else 0.0
        out[i] = qty[inst] if inst in qty else 0.0
    # onto this instrument's own sessions: the quantity HELD DURING each of them = the union-calendar quantity set at the previous union close
    # (so a data gap in one leg, e.g. GC 2020-01 .. 2020-07, behaves as in the repo basket, which forward-fills the missing closes)
    own = session_closes(inst)[0]
    j = np.searchsorted(idx, own, side="left") - 1
    return np.where(j >= 0, out[np.maximum(j, 0)], 0.0)


def _ffill_on(d, c, idx):
    j = np.searchsorted(d, idx, side="right") - 1
    v = np.where(j >= 0, c[np.maximum(j, 0)], np.nan)
    return v


def gate27_pos(inst, **kw):
    q = gate27_qty(inst, **kw)                                       # held during each own session
    m = book.mats(inst); nd = m["C"].shape[0]
    pos = np.zeros((nd, NM)); pos[:, :] = q[:, None]
    return pos


# --------------------------------------------------------------------------------------------------------- overnight drift / turn of month
def trend_state(inst, sma=210):
    d, c = session_closes(inst)
    s = np.array([c[i - sma:i].mean() if i >= sma else np.nan for i in range(c.size)])
    return np.where(np.isfinite(s), (np.r_[np.nan, c[:-1]] > s).astype(float), 0.0)  # known at the start of session i (closes < i)


def night_sigma(inst, look=60):
    """Trailing std (points) of the overnight move C[i-1, last] -> C[i, 929], from nights strictly before session i."""
    m = book.mats(inst); C = m["C"]
    on = np.r_[np.nan, C[1:, 929] - C[:-1, -1]]
    s = np.full(on.size, np.nan)
    for i in range(look + 1, on.size): s[i] = np.nanstd(on[i - look:i], ddof=1)
    return s


def overnight_pos(inst, risk_usd=200.0, gate=True, sma=210, exit_m=930, dow=None):
    """Long from the close of session i-1 to the close of bar exit_m-1 of session i; micros = floor(risk$ / (sigma_night x pv))."""
    m = book.mats(inst); nd = m["C"].shape[0]; pv = F.PVM[inst]
    sg = night_sigma(inst); g = trend_state(inst, sma) if gate else np.ones(nd)
    q = np.where(np.isfinite(sg) & (sg > 0), np.floor(risk_usd / (np.where(sg > 0, sg, 1) * pv)), 0) * (g > 0)
    if dow is not None:
        wd = (m["days"].view("int64") - 4) % 7; q = q * np.isin(wd, dow)
    pos = np.zeros((nd, NM)); pos[:, :exit_m] = q[:, None]
    return pos


def tom_pos(inst, risk_usd=200.0, before=1, after=3, gate=False, sma=210):
    """Turn of the month: long through the last ``before`` sessions of a month and the first ``after`` of the next (close to close);
    micros from the trailing 60-day daily std."""
    m = book.mats(inst); d = m["days"]; nd = d.size; pv = F.PVM[inst]; c = m["C"][:, -1]
    mon = d.astype("datetime64[M]"); newm = np.r_[True, mon[1:] != mon[:-1]]
    k_fw = np.zeros(nd, int); k_bw = np.zeros(nd, int)              # place in the month from the start (1..) and from the end (-1..)
    starts = np.flatnonzero(newm); ends = np.r_[starts[1:], nd]
    for a, b in zip(starts, ends):
        k_fw[a:b] = np.arange(1, b - a + 1); k_bw[a:b] = -np.arange(b - a, 0, -1)
    hold = (k_fw <= after) | (k_bw >= -before)                        # held during these sessions, close to close
    dr = np.r_[np.nan, np.diff(c)]
    sd = np.array([np.nanstd(dr[max(0, i - 60):i], ddof=1) if i > 61 else np.nan for i in range(nd)])
    q = np.where(np.isfinite(sd) & (sd > 0), np.floor(risk_usd / (np.where(sd > 0, sd, 1) * pv)), 0)
    if gate: q = q * (trend_state(inst, sma) > 0)
    pos = np.zeros((nd, NM)); pos[hold, :] = q[hold, None]
    return pos
