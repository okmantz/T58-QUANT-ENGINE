/* node tests/studies.test.js
   Entry / stop / target always show when the strategy has a direction and a zone, and every strategy
   draws its own indicator in the strategy view (M15 Pro Trend = the SMC Structure Suite). */
const assert = require('assert');
const mem = {};
global.localStorage = { getItem: (k) => mem[k] || null, setItem: (k, v) => { mem[k] = v; } };
for (const f of ['engine', 'strategy', 'dtr', 'store', 'history', 'alerts', 'overlay']) require('../js/' + f + '.js');
const T = global.T58;
/* these synthetic markets are tiny next to real trading costs; the cost rule has its own tests in accuracy.test.js */
for (const s of T.PRESETS) delete s.rules.cost;

function market(seed, n, last, ms) {
  let p = 6900; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647, out = [];
  for (let i = 0; i < n; i++) {
    const drift = [0.8, -1.1, 0.9, -0.7][Math.floor(i / 45) % 4], o = p, c = o + drift + (rnd() - 0.5) * 6; p = c;
    out.push({ t: last - (n - 1 - i) * ms, o, c, h: Math.max(o, c) + rnd() * 2.5, l: Math.min(o, c) - rnd() * 2.5 });
  }
  return out;
}
const S = T.store; S.load(); const d = S.get();
d.profile.instrument = 'MES';
const scale = { m: 1, b: 0, decimals: 2 }, P = S.pricer(scale);
const draw = (A, E, view) => { d.view = view;
  const n = A.bars.length;
  return T.overlay.build(A, E, d, { x: (i) => 10 + i * 4, y: (p) => 2000 - (p - 6700) * 3, top: 0, left: 0, right: 10 + n * 4 + 120, unit: 1, price: P }); };
const texts = (shapes) => shapes.filter(s => s.k === 'text' || s.k === 'tag').map(s => s.s);
const has = (shapes, re) => texts(shapes).some(s => re.test(s));

/* 1. A real signal on the entry chart: LONG / SHORT with entry, stop and target drawn */
{
  const ms = 5 * 60e3, end = Date.UTC(2026, 11, 11, 14, 0);
  d.strategyId = 'm15pro'; d.newsOk = T.ny(end).day;
  const bars = market(5, 200, end, ms), { A, E } = T.run(bars, { tf: '5', now: end, scale, remember: false, biasOverride: 1 });
  assert.strictEqual(E.verdict, 'LONG');
  assert.ok(E.plan && !E.plan.far && E.plan.entry > E.plan.stop && E.plan.target > E.plan.entry);
  for (const view of ['clean', 'full']) {
    const sh = draw(A, E, view);
    assert.ok(has(sh, /^LONG ENTRY/), 'entry tag on the chart (' + view + ')');
    assert.ok(has(sh, /^SL /) && has(sh, /^TP 1:/), 'stop and target tags on the chart (' + view + ')');
    assert.ok(sh.some(s => s.k === 'arrow'), 'entry arrow');
  }
  d.newsOk = null;
}

/* 2. On the M15 chart the playbook waits for M1–M5, but the levels to watch are still drawn */
{
  const ms = 15 * 60e3, end = Date.UTC(2026, 11, 11, 15, 0);
  d.strategyId = 'm15pro';
  const bars = market(4, 300, end, ms), { A, E } = T.run(bars, { tf: '15', now: end, scale, remember: false });
  assert.strictEqual(E.verdict, 'WAIT');
  assert.ok(E.plan, 'M15 still gives entry, stop and target to watch');
  assert.strictEqual(E.study.name, 'SMC Structure Suite');
  const sh = draw(A, E, 'clean');
  assert.ok(has(sh, /^WATCH (LONG|SHORT)/) && has(sh, /^SL /) && has(sh, /^TP 1:/), 'watch levels drawn');
  /* the SMC Structure Suite, in the strategy view */
  assert.ok(has(sh, /^SMC Structure Suite$/), 'indicator name');
  assert.ok(has(sh, /^(HH|HL|LH|LL)$/), 'swing labels');
  assert.ok(has(sh, /^(BOS|CHoCH)$/), 'structure breaks');
  assert.ok(has(sh, /^EQ 50%$/), 'premium / discount line');
  assert.ok(has(sh, /^M15 {2}(▲ Bullish|▼ Bearish)/), 'structure dashboard');
  assert.ok(sh.filter(s => s.k === 'rect').length >= 2, 'order blocks / FVGs / sessions');
}

/* 3. A zone too far to trade is never a signal, but stays on the chart as the level to watch */
{
  const ms = 5 * 60e3, end = Date.UTC(2026, 11, 11, 14, 0);
  d.strategyId = 'm15pro'; d.newsOk = T.ny(end).day;
  const bars = market(4, 200, end, ms);
  const A = T.analyze(bars, { ob: { mode: d.obMode, refine: d.refine, aligned: d.obAligned } }), n = A.bars.length, a = A.atr[n - 1], last = A.bars[n - 1].c;
  /* price has already traded through every bullish zone within 6 ATR: only a far one is left */
  let kept = 0;
  for (const z of [...A.obs, ...A.fvgs]) if (z.dir === 1 && z.dead === null) {
    const dist = Math.max(0, last - z.top);
    if (dist < 6 * a) z.dead = n - 1; else kept++;
  }
  const far = { dir: 1, top: last - 8 * a, bot: last - 8.6 * a, i: n - 30, born: n - 28, dead: null, strong: true };
  A.obs.push(far);
  const E = T.evaluate(A, T.PRESETS[0], { tf: '5', bias: { dir: 1, source: 'test' }, now: end, news: 'clear', timed: true });
  assert.strictEqual(E.verdict, 'WAIT', 'too far to be a signal');
  assert.ok(E.plan && E.plan.far && Math.abs(E.plan.away - 8) < 0.01);
  assert.ok(/ATR away/.test(E.rules.find(r => r.key === 'zone').note));
  E.study = T.studyOf(T.PRESETS[0]);
  const sh = draw(A, E, 'clean');
  assert.ok(has(sh, /^WATCH LONG/) && has(sh, /^SL /) && has(sh, /^TP 1:/));
  d.newsOk = null;
}

/* 4. Each strategy draws its own indicator */
{
  const ms = 15 * 60e3, end = Date.UTC(2026, 11, 11, 15, 0), bars = market(4, 300, end, ms);
  d.indicators.forEach(i => { i.on = false; });
  const view = (id) => { d.strategyId = id; const { A, E } = T.run(bars, { tf: '15', now: end, scale, remember: false }); return { E, sh: draw(A, E, 'clean') }; };
  const ema = view('emapb');
  assert.strictEqual(ema.E.study.name, 'EMA Pullback');
  assert.ok(ema.sh.filter(s => s.k === 'path').length >= 2, 'EMA lines drawn for the EMA strategy');
  assert.ok(!has(ema.sh, /^(HH|HL|LH|LL)$/), 'no swing labels on the EMA strategy');
  const sweep = view('sweep');
  assert.ok(has(sweep.sh, /^Session Sweep$/));
  assert.ok(!has(sweep.sh, /^EQ 50%$/));
  const custom = T.studyOf({ id: 'mine', name: 'Mine', rules: { bias: 'req', zone: 'req', fib: 'bonus', ema: 'off' } });
  assert.deepStrictEqual(custom.layers.sort(), ['dash', 'fib', 'fvg', 'ob', 'structure'].sort());
  d.indicators.forEach(i => { i.on = true; });
}
console.log('strategy indicator tests passed');
