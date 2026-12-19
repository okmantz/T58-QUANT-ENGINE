/* node tests/dtr.test.js */
const assert = require('assert');
global.localStorage = { getItem: () => null, setItem() {} };
['engine', 'strategy', 'dtr', 'store', 'alerts'].forEach(f => require(`../js/${f}.js`));
const T = global.T58, S = T.store; S.load();

const t0 = Date.UTC(2026, 11, 10, 14);
const series = (rows, mins) => rows.map(([o, h, l, c], i) => ({ t: t0 + i * mins * 60e3, o, h, l, c }));
/* quiet drift, an impulse 100 -> 120, pullback through the 0.50 (110), bullish close at 112, one forming candle */
const rows = [];
for (let i = 0; i < 30; i++) rows.push(i % 2 ? [101, 101.8, 99.6, 100] : [100, 101.4, 99.2, 101]);
rows.push([100, 104.2, 99.8, 104], [104, 109.2, 103.8, 109], [109, 115.2, 108.8, 115], [115, 120.3, 114.8, 120],
  [120, 120.2, 116, 116.5], [116.5, 117, 112.5, 113], [113, 113.2, 108.5, 109], [109, 112.3, 108.5, 112], [112, 112.6, 111.6, 112.2]);
const mirror = (r) => r.map(([o, h, l, c]) => [220 - o, 220 - l, 220 - h, 220 - c]);

function run(data, dir, over = {}) {
  const bars = series(data, 3), now = bars[bars.length - 1].t;
  const dtr = { entry: 'confirmed', macro: { MES: { dir, strength: 'strong', at: now } }, news: { MES: { day: T.ny(now).day, v: 'none' } },
    h4: { MES: { phase: 'active', dir, at: now, source: 'test' } }, m30: { MES: { dir, at: now, swings: [], areas: [{ mid: 110, half: 2 }] } }, ...over };
  return T.evaluate(T.analyze(bars), T.PRESETS.find(p => p.id === 'dtr'), { tf: '3', now, dtr, inst: 'MES', toPrice: v => v, toBar: p => p, remember: false });
}

let E = run(rows, 1);
assert.strictEqual(E.verdict, 'LONG', E.reason);
assert.strictEqual(E.dtr.leg.mid, 110);                       // body 100 -> body 120
assert.strictEqual(E.plan.entry, 112);
assert.ok(E.plan.stop < 108.5 && E.plan.stop > 107.5);         // just beyond the confirmation wick
assert.strictEqual(E.plan.target, 120);
assert.strictEqual(E.plan.beAt, 116);                          // halfway from entry to target

E = run(mirror(rows), -1);
assert.strictEqual(E.verdict, 'SHORT', E.reason);
assert.strictEqual(E.plan.entry, 108);
assert.strictEqual(E.plan.target, 100);

assert.strictEqual(run(rows, -1).verdict, 'WAIT');             // never against macro
assert.strictEqual(run(rows, 1, { news: {} }).verdict, 'WAIT');
assert.strictEqual(run(rows, 1, { m30: {} }).verdict, 'WAIT');
assert.strictEqual(run(rows, 1, { h4: {} }).verdict, 'WAIT');
/* the confirmation candle must be closed */
assert.strictEqual(run(rows.slice(0, -1), 1).verdict, 'WAIT');
/* a close beyond the origin kills the setup */
assert.strictEqual(run(rows.slice(0, -2).concat([[109, 109.5, 97, 98], [98, 98.5, 97.5, 98.2]]), 1).verdict, 'WAIT');

/* M30 midpoint of a strong candle, wicks excluded */
const quiet = []; for (let i = 0; i < 25; i++) quiet.push(i % 2 ? [101, 102, 99, 100] : [100, 102, 99, 101]);
const m30 = T.dtr.m30Candles(series(quiet.concat([[101, 111.5, 100.5, 111], [111, 112, 110, 111.5]]), 30), 1);
assert.strictEqual(m30[m30.length - 1].mid, 106);

