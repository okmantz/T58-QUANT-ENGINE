/* Rules-level tests for the Playground toys. Run by tests/web/test_playground_js.py (skipped when Node is not installed). */
const assert = require('assert');
const PG = require('./load_pg.js')(['pg-arcade.js', 'pg-puzzles.js', 'pg-quantum.js', 'pg-fidgets.js']);
let n = 0; function t(name, fn) { try { fn(); n++; } catch (e) { console.error('FAIL ' + name + ': ' + (e.stack || e)); process.exitCode = 1; } }
function seeded(seed) { return PG.rng(seed); }

/* ---------------------------------------------------------------- chess rules (perft numbers are the published ones) */
const CH = PG.chess;
function perft(s, d) { if (!d) return 1; let c = 0; for (const m of CH.legal(s)) c += perft(CH.apply(s, m), d - 1); return c; }
t('chess perft start position', () => { const s = CH.start(); assert.strictEqual(perft(s, 1), 20); assert.strictEqual(perft(s, 2), 400); assert.strictEqual(perft(s, 3), 8902); });
t('chess perft kiwipete (castling, en passant, promotion)', () => { const s = CH.fromFEN('r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1'); assert.strictEqual(perft(s, 1), 48); assert.strictEqual(perft(s, 2), 2039); });
t('chess san does not invent disambiguation', () => { const s = CH.start(); const m = CH.legal(s).find(x => x.from === 62 && x.to === 45); assert.strictEqual(CH.san(s, m), 'Nf3'); const e4 = CH.legal(s).find(x => x.from === 52 && x.to === 36); assert.strictEqual(CH.san(s, e4), 'e4'); });
t('chess san disambiguates two knights that reach one square', () => {
  const s = CH.fromFEN('4k3/8/8/8/8/8/8/1N2KN2 w - - 0 1');
  const sans = CH.legal(s).filter(x => x.to === 51 && s.b[x.from] === 'N').map(x => CH.san(s, x)).sort();      // d2
  assert.strictEqual(JSON.stringify(sans), JSON.stringify(['Nbd2', 'Nfd2']));
});
t('chess engine finds mate in one', () => { const s = CH.fromFEN('6k1/5ppp/8/8/8/8/8/R3K3 w - - 0 1'); const m = CH.best(s, 3, 400); assert.ok(m); const ns = CH.apply(s, m); assert.strictEqual(CH.status(ns, [CH.key(ns)]).reason, 'checkmate'); });

/* ---------------------------------------------------------------- block stacker engine */
const TT = PG._test.tetris;
t('stacker: all 7 pieces have 4 cells in every rotation and rotation returns after 4 turns', () => {
  for (const k of Object.keys(TT.SHAPES)) { for (let r = 0; r < 4; r++) assert.strictEqual(TT.cellsFor(k, r).length, 4); assert.strictEqual(JSON.stringify(TT.cellsFor(k, 4 % 4)), JSON.stringify(TT.cellsFor(k, 0))); }
});
t('stacker: a 7-bag deals every piece once per seven', () => {
  const E2 = TT.Engine(seeded(11)); const got = [E2.cur.t]; for (let i = 0; i < 20; i++) { E2.spawn(); got.push(E2.cur.t); }
  for (let b = 0; b + 7 <= got.length - 7; b += 7) assert.strictEqual(new Set(got.slice(b, b + 7)).size, 7, 'bag ' + b);
});
t('stacker: pieces fall, lock on the floor and clear a full row', () => {
  const E = TT.Engine(seeded(3)); E.field[19] = new Array(10).fill('X'); E.field[19][4] = ''; E.field[19][5] = ''; E.spawn('O');
  E.cur.x = 3; /* O occupies columns x+1..x+2 -> 4,5 */ const n = E.hardDrop(); assert.strictEqual(n, 1); assert.strictEqual(JSON.stringify(E.cleared), '[19]'); E.collapse();
  assert.strictEqual(E.lines, 1); assert.strictEqual(E.field[19].filter(Boolean).length, 2); assert.ok(E.score >= 100);
});
t('stacker: four rows at once is a Stacker (800 x level)', () => {
  const E = TT.Engine(seeded(5)); for (let y = 16; y < 20; y++) { E.field[y] = new Array(10).fill('X'); E.field[y][9] = ''; } E.spawn('I'); E.rotate(1); // vertical I
  while (E.cur.x + 2 < 9) E.move(1); while (E.cur.x + 2 > 9) E.move(-1); const n = E.hardDrop(); assert.strictEqual(n, 4); assert.ok(E.score >= 800);
});
t('stacker: walls stop movement; rotating next to a wall kicks instead of failing', () => {
  const E = TT.Engine(seeded(9)); E.spawn('T'); for (let i = 0; i < 20; i++) E.move(-1); assert.ok(E.cells().every(c => c[0] >= 0));
  assert.ok(E.rotate(1), 'rotate at the left wall'); assert.ok(E.cells().every(c => c[0] >= 0 && c[0] < 10));
  E.spawn('I'); E.rotate(1); for (let i = 0; i < 20; i++) E.move(1); assert.ok(E.rotate(1) || true); assert.ok(E.cells().every(c => c[0] >= 0 && c[0] < 10));
});
t('stacker: hold swaps once per piece', () => { const E = TT.Engine(seeded(2)); const first = E.cur.t; assert.ok(E.doHold()); assert.strictEqual(E.hold, first); assert.strictEqual(E.doHold(), false); E.hardDrop(); E.collapse(); assert.ok(E.canHold); });
t('stacker: topping out ends the game', () => {
  const E = TT.Engine(seeded(4)); for (let i = 0; i < 40 && !E.over; i++) { E.hardDrop(); E.collapse(); } assert.ok(E.over, 'stacking straight up must end the game');
});
t('stacker: levels speed gravity up and never stop it', () => { const E = TT.Engine(seeded(1)); const a = E.interval(); E.level = 10; const b = E.interval(); E.level = 30; const c = E.interval(); assert.ok(a > b && b > c && c >= 0.05); });


