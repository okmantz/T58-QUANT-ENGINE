/* Classic ORB Playbook: each rule of the playbook, on small hand-made 5-minute days. Run: node tests/orbpb.test.js */
const assert = require('assert');
for (const f of ['engine', 'strategy', 'dtr', 'history', 'store']) require(`../js/${f}.js`);
const T = global.T58;
const S = T.PRESETS.find(s => s.id === 'orbpb');
const at = (h, m) => Date.UTC(2026, 11, 10, h + 5, m);          /* New York winter time */
const bar = (h, m, o, hi, lo, c) => ({ t: at(h, m), o, h: hi, l: lo, c, v: 1 });
/* quiet candles before the open so there are 30+ on screen */
const pre = Array.from({ length: 30 }, (_, i) => bar(7, i * 5, 99, 101, 98, 99));
const range = [bar(9, 30, 100, 106, 99, 104), bar(9, 35, 104, 110, 103, 108), bar(9, 40, 108, 109, 101, 107)];  /* 99..110, green */
const run = (after, o = {}) => {
  const bars = pre.concat(range, after), last = bars[bars.length - 1];
  return T.evaluate(T.analyze(bars, {}), S, { tf: '5', now: last.t + 30e3, timed: true, inst: 'MNQ', news: 'clear', orbTrend: 1, budget: 500, pointValue: 2,
    toPrice: (v) => v, toBar: (p) => p, ...o });
};
const rule = (E, k) => E.rules.find(r => r.key === k).status;
const breakout = [bar(9, 45, 107, 109, 106, 108), bar(9, 50, 108, 113, 108, 112), bar(9, 55, 112, 112.5, 111.5, 112)];

let E = run(breakout);
assert.strictEqual(E.verdict, 'LONG', E.reason);
assert.strictEqual(E.plan.entry, 112);
assert.strictEqual(E.plan.stop, 98.75);                          /* 1 tick beyond the far side */
assert.strictEqual(E.plan.target, 112 + 0.5 * (112 - 98.75));
assert.strictEqual(E.plan.partial, null);
assert.strictEqual(run(breakout, { orbTrend: -1 }).verdict, 'WAIT');          /* wrong daily side */
assert.strictEqual(rule(run(breakout, { orbTrend: null }), 'orbTrend'), 'wait');
assert.strictEqual(run(breakout, { orbTrend: 0 }).verdict, 'WAIT');
/* first close outside on the wrong side ends the day even if it later breaks up */
E = run([bar(9, 45, 101, 102, 96, 97), bar(9, 50, 97, 113, 97, 112), bar(9, 55, 112, 112.5, 111.5, 112)]);
assert.strictEqual(E.verdict, 'WAIT'); assert.strictEqual(rule(E, 'orbClose'), 'fail');
/* a wick outside is not a breakout */
assert.strictEqual(rule(run([bar(9, 45, 107, 115, 106, 109), bar(9, 50, 109, 110, 108, 109)]), 'orbClose'), 'wait');
/* chase: more than half the 11-point range past the edge */
assert.strictEqual(rule(run([bar(9, 45, 107, 118, 106, 117), bar(9, 50, 117, 118, 116, 117)]), 'orbChase'), 'fail');
/* missed the entry candle: no late entry */
assert.strictEqual(run(breakout.concat(bar(10, 0, 112, 113, 111, 112))).verdict, 'WAIT');
/* red range candle blocks a long */
const keep = range[2]; range[2] = bar(9, 40, 108, 109, 99, 99.5);
assert.strictEqual(rule(run(breakout), 'orbColor'), 'fail'); range[2] = keep;
/* other markets get the warning */
assert.ok(/NQ\/MNQ/.test(run(breakout, { inst: 'MGC' }).reason));
console.log('ORB playbook tests passed');
