/* T58 engine: port of the SMC Structure Suite + indicators. Classic script (also runs in Node). */
(function (T) {
  'use strict';
  function ema(v, n) { const out = Array(v.length).fill(null); if (v.length < n) return out;
    let s = 0; for (let i = 0; i < n; i++) s += v[i]; let e = s / n; out[n - 1] = e; const k = 2 / (n + 1);
    for (let i = n; i < v.length; i++) { e += k * (v[i] - e); out[i] = e; } return out; }
  function sma(v, n) { const out = Array(v.length).fill(null); let s = 0;
    for (let i = 0; i < v.length; i++) { s += v[i]; if (i >= n) s -= v[i - n]; if (i >= n - 1) out[i] = s / n; } return out; }
  function atr(b, n = 14) { const out = []; let a = 0;
    for (let i = 0; i < b.length; i++) { const p = i ? b[i - 1].c : b[i].o;
      const tr = Math.max(b[i].h - b[i].l, Math.abs(b[i].h - p), Math.abs(b[i].l - p));
      a = i < n ? (a * i + tr) / (i + 1) : (a * (n - 1) + tr) / n; out.push(a); } return out; }
  function rsi(c, n = 14) { const out = Array(c.length).fill(null); let g = 0, l = 0;
    for (let i = 1; i < c.length; i++) { const d = c[i] - c[i - 1], u = Math.max(d, 0), w = Math.max(-d, 0);
      if (i <= n) { g += u / n; l += w / n; } else { g = (g * (n - 1) + u) / n; l = (l * (n - 1) + w) / n; }
      if (i >= n) out[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l); } return out; }

  /* 3-candle pullback structure engine: a line-for-line port of f_engine() in tradingview/t58_smc_suite.pine.
     The opposite-side candidate is carried forward from the extreme bar, so the confirming candles' wicks count. */
  function structure(b, resets) {
    let cH, cHi, cL, cLi, mode = 1, pbH = 0, pbL = 0, prevH = null, prevL = null, lastH = null, lastL = null,
      usedH = true, usedL = true, bias = 0, streak = 0;
    const swings = [], events = [], marks = new Set(), biasAt = [];
    for (let i = 0; i < b.length; i++) {
      const x = b[i];
      if (i === 0 || (resets && resets.has(i))) { cH = x.h; cHi = i; cL = x.l; cLi = i; mode = 1; pbH = 0; pbL = 0; }
      if (!usedH && x.c > lastH.p) { const choch = bias !== 1; bias = 1; streak = choch ? 0 : streak + 1; usedH = true;
        events.push({ i, from: lastH.i, price: lastH.p, dir: 1, type: choch ? 'CHoCH' : 'BOS', streak }); }
      if (!usedL && x.c < lastL.p) { const choch = bias !== -1; bias = -1; streak = choch ? 0 : streak + 1; usedL = true;
        events.push({ i, from: lastL.i, price: lastL.p, dir: -1, type: choch ? 'CHoCH' : 'BOS', streak }); }
      biasAt.push(bias);
      if (mode === 1) {
        if (x.h > cH) { cH = x.h; cHi = i; pbH = 0; cL = x.l; cLi = i; }
        else {
          pbH++;
          if (x.l < cL) { cL = x.l; cLi = i; }
          if (pbH >= 3) { const label = prevH === null ? 'H' : cH > prevH ? 'HH' : 'LH';
            swings.push({ i: cHi, at: i, price: cH, high: true, label }); marks.add(i);
            prevH = cH; lastH = { p: cH, i: cHi }; usedH = false; mode = -1; pbL = 0; }
        }
      } else if (x.l < cL) { cL = x.l; cLi = i; pbL = 0; cH = x.h; cHi = i; }
      else {
        pbL++;
        if (x.h > cH) { cH = x.h; cHi = i; }
        if (pbL >= 3) { const label = prevL === null ? 'L' : cL < prevL ? 'LL' : 'HL';
          swings.push({ i: cLi, at: i, price: cL, high: false, label }); marks.add(i);
          prevL = cL; lastL = { p: cL, i: cLi }; usedL = false; mode = 1; pbH = 0; }
      }
    }
    const candidate = b.length ? (mode === 1 ? { high: true, i: cHi, price: cH } : { high: false, i: cLi, price: cL }) : null;
    return { swings, events, bias, streak, marks, biasAt, candidate };
  }
  const phase = (s) => s.bias === 0 ? 'No structure yet' : s.streak === 0 ? 'Change of Character' :
    s.streak === 1 ? 'Trend Confirmation' : 'Trending';

  function fvgs(b) { const out = [];
    for (let i = 2; i < b.length; i++) {
      if (b[i].l > b[i - 2].h) out.push({ i: i - 2, born: i, top: b[i].l, bot: b[i - 2].h, dir: 1 });
      if (b[i].h < b[i - 2].l) out.push({ i: i - 2, born: i, top: b[i - 2].l, bot: b[i].h, dir: -1 });
    }
    return out; }

  /* mode 'script': displacement on the 3rd candle, OB = candle [1] (as in the Pine file).
     mode 'classic': displacement on the middle candle, OB = last opposite candle before it. */
  function orderBlocks(b, o = {}) {
    const a = atr(b), mult = o.mult || 1.5, out = [], classic = o.mode === 'classic';
    for (let i = 2; i < b.length; i++) {
      const imp = classic ? b[i - 1] : b[i];
      for (const dir of [1, -1]) {
        const gap = dir === 1 ? b[i].l > b[i - 2].h : b[i].h < b[i - 2].l;
        if (!gap || (imp.c - imp.o) * dir <= mult * a[i]) continue;
        let j = classic ? i - 2 : i - 1;
        if (classic) { for (let k = i - 2; k >= Math.max(0, i - 8); k--) if ((b[k].c - b[k].o) * dir < 0) { j = k; break; } }
        let top = b[j].h, bot = b[j].l;
        if (o.refine === false) for (let k = j - 1; k >= Math.max(0, j - ((o.maxCluster || 6) - 1)) && (b[k].c - b[k].o) * dir < 0; k--) {
          top = Math.max(top, b[k].h); bot = Math.min(bot, b[k].l); }
        out.push({ i: j, born: i, top, bot, dir });
      }
    }
    return out; }

  /* Marks zones invalidated (close through far edge), tapped, and strong (followed by a BOS/CHoCH). */
  function zoneState(b, zones, events) {
    for (const z of zones) {
      z.dead = null; z.tapped = null;
      for (let k = z.born + 1; k < b.length; k++) {
        if (z.tapped === null && (z.dir === 1 ? b[k].l <= z.top : b[k].h >= z.bot)) z.tapped = k;
        if (z.dir === 1 ? b[k].c < z.bot : b[k].c > z.top) { z.dead = k; break; }
      }
      z.strong = events.some(e => e.dir === z.dir && e.i >= z.born - 1 && e.i <= z.born + 10);
    }
    return zones; }

  /* "Supply / demand zones are only valid once" (MS-LSD). A zone is used up when price has already
     tapped it, left by at least one ATR, and is now coming back for a second visit. */
  function markUsed(b, zones, a) {
    for (const z of zones) {
      z.used = false;
      if (z.tapped === null) continue;
      let left = false;
      for (let k = z.tapped; k < b.length; k++) {
        const away = z.dir === 1 ? b[k].c > z.top + a[k] : b[k].c < z.bot - a[k];
        if (away) left = true;
        else if (left && (z.dir === 1 ? b[k].l <= z.top : b[k].h >= z.bot)) { z.used = true; break; }
      }
      /* it has already delivered its reaction if price left and has not come back yet after an earlier visit */
      z.left = left;
    }
    return zones;
  }

  /* Equal highs / equal lows: two swings within a tenth of an ATR that price has not traded through.
     Both DTR and MS-LSD list these as liquidity. */
  function equalLevels(b, swings, a) {
    const out = [], tol = (a.length ? a[a.length - 1] : 0) * 0.1;
    for (const high of [true, false]) {
      const s = swings.filter(q => q.high === high).slice(-12);
      for (let i = 1; i < s.length; i++) for (let j = 0; j < i; j++) {
        if (Math.abs(s[i].price - s[j].price) > tol) continue;
        const price = high ? Math.max(s[i].price, s[j].price) : Math.min(s[i].price, s[j].price);
        if (b.slice(s[i].i + 1).some(x => high ? x.h > price : x.l < price)) continue;
        out.push({ i: s[j].i, j: s[i].i, price, high, name: high ? 'EQH' : 'EQL' });
      }
    }
    return out;
  }

  const fmt = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', hourCycle: 'h23',
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
  const cache = new Map();
  function ny(t) { let r = cache.get(t); if (r) return r; const p = {};
    for (const q of fmt.formatToParts(new Date(t))) p[q.type] = q.value;
    r = { day: `${p.year}-${p.month}-${p.day}`, min: (+p.hour % 24) * 60 + +p.minute };
    if (cache.size > 20000) cache.clear(); cache.set(t, r); return r; }
  /* Trading day rolls at 18:00 New York. */
  const tradeDay = (t) => ny(t + 6 * 3600e3).day;

  const SESSIONS = [
    { key: 'Asia', from: 20 * 60, to: 24 * 60 },
    { key: 'LDN', from: 2 * 60, to: 5 * 60 },
    { key: 'NY', from: 7 * 60, to: 10 * 60 }];

  /* Monday of the trading week */
  const weekKey = (t) => { const d = new Date(tradeDay(t) + 'T12:00:00Z'); d.setUTCDate(d.getUTCDate() - ((d.getUTCDay() + 6) % 7)); return d.toISOString().slice(0, 10); };

  /* Session, previous-day and previous-week levels, with wick-through-close-back sweeps. */
  function liquidity(b) {
    const levels = [], sweeps = [], boxes = [];
    if (!b.length || b[0].t == null) return { levels, sweeps, boxes };
    for (const s of SESSIONS) {
      let cur = null;
      const done = () => { if (!cur) return; boxes.push(cur);
        levels.push({ i: cur.hi, from: cur.end + 1, price: cur.top, high: true, name: s.key + ' H' });
        levels.push({ i: cur.lo, from: cur.end + 1, price: cur.bot, high: false, name: s.key + ' L' }); cur = null; };
      for (let i = 0; i < b.length; i++) {
        const m = ny(b[i].t).min, inside = m >= s.from && m < s.to;
        if (inside) {
          if (!cur) cur = { name: s.key, start: i, end: i, top: b[i].h, bot: b[i].l, hi: i, lo: i };
          cur.end = i; if (b[i].h > cur.top) { cur.top = b[i].h; cur.hi = i; } if (b[i].l < cur.bot) { cur.bot = b[i].l; cur.lo = i; }
        } else done();
      }
      if (cur) boxes.push(cur);
    }
    const days = [];
    b.forEach((x, i) => { const d = tradeDay(x.t); let r = days[days.length - 1];
      if (!r || r.d !== d) days.push(r = { d, start: i, top: x.h, bot: x.l });
      r.top = Math.max(r.top, x.h); r.bot = Math.min(r.bot, x.l); });
    /* skip the first day in view: it is almost always cut off */
    for (let k = 2; k < days.length; k++) {
      const p = days[k - 1], n = days[k];
      levels.push({ i: n.start, from: n.start, until: days[k + 1] ? days[k + 1].start : b.length, price: p.top, high: true, name: 'PDH' });
      levels.push({ i: n.start, from: n.start, until: days[k + 1] ? days[k + 1].start : b.length, price: p.bot, high: false, name: 'PDL' });
    }
    const weeks = [];
    b.forEach((x, i) => { const w = weekKey(x.t); let r = weeks[weeks.length - 1];
      if (!r || r.w !== w) weeks.push(r = { w, start: i, top: x.h, bot: x.l });
      r.top = Math.max(r.top, x.h); r.bot = Math.min(r.bot, x.l); });
    for (let k = 2; k < weeks.length; k++) {
      const p = weeks[k - 1], w = weeks[k], until = weeks[k + 1] ? weeks[k + 1].start : b.length;
      levels.push({ i: w.start, from: w.start, until, price: p.top, high: true, name: 'PWH' });
      levels.push({ i: w.start, from: w.start, until, price: p.bot, high: false, name: 'PWL' });
    }
    for (const l of levels) {
      const span = l.name[1] === 'W' ? 7 * 24 * 3600e3 : 24 * 3600e3;
      const end = Math.min(l.until || b.length, l.from + Math.ceil(span / Math.max(60e3, step(b))));
      for (let k = l.from; k < end; k++) {
        const x = b[k];
        if (!(l.high ? x.h > l.price : x.l < l.price)) continue;
        if (l.taken === undefined) l.taken = k;
        /* as in the script, a close beyond does not use up the sweep: a later wick-and-return still counts */
        if (l.high ? x.c < l.price : x.c > l.price) {
          sweeps.push({ i: k, price: l.price, name: l.name, dir: l.high ? -1 : 1, extreme: l.high ? x.h : x.l }); break; }
      }
    }
    sweeps.sort((x, y) => x.i - y.i);
    return { levels, sweeps, boxes };
  }
  /* Opening range for the newest candle's New York day. `open` is minutes after midnight ET. */
  function openingRange(b, open, minutes) {
    const n = b.length;
    if (!n || b[0].t == null) return null;
    const day = ny(b[n - 1].t).day, tf = Math.max(1, Math.round(step(b.slice(-20)) / 60e3));
    const idx = [];
    for (let i = n - 1; i >= 0; i--) { const t = ny(b[i].t); if (t.day !== day) break; if (t.min >= open) idx.unshift(i); }
    if (!idx.length) return { state: ny(b[n - 1].t).min < open ? 'before' : 'hidden', tf };
    if (tf > minutes) return { state: 'tf', tf };
    if (ny(b[idx[0]].t).min >= open + tf) return { state: 'hidden', tf };
    const inside = idx.filter(i => ny(b[i].t).min < open + minutes), after = idx.filter(i => ny(b[i].t).min >= open + minutes);
    const high = Math.max(...inside.map(i => b[i].h)), low = Math.min(...inside.map(i => b[i].l));
    return { state: after.length ? 'done' : 'forming', tf, start: inside[0], end: inside[inside.length - 1], high, low, after };
  }
  function step(b) { return b.length > 1 ? Math.max(1, (b[b.length - 1].t - b[0].t) / (b.length - 1)) : 60e3; }

  /* Build higher-timeframe candles from the ones on screen. */
  function aggregate(b, minutes) {
    const out = [], ms = minutes * 60e3; let key = null, cur = null;
    for (const x of b) {
      const k = Math.floor(x.t / ms);
      if (k !== key) { key = k; out.push(cur = { t: k * ms, o: x.o, h: x.h, l: x.l, c: x.c, v: x.v || 0 }); }
      else { cur.h = Math.max(cur.h, x.h); cur.l = Math.min(cur.l, x.l); cur.c = x.c; cur.v += x.v || 0; }
    }
    return out;
  }
  /* Stage wording used by the script's dashboard */
  const stage = (bias, streak) => bias === 0 ? '—' : streak === 0 ? 'Change of Character' : streak === 1 ? 'Expansion' : 'Continuation';
  /* Weekly / daily context rows of the script's dashboard. null when the chart does not reach back far enough. */
  function htfContext(b) {
    const res = { daily: null, weekly: null };
    if (!b.length || b[0].t == null) return res;
    const group = (key) => { const g = []; for (const x of b) { const k = key(x.t); let r = g[g.length - 1];
      if (!r || r.k !== k) g.push(r = { k, h: x.h, l: x.l, c: x.c }); r.h = Math.max(r.h, x.h); r.l = Math.min(r.l, x.l); r.c = x.c; } return g; };
    const d = group(tradeDay), w = group(weekKey), out = (dir, text) => ({ dir, text });
    if (d.length >= 3) { const p = d[d.length - 2], n = d[d.length - 1];
      res.daily = n.c < p.l ? out(-1, 'Close < Prev D Low') : n.c > p.h ? out(1, 'Close > Prev D High') : out(0, 'Inside Prev D Range'); }
    if (w.length >= 3) { const p = w[w.length - 2], n = w[w.length - 1];
      res.weekly = n.h > p.h && n.c < p.h ? out(-1, 'Swept W High') : n.c < p.l ? out(-1, 'Swept W Low') : n.c > p.h ? out(1, 'Close > Prev W High') : out(0, 'Inside Prev W Range'); }
    return res;
  }

  function analyze(b, o = {}) {
    const main = structure(b);
    const internal = structure(b, main.marks);
    const gaps = zoneState(b, fvgs(b), main.events);
    let blocks = orderBlocks(b, o.ob);
    /* "Bias-Aligned Only": keep a block only if swing bias agreed on the candle that created it */
    if (o.ob && o.ob.aligned) blocks = blocks.filter(z => main.biasAt[z.born] === z.dir);
    const obs = zoneState(b, blocks, main.events);
    const c = b.map(x => x.c), a = atr(b);
    markUsed(b, obs, a); markUsed(b, gaps, a);
    return { bars: b, main, internal, fvgs: gaps, obs, liq: liquidity(b), atr: a, equal: equalLevels(b, main.swings, a),
      ema20: ema(c, 20), ema50: ema(c, 50), ema200: ema(c, 200), rsi: rsi(c), closes: c };
  }
  Object.assign(T, { ema, sma, atr, rsi, structure, phase, fvgs, orderBlocks, zoneState, liquidity, openingRange, markUsed, equalLevels, aggregate, stage, htfContext, weekKey, analyze, ny, tradeDay, SESSIONS });
})(typeof window !== 'undefined' ? (window.T58 = window.T58 || {}) : (global.T58 = global.T58 || {}));