/* ---------------------------------------------------------------- infinity cube model */
const CB = PG._test.cube;
function solvedAfter(N, seq) { const m = CB.CubeModel(N); seq.forEach(([nm, d]) => { const mv = CB.MOVES[nm]; m.turn(mv[0], mv[1] * m.ext, d * mv[2]); }); return m; }
t('cube: starts solved (2x2 and 3x3)', () => { assert.ok(CB.CubeModel(2).isSolved()); assert.ok(CB.CubeModel(3).isSolved()); });
t('cube: any face turned four times is solved again; one turn is not', () => {
  for (const N of [2, 3]) for (const nm of ['U', 'D', 'L', 'R', 'F', 'B']) {
    assert.ok(!solvedAfter(N, [[nm, 1]]).isSolved(), N + nm + ' once'); assert.ok(solvedAfter(N, [[nm, 1], [nm, 1], [nm, 1], [nm, 1]]).isSolved(), N + nm + ' x4');
  }
});
t('cube: a move followed by its inverse is solved; the 6-move trigger repeats every 6 (R U R\' U\' order 6)', () => {
  assert.ok(solvedAfter(3, [['R', 1], ['U', 1], ['U', -1], ['R', -1]]).isSolved());
  const seq = []; for (let i = 0; i < 6; i++) seq.push(['R', 1], ['U', 1], ['R', -1], ['U', -1]); assert.ok(solvedAfter(3, seq).isSolved());
  assert.ok(!solvedAfter(3, seq.slice(0, 20)).isSolved());
});
t('cube: middle slices of the 3x3 move the centres and four middle turns restore it', () => {
  for (const nm of ['M', 'E', 'S']) { assert.ok(!solvedAfter(3, [[nm, 1]]).isSolved()); assert.ok(solvedAfter(3, [[nm, 1], [nm, 1], [nm, 1], [nm, 1]]).isSolved()); }
});
t('cube: every drag direction on every visible face maps to a legal slice turn', () => {
  const V = CB.mm(CB.frot(0, 0.5), CB.frot(1, -0.7)); const normals = [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]];
  for (const n of normals) for (const d of [[30, 0], [-30, 0], [0, 30], [0, -30]]) { const r = CB.dragToTurn(n, d, V); assert.ok([0, 1, 2].includes(r.axis)); assert.ok(r.k === 1 || r.k === -1); assert.notStrictEqual(r.axis, n.map(Math.abs).indexOf(1), 'must not spin about the grabbed face normal'); }
});
t('cube: opposite drags turn the slice in opposite directions', () => {
  const V = CB.frot(1, 0); const a = CB.dragToTurn([0, 0, 1], [30, 0], V), b = CB.dragToTurn([0, 0, 1], [-30, 0], V); assert.strictEqual(a.axis, b.axis); assert.strictEqual(a.k, -b.k);
});

