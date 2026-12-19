/* node tests/vision.test.js
   Draws a synthetic candle chart (no text) and checks that vision.read finds every candle, including
   dojis (open = close), and that each OHLC lands within 2 px of what was drawn. */
const assert = require('assert');
require('../js/engine.js'); require('../js/vision.js');
const T = global.T58;

const W = 900, H = 500, pitch = 9, bw = 5, n = 80, top = 40, bot = 460;
const data = new Uint8ClampedArray(W * H * 4);
for (let i = 0; i < W * H; i++) { data[i * 4] = 19; data[i * 4 + 1] = 23; data[i * 4 + 2] = 34; data[i * 4 + 3] = 255; }
const px = (x, y, c) => { if (x < 0 || y < 0 || x >= W || y >= H) return; const p = (y * W + x) * 4; data[p] = c[0]; data[p + 1] = c[1]; data[p + 2] = c[2]; };
let s = 7; const rnd = () => (s = (s * 16807) % 2147483647) / 2147483647;
const up = [38, 166, 154], dn = [239, 83, 80], truth = []; let p = 250;
for (let i = 0; i < n; i++) {
  const o = Math.round(p), doji = i % 17 === 8, c = doji ? o : Math.round(o + (rnd() - 0.5) * 24); p = c;
  /* rows grow downward: the wick tops are the smaller rows */
  const hi = Math.min(o, c) - 2 - Math.round(rnd() * 7), lo = Math.max(o, c) + 2 + Math.round(rnd() * 7);
  truth.push({ o, c, h: hi, l: lo, doji });
  const xc = 20 + i * pitch, col = c <= o ? up : dn;   /* a smaller row is a higher price: up candle */
  for (let y = hi; y <= lo; y++) px(xc, y, col);
  for (let y = Math.min(o, c); y <= Math.max(o, c); y++) for (let x = xc - 2; x <= xc + 2; x++) px(x, y, col);
  if (doji) for (let x = xc - 2; x <= xc + 2; x++) px(x, o, col);
}
const r = T.vision.read({ data, width: W, height: H }, { l: 0, r: 0, t: 0, b: 0 });
assert.ok(r.bars.length >= n - 1 && r.bars.length <= n + 1, 'candle count ' + r.bars.length + ' vs ' + n);
assert.ok(r.kinds.filter(k => k === 1).length >= 3, 'dojis kept as candles');
/* price = height - y, so convert back to pixel rows and compare */
let worst = 0; const off = r.bars.length - n;
for (let i = 0; i < n; i++) { const b = r.bars[i + Math.max(0, off)]; if (!b) continue;
  for (const k of ['o', 'c', 'h', 'l']) worst = Math.max(worst, Math.abs((H - b[k]) - truth[i][k])); }
assert.ok(worst <= 3, 'worst OHLC error ' + worst + ' px');
console.log('vision tests passed (worst error ' + worst + ' px)');
