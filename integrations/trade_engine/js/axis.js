/* Reads the price labels on a chart's right-hand axis, so entry / stop / target come out as real prices.
   Small on-device digit reader: no network, no libraries. A reading is only accepted when at least
   three labels agree on one straight price scale, so a misread digit cannot silently move a level. */
(function (T) {
  'use strict';
  const GW = 10, GH = 16;
  const FONTS = ['sans-serif', 'Roboto', 'Arial', 'Helvetica Neue', 'Trebuchet MS', 'Verdana', 'Inter', 'DejaVu Sans', 'monospace'];
  let templates = null;

  /* area-average an ink rectangle down to a GW x GH grid */
  function grid(ink, W, x0, y0, x1, y1) {
    const g = new Float32Array(GW * GH), w = x1 - x0, h = y1 - y0;
    for (let gy = 0; gy < GH; gy++) for (let gx = 0; gx < GW; gx++) {
      const ax = x0 + gx * w / GW, bx = x0 + (gx + 1) * w / GW, ay = y0 + gy * h / GH, by = y0 + (gy + 1) * h / GH;
      let s = 0, a = 0;
      for (let y = Math.floor(ay); y < Math.ceil(by); y++) for (let x = Math.floor(ax); x < Math.ceil(bx); x++) {
        const k = (Math.min(bx, x + 1) - Math.max(ax, x)) * (Math.min(by, y + 1) - Math.max(ay, y));
        if (k <= 0) continue; s += ink[y * W + x] * k; a += k;
      }
      g[gy * GW + gx] = a ? s / a : 0;
    }
    return g;
  }

  function buildTemplates() {
    if (templates) return templates;
    const S = 64, c = document.createElement('canvas'); c.width = c.height = S;
    const g = c.getContext('2d', { willReadFrequently: true }), seen = new Set(); templates = [];
    for (const size of [40, 20, 14, 11]) for (const weight of [400, 700]) for (const font of FONTS) for (let d = 0; d <= 9; d++) {
      g.fillStyle = '#000'; g.fillRect(0, 0, S, S); g.fillStyle = '#fff';
      g.font = `${weight} ${size}px "${font}", sans-serif`; g.textAlign = 'center'; g.textBaseline = 'alphabetic';
      g.fillText(String(d), S / 2, S * 0.75);
      const px = g.getImageData(0, 0, S, S).data, ink = new Float32Array(S * S);
      let x0 = S, y0 = S, x1 = 0, y1 = 0;
      for (let y = 0; y < S; y++) for (let x = 0; x < S; x++) { const v = px[(y * S + x) * 4] / 255; ink[y * S + x] = v;
        if (v > 0.3) { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x + 1); y1 = Math.max(y1, y + 1); } }
      if (x1 <= x0) continue;
      const t = { d, g: grid(ink, S, x0, y0, x1, y1), aspect: (x1 - x0) / (y1 - y0) };
      const key = d + ':' + Array.from(t.g, v => Math.round(v * 6)).join('');
      if (!seen.has(key)) { seen.add(key); templates.push(t); }
    }
    return templates;
  }

  function digit(g, aspect) {
    let best = 1e9, d = -1;
    for (const t of templates) {
      let s = Math.abs(t.aspect - aspect) * 4;
      for (let i = 0; i < g.length && s < best; i++) { const e = g[i] - t.g[i]; s += e * e; }
      if (s < best) { best = s; d = t.d; }
    }
    return { d, err: best / (GW * GH) };
  }

  /* connected blobs of ink */
  function blobs(mask, w, h) {
    const seen = new Uint8Array(w * h), out = [], stack = [];
    for (let i = 0; i < w * h; i++) {
      if (!mask[i] || seen[i]) continue;
      let x0 = w, y0 = h, x1 = 0, y1 = 0; stack.length = 0; stack.push(i); seen[i] = 1;
      while (stack.length) {
        const p = stack.pop(), x = p % w, y = (p / w) | 0;
        x0 = Math.min(x0, x); x1 = Math.max(x1, x + 1); y0 = Math.min(y0, y); y1 = Math.max(y1, y + 1);
        for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) {
          const nx = x + dx, ny = y + dy; if (nx < 0 || ny < 0 || nx >= w || ny >= h) continue;
          const q = ny * w + nx; if (mask[q] && !seen[q]) { seen[q] = 1; stack.push(q); }
        }
      }
      out.push({ x0, y0, x1, y1, w: x1 - x0, h: y1 - y0 });
    }
    return out;
  }

  /* "6,812.25" / "1.08450" / "6812" -> number */
  function parse(s) {
    if (!/^\d[\d.,]*\d$/.test(s)) return null;
    const seps = s.match(/[.,]/g) || [];
    let dec = -1;
    if (seps.length) {
      const at = Math.max(s.lastIndexOf('.'), s.lastIndexOf(',')), tail = s.length - at - 1, ch = s[at];
      const repeated = seps.filter(c => c === ch).length > 1;
      if (tail !== 3 || (!repeated && ch === '.')) dec = at;
    }
    const whole = (dec < 0 ? s : s.slice(0, dec)).replace(/[.,]/g, ''), frac = dec < 0 ? '' : s.slice(dec + 1);
    const v = Number(whole + (frac ? '.' + frac : ''));
    return Number.isFinite(v) ? { v, decimals: frac.length } : null;
  }

  /* labels: [{v: pixel height from bottom, p: price, h: text height}] -> best straight line, or null */
  function fit(labels) {
    let best = null;
    for (let i = 0; i < labels.length; i++) for (let j = i + 1; j < labels.length; j++) {
      const a = labels[i], b = labels[j]; if (Math.abs(a.v - b.v) < 8) continue;
      const m = (b.p - a.p) / (b.v - a.v); if (!(m > 0)) continue;
      const c = a.p - m * a.v, inl = labels.filter(l => Math.abs(l.p - (c + m * l.v)) <= m * Math.max(2.5, (l.h || 12) * 0.22));
      if (!best || inl.length > best.length) best = inl;
    }
    if (!best || best.length < 3 || best.length < labels.length * 0.5) return null;
    const n = best.length, mv = best.reduce((s, l) => s + l.v, 0) / n, mp = best.reduce((s, l) => s + l.p, 0) / n;
    let num = 0, den = 0; for (const l of best) { num += (l.v - mv) * (l.p - mp); den += (l.v - mv) ** 2; }
    if (!den) return null;
    const m = num / den;
    return { m, b: mp - m * mv, n, decimals: Math.max(...best.map(l => l.decimals || 0)) };
  }

  /* Gridlines sit exactly on their price; label text can sit a few pixels off. Snap when most labels have one. */
  function snap(img, labels) {
    const W = img.width, H = img.height, D = img.data;
    const lum = (x, y) => { const p = (y * W + x) * 4; return (D[p] * 77 + D[p + 1] * 150 + D[p + 2] * 29) >> 8; };
    const found = labels.map(l => {
      const cy = Math.round(H - l.v), reach = Math.max(2, Math.round(l.h * 0.4));
      let best = null;
      for (let y = Math.max(3, cy - reach); y <= Math.min(H - 4, cy + reach); y++) {
        let hit = 0, n = 0;
        for (let k = 0; k < 90; k++) { const x = Math.floor(W * (0.04 + 0.7 * k / 90)); n++;
          const v = lum(x, y); if (Math.abs(v - lum(x, y - 3)) > 3 && Math.abs(v - lum(x, y + 3)) > 3) hit++; }
        if (hit / n > 0.55 && (!best || hit > best.hit)) best = { y, hit };
      }
      if (!best) return null;
      let a = best.y, b = best.y; const x = Math.floor(W * 0.04), v = lum(x, best.y);
      while (a > 1 && best.y - a < 3 && Math.abs(lum(x, a - 1) - v) < 3) a--;
      while (b < H - 2 && b - best.y < 3 && Math.abs(lum(x, b + 1) - v) < 3) b++;
      return H - (a + b + 1) / 2;
    });
    if (found.filter(v => v != null).length < Math.max(3, labels.length * 0.7)) return labels;
    return labels.map((l, i) => found[i] == null ? null : { ...l, v: found[i] }).filter(Boolean);
  }

  /* label text -> [{v: pixel height from bottom, p: price, h: text height}] for one ink threshold */
  function readLabels(mask, ink, w, h, K, y0, H) {
    const all = blobs(mask, w, h).filter(b => b.h <= 90 && b.w <= 80);
    const tall = all.filter(b => b.h >= 9 && b.w <= b.h * 1.05).sort((a, b) => a.x0 - b.x0);
    const lines = [];
    for (const b of tall) {
      const cy = (b.y0 + b.y1) / 2;
      const l = lines.find(l => Math.abs(l.cy - cy) < l.h * 0.3 && b.x0 - l.x1 < l.h * 0.9 && b.x0 >= l.x1 - 2 && Math.abs(l.h - b.h) < l.h * 0.25);
      if (l) { l.parts.push(b); l.x1 = b.x1; } else lines.push({ cy, h: b.h, x0: b.x0, x1: b.x1, y0: b.y0, y1: b.y1, parts: [b] });
    }
    const labels = [];
    for (const l of lines) {
      if (l.parts.length < 2) continue;
      /* if ink of similar size touches either end, only part of the label was picked up: skip it */
      const cut = all.some(b => !l.parts.includes(b) && b.h > l.h * 0.55 && b.y0 < l.y1 && b.y1 > l.y0 &&
        ((b.x0 >= l.x1 - 1 && b.x0 - l.x1 < l.h * 0.7) || (b.x1 <= l.x0 + 1 && l.x0 - b.x1 < l.h * 0.5)));
      if (cut) continue;
      /* punctuation: small blobs sitting on the baseline, inside the run */
      const marks = all.filter(b => b.h < l.h * 0.45 && b.w < l.h * 0.6 && b.h >= 1 && b.x0 > l.x0 && b.x1 < l.x1 && b.y0 > l.y0 + l.h * 0.55 && b.y0 < l.y1 + 2);
      const bottoms = l.parts.map(b => b.y1).sort((a, b) => a - b); l.base = bottoms[bottoms.length >> 1];
      let s = '', err = 0, n = 0;
      for (const b of l.parts.concat(marks).sort((a, b) => a.x0 - b.x0)) {
        if (marks.includes(b)) { s += b.y1 > l.base + Math.max(1, l.h * 0.07) ? ',' : '.'; continue; }
        const r = digit(grid(ink, w, b.x0, b.y0, b.x1, b.y1), b.w / b.h); s += r.d; err = Math.max(err, r.err); n++;
      }
      const v = err < 0.085 && n >= 2 ? parse(s) : null;
      if (v) labels.push({ x: l.x0 / K, v: H - (y0 + (l.y0 + l.y1) / 2 / K), p: v.v, h: l.h / K, decimals: v.decimals, s });
    }
    return labels;
  }

  /* img: {data,width,height}. Looks at the strip to the right of the candles. */
  function read(img, crop) {
    if (typeof document === 'undefined') return null;
    buildTemplates();
    const W = img.width, H = img.height, D = img.data;
    const x0 = Math.floor(W * Math.min(1 - crop.r - 0.01, 0.8)), y0 = Math.floor(H * Math.max(0, crop.t - 0.02)), y1 = Math.ceil(H * Math.min(1, 1 - crop.b + 0.02));
    const sw = W - x0, sh = y1 - y0;
    if (sw < 20 || sh < 40) return null;
    /* small desktop text is unreadable at 1x: enlarge the strip before reading it */
    const K = Math.max(W, H) < 1700 ? 3 : Math.max(W, H) < 2100 ? 2 : 1, w = sw * K, h = sh * K;
    const src = new Uint8Array(sw * sh);
    for (let y = 0; y < sh; y++) for (let x = 0; x < sw; x++) { const p = ((y + y0) * W + x + x0) * 4;
      src[y * sw + x] = (D[p] * 77 + D[p + 1] * 150 + D[p + 2] * 29) >> 8; }
    const lum = new Uint8Array(w * h), hist = new Uint32Array(256);
    for (let y = 0; y < h; y++) {
      const fy = Math.max(0, Math.min(sh - 1, (y + 0.5) / K - 0.5)), ya = fy | 0, yb = Math.min(sh - 1, ya + 1), ty = fy - ya;
      for (let x = 0; x < w; x++) {
        const fx = Math.max(0, Math.min(sw - 1, (x + 0.5) / K - 0.5)), xa = fx | 0, xb = Math.min(sw - 1, xa + 1), tx = fx - xa;
        const v = Math.round((src[ya * sw + xa] * (1 - tx) + src[ya * sw + xb] * tx) * (1 - ty) + (src[yb * sw + xa] * (1 - tx) + src[yb * sw + xb] * tx) * ty);
        lum[y * w + x] = v; hist[v]++;
      }
    }
    let bg = 0; for (let v = 1; v < 256; v++) if (hist[v] > hist[bg]) bg = v;
    const dark = bg < 128, ink = new Float32Array(w * h), mask = new Uint8Array(w * h);
    /* axis text is often grey: scale ink to the strength of the typical text pixel */
    const strong = []; for (let i = 0; i < w * h; i += 3) { const d = dark ? lum[i] - bg : bg - lum[i]; if (d > 40) strong.push(d); }
    if (strong.length < 20) return null;
    strong.sort((a, b) => a - b); const full = strong[Math.floor(strong.length * 0.85)];
    for (let i = 0; i < w * h; i++) { const d = dark ? lum[i] - bg : bg - lum[i]; ink[i] = Math.max(0, Math.min(1, d / full)); }
    /* Digits that touch at one ink threshold usually separate at a stricter one, so try a few and keep the best fit. */
    let best = null;
    for (const thr of [0.42, 0.56, 0.7]) {
      for (let i = 0; i < w * h; i++) mask[i] = ink[i] > thr ? 1 : 0;
      const labels = readLabels(mask, ink, w, h, K, y0, H), rough = fit(labels);
      if (rough && (!best || rough.n > best.rough.n)) best = { labels, rough };
      if (best && best.rough.n >= 5) break;
    }
    if (!best) return null;
    const { labels, rough } = best;
    for (const l of labels) l.x += x0;   /* strip -> image coordinates */
    const f = fit(snap(img, labels));
    return f ? { ...f, labels } : { ...rough, labels };
  }
  T.axis = { read, fit, parse };
})(typeof window !== 'undefined' ? (window.T58 = window.T58 || {}) : (global.T58 = global.T58 || {}));
