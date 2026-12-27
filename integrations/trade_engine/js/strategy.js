/* Strategy evaluation. A strategy = list of rules (required / bonus) + settings. */
(function (T) {
  'use strict';
  const RULES = {
    bias: { name: 'M15 pro-trend bias', hint: 'Direction comes from 15-minute structure' },
    aoi: { name: 'Strong POI or liquidity sweep', hint: 'Session / previous-day sweep, or an order block with a structure break' },
    trigger: { name: 'M1–M5 CHoCH / BOS with bias', hint: 'Fresh break on the entry chart' },
    zone: { name: 'M1–M5 OB or FVG entry', hint: 'Unmitigated zone to enter from' },
    rr: { name: 'Reward meets minimum R', hint: 'Target is the opposing swing extreme' },
    cost: { name: 'Costs small next to the stop', hint: 'Commission and slippage at most 10% of the stop distance' },
    window: { name: 'Inside execution window', hint: 'New York time' },
    news: { name: 'News is clear', hint: 'No CPI / NFP / FOMC session' },
    pd: { name: 'Premium / discount (50%+)', hint: 'Longs in discount, shorts in premium' },
    fib: { name: 'Fib 0.5 / 0.618 / 0.786 reaction', hint: 'Entry zone or recent wick at a key retracement' },
    ema: { name: '20/50 EMA bounce, 200 aligned', hint: 'Needs 200+ candles on screen' },
    trend200: { name: 'Price on the right side of 200 EMA', hint: 'Needs 200+ candles' },
    emacross: { name: '20 EMA over/under 50 EMA', hint: 'Momentum alignment' },
    rsi: { name: 'RSI not stretched', hint: 'Long below 70, short above 30' },
    sweep: { name: 'Session liquidity sweep', hint: 'Sweep is mandatory, a POI alone is not enough' },
    idm: { name: 'Internal liquidity swept first', hint: 'MS-LSD: price takes a minor swing before it taps the zone' },
    bos: { name: 'Zone broke structure', hint: 'MS-LSD: the impulse from the zone made a BOS / CHoCH' },
    phase: { name: 'Trend confirmed (not the first CHoCH)', hint: 'M15 playbook: Trend Confirmation or Trending' },
    orbRange: { name: 'Opening range is set', hint: 'The whole range must be visible on the chart', orb: true },
    orbBreak: { name: 'Breakout of the range', hint: 'First move out of the range today', orb: true },
    orbFresh: { name: 'Entry still available', hint: 'Not chased, stopped out or already at target', orb: true },
    orbRisk: { name: 'Stop fits your risk', hint: 'One contract must fit your account risk', orb: true },
    orbCandle: { name: 'Range candle agrees', hint: 'The opening range closed in the breakout direction', orb: true },
    orbTrend: { name: 'Daily 20-day trend allows this side', hint: 'Yesterday\'s close above the 20-day average: longs only. Below: shorts only', orb: true },
    orbColor: { name: 'Range candle matches the side', hint: 'Green for longs, red for shorts', orb: true },
    orbClose: { name: 'First 5-minute close outside, by 11:00', hint: 'Wicks do not count', orb: true },
    orbChase: { name: 'Not chased', hint: 'Closed no more than half a range past the edge', orb: true },
    orbDay: { name: 'Favourable weekday', hint: 'Wednesday showed the most double breaks', orb: true },
    orbVol: { name: 'Above-average opening volume', hint: 'Needs volume (CSV import)', orb: true },
    dtrMacro: { name: 'Macro direction set', hint: 'Macro chooses the side', dtr: true },
    dtrNews: { name: "Today's news checked", hint: 'Supports, opposes or nothing', dtr: true },
    dtrH4: { name: 'H4 phase assessed', hint: 'Estimated from this chart, or your pick', dtr: true },
    dtrM30: { name: 'M30 midpoint area reached', hint: "Built from this chart's M30 candles", dtr: true },
    dtrDisp: { name: 'M3 displacement', hint: 'Strong leg in the macro direction', dtr: true },
    dtrRetrace: { name: 'Retraced to the 0.50', hint: 'Body to body; never chase', dtr: true },
    dtrClose: { name: 'Closed confirmation candle', hint: 'Completed candles only', dtr: true },
    dtrRoom: { name: 'Room to opposing liquidity', hint: 'A realistic target exists', dtr: true },
    dtrBreak: { name: 'Displacement broke structure', hint: 'Preferred, not compulsory', dtr: true },
    dtrSupport: { name: 'H4 delivering with macro', hint: 'Active or resuming', dtr: true },
    dtrOverlap: { name: 'M30 and M3 midpoints overlap', hint: 'Not mandatory', dtr: true }
  };
  const PRESETS = [
    { id: 'm15pro', name: 'M15 Pro Trend Intraday', builtin: true, desc: 'Your playbook: M15 bias, POI or sweep, M1–M5 entry, 1:3 minimum.',
      rules: { bias: 'req', aoi: 'req', trigger: 'req', zone: 'req', rr: 'req', cost: 'req', window: 'req', news: 'req', pd: 'bonus', fib: 'bonus', ema: 'bonus', phase: 'bonus', idm: 'bonus' },
      minRR: 3, from: '02:00', to: '10:00' },
    { id: 'dtr', type: 'dtr', name: 'DTR Method', builtin: true, desc: 'Macro direction, then one M3 screenshot: H4 phase, M30 body midpoints, M3 displacement and 0.50 entry.',
      rules: { dtrMacro: 'req', dtrNews: 'req', dtrH4: 'req', dtrM30: 'req', dtrDisp: 'req', dtrRetrace: 'req', dtrClose: 'req', dtrRoom: 'req', dtrBreak: 'bonus', dtrSupport: 'bonus', dtrOverlap: 'bonus' },
      minRR: 1, from: '00:00', to: '23:59' },
    { id: 'mslsd', name: 'MS-LSD Confirmation', builtin: true, desc: 'Your MS-LSD playbook: bias, internal liquidity swept, unmitigated zone that broke structure, then a lower-timeframe CHoCH. 1:3 minimum. Experimental: it lost on MES and MNQ in a short backtest, so paper-trade it first.',
      rules: { bias: 'req', idm: 'req', zone: 'req', bos: 'req', trigger: 'req', rr: 'req', cost: 'req', news: 'req', aoi: 'bonus', pd: 'bonus', fib: 'bonus', window: 'bonus' },
      minRR: 3, from: '02:00', to: '11:00' },
    { id: 'sweep', name: 'Session Sweep Reversal', builtin: true, desc: 'Sweep, structure shift, zone entry.',
      rules: { sweep: 'req', trigger: 'req', zone: 'req', rr: 'req', cost: 'req', window: 'req', news: 'req', pd: 'bonus', bos: 'bonus', idm: 'bonus' },
      minRR: 2, from: '02:00', to: '11:00' },
    { id: 'emapb', name: 'EMA Trend Pullback', builtin: true, desc: 'Trend continuation from the 20/50 EMA.',
      rules: { emacross: 'req', zone: 'req', rr: 'req', cost: 'req', trend200: 'bonus', ema: 'bonus', rsi: 'bonus' },
      minRR: 2, from: '00:00', to: '23:59' },
    { id: 'orb', type: 'orb', name: 'Classic ORB', builtin: true, desc: 'Opening range breakout: trade the first break of the New York open range.',
      rules: { orbRange: 'req', orbBreak: 'req', orbFresh: 'req', orbRisk: 'req', window: 'req', news: 'req', orbCandle: 'bonus', orbDay: 'bonus', orbVol: 'bonus', emacross: 'bonus', trend200: 'bonus', rsi: 'bonus' },
      minRR: 2, from: '09:30', to: '11:30' },
    { id: 'orbpb', type: 'orb', playbook: true, name: 'Classic ORB Playbook (NQ)', builtin: true, desc: 'Your playbook exactly: 15-minute range, daily 20-day trend filter, matching range candle, first 5-minute close outside by 11:00, 0.5R target. Tested on NQ/MNQ only.',
      rules: { orbRange: 'req', orbTrend: 'req', orbColor: 'req', orbClose: 'req', orbChase: 'req', orbFresh: 'req', orbRisk: 'req', news: 'bonus' },
      minRR: 0.5, from: '09:30', to: '11:00' }
  ];
  /* Every strategy draws its own indicator on the chart: the parts of the market it reads.
     m15pro is the SMC Structure Suite (tradingview/t58_smc_suite.pine): swing structure with HH/HL/LH/LL,
     BOS / CHoCH, bias-aligned order blocks, FVGs, sessions, PDH/PDL/PWH/PWL with sweeps, the dealing
     range's 50% line and the multi-timeframe structure dashboard. */
  const STUDIES = {
    m15pro: { name: 'SMC Structure Suite', layers: ['structure', 'ob', 'fvg', 'liquidity', 'sessions', 'pd', 'dash'] },
    mslsd: { name: 'MS-LSD', layers: ['structure', 'internal', 'ob', 'fvg', 'liquidity', 'pd', 'dash'] },
    sweep: { name: 'Session Sweep', layers: ['sessions', 'liquidity', 'events', 'ob', 'fvg', 'dash'] },
    emapb: { name: 'EMA Pullback', layers: ['ema', 'ob', 'fvg', 'dash'] },
    orb: { name: 'Opening Range', layers: ['ema'] },
    dtr: { name: 'DTR levels', layers: ['events'] }
  };
  /* your own strategies: built from the rules you switched on */
  function studyOf(S) {
    if (!S) return { name: '', layers: [] };
    if (STUDIES[S.id]) return STUDIES[S.id];
    if (S.type === 'orb') return STUDIES.orb;
    if (S.type === 'dtr') return STUDIES.dtr;
    const on = (k) => S.rules && S.rules[k] && S.rules[k] !== 'off', L = new Set();
    if (on('bias') || on('trigger')) { L.add('structure'); L.add('dash'); }
    if (on('zone') || on('aoi')) { L.add('ob'); L.add('fvg'); }
    if (on('aoi') || on('sweep')) { L.add('liquidity'); L.add('sessions'); }
    if (on('pd')) L.add('pd');
    if (on('fib')) L.add('fib');
    if (on('ema') || on('emacross') || on('trend200')) L.add('ema');
    if (on('idm')) L.add('internal');
    return { name: S.name + ' indicator', layers: [...L] };
  }
  const MAX_COST = 0.1;   /* round-trip cost as a share of the stop distance */
  const hm = (s) => +s.slice(0, 2) * 60 + +s.slice(3, 5);

  function inWindow(s, now) { const m = T.ny(now).min, a = hm(s.from), b = hm(s.to); return a <= b ? m >= a && m < b : m >= a || m < b; }

  const FRANK = [60, 120], LULL = [300, 420];   /* 01:00-02:00 and 05:00-07:00 New York */
  function setupTag(sweep, now) {
    if (!sweep) return null; const m = T.ny(now).min, lv = sweep.name.split(' ')[0];
    /* the playbook's Frankfurt and lull sweeps are named by when the sweep happens */
    if (m >= FRANK[0] && m < FRANK[1] && (lv === 'Asia' || lv === 'LDN')) return 'Frank sweep ' + lv;
    if (m >= LULL[0] && m < LULL[1] && lv === 'LDN') return 'Lull sweep LDN';
    if (m >= 7 * 60 && m < 11 * 60 && (lv === 'LDN' || lv === 'Asia')) return 'NY sweep ' + lv;
    if (m >= 2 * 60 && m < 5 * 60 && lv === 'Asia') return 'LDN sweep Asia';
    return 'Swept ' + sweep.name;
  }

  const ORB_DEFAULTS = { auto: true, open: '09:30', minutes: 15, entry: 'close', stop: 'range', targetR: 2, second: false };
  /* Starting points per market, taken from public backtests (see README, "What the research says").
     They are not proof of an edge. Switch "Auto" off to use your own numbers. */
  const ORB_PROFILES = {
    ES: { open: '09:30', minutes: 15, targetR: 1.5 }, NQ: { open: '09:30', minutes: 30, targetR: 2 },
    GC: { open: '09:30', minutes: 30, targetR: 2 }, CL: { open: '09:00', minutes: 30, targetR: 2 },
    RTY: { open: '09:30', minutes: 30, targetR: 2 }, YM: { open: '09:30', minutes: 30, targetR: 2 } };
  const family = (inst) => String(inst || '').replace(/^M(?=ES|NQ|GC|CL|YM)/, '').replace(/^M2K$/, 'RTY');
  function orbSettings(saved, inst) {
    const o = { ...ORB_DEFAULTS, ...saved };
    return o.auto && ORB_PROFILES[family(inst)] ? { ...o, ...ORB_PROFILES[family(inst)] } : o;
  }
  const clock = (m) => String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');

  /* Opening range breakout. The first break of the day counts; with "second break" on, a failed first
     break followed by a break of the other side is traded instead. */
  function evaluateORB(A, S, ctx) {
    const b = A.bars, n = b.length, last = b[n - 1], o = orbSettings(ctx.orb, ctx.inst), open = hm(o.open);
    const minutes = +o.minutes, targetR = +o.targetR, a = A.atr[n - 1] || (last.h - last.l) || 1;
    const rg = ctx.timed ? T.openingRange(b, open, minutes) : null, have = !!rg && rg.high != null, set_ = rg && rg.state === 'done';
    /* a close that barely pokes out is not a break */
    const buf = o.entry === 'break' ? 0 : a * 0.05;
    const crosses = (x) => {
      const up = o.entry === 'break' ? x.h > rg.high : x.c > rg.high + buf, dn = o.entry === 'break' ? x.l < rg.low : x.c < rg.low - buf;
      return up && dn ? (x.c >= x.o ? 1 : -1) : up ? 1 : dn ? -1 : 0;
    };
    let brk = null, second = false;
    if (set_) for (const i of rg.after) {
      const d = crosses(b[i]);
      if (!d) continue;
      if (!brk) { brk = { i, dir: d }; if (!o.second) break; }
      else if (d !== brk.dir) { brk = { i, dir: d }; second = true; break; }
    }
    const planFor = (dir, entry) => {
      const stop = o.stop === 'mid' ? (rg.high + rg.low) / 2 : dir === 1 ? rg.low : rg.high, risk = (entry - stop) * dir;
      return risk > 0 ? { dir, entry, stop, target: entry + dir * targetR * risk, risk } : null;
    };
    let plan = null, fresh = false, freshNote = 'Waiting for a breakout';
    if (brk) {
      const dir = brk.dir, level = dir === 1 ? rg.high : rg.low;
      const base = planFor(dir, o.entry === 'break' ? level : b[brk.i].c);
      if (base) {
        const { entry, stop, target, risk } = base;
        plan = { ...base, rr: targetR, partial: entry + dir * risk, breakeven: entry + dir * risk, market: false };
        const later = b.slice(brk.i + 1);
        const stopped = later.some(x => dir === 1 ? x.l <= stop : x.h >= stop), hit = later.some(x => dir === 1 ? x.h >= target : x.l <= target);
        const run = (last.c - entry) * dir / risk;
        plan.market = Math.abs(run) <= 0.15;
        fresh = !stopped && !hit && run <= 0.5;
        freshNote = stopped ? 'Stop level already traded. Done for this setup' : hit ? 'Target already reached' :
          run > 0.5 ? `Price has run ${run.toFixed(1)}R past entry. Do not chase` : plan.market ? 'Price is at the entry' : 'Pullback toward the entry is still open';
      }
    }
    const rangeDir = set_ ? Math.sign(b[rg.end].c - b[rg.start].o) : 0;
    const guess = brk ? brk.dir : rangeDir || (A.ema50[n - 1] != null && A.ema20[n - 1] < A.ema50[n - 1] ? -1 : 1);
    const R = {}, set = (k, status, note) => (R[k] = { status, note });
    const why = !rg ? 'Needs candle times' : rg.state === 'before' ? `Range starts ${o.open} ET` : rg.state === 'tf' ? `Use a ${minutes}-minute chart or lower` :
      rg.state === 'hidden' ? `Zoom out until the ${o.open} candle is visible` : rg.state === 'forming' ? `Forming until ${clock(open + minutes)} ET` : `${minutes}-minute range from ${o.open} ET`;
    set('orbRange', set_ ? 'pass' : rg && (rg.state === 'hidden' || rg.state === 'tf') ? 'fail' : 'wait', why);
    set('orbBreak', brk ? 'pass' : 'wait', brk ? `${second ? 'Second break: ' : 'Broke '}${brk.dir === 1 ? 'above' : 'below'} ${n - 1 - brk.i} candles ago` : 'No break yet');
    set('orbFresh', fresh ? 'pass' : brk ? 'fail' : 'wait', freshNote);
    /* can one contract be taken at your risk setting? */
    const risk = plan ? plan.risk : set_ ? (rg.high - rg.low) * (o.stop === 'mid' ? 0.5 : 1) : 0;
    const dollars = ctx.toPrice && ctx.pointValue && risk ? Math.abs(ctx.toPrice(risk) - ctx.toPrice(0)) * ctx.pointValue : null;
    const tooBig = dollars != null && !!ctx.budget && dollars > ctx.budget;
    set('orbRisk', !set_ ? 'wait' : dollars == null || !ctx.budget ? 'na' : tooBig ? 'fail' : 'pass',
      dollars == null ? 'Needs a readable price scale' : `One contract risks $${Math.round(dollars)} of your $${Math.round(ctx.budget || 0)}`);
    set('orbCandle', !rangeDir || !brk ? 'wait' : rangeDir === guess ? 'pass' : 'fail', !rangeDir ? '—' : `Range closed ${rangeDir === 1 ? 'up' : 'down'}`);
    const dow = new Date(T.tradeDay(ctx.now) + 'T12:00:00Z').getUTCDay();
    set('orbDay', dow === 3 ? 'fail' : 'pass', ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'][dow]);
    let rv = null;
    if (set_) {
      const vol = {}; for (const x of b) { const t = T.ny(x.t); if (t.min >= open && t.min < open + minutes) vol[t.day] = (vol[t.day] || 0) + (x.v || 0); }
      const today = T.ny(last.t).day, past = Object.keys(vol).filter(k => k < today).sort().slice(-14).map(k => vol[k]).filter(v => v > 0);
      if (past.length >= 5 && vol[today] > 0) rv = vol[today] / (past.reduce((s, v) => s + v, 0) / past.length);
    }
    set('orbVol', rv == null ? 'na' : rv >= 1 ? 'pass' : 'fail', rv == null ? 'No volume history' : `${rv.toFixed(1)}× the usual opening volume`);
    set('window', inWindow(S, ctx.now) ? 'pass' : 'fail', `${S.from}–${S.to} ET`);
    set('news', ctx.news === 'clear' ? 'pass' : ctx.news === 'blocked' ? 'fail' : 'wait',
      ctx.news === 'clear' ? 'Confirmed clear' : ctx.news === 'blocked' ? 'News day on your calendar' : 'Tap “News is clear” after checking');
    const e20 = A.ema20[n - 1], e50 = A.ema50[n - 1], e200 = A.ema200[n - 1], rsi = A.rsi[n - 1];
    set('emacross', e50 == null ? 'na' : (e20 - e50) * guess > 0 ? 'pass' : 'fail', e50 == null ? 'Fewer than 50 candles' : '20 vs 50 EMA');
    set('trend200', e200 == null ? 'na' : (last.c - e200) * guess > 0 ? 'pass' : 'fail', e200 == null ? 'Fewer than 200 candles visible' : '200 EMA');
    set('rsi', rsi == null ? 'na' : (guess === 1 ? rsi < 70 : rsi > 30) ? 'pass' : 'fail', rsi == null ? '—' : 'RSI ' + Math.round(rsi));
    const rules = Object.keys(S.rules).filter(k => R[k] && S.rules[k] !== 'off').map(k => ({ key: k, ...R[k], name: RULES[k].name, required: S.rules[k] === 'req' }));
    const ok = (x) => x.status === 'pass' || (x.key === 'orbRisk' && x.status === 'na');
    const req = rules.filter(x => x.required), passed = req.filter(ok).length, failing = req.filter(x => !ok(x));
    const extra = rules.filter(x => !x.required && x.status !== 'na'), bonus = extra.filter(x => x.status === 'pass').length;
    const share = extra.length ? bonus / extra.length : 0;
    const valid = n >= 30 && !!plan && !failing.length;
    /* levels to watch before anything has broken */
    const watching = set_ && !brk && inWindow(S, ctx.now) && ctx.news !== 'blocked' && !tooBig;
    const levels = watching ? [planFor(1, rg.high), planFor(-1, rg.low)].filter(Boolean) : null;
    return {
      verdict: valid ? (plan.dir === 1 ? 'LONG' : 'SHORT') : 'WAIT', grade: valid ? (share >= 0.75 ? 'A' : share >= 0.5 ? 'B' : 'C') : null,
      dir: brk ? brk.dir : 0, rules, passed, total: req.length, bonus, plan, tag: brk ? (second ? '2nd break ' : 'ORB ') + (brk.dir === 1 ? 'up' : 'down') : null,
      phase: T.phase(A.main), candles: n,
      orb: have ? { high: rg.high, low: rg.low, start: rg.start, end: rg.end, brk: brk && brk.i, forming: rg.state === 'forming', minutes,
        levels, confirm: o.entry === 'break' ? '' : 'close' } : null,
      reason: valid ? (plan.market ? 'Breakout confirmed and price is at the entry.' : 'Breakout confirmed. Use a limit at the entry; do not chase.') :
        !rg || rg.state !== 'done' ? why + '.' : !brk ? 'Range is set. Wait for a break above the high or below the low.' :
        !fresh ? freshNote + '.' : 'Missing: ' + failing.map(x => x.name).join(', ') + '.'
    };
  }

  const TICK = { ES: 0.25, NQ: 0.25, GC: 0.1, RTY: 0.1, YM: 1, CL: 0.01 };

  /* The Classic ORB playbook, rule for rule. Only closed candles count, the first close outside decides the
     day, and there is one entry: the close of that candle. The daily 20-day trend cannot be seen on an
     intraday screenshot, so you record it before the open (ctx.orbTrend: 1, -1, 0 = equal, null = not set). */
  function evaluateORBPlaybook(A, S, ctx) {
    const b = A.bars, n = b.length, last = b[n - 1], tf = +ctx.tf;
    const rg = ctx.timed ? T.openingRange(b, 9 * 60 + 30, 15) : null, set_ = !!rg && rg.state === 'done';
    const have = !!rg && rg.high != null, tick = ctx.toBar ? Math.abs(ctx.toBar(TICK[family(ctx.inst)] || 0.25) - ctx.toBar(0)) : 0;
    const R = {}, set = (k, status, note) => (R[k] = { status, note });
    set('orbRange', set_ ? 'pass' : rg && (rg.state === 'hidden' || rg.state === 'tf') ? 'fail' : 'wait',
      !rg ? 'Needs candle times' : tf > 5 ? 'Use a 1, 3 or 5-minute chart' : rg.state === 'before' ? 'Range starts 09:30 ET' :
      rg.state === 'hidden' ? 'Zoom out until the 09:30 candle is visible' : rg.state === 'forming' ? 'Forming until 09:45 ET' : '09:30–09:45 ET range');

    /* 5-minute candles that have closed after 09:45; the newest chart candle is still forming */
    let five = [];
    if (set_ && tf <= 5) {
      const closed = b.slice(0, -1);
      const all = tf === 5 ? closed.map((x, i) => ({ ...x, i0: i, i1: i })) : T.dtr.higher(closed, 5);
      const day = T.ny(last.t).day;
      five = all.filter(x => { const t = T.ny(x.t); return t.day === day && t.min >= 585 && t.min + 5 <= 660; });
    }
    const colour = set_ ? Math.sign(b[rg.end].c - b[rg.start].o) : 0;
    let brk = null;
    for (const x of five) {
      const dir = x.c >= rg.high + tick * 0.5 && x.c > rg.high ? 1 : x.c <= rg.low - tick * 0.5 && x.c < rg.low ? -1 : 0;
      if (dir) { brk = { ...x, dir }; break; }
    }
    const trend = ctx.orbTrend == null ? null : ctx.orbTrend;
    const side = trend || colour, dir = brk ? brk.dir : side;
    const word = (d) => d === 1 ? 'long' : 'short';
    set('orbTrend', trend == null ? 'wait' : trend === 0 ? 'fail' : !dir || dir === trend ? 'pass' : 'fail',
      trend == null ? 'Set today\'s daily trend under “Before you scan”' : trend === 0 ? 'Close equals the 20-day average: no trade today' : `Today is ${word(trend)}-only`);
    set('orbColor', !set_ ? 'wait' : !colour ? 'fail' : !dir || colour === dir ? 'pass' : 'fail',
      !set_ ? '—' : !colour ? 'Range candle is flat: no trade' : `Range candle is ${colour === 1 ? 'green' : 'red'}`);
    const now = T.ny(ctx.now).min, late = now >= 661;
    const wrong = !!brk && ((trend && brk.dir !== trend) || (colour && brk.dir !== colour));
    set('orbClose', brk ? (wrong ? 'fail' : 'pass') : late ? 'fail' : 'wait',
      brk ? `${wrong ? 'First close outside was on the wrong side: done for today' : 'Closed ' + (brk.dir === 1 ? 'above' : 'below') + ' the range'}` : late ? 'No close outside by 11:00: done for today' : 'Waiting for a 5-minute close outside');

    const width = set_ ? rg.high - rg.low : 0;
    const planFor = (d, close) => {
      const stop = d === 1 ? rg.low - tick : rg.high + tick, risk = (close - stop) * d;
      return risk > 0 ? { dir: d, entry: close, stop, target: close + d * 0.5 * risk, risk, rr: 0.5, partial: null, breakeven: null, beAt: null, market: true } : null;
    };
    let plan = null, chased = false, fresh = false, freshNote = 'Enter only as the breakout candle closes';
    if (brk && !wrong) {
      const past = (brk.c - (brk.dir === 1 ? rg.high : rg.low)) * brk.dir;
      chased = past > width * 0.5;
      plan = planFor(brk.dir, brk.c);
      const later = five.filter(x => x.t > brk.t).length, run = plan ? (last.c - plan.entry) * brk.dir / plan.risk : 0;
      /* "I missed the entry candle: no trade" */
      fresh = !!plan && later === 0 && now < 666 && Math.abs(run) <= 0.15;
      freshNote = fresh ? 'The breakout candle has just closed' : 'The entry candle has passed: do not enter late';
    }
    set('orbChase', brk ? (chased ? 'fail' : 'pass') : 'wait', !brk ? 'Checked at the breakout close' : chased ? 'Closed more than half a range past the edge: skip the day' : 'Within half a range of the edge');
    set('orbFresh', brk && !wrong ? (fresh ? 'pass' : 'fail') : 'wait', freshNote);

    const risk = plan ? plan.risk : set_ ? width + 2 * tick : 0;
    const dollars = ctx.toPrice && ctx.pointValue && risk ? Math.abs(ctx.toPrice(risk) - ctx.toPrice(0)) * ctx.pointValue : null;
    set('orbRisk', !set_ ? 'wait' : dollars == null || !ctx.budget ? 'na' : dollars > ctx.budget ? 'fail' : 'pass',
      dollars == null ? 'Needs a readable price scale' : `One contract risks about $${Math.round(dollars)} of your $${Math.round(ctx.budget || 0)}`);
    set('news', ctx.news === 'clear' ? 'pass' : ctx.news === 'blocked' ? 'fail' : 'wait',
      ctx.news === 'clear' ? 'Confirmed clear' : ctx.news === 'blocked' ? 'News day (the playbook test did not filter news)' : 'Optional: the playbook test did not filter news');

    const rules = Object.keys(S.rules).filter(k => R[k] && S.rules[k] !== 'off').map(k => ({ key: k, ...R[k], name: RULES[k].name, required: S.rules[k] === 'req' }));
    const req = rules.filter(x => x.required), ok = (x) => x.status === 'pass' || (x.key === 'orbRisk' && x.status === 'na');
    const passed = req.filter(ok).length, failing = req.filter(x => !ok(x));
    const valid = n >= 30 && !!plan && !failing.length;
    const bonus = rules.filter(x => !x.required && x.status === 'pass').length;
    const nq = family(ctx.inst) === 'NQ';
    return {
      verdict: valid ? (plan.dir === 1 ? 'LONG' : 'SHORT') : 'WAIT', grade: valid ? (nq ? 'A' : 'C') : null,
      dir: brk ? brk.dir : 0, rules, passed, total: req.length, bonus, plan: valid ? plan : null,
      tag: brk ? 'ORB ' + (brk.dir === 1 ? 'up' : 'down') : null, phase: T.phase(A.main), candles: n,
      orb: have ? { high: rg.high, low: rg.low, start: rg.start, end: rg.end, brk: brk && brk.i1, forming: rg.state === 'forming', minutes: 15, levels: null, confirm: 'close' } : null,
      reason: (valid ? 'All playbook rules pass. Enter at market with stop and target together, then hands off until 16:00.' :
        failing.length ? failing[0].name + ': ' + failing[0].note + '.' : 'Wait.') + (nq ? '' : ' Note: this playbook is for NQ/MNQ; ES and gold averaged almost nothing in testing.')
    };
  }

  /* ctx: {tf, bias:{dir,source}|null, now, news:'clear'|'blocked'|'unconfirmed', timed:boolean} */
  function evaluate(A, S, ctx) {
    if (S.type === 'orb') return (S.playbook ? evaluateORBPlaybook : evaluateORB)(A, S, ctx);
    if (S.type === 'dtr') return T.dtr.evaluate(A, S, ctx);
    const b = A.bars, n = b.length, last = b[n - 1], a = A.atr[n - 1] || (last.h - last.l) || 1;
    const usesBias = !!S.rules.bias;
    let dir = 0, biasSrc = '';
    if (ctx.bias && ctx.bias.dir) { dir = ctx.bias.dir; biasSrc = ctx.bias.source; }
    else if (!usesBias || ctx.tf === '15') { dir = A.main.bias; biasSrc = ctx.tf === '15' ? 'this M15 chart' : 'this chart'; }
    if (!usesBias && S.rules.emacross && A.ema50[n - 1] != null) { dir = A.ema20[n - 1] > A.ema50[n - 1] ? 1 : -1; biasSrc = '20/50 EMA'; }
    /* never invent a side: with no direction there is no plan */
    const guess = dir || A.main.bias || 0;

    const fresh = (i, k) => i >= n - k;
    /* a sweep only counts while it holds: a later close back beyond the level is acceptance, not a sweep */
    const sweep = [...A.liq.sweeps].reverse().find(s => s.dir === guess && fresh(s.i, 40) && !b.slice(s.i + 1).some(x => (x.c - s.price) * guess < 0));
    const trigger = [...A.main.events, ...A.internal.events].filter(e => e.dir === guess && fresh(e.i, 20)).sort((x, y) => y.i - x.i)[0];

    /* entry zone: nearest live OB/FVG on the correct side */
    const zones = [...A.obs.map(z => ({ ...z, kind: 'OB' })), ...A.fvgs.map(z => ({ ...z, kind: 'FVG' }))]
      .filter(z => z.dir === guess && z.dead === null && !z.used && fresh(z.born, 200) && (z.top - z.bot) < 4 * a &&
        (guess === 1 ? z.bot < last.c : z.top > last.c));
    const dist = (z) => guess === 1 ? Math.max(0, last.c - z.top) : Math.max(0, z.bot - last.c);
    zones.sort((x, y) => (dist(x) - dist(y)) || ((y.kind === 'OB') - (x.kind === 'OB')) || (y.born - x.born));
    /* a zone close to price (and recent) can be traded; a farther one is still the level to watch,
       so the plan is drawn as WATCH with its entry, stop and target, but it can never be a signal */
    const near = zones.find(z => dist(z) < 6 * a && fresh(z.born, 120)) || null;
    const zone = near || zones.find(z => dist(z) < 20 * a) || null;

    let plan = null;
    const look = b.slice(Math.max(0, n - 150));
    const hi = Math.max(...look.map(x => x.h)), lo = Math.min(...look.map(x => x.l));
    if (zone) {
      const entry = guess === 1 ? Math.min(last.c, zone.top) : Math.max(last.c, zone.bot);
      let edge = guess === 1 ? zone.bot : zone.top;
      if (sweep && Math.abs(sweep.extreme - edge) < 1.5 * a) edge = guess === 1 ? Math.min(edge, sweep.extreme) : Math.max(edge, sweep.extreme);
      let stop = edge - guess * 0.15 * a;
      /* a stop inside normal candle noise inflates R:R, so keep at least half an ATR */
      if ((entry - stop) * guess < 0.5 * a) stop = entry - guess * 0.5 * a;
      const target = guess === 1 ? hi : lo;
      const risk = (entry - stop) * guess, reward = (target - entry) * guess;
      if (risk > 0) {
        const sw = [...A.main.swings].reverse().find(s => s.high === (guess === 1) && (s.price - entry) * guess > 0);
        plan = { dir: guess, entry, stop, target, risk, rr: Math.max(0, reward / risk), partial: entry + (target - entry) / 2,
          breakeven: sw && (target - sw.price) * guess > 0 ? sw.price : null, zone, market: dist(zone) === 0, far: !near, away: dist(zone) / a };
      }
    }

    const ret = (p) => (hi - lo) ? (guess === 1 ? (hi - p) : (p - lo)) / (hi - lo) : 0;
    const have200 = A.ema200[n - 1] != null;
    const recent = b.slice(-6), R = {};
    const set = (k, status, note) => (R[k] = { key: k, status, note });

    if (!dir) set('bias', 'wait', 'Scan the M15 chart first, or set the bias manually');
    else set('bias', 'pass', `${dir === 1 ? 'Bullish' : 'Bearish'} from ${biasSrc}${ctx.tf === '15' ? ' · ' + T.phase(A.main) : ''}`);

    const strong = near && near.kind === 'OB' && near.strong;
    set('aoi', sweep || strong ? 'pass' : 'fail', sweep ? `${setupTag(sweep, ctx.now)}` : strong ? 'Strong order block' : 'No sweep or strong POI');
    set('sweep', !ctx.timed ? 'wait' : sweep ? 'pass' : 'fail', sweep ? setupTag(sweep, ctx.now) : 'No recent session sweep');

    if (usesBias && ctx.tf === '15') set('trigger', 'wait', 'Now scan your M1 or M5 chart');
    else set('trigger', trigger ? 'pass' : 'fail', trigger ? `${trigger.type} ${n - 1 - trigger.i} candles ago` : 'No fresh break in bias direction');

    if (usesBias && ctx.tf === '15') set('zone', 'wait', 'Refine the entry on M1–M5');
    else set('zone', near ? 'pass' : 'fail', near ? `${zone.kind}${zone.strong ? ' (strong)' : ''} · ${plan && plan.market ? 'price is in it' : 'waiting for retrace'}` :
      zone ? `Nearest ${zone.kind} is ${(dist(zone) / a).toFixed(1)} ATR away: watch it` : 'No live zone nearby');

    set('rr', plan && plan.rr >= S.minRR ? 'pass' : 'fail', plan ? `1:${plan.rr.toFixed(1)} (need 1:${S.minRR})` : 'No trade plan yet');
    const stopSize = plan && ctx.toPrice ? Math.abs(ctx.toPrice(plan.risk) - ctx.toPrice(0)) : 0;
    const share = stopSize && ctx.cost ? ctx.cost / stopSize : null;
    set('cost', share == null ? 'na' : share <= MAX_COST ? 'pass' : 'fail',
      share == null ? 'Needs a readable price scale' : `Costs are ${Math.round(share * 100)}% of the stop (limit ${MAX_COST * 100}%)`);
    set('window', inWindow(S, ctx.now) ? 'pass' : 'fail', `${S.from}–${S.to} ET`);
    set('news', ctx.news === 'clear' ? 'pass' : ctx.news === 'blocked' ? 'fail' : 'wait',
      ctx.news === 'clear' ? 'Confirmed clear' : ctx.news === 'blocked' ? 'News day on your calendar' : 'Tap “News is clear” after checking');
    const r = plan ? ret(plan.entry) : null;
    set('pd', plan && r >= 0.5 ? 'pass' : 'fail', plan ? `${Math.round(r * 100)}% retracement` : '—');
    const fibHit = plan && [plan.entry, ...recent.map(x => guess === 1 ? x.l : x.h)]
      .map(ret).some(v => [0.5, 0.618, 0.786].some(f => Math.abs(v - f) < 0.035));
    set('fib', fibHit ? 'pass' : 'fail', fibHit ? 'Reacting at a key level' : 'No key-level reaction');
    const e20 = A.ema20[n - 1], e50 = A.ema50[n - 1], e200 = A.ema200[n - 1];
    const bounce = recent.some((x, k) => { const i = n - recent.length + k;
      return [A.ema20[i], A.ema50[i]].some(e => e != null && x.l <= e && x.h >= e && (x.c - e) * guess > 0); });
    set('ema', !have200 ? 'na' : bounce && (last.c - e200) * guess > 0 ? 'pass' : 'fail', !have200 ? 'Fewer than 200 candles visible' : !bounce ? 'No bounce' : (last.c - e200) * guess > 0 ? 'Bounce with 200 EMA aligned' : 'Bounce, but wrong side of 200 EMA');
    set('trend200', !have200 ? 'na' : (last.c - e200) * guess > 0 ? 'pass' : 'fail', !have200 ? 'Fewer than 200 candles visible' : '200 EMA');
    set('emacross', e50 == null ? 'na' : (e20 - e50) * guess > 0 ? 'pass' : 'fail', e50 == null ? 'Fewer than 50 candles' : '20 vs 50 EMA');
    const rv = A.rsi[n - 1];
    set('rsi', rv == null ? 'na' : (guess === 1 ? rv < 70 : rv > 30) ? 'pass' : 'fail', rv == null ? '—' : 'RSI ' + Math.round(rv));

    /* MS-LSD: a minor (internal) swing is taken on the way into the zone */
    let idm = null;
    if (zone) for (const s of [...A.internal.swings].reverse()) {
      if (s.high !== (guess === -1) || s.i <= zone.born || !fresh(s.i, 60) || (guess === 1 ? s.price <= zone.top : s.price >= zone.bot)) continue;
      if (b.slice(s.at + 1).some(x => guess === 1 ? x.l < s.price : x.h > s.price)) { idm = s; break; }
    }
    set('idm', idm ? 'pass' : zone ? 'wait' : 'fail', idm ? `Minor ${guess === 1 ? 'low' : 'high'} taken before the zone` : zone ? 'Waiting for a minor swing to be taken' : 'No zone yet');
    set('bos', zone && zone.strong ? 'pass' : 'fail', zone ? (zone.strong ? 'Impulse broke structure' : 'No structure break from this zone') : 'No zone yet');
    set('phase', A.main.bias === guess && A.main.streak >= 1 ? 'pass' : 'fail', T.phase(A.main));

    const rules = Object.keys(S.rules).filter(k => R[k] && S.rules[k] !== 'off').map(k => ({ ...R[k], name: RULES[k].name, required: S.rules[k] === 'req' }));
    /* an unknown cost (no price scale) does not block: there are no price levels to trade then either */
    const met = (x) => x.status === 'pass' || (x.key === 'cost' && x.status === 'na');
    const req = rules.filter(x => x.required), passed = req.filter(met).length;
    const bonus = rules.filter(x => !x.required && x.status === 'pass').length;
    const enough = n >= 30;
    const valid = enough && !!plan && !plan.far && !!dir && req.every(met);
    const missing = req.filter(x => !met(x));
    return {
      verdict: valid ? (plan.dir === 1 ? 'LONG' : 'SHORT') : 'WAIT',
      grade: valid ? (bonus >= 2 ? 'A' : bonus === 1 ? 'B' : 'C') : null,
      dir, rules, passed, total: req.length, bonus, plan: dir ? plan : null,
      tag: setupTag(sweep, ctx.now), phase: T.phase(A.main), candles: n,
      reason: !enough ? `Only ${n} candles read. Zoom out to show at least 30.` :
        valid ? (plan.market ? 'All required rules pass. Price is at the zone.' : 'All required rules pass. Place a limit at the zone; do not chase.') :
        missing.length ? 'Missing: ' + missing.map(x => x.name).join(', ') + '.' : 'No usable entry zone yet.'
    };
  }
  Object.assign(T, { RULES, PRESETS, ORB_PROFILES, orbSettings, ORB_DEFAULTS, STUDIES, studyOf, evaluate, inWindow });
})(typeof window !== 'undefined' ? (window.T58 = window.T58 || {}) : (global.T58 = global.T58 || {}));
