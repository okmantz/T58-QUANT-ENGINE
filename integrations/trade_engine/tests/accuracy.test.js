/* node tests/accuracy.test.js
   The cost rule, the sweep-must-hold rule, DTR watch levels, overlay rows and the knowledge base links. */
const assert = require('assert'), fs = require('fs');
global.localStorage = { getItem: () => null, setItem() {} };
for (const f of ['engine', 'strategy', 'dtr', 'store', 'history', 'alerts', 'overlay', 'knowledge']) require('../js/' + f + '.js');
const T = global.T58, S = T.store; S.load(); const d = S.get();

/* round-trip cost in points */
assert.ok(Math.abs(S.cost('MES') - (0.5 + 1.24 / 5)) < 1e-9);
assert.ok(Math.abs(S.cost('ES') - (0.5 + 4.5 / 50)) < 1e-9);
assert.strictEqual(S.cost('Other'), null);

/* a stop too small for its costs can never be a signal; the same setup with cheap costs can */
let p = 6900, seed = 5;
const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647, end = Date.UTC(2026, 11, 11, 14);
const bars = Array.from({ length: 200 }, (_, i) => { const drift = [0.8, -1.1, 0.9, -0.7][Math.floor(i / 45) % 4], o = p, c = o + drift + (rnd() - 0.5) * 6; p = c;
  return { t: end - (199 - i) * 300e3, o, c, h: Math.max(o, c) + rnd() * 2.5, l: Math.min(o, c) - rnd() * 2.5 }; });
const m15 = T.PRESETS.find(s => s.id === 'm15pro');
const read = (cost) => T.evaluate(T.analyze(bars, { ob: {} }), m15, { tf: '5', now: end, news: 'clear', timed: true, bias: { dir: 1, source: 'x' }, toPrice: (v) => v, cost });
assert.strictEqual(read(0.01).verdict, 'LONG');
const dear = read(0.748);
assert.strictEqual(dear.verdict, 'WAIT');
assert.ok(/Costs small/.test(dear.reason), dear.reason);
assert.strictEqual(read(null).verdict, 'LONG');                       /* unknown cost does not block */

/* a sweep stops counting once price closes back beyond the swept level */
const A = T.analyze(bars, { ob: {} });
A.liq.sweeps = [{ i: 190, price: Math.min(...bars.slice(191).map(b => b.c)) - 1, name: 'PDL', dir: 1, extreme: 0 }];
const aoi = (A) => T.evaluate(A, m15, { tf: '5', now: end, news: 'clear', timed: true, bias: { dir: 1, source: 'x' } }).rules.find(r => r.key === 'aoi');
assert.strictEqual(aoi(A).status, 'pass');
A.liq.sweeps[0].price = bars[195].c + 0.5;
assert.notStrictEqual(aoi(A).note, 'Swept PDL');

/* DTR: while the setup develops, entry / stop / target are shown to watch, never as a signal */
const rows = [];
for (let i = 0; i < 30; i++) rows.push(i % 2 ? [101, 101.8, 99.6, 100] : [100, 101.4, 99.2, 101]);
rows.push([100, 104.2, 99.8, 104], [104, 109.2, 103.8, 109], [109, 115.2, 108.8, 115], [115, 120.3, 114.8, 120], [120, 120.2, 116, 116.5], [116.5, 117, 115, 115.5]);
const t0 = Date.UTC(2026, 11, 10, 14), series = rows.map(([o, h, l, c], i) => ({ t: t0 + i * 180e3, o, h, l, c })), now = series[series.length - 1].t;
const dtr = { entry: 'confirmed', macro: { MES: { dir: 1, strength: 'strong', at: now } }, news: {}, h4: {}, m30: {} };
const E = T.evaluate(T.analyze(series), T.PRESETS.find(s => s.id === 'dtr'), { tf: '3', now, dtr, inst: 'MES', toPrice: (v) => v, toBar: (v) => v });
assert.strictEqual(E.verdict, 'WAIT');
assert.ok(E.plan && E.plan.watch, 'watch levels');
assert.strictEqual(E.plan.entry, 110);
assert.ok(E.plan.stop < 100 && E.plan.target === 120);

/* overlay: the card says what is missing, and an off-screen level keeps its pill inside the chart */
const P = S.pricer({ m: 1, b: 0, decimals: 2 });
const shapes = T.overlay.build(T.analyze(series), E, d, { x: (i) => i * 8, y: (v) => 600 - (v - 100) * 40, top: 0, bottom: 600, left: 0, right: 500, unit: 1, price: P });
const words = shapes.filter(s => s.k === 'text').map(s => s.s);
assert.ok(words.some(s => /^Needs: /.test(s)), 'missing rules');
assert.ok(words.some(s => /^1:\d/.test(s)), 'reward to risk');
for (const s of shapes.filter(s => s.k === 'tag')) assert.ok(s.y >= 0 && s.y <= 600, 'pill on screen: ' + s.s);
assert.ok(shapes.some(s => s.k === 'tag' && /^▲ /.test(s.s)), 'off-screen arrow');

/* knowledge base: generated file is current, and every linked title exists */
const kb = require('../tools/build-knowledge.js');
assert.strictEqual(fs.readFileSync(kb.file, 'utf8'), kb.render(), 'run node tools/build-knowledge.js');
const all = kb.parse();
assert.strictEqual(all.length, 2900);
const titles = new Set(all.map(e => e[1]));
for (const t of Object.values(T.knowledge.NOTES).flat()) assert.ok(titles.has(t), 'missing entry: ' + t);
for (const i of ['ES', 'MES', 'NQ', 'MNQ', 'GC', 'MGC', 'CL', 'MCL']) assert.ok(titles.has(i + ' Slippage Cost in Sizing'), i);
assert.ok(T.knowledge.search(all, 'london sweep asia high')[0][1].includes('London sweeps Asia high'));
console.log('accuracy tests passed');
