/* Reads candles out of a chart screenshot. Returns OHLC in "pixel price" units (height - y). */
(function (T) {
  'use strict';
  function classify(r, g, b, custom) {
    if (custom) {
      const d = (c) => Math.abs(r - c[0]) + Math.abs(g - c[1]) + Math.abs(b - c[2]);
      const u = d(custom.up), w = d(custom.down);
      return Math.min(u, w) > 70 ? 0 : u <= w ? 1 : 2;
    }
    const mx = Math.max(r, g, b), mn = Math.min(r, g, b), c = mx - mn;
    if (c < 60 || c / mx < 0.4) return 0;
    let h = mx === r ? ((g - b) / c) % 6 : mx === g ? (b - r) / c + 2 : (r - g) / c + 4;
    h = (h * 60 + 360) % 360;
    if (h >= 75 && h <= 250) return 1;          /* green, teal, blue */
    if (h <= 25 || h >= 310) return 2;          /* red, pink */
    return 0;
  }
  const median = (a) => { const s = [...a].sort((x, y) => x - y); return s.length ? s[s.length >> 1] : 0; };

  /* The candle colours are the ones that fill solid blocks; indicator lines are too thin to. */
  function autoColors(D, W, x0, y0, x1, y1) {
    const found = [null, new Map(), new Map()];
    for (let y = y0; y < y1 - 2; y += 2) for (let x = x0; x < x1 - 2; x++) {
      const p = (y * W + x) * 4, r = D[p], g = D[p + 1], b = D[p + 2], cls = classify(r, g, b);
      if (!cls) continue;
      let solid = true;
      for (const [dx, dy] of [[2, 0], [0, 2], [2, 2], [1, 1], [1, 2]]) { const q = ((y + dy) * W + x + dx) * 4;
        if (Math.abs(D[q] - r) + Math.abs(D[q + 1] - g) + Math.abs(D[q + 2] - b) > 30) { solid = false; break; } }
      if (!solid) continue;
      const k = (r >> 4) << 8 | (g >> 4) << 4 | (b >> 4), e = found[cls].get(k) || [0, 0, 0, 0];
      e[0]++; e[1] += r; e[2] += g; e[3] += b; found[cls].set(k, e);
    }
    const best = (m) => { let t = null; for (const e of m.values()) if (!t || e[0] > t[0]) t = e; return t && t[0] > 40 ? [t[1] / t[0], t[2] / t[0], t[3] / t[0]] : null; };
    const up = best(found[1]), down = best(found[2]);
    return up && down ? { up, down } : null;
  }

  /* img: {data,width,height}; crop: fractions {l,t,r,b} trimmed from each side */
  function read(img, crop, custom) {
    const W = img.width, H = img.height, D = img.data;
    const x0 = Math.round(W * crop.l), x1 = Math.round(W * (1 - crop.r)), y0 = Math.round(H * crop.t), y1 = Math.round(H * (1 - crop.b));
    const w = x1 - x0, h = y1 - y0;
    const m = new Uint8Array(w * h);
    custom = custom || autoColors(D, W, x0, y0, x1, y1);
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const p = ((y + y0) * W + x + x0) * 4; m[y * w + x] = classify(D[p], D[p + 1], D[p + 2], custom);
    }
    /* remove thin full-width price lines (solid or dotted) */
    const rowFrac = new Float32Array(h);
    for (let y = 0; y < h; y++) { let first = -1, lastx = -1, cnt = 0;
      for (let x = 0; x < w; x++) if (m[y * w + x]) { if (first < 0) first = x; lastx = x; cnt++; }
      rowFrac[y] = cnt > w * 0.3 && lastx - first > w * 0.8 ? cnt / w : 0; }
    for (let y = 0; y < h; y++) if (rowFrac[y]) {
      let e = y; while (e < h && rowFrac[e]) e++;
      if (e - y <= 4) for (let k = y; k < e; k++) for (let x = 0; x < w; x++) {
        const up = y > 0 && m[(y - 1) * w + x], dn = e < h && m[e * w + x];
        if (!(up && dn)) m[k * w + x] = 0; }
      y = e;
    }
    /* background colour, so indicator lines drawn over a candle don't cut it in two */
    const tally = new Map();
    for (let y = y0; y < y1; y += 7) for (let x = x0; x < x1; x += 7) { const p = (y * W + x) * 4;
      const k = (D[p] >> 3) << 10 | (D[p + 1] >> 3) << 5 | (D[p + 2] >> 3); tally.set(k, (tally.get(k) || 0) + 1); }
    let bk = 0, bc = 0; for (const [k, c] of tally) if (c > bc) { bc = c; bk = k; }
    const bg = [(bk >> 10) * 8 + 4, (bk >> 5 & 31) * 8 + 4, (bk & 31) * 8 + 4];
    const covered = (x, y) => { const p = ((y + y0) * W + x + x0) * 4;
      return Math.abs(D[p] - bg[0]) + Math.abs(D[p + 1] - bg[1]) + Math.abs(D[p + 2] - bg[2]) > 75; };
    const maxCover = Math.max(4, Math.round(W / 110));
    /* vertical runs per column, tolerating 1px breaks */
    const cols = [];
    for (let x = 0; x < w; x++) {
      const runs = []; let s = -1, gap = 0, up = 0, dn = 0, over = true;
      for (let y = 0; y <= h; y++) {
        const v = y < h ? m[y * w + x] : 0;
        if (v) { if (s < 0) { s = y; up = dn = 0; } gap = 0; over = true; v === 1 ? up++ : dn++; }
        else if (s >= 0) {
          gap++; over = over && y < h && covered(x, y);
          if (y >= h || (gap > 1 && !(over && gap <= maxCover))) { runs.push({ a: s, z: y - gap, cls: up >= dn ? 1 : 2 }); s = -1; gap = 0; over = true; }
        }
      }
      cols.push(runs);
    }
    /* volume pane: many runs sharing one baseline in the lower half */
    const base = new Map(); let filled = 0;
    cols.forEach(r => { if (r.length) filled++; r.forEach(q => { if (q.z > h * 0.55) base.set(q.z, (base.get(q.z) || 0) + 1); }); });
    let bl = -1, bn = 0;
    for (const [z] of base) { const c = (base.get(z - 1) || 0) + base.get(z) + (base.get(z + 1) || 0); if (c > bn) { bn = c; bl = z; } }
    const hasVol = bn > filled * 0.4;
    const pick = cols.map(r => {
      const q = r.filter(q => !(hasVol && Math.abs(q.z - bl) <= 2));
      let best = null; for (const k of q) if (k.z - k.a >= 1 && (!best || k.z - k.a > best.z - best.a)) best = k;
      return best;
    });
    /* group adjacent same-colour columns into candidate candles */
    let groups = [], g = null;
    for (let x = 0; x < w; x++) {
      const q = pick[x];
      if (q && g && g.cls === q.cls && q.a <= g.z + 2 && q.z >= g.a - 2) { g.cols.push(q); g.a = q.a; g.z = q.z; g.x1 = x; }
      else { if (g) groups.push(g); g = q ? { cls: q.cls, x0: x, x1: x, a: q.a, z: q.z, cols: [q] } : null; }
    }
    if (g) groups.push(g);
    if (groups.length < 5) return { bars: [], xs: [], quality: 0 };
    const widths = groups.map(g => g.cols.length).filter(n => n > 1);
    const bw = Math.max(1, median(widths));
    /* split touching candles, drop slivers */
    const out = [];
    for (const g of groups) {
      const n = g.cols.length;
      if (bw > 3 && n < bw * 0.45) continue;
      const parts = n > bw * 1.6 ? Math.round(n / (bw + 1)) || 1 : 1;
      for (let p = 0; p < parts; p++) {
        const c = g.cols.slice(Math.floor(p * n / parts), Math.floor((p + 1) * n / parts));
        if (!c.length) continue;
        const top = Math.min(...c.map(q => q.a)), bot = Math.max(...c.map(q => q.z));
        const heights = c.map(q => q.z - q.a);
        /* a sloping indicator line has many short runs spanning a tall area */
        if (parts > 3 && median(heights) < (bot - top) * 0.25) continue;
        /* body = the extent shared by most columns (wick columns are the outliers) */
        const wide = c.length >= 3;
        const at = (arr, f) => arr[Math.min(arr.length - 1, Math.floor(arr.length * f))];
        const as = c.map(q => q.a).sort((a, b) => a - b), zs = c.map(q => q.z).sort((a, b) => a - b);
        let bt = wide ? at(as, 0.6) : top, bb = wide ? at(zs, 0.35) : bot;
        if (bb < bt) bb = bt;
        const hi = H - (top + y0), lo = H - (bot + y0 + 1);
        const bHi = H - (bt + y0), bLo = H - (bb + y0 + 1), up = g.cls === 1;
        out.push({ x: x0 + g.x0 + (p + 0.5) * n / parts, o: up ? bLo : bHi, c: up ? bHi : bLo, h: hi, l: lo, v: 0 });
      }
    }
    if (out.length < 5) return { bars: [], xs: [], quality: 0 };
    const gaps = out.slice(1).map((b, i) => b.x - out[i].x), pitch = median(gaps) || bw + 1;
    const regular = gaps.filter(d => Math.abs(d - pitch) <= Math.max(2, pitch * 0.3)).length / gaps.length;

    /* A doji (open = close) is only a thin wick plus a 1px tick, so the sliver filter above drops it, and every
       candle before it would then shift by one place. Charts space candles evenly, so any missing slot is found
       by position: read the wick and tick if they are there, otherwise hold the previous close as a flat candle. */
    const half = Math.max(1, Math.floor(bw / 2) - 1);
    const doji = (xc) => {
      const cx = Math.round(xc - x0), reach = Math.max(1, Math.round(pitch * 0.2)), lo = Math.max(0, cx - reach), hi = Math.min(w - 1, cx + reach);
      let wick = null;
      for (let x = lo; x <= hi; x++) for (const q of cols[x]) if (q.z - q.a >= 2 && (!wick || q.z - q.a > wick.z - wick.a)) wick = { x, a: q.a, z: q.z, cls: q.cls };
      if (!wick || (hasVol && Math.abs(wick.z - bl) <= 2)) return null;
      const l = wick.x - half, r = wick.x + half; let tick = -1;
      if (bw > 3 && l >= 0 && r < w) for (let y = wick.a; y <= wick.z; y++) if (m[y * w + l] && m[y * w + r]) { tick = y; break; }
      const hi_ = H - (wick.a + y0), lo_ = H - (wick.z + y0 + 1), mid = tick >= 0 ? H - (tick + y0 + 0.5) : null;
      return { x: x0 + wick.x + 0.5, o: mid, c: mid, h: hi_, l: lo_, v: 0, tick: tick >= 0, doji: true };
    };
    const seq = [];
    for (let i = 0; i < out.length; i++) {
      if (i) {
        const dx = out[i].x - out[i - 1].x, k = Math.round(dx / pitch);
        if (k >= 2 && k <= 4 && Math.abs(dx - k * pitch) < pitch * 0.35) for (let j = 1; j < k; j++) {
          const xc = out[i - 1].x + j * dx / k, p = seq[seq.length - 1], d = doji(xc);
          if (d) { if (d.o == null) d.o = d.c = Math.min(d.h, Math.max(d.l, p.c)); seq.push(d); }
          else seq.push({ x: xc, o: p.c, c: p.c, h: p.c, l: p.c, v: 0, ghost: true });
        }
      }
      seq.push(out[i]);
    }
    /* the newest candle is the one that matters most: look for a doji just past each end */
    const first = seq[0].x, last = seq[seq.length - 1].x;
    for (let xc = last + pitch; xc + bw / 2 < x1; xc += pitch) { const d = doji(xc); if (!d) break; if (d.o == null) d.o = d.c = d.l + (d.h - d.l) / 2; seq.push(d); }
    for (let xc = first - pitch; xc - bw / 2 > x0; xc -= pitch) { const d = doji(xc); if (!d) break; if (d.o == null) d.o = d.c = d.l + (d.h - d.l) / 2; seq.unshift(d); }
    return { bars: seq.map(({ x, tick, ghost, doji, ...r }) => ({ ...r })), xs: seq.map(b => b.x), pitch, quality: regular, filled: seq.filter(b => b.ghost).length, kinds: seq.map(b => b.ghost ? 2 : b.doji ? 1 : 0) };
  }
  T.vision = { read, classify };
})(typeof window !== 'undefined' ? (window.T58 = window.T58 || {}) : (global.T58 = global.T58 || {}));
