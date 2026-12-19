/* DTR Method: Macro (you) -> H4 phase -> M30 body midpoints -> M3 displacement, 0.50, closed candle.
   Source: DTR textbook v3.0 / student handbook v1.0 (see Resources).
   ONE CHART IS ENOUGH: scan only your M3 chart. The M30 candles, their body midpoints and the phase are built
   from the M3 candles on screen and in the candle memory (js/history.js), so no H4 or M30 screenshot is needed.
   The handbook leaves "meaningful" candles, area width and stop buffer to judgment; the numbers in
   TUNE are this app's defaults for those, and are the only invented values. */
(function (T) {
  'use strict';
  const TUNE = {
    m30Body: 1.2,      /* M30 candle body at least this multiple of the recent average body */
    m30Solid: 0.6,     /* body as a share of the candle's range (small wicks) */
    areaHalf: 0.2,     /* reaction area: midpoint +/- this share of the body */
    legAtr: 3,         /* M3 displacement covers at least this many ATRs */
    legEff: 0.6,       /* net progress / sum of candle bodies (little overlap) */
    legBars: 25,       /* longest leg */
    stopAtr: 0.05,     /* buffer beyond the confirmation candle wick */
    minTargetR: 1,     /* skip objectives closer than this */
    freshBars: 3,      /* a signal older than this many closed candles is stale */
    m30Min: 5,         /* closed M30 candles needed on the one chart before midpoints and the phase are built */
    phaseHours: 4      /* the phase estimate compares the last 4 hours (one H4 candle's worth of M30 candles) */
  };
  const H4_HOURS = 12, M30_HOURS = 24;
  const PHASES = { active: 'Active delivery', retrace: 'Retracement', resume: 'Potential resumption', unclear: 'Unclear' };

  /* Mirror bearish charts so every test below reads as a buy. */
  const mirror = (b, dir) => dir === 1 ? b : b.map(x => ({ ...x, o: -x.o, c: -x.c, h: -x.l, l: -x.h }));
  const top = (x) => Math.max(x.o, x.c), bottom = (x) => Math.min(x.o, x.c);

  /* Meaningful macro-aligned candles that have not been closed through. */
  function m30Candles(bars, dir) {
    const b = mirror(bars, dir), out = [];
    for (let i = 3; i < b.length; i++) {
      const x = b[i], body = x.c - x.o, range = x.h - x.l;
      if (body <= 0 || !range) continue;
      const prior = b.slice(Math.max(0, i - 20), i), avg = prior.reduce((s, p) => s + Math.abs(p.c - p.o), 0) / prior.length;
      if (body < TUNE.m30Body * avg || body / range < TUNE.m30Solid) continue;
      if (b.slice(i + 1).some(p => p.c < x.o)) continue;
      out.push({ i, mid: (x.o + x.c) / 2 * dir, half: body * TUNE.areaHalf, t: x.t, i0: x.i0, i1: x.i1 });
    }
    return out.slice(-4);
  }

  /* H4 phase from closed candles, relative to the macro direction. */
  function h4Phase(bars, dir) {
    const b = mirror(bars, dir), n = b.length;
    if (n < 4) return 'unclear';
    const x = b[n - 1], p = b[n - 2];
    if (x.c > x.o && p.c < p.o && x.c >= p.o && x.o <= p.c) return 'resume';
    return x.c > b[n - 4].c ? 'active' : 'retrace';
  }

  /* Whole higher-timeframe candles built from the chart's own candles. Candle times are exact multiples of the
     chart's step (the candle memory stamps them), so M3 -> M30 buckets line up with the platform's M30 candles.
     Each result keeps i0..i1, the chart candles it covers. Partly shown buckets are dropped. */
  function stepOf(bars) { const g = []; for (let i = 1; i < bars.length; i++) if (bars[i].t > bars[i - 1].t) g.push(bars[i].t - bars[i - 1].t); g.sort((a, b) => a - b); return g.length ? g[g.length >> 1] : 0; }
  function higher(bars, minutes) {
    if (!bars.length || bars[0].t == null) return [];
    const step = stepOf(bars), ms = minutes * 60e3, per = Math.round(ms / (step || 1));
    if (!step || per < 2 || Math.abs(per * step - ms) > step * 0.01) return [];
    const out = []; let key = null, cur = null;
    bars.forEach((x, i) => {
      const k = Math.floor(x.t / ms);
      if (k !== key) { key = k; out.push(cur = { t: k * ms, o: x.o, h: x.h, l: x.l, c: x.c, i0: i, i1: i, n: 1 }); }
      else { cur.h = Math.max(cur.h, x.h); cur.l = Math.min(cur.l, x.l); cur.c = x.c; cur.i1 = i; cur.n++; }
    });
    return out.filter(c => c.n === per).map(({ n, ...c }) => c);
  }

  /* Stand-in for the H4 phase when only an M3 chart is shown: the same active / retracement / resumption reading,
     taken from the last 4 hours of M30 candles. Your own pick on the Scan tab always replaces it. */
  function phaseEstimate(h30, dir) {
    const n = h30.length;
    if (n < TUNE.m30Min) return 'unclear';
    const b = mirror(h30, dir), x = b[n - 1], p = b[n - 2], win = Math.min(Math.round(TUNE.phaseHours * 2), n - 1);
    if (x.c > x.o && p.c < p.o && x.c >= p.o && x.o <= p.c) return 'resume';
    return x.c > b[n - 1 - win].c ? 'active' : 'retrace';
  }

  /* Latest strong directional leg, body extreme to body extreme. Returns bar indexes of origin and end. */
  function displacement(bars, dir, atr) {
    const b = mirror(bars, dir), n = b.length;
    for (let e = n - 1; e >= Math.max(1, n - 60); e--) {
      if (b[e].c <= b[e].o) continue;
      if (b.slice(e + 1).some(x => top(x) > top(b[e]) + 0.25 * atr[e])) continue;   /* a clearly higher body top later means the leg ran on */
      let best = null, low = bottom(b[e]), lowAt = e, path = Math.abs(b[e].c - b[e].o), strong = path >= atr[e];
      for (let s = e - 1; s >= Math.max(0, e - TUNE.legBars); s--) {
        if (top(b[s]) > top(b[e])) break;
        const body = Math.abs(b[s].c - b[s].o);
        path += body; if (b[s].c - b[s].o >= atr[e]) strong = true;
        if (bottom(b[s]) < low) { low = bottom(b[s]); lowAt = s; }
        const move = top(b[e]) - low;
        if (lowAt === s && strong && move >= TUNE.legAtr * atr[e] && move / path >= TUNE.legEff && (!best || move > best.move)) best = { s, e, move };
      }
      if (best) return { s: best.s, e: best.e, origin: bottom(b[best.s]) * dir, end: top(b[best.e]) * dir, mid: (bottom(b[best.s]) + top(b[best.e])) / 2 * dir };
    }
    return null;
  }

  const age = (at, now) => { const m = Math.max(0, Math.round((now - at) / 60e3)); return m < 60 ? m + 'm ago' : Math.floor(m / 60) + 'h ago'; };

  /* What the user has recorded for this instrument. */
  function context(dtr, inst, now) {
    const macro = dtr.macro[inst] || null, dir = macro ? macro.dir : 0;
    const news = dtr.news[inst], h4 = dtr.h4[inst], m30 = dtr.m30[inst];
    return {
      macro, dir,
      news: news && news.day === T.ny(now).day ? news.v : null,
      h4: h4 && h4.dir === dir && now - h4.at < H4_HOURS * 3600e3 ? h4 : null,
      m30: m30 && m30.dir === dir && now - m30.at < M30_HOURS * 3600e3 ? m30 : null
    };
  }

  /* ctx: {tf, now, dtr: the saved DTR settings, inst, toPrice(barValue), toBar(price)} */
  function evaluate(A, S, ctx) {
    const bars = A.bars, n = bars.length, now = ctx.now, tf = String(ctx.tf), d = ctx.dtr;
    const closed = bars.slice(0, -1), last = bars[n - 1];   /* the newest candle is still forming */
    const K = context(d, ctx.inst, now);
    const dir = K.dir, priced = !!ctx.toPrice, exec = tf === '3';

    const R = {}, set = (k, status, note) => (R[k] = { status, note });
    const word = dir === 1 ? 'Bullish' : 'Bearish';
    set('dtrMacro', dir ? 'pass' : 'wait', dir ? `${word} · ${K.macro.strength} · set ${age(K.macro.at, now)}` : 'Set your macro direction first');
    const opposed = K.news === 'oppose', weak = K.macro && K.macro.strength === 'weak';
    set('dtrNews', !K.news ? 'wait' : opposed && weak ? 'fail' : 'pass', !K.news ? "Mark today's news: supports, opposes or nothing" :
      opposed ? (weak ? 'Weak bias with opposing news: reassess before trading' : 'Opposing news: expect a retracement') : K.news === 'support' ? 'Supports the bias' : 'No major catalyst');

    /* everything below comes from the ONE M3 chart: M30 candles, their body midpoints and the phase */
    const h30 = dir && exec ? higher(closed, 30) : [];
    const built = dir && h30.length >= TUNE.m30Min ? m30Candles(h30, dir).map(z => ({ mid: z.mid, half: z.half, at: h30[z.i].i1, auto: true })) : [];
    /* midpoints you typed in by hand still count, unless the chart already has that area */
    const typed = K.m30 && priced ? K.m30.areas.map(z => ({ mid: ctx.toBar(z.mid), half: Math.abs(ctx.toBar(z.mid + z.half) - ctx.toBar(z.mid)) })) : [];
    const areas = built.concat(typed.filter(z => !built.some(a => Math.abs(a.mid - z.mid) <= a.half)));

    const picked = K.h4 ? K.h4.phase : null, est = dir && exec ? phaseEstimate(h30, dir) : 'unclear';
    const phase = picked || (est !== 'unclear' ? est : null);
    set('dtrH4', phase && phase !== 'unclear' ? 'pass' : 'wait', phase ? `${PHASES[phase]} (${picked ? K.h4.source + ', ' + age(K.h4.at, now) : 'estimated from this chart'})` :
      exec ? 'Show about 3 hours of candles, or pick the phase yourself' : 'Scan your M3 chart or pick the phase');

    let leg = null, plan = null, signal = null, room = [], spent = false;
    const a = closed.length ? A.atr[closed.length - 1] : 0;
    if (dir && exec && n >= 30) leg = displacement(closed, dir, A.atr);

    let reached = null;
    if (areas.length) {
      const span = bars.slice(leg ? leg.s : Math.max(0, n - 20)), hi = Math.max(...span.map(x => x.h)), lo = Math.min(...span.map(x => x.l));
      reached = areas.find(z => lo <= z.mid + z.half && hi >= z.mid - z.half) || null;
    }
    set('dtrM30', reached ? 'pass' : 'wait', !exec ? 'Scan your M3 chart' : !areas.length ?
      (h30.length < TUNE.m30Min ? `Only ${h30.length} whole M30 candles on this chart: zoom out to show about 3 hours` : 'No meaningful macro-aligned M30 candle on this chart. Wait') :
      reached ? `Price reached an M30 midpoint area (${areas.length} found on this chart)` : `Price has not reached any of the ${areas.length} M30 midpoint area(s)`);

    let dispNote = exec ? 'No meaningful displacement yet' : 'Scan your M3 chart';
    let retNote = 'Waiting for displacement', closeNote = 'Waiting for the 0.50 retracement', invalid = false, touch = -1, direct = false;
    if (leg) {
      const b = mirror(closed, dir), mid = leg.mid * dir, origin = leg.origin * dir;
      dispNote = `${b.length - 1 - leg.e} closed candles ago, ${leg.e - leg.s + 1} candles long`;
      invalid = b.slice(leg.e + 1).some(x => x.c < origin);
      for (let k = leg.e + 1; k < b.length; k++) if (b[k].l <= mid) { touch = k; break; }
      retNote = invalid ? 'Price closed past the leg origin. Wait for a new displacement' : touch < 0 ? 'Not retraced to 0.50. Do not chase' : 'Touched 0.50';
      direct = d.entry === 'direct' && phase === 'active';
      if (touch >= 0 && !invalid) {
        if (direct) signal = touch;
        else for (let k = b.length - 1; k >= touch; k--) {
          const x = b[k];
          if (x.c > x.o && x.c >= mid && (x.l <= mid || (k > 0 && b[k - 1].c < mid))) { signal = k; break; }
        }
        closeNote = signal == null ? 'Waiting for a candle to close back in your direction' : direct ? 'Direct entry: the touch candle has closed' : 'Confirmation candle closed';
      }
    }

    if (signal != null) {
      const b = mirror(bars, dir), x = b[signal], entry = x.c, stop = x.l - TUNE.stopAtr * a, risk = entry - stop;
      if (risk > 0) {
        const past = T.structure(b.slice(0, signal + 1)).swings.filter(w => w.high).map(w => w.price);
        /* the M30 swings of this same chart are further targets */
        const m30s = h30.length >= TUNE.m30Min ? T.structure(h30).swings.filter(w => w.high === (dir === 1)).slice(-6).map(w => w.price * dir) : [];
        /* handbook p.12: equal highs / lows and opposing M30 midpoints are also objectives */
        const equal = (A.equal || []).filter(q => q.high === (dir === 1) && q.i <= signal).map(q => q.price * dir);
        const opposing = h30.length >= TUNE.m30Min ? m30Candles(h30, -dir).map(z => z.mid * dir) : [];
        const liq = past.concat(leg.end * dir, m30s, equal, opposing);
        room = [...new Set(liq)].filter(t => t - entry >= TUNE.minTargetR * risk).sort((p, q) => p - q);
        const after = b.slice(signal + 1);
        const stopped = after.some(y => y.l <= stop), run = (b[b.length - 1].c - entry) / risk;
        const hit = room.length && after.some(y => y.h >= room[0]);
        const stale = closed.length - 1 - signal >= TUNE.freshBars;
        if (stopped) closeNote = 'Stop level already traded';
        else if (hit) closeNote = 'Target already reached';
        else if (stale) closeNote = 'That signal is old. Wait for a new one';
        else if (run > 0.5) closeNote = `Price ran ${run.toFixed(1)}R past entry. Do not chase`;
        const fresh = !stopped && !hit && !stale && run <= 0.5;
        if (!fresh) { signal = null; spent = true; }
        else if (room.length) {
          const target = room[0], half = (entry + target) / 2;
          plan = { dir, entry: entry * dir, stop: stop * dir, target: target * dir, risk, rr: (target - entry) / risk,
            partial: half * dir, beAt: half * dir, breakeven: null, market: true, others: room.slice(1, 3).map(t => t * dir) };
        }
      }
    }
    set('dtrDisp', leg ? 'pass' : exec ? 'fail' : 'wait', dispNote);
    set('dtrRetrace', invalid ? 'fail' : touch >= 0 ? 'pass' : 'wait', retNote);
    set('dtrClose', signal != null ? 'pass' : 'wait', closeNote);
    set('dtrRoom', plan ? 'pass' : signal != null ? 'fail' : 'wait', plan ? `Opposing liquidity at 1:${plan.rr.toFixed(1)}` : signal != null ? 'No realistic room to a target' : 'Checked once a candle confirms');

    /* bonus: what the handbook calls preferred */
    let broke = false;
    if (leg) {
      const b = mirror(closed, dir), prior = T.structure(b.slice(0, leg.s + 1)).swings.filter(w => w.high).pop();
      broke = !!prior && b.slice(leg.s, leg.e + 1).some(x => x.c > prior.price);
    }
    set('dtrBreak', broke ? 'pass' : leg ? 'fail' : 'wait', broke ? 'Displacement closed beyond structure' : 'No structural break (allowed)');
    set('dtrSupport', phase === 'active' || phase === 'resume' ? 'pass' : phase ? 'fail' : 'wait', phase === 'retrace' ? 'H4 still retracing' : phase ? PHASES[phase] : '—');
    const over = leg && areas.some(z => Math.abs(leg.mid - z.mid) <= z.half);
    set('dtrOverlap', over ? 'pass' : leg && areas.length ? 'fail' : 'wait', over ? 'M3 0.50 sits inside an M30 area' : 'Midpoints do not overlap (allowed)');

    const rules = Object.keys(S.rules).filter(k => R[k] && S.rules[k] !== 'off').map(k => ({ key: k, ...R[k], name: T.RULES[k].name, required: S.rules[k] === 'req' }));
    const req = rules.filter(x => x.required), passed = req.filter(x => x.status === 'pass').length;
    const bonus = rules.filter(x => !x.required && x.status === 'pass').length;
    const valid = n >= 30 && !!plan && req.every(x => x.status === 'pass');
    const firstOpen = req.find(x => x.status !== 'pass');
    let reason;
    if (n < 30) reason = `Only ${n} candles read. Zoom out to show at least 30.`;
    else if (!dir) reason = 'Set your macro direction (Before you scan), then scan again.';
    else if (!exec) reason = 'DTR needs only one chart: your M3. Set the timeframe to M3 and scan it.';
    else if (valid) reason = `All required steps pass. Enter on the next candle, stop beyond the ${direct ? 'touch' : 'confirmation'} candle, move stop to entry halfway.`;
    else if (!areas.length && h30.length < TUNE.m30Min) reason = 'Zoom out so the M3 chart shows about 3 hours (60+ candles, 120 is better). The M30 midpoints are built from this one chart.';
    else reason = firstOpen ? `${firstOpen.name}: ${firstOpen.note}.` : 'Wait.';
    /* Levels to watch while the setup is still developing: the 0.50 entry, the leg origin as the stop and the leg
       end as the target. Never a signal, and never shown once a setup is spent or invalidated. */
    let watch = null;
    if (!valid && !plan && leg && !invalid && !spent) {
      const entry = leg.mid, stop = leg.origin - dir * TUNE.stopAtr * a, risk = (entry - stop) * dir, target = leg.end;
      if (risk > 0) watch = { dir, entry, stop, target, risk, rr: (target - entry) * dir / risk, partial: (entry + target) / 2,
        beAt: (entry + target) / 2, breakeven: null, market: false, watch: true };
    }
    return {
      verdict: valid ? (dir === 1 ? 'LONG' : 'SHORT') : 'WAIT', grade: valid ? (bonus >= 2 ? 'A' : bonus === 1 ? 'B' : 'C') : null,
      dir, rules, passed, total: req.length, bonus, plan: valid ? plan : watch, reason, phase: phase ? 'H4 ' + PHASES[phase] + (picked ? '' : ' (est.)') : 'H4 not assessed',
      tag: dir ? word + ' macro' : null, candles: n,
      dtr: { leg: leg && !invalid ? leg : null, areas, price: last.c, phase: phase || null, phaseSource: picked ? 'you' : phase ? 'chart' : null, m30: h30.length }
    };
  }
  T.dtr = { TUNE, PHASES, m30Candles, h4Phase, higher, phaseEstimate, displacement, context, evaluate };
})(typeof window !== 'undefined' ? (window.T58 = window.T58 || {}) : (global.T58 = global.T58 || {}));