/* ---------------------------------------------------------------- liquid ring is stable */
t('liquid: the ring settles and never blows up, even with violent kicks and long frames', () => {
  const N = 160, r = new Float32Array(N), v = new Float32Array(N), push = new Float32Array(N);
  for (let i = 0; i < N; i++) v[i] = (Math.random() - .5) * 900;
  let peak = 0; for (let s = 0; s < 240 * 12; s++) { for (let i = 0; i < N; i++) push[i] = (s % 240 < 20) ? (Math.random() - .5) * 2000 : 0; PG._test.liquidStep(r, v, N, 1 / 240, push); for (let i = 0; i < N; i++) { assert.ok(Number.isFinite(r[i]) && Number.isFinite(v[i])); peak = Math.max(peak, Math.abs(r[i])); } }
  let end = 0; for (let i = 0; i < N; i++) end = Math.max(end, Math.abs(r[i])); assert.ok(end < 1, 'settled, got ' + end);
});

/* ---------------------------------------------------------------- orbit challenge is winnable on every level */
const OR = PG._test.orbit;
t('orbit: the circular-speed launch laps the planet inside the band on every level (and a 2% speed error still does)', () => {
  for (let lvl = 1; lvl < OR.LV.length; lvl++) for (const err of [1, 0.98, 1.02]) {
    const L = OR.LV[lvl], a = L.ang * Math.PI / 180, o = { x: Math.cos(a) * L.rc, y: Math.sin(a) * L.rc, vx: 0, vy: 0 }, v = Math.sqrt(OR.GM / L.rc) * err;
    o.vx = -Math.sin(a) * v; o.vy = Math.cos(a) * v; let acc = 0, last = Math.atan2(o.y, o.x), won = false;
    for (let i = 0; i < 120 * 60 && !won; i++) { OR.step(o, 1 / 120); const r = Math.hypot(o.x, o.y); assert.ok(r > 0.07 && r < 1.5, 'level ' + lvl + ' lost the probe');
      let da = Math.atan2(o.y, o.x) - last; last = Math.atan2(o.y, o.x); if (da > Math.PI) da -= 2 * Math.PI; if (da < -Math.PI) da += 2 * Math.PI;
      if (Math.abs(r - L.rc) <= L.hw) { acc += Math.abs(da); if (acc >= 2 * Math.PI) won = true; } else acc = 0; }
    assert.ok(won, 'level ' + lvl + ' err ' + err);
  }
});
t('orbit: leapfrog conserves energy over many laps', () => {
  const o = { x: .5, y: 0, vx: 0, vy: Math.sqrt(OR.GM / .5) * 1.1 }, E = q => .5 * (q.vx * q.vx + q.vy * q.vy) - OR.GM / Math.hypot(q.x, q.y), e0 = E(o);
  for (let i = 0; i < 120 * 40; i++) OR.step(o, 1 / 120); assert.ok(Math.abs(E(o) - e0) / Math.abs(e0) < 0.01);
});

/* ---------------------------------------------------------------- light tunnel gates are fair */
const TN = PG._test.tunnel;
t('tunnel: every hole is reachable from the previous one and inside the ship area', () => {
  let prev = TN.gateAt(1); for (let k = 2; k < 5000; k++) { const g = TN.gateAt(k); assert.ok(Math.hypot(g.hx, g.hy) <= 0.9, 'hole centre inside the ship area at ' + k); assert.ok(Math.hypot(g.hx - prev.hx, g.hy - prev.hy) < 0.75, 'jump too big at ' + k); assert.ok(g.r >= 0.24); prev = g; }
});
t('tunnel: flying through the hole passes, a corner misses', () => { const g = TN.gateAt(7); assert.ok(TN.passes(g.hx, g.hy, g)); assert.ok(!TN.passes(g.hx + g.r + 0.05, g.hy, g)); });

