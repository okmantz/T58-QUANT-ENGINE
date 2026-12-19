/* node tests/history.test.js
   Regression test for the overlay that said SHORT, then LONG after zooming in on the same chart. */
const assert = require('assert');
const mem = {};
global.localStorage = { getItem: (k) => mem[k] || null, setItem: (k, v) => { mem[k] = v; } };
for (const f of ['engine', 'strategy', 'dtr', 'store', 'history', 'alerts']) require('../js/' + f + '.js');
const T = global.T58;
/* these synthetic markets are tiny next to real trading costs; the cost rule has its own tests in accuracy.test.js */
for (const s of T.PRESETS) delete s.rules.cost;

/* 400 fifteen-minute candles of a market that swings up and down */
const ms = 15 * 60e3, end = Date.UTC(2026, 11, 11, 15, 0);
function market(seed, n, last) {
  let p = 6900; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647, out = [];
  for (let i = 0; i < n; i++) {
    const drift = [0.8, -1.1, 0.9, -0.7][Math.floor(i / 45) % 4], o = p, c = o + drift + (rnd() - 0.5) * 6; p = c;
    out.push({ t: last - (n - 1 - i) * ms, o, c, h: Math.max(o, c) + rnd() * 2.5, l: Math.min(o, c) - rnd() * 2.5 });
  }
  return out;
}
const bars = market(4, 400, end);
/* what the screen reader returns: whole-pixel heights from the bottom, for a given zoom */
const screen = (list, m, b) => list.map(x => ({ o: Math.round((x.o - b) / m), h: Math.round((x.h - b) / m), l: Math.round((x.l - b) / m), c: Math.round((x.c - b) / m) }));
const zoomOut = { m: 0.5, b: 6700, decimals: 2, n: 8 }, zoomIn = { m: 0.05, b: 6880, decimals: 2, n: 6 };
const wide = screen(bars.slice(-250), zoomOut.m, zoomOut.b), close = screen(bars.slice(-60), zoomIn.m, zoomIn.b);

const S = T.store; S.load(); const d = S.get();
d.profile.instrument = 'MES'; d.strategyId = 'emapb';

/* 1. The cause: judged on the visible candles alone, zooming in flips the call */
const visible = (raw, sc) => T.run(T.stamp(raw, '15', end), { tf: '15', now: end, scale: sc, remember: false }).E;
const before = visible(wide, zoomOut), after = visible(close, zoomIn);
assert.strictEqual(before.verdict, 'SHORT');
assert.strictEqual(after.verdict, 'LONG', 'visible-only analysis flips to long after zooming in');

/* 2. The fix: both screenshots feed one candle memory, so the call and the levels stay put */
function scan(raw, sc, now, o) {
  const prep = T.prepare(raw, { scale: sc, tf: '15', now, ...(o || {}) });
  const r = T.run(prep.bars, { tf: '15', now, scale: prep.scale });
  return { prep, E: r.E, A: r.A };
}
const a = scan(wide, zoomOut, end);
assert.strictEqual(a.prep.mode, 'new');
assert.strictEqual(a.E.verdict, 'SHORT');
const b = scan(close, zoomIn, end + 20e3);
assert.strictEqual(b.prep.mode, 'live');
assert.strictEqual(b.prep.offset, 250 - 60, 'zoomed-in candles line up with the right part of the history');
assert.strictEqual(b.E.verdict, 'SHORT', 'zooming in no longer flips the call');
assert.ok(Math.abs(b.E.plan.entry - a.E.plan.entry) < 0.5 && Math.abs(b.E.plan.stop - a.E.plan.stop) < 0.5 && Math.abs(b.E.plan.target - a.E.plan.target) < 0.5,
  'entry, stop and target stay at the same prices');
assert.strictEqual(b.E.change, null, 'nothing changed, so no change note');

/* 3. Scrolling back: older candles on screen, the call is still from the newest candles */
const back = scan(screen(bars.slice(-200, -110), 0.3, 6800), { m: 0.3, b: 6800, decimals: 2, n: 7 }, end + 40e3);
assert.strictEqual(back.prep.mode, 'back');
assert.strictEqual(back.prep.offset, 50);
assert.strictEqual(back.E.verdict, 'SHORT');
assert.strictEqual(back.prep.bars.length, 250);
/* the screen x of every candle follows the scrolled chart */
const xs = Array.from({ length: 90 }, (_, i) => 20 + i * 9), X = T.history.screenX(xs, 9, back.prep.offset);
assert.strictEqual(X(50), 20); assert.strictEqual(X(139), 20 + 89 * 9); assert.strictEqual(X(49), 11); assert.ok(X(249) > xs[89]);

/* 4. New candles: closed candles are frozen, new ones are added, the axis being read 0.75 off is tolerated */
const later = market(4, 403, end + 3 * ms);   // same market, three more candles
const shifted = { m: 0.12, b: 6860 + 0.75, decimals: 2, n: 6 };
const c = scan(screen(later.slice(-70), 0.12, 6860), shifted, end + 3 * ms + 10e3);
assert.strictEqual(c.prep.mode, 'live');
assert.strictEqual(c.prep.bars.length, 253);
assert.ok(Math.abs(c.prep.fit.off - 0.75) < 0.2, 'axis offset found');

/* 4b. The reader missed one candle in the middle of the screen: still lined up by the newest candles */
const gap = screen(later.slice(-70), 0.12, 6860); gap.splice(20, 1);
const c2 = scan(gap, { m: 0.12, b: 6860, decimals: 2, n: 6 }, end + 3 * ms + 15e3);
assert.strictEqual(c2.prep.mode, 'live');
assert.strictEqual(c2.prep.bars.length, 253);
assert.strictEqual(c2.E.verdict, c.E.verdict);

/* 5. A different chart (or a stale memory) starts fresh instead of mixing candles */
const other = market(99, 120, end).map(x => ({ ...x, o: x.o + 400, h: x.h + 400, l: x.l + 400, c: x.c + 400 }));
const e = scan(screen(other, 0.5, 7100), { m: 0.5, b: 7100, decimals: 2, n: 8 }, end + 3 * ms + 30e3);
assert.strictEqual(e.prep.mode, 'reset');
assert.strictEqual(e.prep.bars.length, 120);

/* 6. A real flip is announced with the reason */
d.lastSig = {}; d.strategyId = 'emapb';
const key = 'MES|15|emapb';
d.lastSig[key] = { label: 'WATCH LONG', dir: 1, entry: 1, rules: { emacross: { s: 'pass', n: '20 EMA over/under 50 EMA' } }, at: end };
const f = T.run(T.stamp(wide, '15', end), { tf: '15', now: end + 60e3, scale: zoomOut });
assert.ok(f.E.change && f.E.change.flip && /Changed|structure|setup/.test(f.E.change.why));

/* 7. Without a price scale nothing is remembered (zoom cannot be matched in pixels) */
const g = T.prepare(wide, { scale: null, tf: '15', now: end });
assert.strictEqual(g.mode, 'screen');
console.log('history tests passed');
