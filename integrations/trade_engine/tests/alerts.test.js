/* node tests/alerts.test.js: entry alerts must fire even when the touch happened between two scans */
const assert = require('assert');
global.localStorage = { getItem: () => null, setItem() {} };
for (const f of ['engine', 'strategy', 'store', 'alerts', 'push']) require('../js/' + f + '.js');
const T = global.T58, d = T.store.load(), P = T.store.pricer({ m: 1, b: 0, decimals: 2 }), t0 = Date.UTC(2026, 11, 14, 15, 0), wait = { verdict: 'WAIT' };
const c = (k, o, h, l, cl) => ({ t: t0 + k * 60e3, o, h, l, c: cl });

/* short armed at 100 (stop 104, target 92) in the middle of candle 0 */
d.trade = { inst: 'MES', dir: -1, entry: 100, stop: 104, target: 92, at: t0 + 30e3, stage: 'pending' };
/* scan 1: still below the entry */
assert.strictEqual(T.alerts.check(d, { E: wait, inst: 'MES', price: P, bars: [c(0, 98, 99.5, 97, 98)], now: t0 + 40e3 }).length, 0);
/* candle 1 wicked to 100.5 and closed at 98 before the next scan; scan 2 sees candles 1 and 2 */
let ev = T.alerts.check(d, { E: wait, inst: 'MES', price: P, bars: [c(0, 98, 99.5, 97, 98), c(1, 98, 100.5, 97.5, 98), c(2, 98, 98.5, 97, 97.5)], now: t0 + 150e3 });
assert.strictEqual(ev.length, 1); assert.ok(/entry reached/.test(ev[0].title));
/* the same candles again: nothing new */
assert.strictEqual(T.alerts.check(d, { E: wait, inst: 'MES', price: P, bars: [c(1, 98, 100.5, 97.5, 98), c(2, 98, 98.5, 97, 97.5)], now: t0 + 170e3 }).length, 0);
/* target in a later candle */
ev = T.alerts.check(d, { E: wait, inst: 'MES', price: P, bars: [c(2, 98, 98.5, 97, 97.5), c(3, 97.5, 97.5, 91.75, 92.5)], now: t0 + 230e3 });
assert.ok(/TARGET hit/.test(ev[0].title)); assert.strictEqual(T.alerts.live(d).length, 0);

/* target reached first, entry never filled: "missed", not a fill */
d.trade = { inst: 'MES', dir: 1, entry: 100, stop: 96, target: 108, at: t0 + 30e3, stage: 'pending' };
ev = T.alerts.check(d, { E: wait, inst: 'MES', price: P, bars: [c(1, 102, 108.5, 101, 108)], now: t0 + 90e3 });
assert.ok(/missed/.test(ev[0].title));

/* price alert: a wick from a candle that started before the alert does not count */
d.priceAlerts = []; T.alerts.addPrice(d, 'MES', 110, 'above', ''); d.priceAlerts[0].at = t0 + 30e3;
assert.strictEqual(T.alerts.check(d, { E: wait, inst: 'MES', price: P, bars: [c(0, 105, 111, 104, 106)], now: t0 + 40e3 }).length, 0);
assert.strictEqual(T.alerts.check(d, { E: wait, inst: 'MES', price: P, bars: [c(0, 105, 111, 104, 106), c(1, 106, 110.25, 105, 107)], now: t0 + 90e3 }).length, 1);

/* several strategies at once: separate cards, none overwrites another */
d.watches = []; d.seenSetups = {}; d.alertLog = []; d.autoTrade = true;
const day = t0 + 600e3, last = [c(10, 100, 100.2, 99.8, 100)];
const mk = (sid, sname, entry, stop, target) => ({ sid, sname, E: { verdict: 'LONG', grade: 'A', plan: { dir: 1, entry, stop, target, rr: 3 } } });
ev = T.alerts.check(d, { results: [mk('a', 'Alpha', 98, 96, 104), mk('b', 'Beta', 97, 95, 103)], inst: 'MES', price: P, bars: last, now: day });
assert.strictEqual(ev.length, 2); assert.strictEqual(T.alerts.live(d, 'MES').length, 2);
T.alerts.arm(d, { inst: 'MES', sid: 'a', sname: 'Alpha', dir: 1, entry: 90, stop: 88, target: 96, ref: 100, manual: true, now: day });
assert.strictEqual(T.alerts.live(d).length, 3);                       // yours sits beside the automatic one
/* another instrument's prices never touch these */
assert.strictEqual(T.alerts.check(d, { results: [], inst: 'MGC', price: P, bars: [c(11, 50, 50, 50, 50)], now: day + 60e3 }).length, 0);
ev = T.alerts.check(d, { results: [], inst: 'MES', price: P, bars: [c(12, 100, 100, 97.9, 98.5)], now: day + 120e3 });
assert.deepStrictEqual(ev.filter(e => /entry reached/.test(e.title)).map(e => e.title), ['MES LONG · Alpha: entry reached']);

/* a breakout entry above the market is not "reached" when armed, only when price gets there */
d.watches = [];
T.alerts.arm(d, { inst: 'MES', dir: 1, entry: 110, stop: 105, target: 120, ref: 100, manual: true, now: day });
assert.strictEqual(T.alerts.check(d, { results: [], inst: 'MES', price: P, bars: [c(11, 100, 101, 99, 100)], now: day + 60e3 }).length, 0);
ev = T.alerts.check(d, { results: [], inst: 'MES', price: P, bars: [c(12, 100, 110.5, 100, 110)], now: day + 120e3 });
assert.ok(/entry reached/.test(ev[0].title));

/* ORB range: both sides watched, the side that closes outside cancels the other */
d.watches = []; d.seenSetups = {};
const orbE = { sid: 'orb', sname: 'ORB', E: { verdict: 'WAIT', orb: { high: 105, low: 95, confirm: 'close', levels: [
  { dir: 1, entry: 105, stop: 95, target: 125 }, { dir: -1, entry: 95, stop: 105, target: 75 }] } } };
T.alerts.check(d, { results: [orbE], inst: 'MES', price: P, bars: [c(10, 100, 101, 99, 100)], now: day });
assert.strictEqual(T.alerts.live(d).length, 2);
assert.strictEqual(T.alerts.check(d, { results: [], inst: 'MES', price: P, bars: [c(12, 100, 106, 99, 104), c(13, 104, 104, 103, 104)], now: day + 180e3 })
  .filter(e => /entry/.test(e.title) && /reached/.test(e.title)).length, 0);   // wick only: no close outside
ev = T.alerts.check(d, { results: [], inst: 'MES', price: P, bars: [c(14, 104, 106, 104, 105.5), c(15, 105.5, 106, 105, 105.75)], now: day + 300e3 });
assert.ok(ev.some(e => /entry reached/.test(e.title)));
assert.deepStrictEqual(T.alerts.live(d).map(w => [w.dir, w.stage]), [[1, 'open']]);
assert.ok(/MES,LONG,105,95,125,ORB/.test(T.alerts.tvLines(d)));

/* push channel: private random topic, never sent while off */
const topic = T.push.newTopic();
assert.ok(T.push.valid(topic) && topic.length >= 20);
assert.notStrictEqual(topic, T.push.newTopic());
d.push = { on: false, topic };
T.push.send(d, 'x', 'y').then(sent => { assert.strictEqual(sent, false); console.log('alert tests passed'); });
