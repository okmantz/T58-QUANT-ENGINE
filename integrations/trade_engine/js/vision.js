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

  /* The candle colours are the ones that fill MANY separate solid blocks. Counting pixels alone picked the
     wrong colour on real phone charts: one big blue price tag outweighed all the teal candles, so every
     up candle was dropped. Candidates come from solid pixels; the winner is the colour with most candle-like blocks. */
  function blocks(D, W, x0, y0, x1, y1, c) {
    let n = 0, width = 0; const widest = Math.max(12, Math.round((x1 - x0) / 12));
    for (let x = x0; x <= x1; x++) {
      let run = 0, hit = false;
      if (x < x1) for (let y = y0; y < y1; y++) { const p = (y * W + x) * 4;
        if (Math.abs(D[p] - c[0]) + Math.abs(D[p + 1] - c[1]) + Math.abs(D[p + 2] - c[2]) <= 45) { if (++run >= 3) { hit = true; break; } } else run = 0; }
      if (hit) width++; else { if (width >= 2 && width <= widest) n++; width = 0; }
    }
    return n;
  }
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
    const best = (m) => {
      const top = [...m.values()].filter(e => e[0] > 25).sort((a, b) => b[0] - a[0]).slice(0, 6).map(e => ({ c: [e[1] / e[0], e[2] / e[0], e[3] / e[0]], px: e[0] }));
      for (const t of top) t.n = blocks(D, W, x0, y0, x1, y1, t.c);
      top.sort((a, b) => (b.n - a.n) || (b.px - a.px));
      return top.length ? top[0].c : null;
    };
    const up = best(found[1]), down = best(found[2]);
    return up && down ? { up, down } : null;
  }

  /* The plot area, worked out from the price axis: candles sit left of the labels, between the top and bottom
     label, and no further left than the gridlines run. Keeps headers, price tags and toolbars out. */
  function plotBox(img, labels) {
    const L = (labels || []).filter(l => l.x != null);
    if (L.length < 3) return null;
    const W = img.width, H = img.height, D = img.data;
    const xs = L.map(l => l.x).sort((a, b) => a - b), right = xs[xs.length >> 1] - Math.max(4, median(L.map(l => l.h || 12)) * 1.1);   /* price tags are padded to the left of their text */
    const ys = L.map(l => H - l.v).sort((a, b) => a - b), gap = median(ys.slice(1).map((y, i) => y - ys[i])) || 40;
    const lum = (x, y) => { const p = (y * W + x) * 4; return (D[p] * 77 + D[p + 1] * 150 + D[p + 2] * 29) >> 8; };
    const lefts = [];
    for (const ly of ys) {
      let row = null;
      for (let y = Math.max(3, Math.round(ly) - 8); y <= Math.min(H - 4, Math.round(ly) + 8) && row == null; y++) {
        let hit = 0; for (let k = 0; k < 60; k++) { const x = Math.floor(right * (0.3 + 0.65 * k / 60)), v = lum(x, y);
          if (Math.abs(v - lum(x, y - 3)) > 3 && Math.abs(v - lum(x, y + 3)) > 3) hit++; }
        if (hit > 36) row = y;
      }
      if (row == null) continue;
      let x = Math.floor(right * 0.6), miss = 0, last = x;
      for (; x > 0 && miss <= 14; x--) { const v = lum(x, row);
        if (Math.abs(v - lum(x, row - 3)) > 3 || Math.abs(v - lum(x, row + 3)) > 3) { last = x; miss = 0; } else miss++; }
      lefts.push(last);
    }
    return { x0: lefts.length >= 3 ? Math.max(0, median(lefts) - 2) : 0, x1: right,
      y0: Math.max(0, ys[0] - gap * 1.1), y1: Math.min(H, ys[ys.length - 1] + gap * 0.6) };
  }

  /* img: {data,width,height}; crop: fractions {l,t,r,b} trimmed from each side */
  function read(img, crop, custom, box) {
    const W = img.width, H = img.height, D = img.data;
    let x0 = Math.round(W * crop.l), x1 = Math.round(W * (1 - crop.r)), y0 = Math.round(H * crop.t), y1 = Math.round(H * (1 - crop.b));
    /* never wider than what the user boxed; a box that would leave almost nothing is ignored */
    if (box) { const a = Math.max(x0, Math.round(box.x0)), b = Math.min(x1, Math.round(box.x1)), c = Math.max(y0, Math.round(box.y0)), d = Math.min(y1, Math.round(box.y1));
      if (b - a > W * 0.25 && d - c > H * 0.15) { x0 = a; x1 = b; y0 = c; y1 = d; } }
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
    /* Position tags, order labels and price badges are solid boxes in the candle colours. Their top and bottom
       rows are far wider than any candle, so those boxes are wiped. */
    const tooWide = Math.max(30, Math.round(W / 16)), boxes = [];
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      if (!m[y * w + x]) continue;
      let e = x; while (e < w && m[y * w + e]) e++;
      if (e - x >= tooWide) {
        const hit = boxes.find(b => y - b.y1 <= H / 45 && x < b.x1 && e > b.x0);
        if (hit) { hit.x0 = Math.min(hit.x0, x); hit.x1 = Math.max(hit.x1, e); hit.y1 = y; hit.rows++; }
        else boxes.push({ x0: x, x1: e, y0: y, y1: y, rows: 1 });
      }
      x = e;
    }
    for (const b of boxes) if (b.rows >= 6 && b.y1 - b.y0 <= H / 12)
      for (let y = Math.max(0, b.y0 - 1); y <= Math.min(h - 1, b.y1 + 1); y++) for (let x = Math.max(0, b.x0 - 2); x < Math.min(w, b.x1 + 2); x++) m[y * w + x] = 0;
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
    /* Price moves continuously: something far above or below its neighbours is header text or a marker. Take
       the run in that column that sits with its neighbours instead, or nothing. */
    const reachY = Math.max(40, Math.round(w / 8)), limit = h * 0.15;
    const mids = pick.map(q => q ? (q.a + q.z) / 2 : null);
    const away = (q, ref) => Math.max(0, q.a - ref, ref - q.z);
    for (let x = 0; x < w; x++) {
      if (!pick[x]) continue;
      const near = []; for (let k = Math.max(0, x - reachY); k <= Math.min(w - 1, x + reachY); k++) if (mids[k] != null) near.push(mids[k]);
      const ref = median(near);
      if (away(pick[x], ref) <= limit) continue;
      let best = null; for (const q of cols[x]) if (q.z - q.a >= 1 && away(q, ref) <= limit && (!best || away(q, ref) < away(best, ref))) best = q;
      pick[x] = best;
    }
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
    /* drop a stray icon or label: a tiny cluster standing well apart at either end */
    const typical = median(out.slice(1).map((b, i) => b.x - out[i].x)) || bw + 1, apart = Math.max(typical * 3, 24);
    for (let i = 1; i <= Math.min(3, out.length - 5); i++) if (out[i].x - out[i - 1].x > apart) out.splice(0, i), i = 0;
    for (let k = 1; k <= 3 && out.length > 8; k++) { const i = out.length - k; if (out[i].x - out[i - 1].x > apart * 2) out.splice(i), k = 0; }
    const gaps = out.slice(1).map((b, i) => b.x - out[i].x), pitch = median(gaps) || bw + 1;
    const regular = gaps.filter(d => Math.abs(d - pitch) <= Math.max(2, pitch * 0.3)).length / gaps.length;

    /* A doji (open = close) is only a thin wick plus a 1px tick, so the sliver filter above drops it, and every
       candle before it would then shift by one place. Charts space candles evenly, so any missing slot is found
       by position: read the wick and tick if they are there, otherwise hold the previous close as a flat candle. */
    const half = Math.max(1, Math.floor(bw / 2) - 1);
    const doji = (xc) => {
      const cx = Math.round(xc - x0), reach = Math.max(1, Math.round(pitch * 0.2)), lo = Math.max(0, cx - reach), hi = Math.min(w - 1, cx + reach);
      let wick = null;
      const near = []; for (let k = Math.max(0, cx - reachY); k <= Math.min(w - 1, cx + reachY); k++) if (pick[k]) near.push((pick[k].a + pick[k].z) / 2);
      const ref = near.length ? median(near) : null;
      for (let x = lo; x <= hi; x++) for (const q of cols[x]) if (q.z - q.a >= 2 && (ref == null || away(q, ref) <= limit) && (!wick || q.z - q.a > wick.z - wick.a)) wick = { x, a: q.a, z: q.z, cls: q.cls };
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
  T.vision = { read, classify, plotBox };
})(typeof window !== 'undefined' ? (window.T58 = window.T58 || {}) : (global.T58 = global.T58 || {}));