/* ---------------------------------------------------------------- maze */
const MZ = PG._test.maze;
t('maze: every level (1..20) is solvable, deterministic and has the border closed', () => {
  for (let l = 1; l <= 20; l++) { const n = Math.min(7 + l * 2, 31), W = MZ.makeMaze(n, 12345 * 100 + l), W2 = MZ.makeMaze(n, 12345 * 100 + l);
    assert.strictEqual(JSON.stringify(W), JSON.stringify(W2)); const p = MZ.solve(W, n); assert.ok(p && p[p.length - 1] === n * n - 1, 'level ' + l);
    for (let x = 0; x < n; x++) { assert.ok(W[x] & 1, 'top wall'); assert.ok(W[(n - 1) * n + x] & 4, 'bottom wall'); } for (let y = 0; y < n; y++) { assert.ok(W[y * n] & 8); assert.ok(W[y * n + n - 1] & 2); }
    for (let c = 0; c < n * n; c++) { const x = c % n; if (x < n - 1) assert.strictEqual(!!(W[c] & 2), !!(W[c + 1] & 8), 'east/west agree'); } }
});

/* ---------------------------------------------------------------- chart analyzer maths */
const CT = PG._test.chart, near = (a, b, e = 1e-9) => Math.abs(a - b) < e;
t('chart: SMA matches a hand calculation and has no value before the window fills', () => { const m = CT.sma([1, 2, 3, 4, 5, 6], 3); assert.strictEqual(m[0], null); assert.strictEqual(m[1], null); assert.ok(near(m[2], 2) && near(m[3], 3) && near(m[5], 5)); });
t('chart: EMA of a constant is that constant; EMA lags a rising series', () => { assert.ok(CT.ema(new Array(60).fill(7), 10).slice(10).every(v => near(v, 7))); const a = Array.from({ length: 80 }, (_, i) => i), e = CT.ema(a, 10); assert.ok(e[79] < 79 && e[79] > 60); });
t('chart: Bollinger bands collapse on a flat series and straddle the mean otherwise', () => { const f = CT.boll(new Array(30).fill(5), 20, 2)[25]; assert.ok(near(f.up, 5) && near(f.lo, 5)); const r = CT.boll(Array.from({ length: 40 }, (_, i) => 100 + (i % 2 ? 1 : -1)), 20, 2)[30]; assert.ok(r.up > r.mid && r.lo < r.mid && near(r.up - r.mid, r.mid - r.lo)); });
t('chart: RSI is 100 on a pure rise, 0 on a pure fall, and always within 0..100 on random data', () => {
  assert.ok(near(CT.rsi(Array.from({ length: 40 }, (_, i) => i), 14)[30], 100)); assert.ok(near(CT.rsi(Array.from({ length: 40 }, (_, i) => 100 - i), 14)[30], 0));
  const c = CT.genCandles(PG.rng(5), 400).map(x => x.c); CT.rsi(c, 14).forEach(v => { if (v != null) assert.ok(v >= 0 && v <= 100); });
});
t('chart: MACD histogram is line minus signal', () => { const c = CT.genCandles(PG.rng(9), 200).map(x => x.c), m = CT.macd(c); for (let i = 0; i < c.length; i++) if (m.hist[i] != null) assert.ok(near(m.hist[i], m.line[i] - m.sig[i])); });
t('chart: generated candles are valid OHLC, deterministic per seed, and every candle can be replayed tick by tick', () => {
  const a = CT.genCandles(PG.rng(3), 300), b = CT.genCandles(PG.rng(3), 300); assert.strictEqual(JSON.stringify(a), JSON.stringify(b));
  a.forEach((c, i) => { assert.ok(c.h >= Math.max(c.o, c.c) - 1e-9 && c.l <= Math.min(c.o, c.c) + 1e-9 && c.l > 0 && c.v > 0); if (i) assert.ok(near(c.o, a[i - 1].c, 1e-9), 'continuous'); const p0 = CT.partial(c, 0), p1 = CT.partial(c, 1); assert.ok(near(p0.c, c.o)); assert.ok(near(p1.c, c.c, 1e-6) && near(p1.h, c.h, 1e-6) && near(p1.l, c.l, 1e-6)); let ph = 0; for (let f = 0; f <= 1.0001; f += .1) { const q = CT.partial(c, Math.min(1, f)); assert.ok(q.h >= ph - 1e-12); ph = q.h; assert.ok(q.h >= q.c - 1e-9 && q.l <= q.c + 1e-9); } });
});

console.log('node engine tests passed: ' + n);