/* ONE CHART: only macro direction and news are set. The M30 candle, its midpoint area and the phase all come from the M3 chart. */
const oneChart = (() => {
  const t30 = Date.UTC(2026, 11, 10, 8), r = [];                       // 08:00 UTC sits on an M30 boundary
  for (let i = 0; i < 50; i++) r.push(i % 2 ? [92.5, 93.2, 91.6, 92] : [92, 92.9, 91.4, 92.5]);   // five quiet M30 candles
  for (let i = 0; i < 10; i++) { const o = 92 + 1.6 * i, c = o + 1.6; r.push([o, c + 0.15, o - 0.1, c]); } // one strong solid M30 candle: body 92 -> 108, midpoint 100
  r.push([108, 108.2, 99.8, 100]);
  for (let i = 0; i < 29; i++) r.push(i % 2 ? [101, 101.8, 99.6, 100] : [100, 101.4, 99.2, 101]);
  r.push([100, 104.2, 99.8, 104], [104, 109.2, 103.8, 109], [109, 115.2, 108.8, 115], [115, 120.3, 114.8, 120],
    [120, 120.2, 116, 116.5], [116.5, 117, 112.5, 113], [113, 113.2, 108.5, 109], [109, 112.3, 108.5, 112], [112, 112.6, 111.6, 112.2]);
  return { t30, rows: r, at: (rows) => rows.map(([o, h, l, c], i) => ({ t: t30 + i * 3 * 60e3, o, h, l, c })) };
})();
function single(rows, dir, over = {}) {
  const bars = oneChart.at(rows), now = bars[bars.length - 1].t;
  const dtr = { entry: 'confirmed', macro: { MES: { dir, strength: 'strong', at: now } }, news: { MES: { day: T.ny(now).day, v: 'none' } }, h4: {}, m30: {}, ...over };
  return { E: T.evaluate(T.analyze(bars), T.PRESETS.find(p => p.id === 'dtr'), { tf: '3', now, dtr, inst: 'MES', toPrice: v => v, toBar: p => p }), dtr };
}
let one = single(oneChart.rows, 1);
assert.strictEqual(one.E.verdict, 'LONG', one.E.reason);
assert.strictEqual(one.E.dtr.areas.length, 1);
assert.strictEqual(one.E.dtr.areas[0].mid, 100);                      // (92 + 108) / 2, wicks excluded
assert.strictEqual(one.E.dtr.phaseSource, 'chart');                  // nothing was typed in
assert.ok(/est\./.test(one.E.phase));
assert.strictEqual(one.E.plan.entry, 112); assert.strictEqual(one.E.plan.target, 120);
assert.deepStrictEqual(one.dtr.h4, {}); assert.deepStrictEqual(one.dtr.m30, {});   // nothing needed saving from another chart
one = single(mirror(oneChart.rows), -1);
assert.strictEqual(one.E.verdict, 'SHORT', one.E.reason);
assert.strictEqual(one.E.plan.entry, 108); assert.strictEqual(one.E.plan.target, 100);
/* no meaningful M30 candle on the chart: wait, and say so */
const flat = oneChart.rows.map((r, i) => i >= 50 && i < 60 ? (i % 2 ? [92.5, 93.2, 91.6, 92] : [92, 92.9, 91.4, 92.5]) : r);
one = single(flat, 1);
assert.strictEqual(one.E.verdict, 'WAIT'); assert.strictEqual(one.E.rules.find(r => r.key === 'dtrM30').status, 'wait');
/* too little history to build M30 candles: the message tells you what to do */
one = single(oneChart.rows.slice(-40), 1);
assert.strictEqual(one.E.verdict, 'WAIT'); assert.ok(/Zoom out/.test(one.E.reason), one.E.reason);
/* your own H4 pick replaces the estimate */
one = single(oneChart.rows, 1, { h4: { MES: { phase: 'retrace', dir: 1, at: oneChart.t30 + 3600e3 * 4, source: 'your call' } } });
assert.strictEqual(one.E.dtr.phaseSource, 'you'); assert.ok(!/est\./.test(one.E.phase));
/* only an M3 chart is read; other timeframes are told to switch, never half-evaluated */
{ const bars = oneChart.at(oneChart.rows), now = bars[bars.length - 1].t, dtr = { entry: 'confirmed', macro: { MES: { dir: 1, strength: 'strong', at: now } }, news: { MES: { day: T.ny(now).day, v: 'none' } }, h4: {}, m30: {} };
  const E5 = T.evaluate(T.analyze(bars), T.PRESETS.find(p => p.id === 'dtr'), { tf: '15', now, dtr, inst: 'MES', toPrice: v => v, toBar: p => p });
  assert.strictEqual(E5.verdict, 'WAIT'); assert.ok(/only one chart/.test(E5.reason)); }
/* M30 buckets: whole candles only, built from the chart's own spacing */
{ const b = oneChart.at(oneChart.rows), h = T.dtr.higher(b, 30);
  assert.ok(h.every(c => c.i1 - c.i0 === 9)); assert.strictEqual(h[0].t % (30 * 60e3), 0);
  assert.strictEqual(T.dtr.higher(b.slice(2), 30)[0].i0, 8);        // a partly shown first bucket is dropped
  assert.strictEqual(T.dtr.higher(b, 7).length, 0); }                // 7 minutes is not a multiple of M3: nothing invented
/* the phase estimate */
{ const mk30 = (cs) => cs.map(([o, c], i) => ({ t: i * 1800e3, o, h: Math.max(o, c) + 0.1, l: Math.min(o, c) - 0.1, c }));
  assert.strictEqual(T.dtr.phaseEstimate(mk30([[100, 101], [101, 102], [102, 103], [103, 104], [104, 105], [105, 106], [106, 107]]), 1), 'active');
  assert.strictEqual(T.dtr.phaseEstimate(mk30([[100, 101], [101, 102], [102, 103], [103, 104], [104, 103], [103, 102], [102, 101]]), 1), 'retrace');
  assert.strictEqual(T.dtr.phaseEstimate(mk30([[100, 101], [101, 102], [102, 103], [103, 104], [104, 103], [103, 102], [101.5, 104.5]]), 1), 'resume');
  assert.strictEqual(T.dtr.phaseEstimate(mk30([[100, 101], [101, 102]]), 1), 'unclear'); }

/* halfway moves the tracked stop to entry */
const d = S.get(); d.trade = { inst: 'MES', dir: 1, entry: 112, stop: 108, target: 120, beAt: 116, at: t0, stage: 'open' };
const price = Object.assign(v => v.toFixed(2), { num: v => v, fmt: p => p.toFixed(2) });
const ev = T.alerts.check(d, { E: { verdict: 'WAIT' }, inst: 'MES', price, bars: [{ t: t0 + 60e3, o: 113, h: 116.5, l: 113, c: 116 }], now: t0 + 120e3 });
assert.ok(/halfway/.test(ev[0].title)); assert.strictEqual(d.watches[0].stop, 112);
console.log('DTR tests passed');
