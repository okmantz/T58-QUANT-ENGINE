/* Candle memory: keeps every candle T58 has read for one instrument and timeframe, in real prices,
   so zooming or scrolling the chart never changes the analysis. Each new screenshot is lined up
   with what is already known by matching candle shapes, closed candles are frozen, and the
   strategy always runs on the same full history.

   Without this, the engine saw only the candles on screen: zooming in dropped older swings,
   restarted the EMAs and moved the target, so the same chart could read SHORT and then LONG. */
(function (T) {
  'use strict';
  const MAX = 900;                       // candles kept per instrument and timeframe
  const r6 = (v) => +(+v).toPrecision(10);
  const median = (a) => { if (!a.length) return 0; const s = [...a].sort((x, y) => x - y), k = s.length >> 1; return s.length % 2 ? s[k] : (s[k - 1] + s[k]) / 2; };

  /* pixel candles (value = height from the bottom) -> price candles */
  function toPrices(bars, scale) {
    return bars.map(b => ({ t: b.t, o: r6(scale.b + scale.m * b.o), h: r6(scale.b + scale.m * b.h), l: r6(scale.b + scale.m * b.l), c: r6(scale.b + scale.m * b.c), v: b.v || 0 }));
  }

  /* Best place for the new candles inside the known ones.
     Returns {s, off, err, ov} where new[j] sits at known[s + j] and new = known + off, or null. */
  function align(known, fresh, prior) {
    const nK = known.length, nF = fresh.length;
    const range = median(fresh.map(b => b.h - b.l).concat(known.slice(-200).map(b => b.h - b.l))) || 1;
    const minOv = Math.max(10, Math.min(20, Math.floor(nF * 0.35)));
    let best = null;
    /* the newest known candle and the newest read candle may still be forming, so neither is scored */
    for (let s = -(nF - minOv); s <= nK - minOv; s++) {
      const j0 = Math.max(0, -s), j1 = Math.min(nF - 1, nK - 1 - s);   // exclusive of the forming ends
      const pairs = [];
      for (let j = j0; j < j1; j++) if (s + j < nK - 1) pairs.push(j);
      if (pairs.length < minOv) continue;
      /* the price scale read from the axis can be a little off between screenshots: allow a small shift */
      const off = median(pairs.map(j => fresh[j].c - known[s + j].c));
      if (Math.abs(off) > 0.6 * range) continue;
      let good = 0, sum = 0;
      for (const j of pairs) {
        const k = known[s + j], f = fresh[j];
        const e = (Math.abs(f.o - off - k.o) + Math.abs(f.h - off - k.h) + Math.abs(f.l - off - k.l) + Math.abs(f.c - off - k.c)) / 4 / range;
        if (e <= 0.22) good++;
        sum += Math.min(e, 1);
      }
      const frac = good / pairs.length, err = sum / pairs.length;
      if (frac < 0.8 || err > 0.15) continue;
      /* timestamps are only a hint: prefer the expected position when two fits are equally good */
      const score = err + (prior == null ? 0 : Math.min(0.05, Math.abs(s - prior) * 0.0005));
      if (!best || score < best.score) best = { s, off, err, ov: pairs.length, score };
    }
    return best;
  }

  /* d: saved settings. key: 'MES|1'. fresh: price candles from this screenshot (oldest first).
     Returns {bars, offset, mode, note}: offset is where fresh[0] sits in bars.
     mode: 'new' (nothing known yet), 'live' (lined up, newest candle on screen), 'back' (you scrolled back),
     'reset' (screen did not match what was known, started again). */
  function merge(d, key, fresh, o) {
    const tf = +o.tf || 1, ms = tf * 60e3, now = o.now || Date.now();
    const store = d.hist || (d.hist = {});
    const old = store[key];
    const stamp = (bars, end) => { const last = Math.floor(end / ms) * ms; return bars.map((b, i) => ({ ...b, t: last - (bars.length - 1 - i) * ms })); };
    const keep = (bars, mode, offset, note) => {
      const cut = Math.max(0, bars.length - MAX);
      store[key] = { bars: bars.slice(cut).map(b => ({ t: b.t, o: b.o, h: b.h, l: b.l, c: b.c })), at: now };
      return { bars, offset, mode, note };
    };
    const fresh0 = () => keep(stamp(fresh, now), old ? 'reset' : 'new', 0, old ? 'This chart did not match the candles read before, so T58 started a new read.' : '');
    /* very old memory (or another session) is not trusted */
    if (!old || !old.bars || old.bars.length < 10 || now - old.at > Math.max(8 * 3600e3, 240 * ms) || o.fresh) return fresh0();
    const K = old.bars, lastK = K[K.length - 1];
    /* if the newest candle is on screen, it should sit this many candles after the last known one */
    const elapsed = Math.max(0, Math.round((Math.floor(now / ms) * ms - lastK.t) / ms));
    const prior = K.length - 1 + elapsed - (fresh.length - 1);
    let fit = align(K, fresh, prior);
    /* a candle the reader missed or merged shifts everything before it: line up the newest half instead */
    if (!fit && fresh.length >= 30) {
      const cut = Math.floor(fresh.length / 2), tail = align(K, fresh.slice(cut), prior + cut);
      if (tail) fit = { ...tail, s: tail.s - cut, partial: true };
    }
    if (!fit) return fresh0();
    const { s, off } = fit;
    /* known candles move onto today's price scale; closed ones are otherwise frozen */
    const base = K.map(b => ({ ...b, o: r6(b.o + off), h: r6(b.h + off), l: r6(b.l + off), c: r6(b.c + off) }));
    const pre = s < 0 ? fresh.slice(0, -s) : [];
    const out = pre.concat(base);
    const shift = pre.length, at = s + shift;                // fresh[0] index in out
    const newestShown = at + fresh.length - 1;
    const lastKnown = shift + base.length - 1;
    let mode = 'live';
    for (let j = 0; j < fresh.length; j++) {
      const g = at + j;
      if (g < lastKnown) continue;                            // closed and already known: keep it exactly
      if (g === lastKnown) out[g] = { ...fresh[j] };          // was forming at the last read
      else out.push({ ...fresh[j] });
    }
    if (newestShown < lastKnown) mode = 'back';
    let bars;
    if (mode === 'live') bars = stamp(out, now);
    else { /* scrolled back: the newest known candle keeps its time */
      const end = lastK.t; bars = out.map((b, i) => ({ ...b, t: end - (out.length - 1 - i) * ms })); }
    const res = keep(bars, mode, at, mode === 'back' ? 'You scrolled back. Signals use the newest candles T58 has seen.' : '');
    res.fit = fit;
    return res;
  }

  /* Screen x for any candle in the merged history (candles off screen get off-screen x values). */
  function screenX(xs, pitch, offset) {
    const n = xs.length, step = pitch || (n > 1 ? (xs[n - 1] - xs[0]) / (n - 1) : 8);
    return (g) => { const j = g - offset;
      if (j >= 0 && j < n) return xs[j];
      return j < 0 ? xs[0] + j * step : xs[n - 1] + (j - n + 1) * step; };
  }
  const keyOf = (inst, tf) => inst + '|' + tf;
  function forget(d, key) { if (d.hist) { if (key) delete d.hist[key]; else d.hist = {}; } }
  T.history = { toPrices, align, merge, screenX, keyOf, forget, MAX };
})(typeof window !== 'undefined' ? (window.T58 = window.T58 || {}) : (global.T58 = global.T58 || {}));
