/* node tests/engine.test.js */
const assert = require('assert');
global.localStorage = { getItem: () => null, setItem() {} };
require('../js/engine.js'); require('../js/strategy.js');
const T = global.T58, mk = (a) => a.map(([o, h, l, c], i) => ({ t: Date.UTC(2026, 11, 10, 14) + i * 60e3, o, h, l, c }));

// swing high, pullback of 3 candles, then a close above it
const bars = mk([[10,12,9,11],[11,15,10,14],[14,14,12,13],[13,13,11,12],[12,12,10,11],[11,17,11,16]]);
const s = T.structure(bars);
assert.strictEqual(s.swings[0].price, 15);
assert.strictEqual(s.events[0].type, 'CHoCH');
assert.strictEqual(s.bias, 1);
assert.strictEqual(T.phase(s), 'Change of Character');

assert.strictEqual(T.fvgs(mk([[1,2,1,2],[2,6,2,6],[6,8,4,7]])).length, 1);
assert.strictEqual(T.ny(Date.UTC(2026, 11, 10, 14)).min, 9 * 60);   // winter
assert.strictEqual(T.ny(Date.UTC(2026, 5, 10, 14)).min, 10 * 60);   // summer

// too little data must never produce a trade
const E = T.evaluate(T.analyze(bars), T.PRESETS[0], { tf: '1', bias: { dir: 1, source: 'x' }, now: bars[5].t, news: 'clear', timed: true });
assert.strictEqual(E.verdict, 'WAIT');
console.log('engine tests passed');

/* ---------- price axis ---------- */
require('../js/axis.js');
assert.deepStrictEqual(T.axis.parse('6,812.25'), { v: 6812.25, decimals: 2 });
assert.strictEqual(T.axis.parse('21,980').v, 21980);
assert.strictEqual(T.axis.parse('1.09450').v, 1.0945);
const line = [100, 200, 300, 400].map(v => ({ v, p: 6000 + v / 10, h: 20 }));
const f = T.axis.fit(line.concat({ v: 250, p: 9999, h: 20 }));   // one misread label is ignored
assert.ok(Math.abs(f.m - 0.1) < 1e-9 && Math.abs(f.b - 6000) < 1e-6 && f.n === 4);
assert.strictEqual(T.axis.fit(line.slice(0, 2)), null);          // two labels are not enough to trust

/* ---------- classic ORB ---------- */
const orbS = T.PRESETS.find(s => s.id === 'orb');
const session = (after) => [[100, 102, 99, 101], [101, 103, 100, 102], [102, 102.5, 100.5, 101]].concat(after);
const prior = Array(30).fill([100, 101, 99.5, 100.5]);
const run = (after, now) => {
  const all = prior.concat(session(after)), start = Date.UTC(2026, 11, 10, 14, 30) - prior.length * 300e3;  // range starts 09:30 ET
  const b = all.map(([o, h, l, c], i) => ({ t: start + i * 300e3, o, h, l, c }));
  return T.evaluate(T.analyze(b), orbS, { tf: '5', now: now || b[b.length - 1].t, news: 'clear', timed: true, orb: {} });
};
let r = run([[101, 104.2, 101, 104]]);
assert.strictEqual(r.verdict, 'LONG');
assert.deepStrictEqual([r.plan.entry, r.plan.stop, r.plan.target, r.orb.high, r.orb.low], [104, 99, 114, 103, 99]);
r = run([[101, 101, 97.8, 98]]);
assert.strictEqual(r.verdict, 'SHORT');
assert.deepStrictEqual([r.plan.entry, r.plan.stop, r.plan.target], [98, 103, 88]);
assert.strictEqual(run([[101, 102, 100, 101]]).verdict, 'WAIT');                              // no breakout
assert.strictEqual(run([[101, 104.2, 101, 104], [104, 111, 104, 110]]).verdict, 'WAIT');      // chased
assert.strictEqual(run([[101, 104.2, 101, 104], [104, 104, 98, 103.9]]).verdict, 'WAIT');     // already stopped
assert.strictEqual(run([[101, 104.2, 101, 104]], Date.UTC(2026, 11, 10, 18)).verdict, 'WAIT'); // after the window

/* ---------- alerts ---------- */
require('../js/store.js'); require('../js/alerts.js');
const d = T.store.load(), P = T.store.pricer({ m: 1, b: 0, decimals: 2 }), t0 = Date.now();
T.alerts.addPrice(d, 'MES', 105, 'above', 'test');
const bar = (c, k) => [{ t: t0 + k * 60e3, o: c, h: c, l: c, c }];
const wait = { verdict: 'WAIT' };
assert.strictEqual(T.alerts.check(d, { E: wait, inst: 'MES', price: P, bars: bar(104, 1), now: t0 + 60e3 }).length, 0);
assert.strictEqual(T.alerts.check(d, { E: wait, inst: 'NQ', price: P, bars: bar(106, 2), now: t0 + 120e3 }).length, 0);
assert.strictEqual(T.alerts.check(d, { E: wait, inst: 'MES', price: P, bars: bar(106, 3), now: t0 + 180e3 }).length, 1);
assert.strictEqual(T.alerts.check(d, { E: wait, inst: 'MES', price: P, bars: bar(107, 4), now: t0 + 240e3 }).length, 0);  // fires once

const setup = { verdict: 'LONG', grade: 'A', plan: { dir: 1, entry: 100, stop: 95, target: 110, rr: 2, market: false } };
let ev = T.alerts.check(d, { E: setup, inst: 'MES', price: P, bars: bar(102, 5), now: t0 + 300e3 });
assert.strictEqual(ev.length, 1); assert.ok(/Entry 100.00 · SL 95.00 · TP 110.00/.test(ev[0].body));
assert.strictEqual(T.alerts.check(d, { E: setup, inst: 'MES', price: P, bars: bar(102, 6), now: t0 + 360e3 }).length, 0);  // same setup, no repeat
assert.ok(/entry reached/.test(T.alerts.check(d, { E: wait, inst: 'MES', price: P, bars: bar(99.75, 7), now: t0 + 420e3 })[0].title));
assert.ok(/TARGET hit/.test(T.alerts.check(d, { E: wait, inst: 'MES', price: P, bars: bar(110.25, 8), now: t0 + 480e3 })[0].title));
assert.strictEqual(T.alerts.live(d).length, 0);

/* ---------- daily guardrail ---------- */
d.journal = [{ at: Date.now(), result: 'loss', rr: 3 }, { at: Date.now(), result: 'loss', rr: 3 }];
assert.strictEqual(T.store.today(Date.now()).stop, 'Daily loss limit reached');
console.log('ORB, axis, alert and guardrail tests passed');
