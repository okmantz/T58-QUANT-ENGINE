/* Walk-forward replay of the engine on your own candle file. No look-ahead: each step sees only closed candles.
   node tools/replay.js MES candles.json [candles2.json ...]     candles.json = [{t(ms),o,h,l,c,v}, ...] 5-minute bars
   A limit entry fills only when price trades there, the stop counts first when one candle touches both,
   every trade is charged costs, and it is closed at the end of the trading day.
   Simplified: no news calendar, M15 bias rebuilt from the 5-minute bars, DTR needs your macro call so it is skipped. */
'use strict';
const fs = require('fs'), path = require('path');
for (const f of ['engine', 'strategy']) require(path.join(__dirname, '..', 'js', f + '.js'));
const T = global.T58;
/* round trip in points: commission plus one tick of slippage on each side */
const COST = { MES: 0.25 * 2 + 1.24 / 5, MNQ: 0.25 * 2 + 1.24 / 2, MGC: 0.1 * 2 + 1.64 / 10 };
const POINT = { MES: 5, MNQ: 2, MGC: 10 };
const WINDOW = 600;

function replay(inst, bars, strategies) {
  const out = {}, open = {}, seen = new Set();
  for (const S of strategies) out[S.id] = [];
  for (let i = WINDOW; i < bars.length; i++) {
    const x = bars[i], day = T.tradeDay(x.t);
    /* manage what is already working with the new candle */
    for (const id in open) {
      const w = open[id], up = w.dir === 1;
      let exit = null;
      if (day !== w.day) exit = w.filled ? bars[i - 1].c : 'drop';
      else if (!w.filled) {
        if (up ? x.l <= w.entry : x.h >= w.entry) { w.filled = true; if (up ? x.l <= w.stop : x.h >= w.stop) exit = w.stop; }
        else if (up ? x.h >= w.target : x.l <= w.target) exit = 'drop';
      } else if (up ? x.l <= w.stop : x.h >= w.stop) exit = w.stop;
      else if (up ? x.h >= w.target : x.l <= w.target) exit = w.target;
      if (exit === null) continue;
      if (exit !== 'drop') out[id].push({ day, r: ((exit - w.entry) * w.dir - COST[inst]) / w.risk, grade: w.grade });
      delete open[id];
    }
    const b = bars.slice(i - WINDOW + 1, i + 1), now = x.t + 300e3;
    const h = T.aggregate(bars.slice(Math.max(0, i - 1500), i + 1), 15);
    if (bars[i].t % 900e3 !== 600e3) h.pop();                       /* only closed M15 candles */
    const bias = T.structure(h).bias;
    let A = null;
    for (const S of strategies) {
      if (open[S.id] && open[S.id].filled) continue;
      if (!T.inWindow(S, now)) continue;
      A = A || T.analyze(b, { ob: {} });
      const E = T.evaluate(A, S, { tf: '5', now, news: 'clear', timed: true, orb: {}, inst, bias: S.rules.bias ? { dir: bias, source: 'M15' } : null,
        cost: COST[inst], cost: COST[inst], toPrice: (v) => v, pointValue: POINT[inst], budget: 250 });
      const p = E.plan;
      if (E.verdict === 'WAIT' || !p) continue;
      const key = [S.id, day, p.dir, Math.round(p.stop / (x.c * 0.0004))].join('|');
      if (seen.has(key)) continue;
      seen.add(key);
      const atMarket = p.market || S.type === 'orb';
      const entry = S.type === 'orb' ? x.c : p.entry, risk = (entry - p.stop) * p.dir;
      if (risk <= 0) continue;
      open[S.id] = { dir: p.dir, entry, stop: p.stop, target: p.target, risk, filled: atMarket, day, grade: E.grade };
    }
  }
  return out;
}
function stats(t) {
  const n = t.length, sum = t.reduce((s, x) => s + x.r, 0), win = t.filter(x => x.r > 0).length;
  let peak = 0, eq = 0, dd = 0; for (const x of t) { eq += x.r; peak = Math.max(peak, eq); dd = Math.max(dd, peak - eq); }
  const mean = n ? sum / n : 0, sd = n > 1 ? Math.sqrt(t.reduce((s, x) => s + (x.r - mean) ** 2, 0) / (n - 1)) : 0;
  return { trades: n, winPct: n ? Math.round(100 * win / n) : 0, totalR: +sum.toFixed(1), avgR: +mean.toFixed(2), maxDD: +dd.toFixed(1), t: n > 1 && sd ? +(mean / (sd / Math.sqrt(n))).toFixed(1) : 0 };
}
module.exports = { replay, stats };
if (require.main === module) {
  const [inst, ...files] = process.argv.slice(2);
  if (!COST[inst] || !files.length) { console.log('usage: node tools/replay.js MES|MNQ|MGC candles.json [...]'); process.exit(1); }
  for (const f of files) {
    const res = replay(inst, JSON.parse(fs.readFileSync(f, 'utf8')), T.PRESETS.filter(s => s.type !== 'dtr'));
    console.log(`\n${inst} ${path.basename(f)}`);
    console.table(Object.fromEntries(Object.entries(res).map(([k, v]) => [k, stats(v)])));
  }
}
