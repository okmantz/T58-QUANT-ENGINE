/* Turns an analysis into a display list (used by the web canvas and the Android overlay).
   map: {x(i), y(v), right, left, unit, price (pricer or null)}. x takes any candle index (off-screen ones too);
   y takes the same units as the candles (prices when the candle memory is used). view: 'clean' | 'full'.

   Shapes: line, rect, path, text, tag (price pill on the right edge), arrow, panel (rounded card).
   Older builds of the Android app ignore shapes they do not know, so a new shape can never break them.

   Rendering rules that keep the drawing clean:
   - horizontal lines and zone edges sit on whole device pixels, so they stay sharp instead of blurring
   - labels never overlap: the more important one wins, the other is left out
   - price pills are spread apart; the most important keeps its exact height */
(function (T) {
  'use strict';
  const C = { bull: '#4da3ff', bear: '#ff5d73', ob: '#4da3ff', fvg: '#a78bfa', liq: '#a9b1c2', entry: '#ffffff', stop: '#ff5d73', tp: '#34d399', gold: '#e8c268', mute: '#93a3c4', card: '#0a0e1c' };
  const FONT = 'ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif';
  const CHAR = 0.6;                        /* average glyph width as a share of the font size (bold UI fonts) */

  function build(A, E, set, map) {
    const out = [], tags = [], labels = [], n = A.bars.length, { x, y, right, unit } = map, on = set.on, full = set.view === 'full';
    /* crisp strokes: a line k px wide is centred on a pixel centre when k is odd, on a pixel edge when even */
    const crisp = (v, k) => (k % 2 ? Math.floor(v) + 0.5 : Math.round(v));
    const line = (x1, y1, x2, y2, color, dash, width) => {
      let w = (width || 1) * unit;
      if (y1 === y2) { const k = Math.max(1, Math.round(w)); y1 = y2 = crisp(y1, k); w = k; }
      out.push({ k: 'line', x1, y1, x2, y2, color, dash: !!dash, w });
    };
    const rect = (x1, y1, x2, y2, color, alpha) => {
      const a = Math.round(Math.min(x1, x2)), b = Math.round(Math.max(x1, x2)), c = Math.round(Math.min(y1, y2)), d = Math.round(Math.max(y1, y2));
      out.push({ k: 'rect', x: a, y: c, w: Math.max(1, b - a), h: Math.max(1, d - c), color, alpha });
    };
    /* pri: higher wins when two labels would overlap */
    const text = (s, px, py, color, size, align, pri) => labels.push({ k: 'text', s, x: px, y: py, color, size: (size || 10) * unit, align: align || 'center', pri: pri || 1, at: out.length });
    const path = (pts, color, width) => pts.length > 1 && out.push({ k: 'path', pts, color, w: (width || 1.3) * unit });
    const series = (arr, color) => path(arr.map((v, i) => v == null ? null : [x(i), y(v)]).filter(Boolean), color);
    /* right-edge label pill, collected so they can be spread apart at the end */
    const tag = (v, label, color, size, pri) => tags.push({ y: y(v), s: label + (map.price ? '  ' + map.price(v) : ''), color, size: (size || 10) * unit, pri: pri || 0 });
    const closes = A.closes, p = E && E.plan, orb = E && E.orb;
    /* Layers: "All layers" draws everything you switched on. The strategy view draws the active
       strategy's own indicator (E.study, see T.studyOf in js/strategy.js), so the chart always shows
       what the strategy is reading: structure, zones, sessions, liquidity, EMAs or the opening range. */
    const study = (E && E.study) || { name: '', layers: [] }, L = new Set(study.layers);
    if (full) for (const k of ['structure', 'internal', 'ob', 'fvg', 'liquidity', 'sessions', 'fib', 'volume']) if (on[k]) L.add(k);
    if (L.has('structure')) L.add('events');
    const cap = (k) => full ? k : Math.ceil(k * 0.6);

    if (L.has('sessions')) for (const s of A.liq.boxes) {
      const col = { Asia: '#4da3ff', LDN: '#34d399', NY: '#f59e0b' }[s.name];
      rect(x(s.start), y(s.top), x(s.end), y(s.bot), col, 0.08); text(s.name, x(s.start), y(s.top) - 3 * unit, col, 9, 'left', 0);
    }
    if (L.has('fvg')) for (const z of A.fvgs.filter(z => z.dead === null).slice(-cap(8)))
      rect(x(z.i), y(z.top), Math.min(right, x(n - 1) + 8 * unit), y(z.bot), C.fvg, 0.16);
    if (L.has('ob')) for (const z of A.obs.filter(z => z.dead === null).slice(-cap(6))) {
      rect(x(z.i), y(z.top), right, y(z.bot), C.ob, 0.18);
      text(z.dir === 1 ? '+OB' : '-OB', x(z.i), z.dir === 1 ? y(z.bot) + 10 * unit : y(z.top) - 3 * unit, z.dir === 1 ? C.bull : C.bear, 9, 'center', 1);
    }
    if (!L.has('ob') && !L.has('fvg') && p && p.zone) rect(x(p.zone.i), y(p.zone.top), right, y(p.zone.bot), p.zone.kind === 'OB' ? C.ob : C.fvg, 0.2);
    if (on.liquidity || L.has('liquidity')) {
      const all = L.has('liquidity'), latest = {}; for (const l of A.liq.levels) latest[l.name] = l;
      for (const l of Object.values(latest)) {
        if (!all && !(l.taken == null && /^P[DW][HL]$/.test(l.name))) continue;
        if (all && !full && l.taken != null && !/^P[DW][HL]$/.test(l.name)) continue;   // strategy view: swept session levels show as ✕ only
        line(x(l.i), y(l.price), l.taken != null ? x(l.taken) : right, y(l.price), C.liq, true, 0.9);
        text(l.name, l.taken != null ? x(l.taken) : x(l.i) + 2 * unit, y(l.price) - 3 * unit, C.liq, 9, l.taken != null ? 'right' : 'left', 2); }
      for (const s of A.liq.sweeps.slice(full ? -6 : all ? -3 : -2)) text('✕ ' + s.name, x(s.i), y(s.extreme) + (s.dir === 1 ? 11 : -4) * unit, s.dir === 1 ? C.bull : C.bear, 9, 'center', 3);
    }
    if (L.has('structure')) {
      for (const high of [true, false]) { const s = [...A.main.swings].reverse().find(q => q.high === high);
        if (s) line(x(s.i), y(s.price), right, y(s.price), high ? C.bull : C.bear, false, 0.8); }
      const k = A.main.candidate;
      if (k) { line(x(k.i), y(k.price), x(n - 1), y(k.price), k.high ? C.bull : C.bear, true, 0.8); text(k.high ? 'Swing High' : 'Swing Low', x(n - 1), y(k.price) + (k.high ? -3 : 11) * unit, '#9aa4bd', 8, 'right', 1); }
      for (const s of A.main.swings.slice(-cap(14))) text(s.label, x(s.i), y(s.price) + (s.high ? -4 : 11) * unit, s.high ? C.bull : C.bear, 10, 'center', 2);
    }
    if (L.has('events')) for (const e of A.main.events.slice(-cap(8))) { const col = e.dir === 1 ? C.bull : C.bear;
      line(x(e.from), y(e.price), x(e.i), y(e.price), col, false, 1); text(e.type, (x(e.from) + x(e.i)) / 2, y(e.price) + (e.dir === 1 ? -3 : 10) * unit, col, 9, 'center', 4); }
    if (L.has('pd') && n > 20) {
      /* the strategy's dealing range (last 150 candles): longs want discount, shorts want premium */
      const look = A.bars.slice(Math.max(0, n - 150)), hi = Math.max(...look.map(b => b.h)), lo = Math.min(...look.map(b => b.l)), eq = (hi + lo) / 2, from = Math.max(0, n - 150);
      /* labels sit at the left end of the line (kept on the chart), clear of the price pills on the right */
      const lx = Math.max(x(from) + 4 * unit, (map.left == null ? 0 : map.left) + 8 * unit);
      if (hi > lo) { line(x(from), y(eq), right, y(eq), '#9aa4bd', true, 0.9); text('EQ 50%', lx, y(eq) - 3 * unit, '#9aa4bd', 8, 'left', 3);
        text('Premium', lx, y(hi) + 11 * unit, C.bear, 8, 'left', 2); text('Discount', lx, y(lo) - 4 * unit, C.bull, 8, 'left', 2); }
    }
    if (L.has('ema')) {
      /* the strategy's own moving averages, unless you already draw the same ones */
      const mine = new Set(set.indicators.filter(i => i.on && i.type === 'ema').map(i => +i.period));
      for (const [len, arr, col] of [[20, A.ema20, '#e8c268'], [50, A.ema50, '#34d399'], [200, A.ema200, '#f472b6']]) if (!mine.has(len)) series(arr, col);
    }
    if (L.has('internal')) for (const s of A.internal.swings.slice(-16)) text(s.label.toLowerCase(), x(s.i), y(s.price) + (s.high ? -13 : 20) * unit, '#8b93a7', 8, 'center', 0);
    for (const ind of set.indicators.filter(i => i.on)) {
      const len = ind.period;
      if (ind.type === 'ema') series(T.ema(closes, len), ind.color);
      if (ind.type === 'sma') series(T.sma(closes, len), ind.color);
      if (ind.type === 'bb') { const mid = T.sma(closes, len);
        const sd = closes.map((_, i) => mid[i] == null ? null : Math.sqrt(closes.slice(i - len + 1, i + 1).reduce((s, v) => s + (v - mid[i]) ** 2, 0) / len));
        series(mid, ind.color); series(mid.map((m, i) => m == null ? null : m + 2 * sd[i]), ind.color); series(mid.map((m, i) => m == null ? null : m - 2 * sd[i]), ind.color); }
      if (ind.type === 'donchian') { const f = (hi) => A.bars.map((_, i) => i < len - 1 ? null : (hi ? Math.max : Math.min)(...A.bars.slice(i - len + 1, i + 1).map(b => hi ? b.h : b.l)));
        series(f(true), ind.color); series(f(false), ind.color); }
    }
    if (L.has('fib') && n > 2) {
      /* as in the script: measured down from the last confirmed swing high to the last confirmed swing low */
      const H = [...A.main.swings].reverse().find(s => s.high), Lo = [...A.main.swings].reverse().find(s => !s.high);
      if (H && Lo && H.price > Lo.price) for (const [f, col] of [[0.5, '#4da3ff'], [0.618, '#34d399'], [0.786, '#f59e0b']]) {
        const v = H.price - (H.price - Lo.price) * f, from = Math.min(H.i, Lo.i), h = (H.price - Lo.price) * 0.004;
        rect(x(from), y(v + h), right, y(v - h), col, 0.35); text(String(f), x(from), y(v + h) - 2 * unit, col, 8, 'left', 1); }
    }
    if (L.has('volume') && A.bars.some(b => b.v > 0)) {
      /* swing volume profile: from the latest confirmed swing, split into up and down candles */
      const sw = A.main.swings, H = [...sw].reverse().find(s => s.high), Lo = [...sw].reverse().find(s => !s.high);
      if (H && Lo && H.price > Lo.price) {
        const start = Math.max(H.at, Lo.at), rows = 24, up = Array(rows).fill(0), dn = Array(rows).fill(0), h = (H.price - Lo.price) / rows;
        for (const b of A.bars.slice(start)) if (b.c >= Lo.price && b.c <= H.price) (b.c >= b.o ? up : dn)[Math.min(rows - 1, Math.floor((b.c - Lo.price) / h))] += b.v;
        const tot = up.map((v, i) => v + dn[i]), max = Math.max(...tot), wide = Math.abs(x(12) - x(0));
        if (max > 0) { tot.forEach((v, i) => { const a = x(start), m = a + wide * up[i] / max, e = a + wide * v / max, y1 = y(Lo.price + h * (i + 1)), y2 = y(Lo.price + h * i);
          if (up[i]) rect(a, y1, m, y2, '#26a69a', 0.6); if (dn[i]) rect(m, y1, e, y2, '#ef5350', 0.6); });
          const poc = Lo.price + h * (tot.indexOf(max) + 0.5); line(x(start), y(poc), right, y(poc), '#facc15', true, 1); }
      }
    }
    const dtr = E && E.dtr;
    if (dtr) {
      /* M30 midpoint areas, built from this one chart: drawn from the M30 candle that made them */
      for (const z of dtr.areas) { const x0 = z.at != null ? x(z.at) : x(0);
        rect(x0, y(z.mid + z.half), right, y(z.mid - z.half), C.gold, 0.12); line(x0, y(z.mid), right, y(z.mid), C.gold, true, 1);
        text('M30 mid', x0 + 2 * unit, y(z.mid) - 3 * unit, C.gold, 9, 'left', 3); }
      if (dtr.leg) { const Lg = dtr.leg, x1 = x(Lg.s);
        line(x1, y(Lg.origin), x(Lg.e), y(Lg.end), C.bull, false, 1.6);
        line(x1, y(Lg.mid), right, y(Lg.mid), C.bull, false, 1.4);
        text('0.50', x1 + 3 * unit, y(Lg.mid) - 3 * unit, C.bull, 9, 'left', 4);
        for (const [v, s] of [[Lg.end, '0'], [Lg.origin, '1']]) { line(x1, y(v), right, y(v), C.liq, true, 0.8); text(s, x1 - 3 * unit, y(v) + 3 * unit, C.liq, 9, 'right', 2); }
        if (!p) tag(Lg.mid, 'M3 0.50', C.bull, 10, 3); }
    }
    if (orb) {
      rect(x(orb.start), y(orb.high), right, y(orb.low), C.gold, 0.09);
      line(x(orb.start), y(orb.high), right, y(orb.high), C.gold, false, 1.2); line(x(orb.start), y(orb.low), right, y(orb.low), C.gold, false, 1.2);
      text(`ORB ${orb.minutes}m`, x(orb.start), y(orb.high) - 4 * unit, C.gold, 9, 'left', 3);
      if (!p) { tag(orb.high, orb.forming ? 'OR HIGH' : 'BUY ABOVE', C.gold, 10, 2); tag(orb.low, orb.forming ? 'OR LOW' : 'SELL BELOW', C.gold, 10, 2); }
    }
    if (p && set.showPlan) {
      const live = E.verdict !== 'WAIT', from = orb && orb.brk != null ? orb.brk : Math.max(0, n - 14);
      const x1 = Math.min(x(from), right - 90 * unit);
      rect(x1, y(p.entry), right, y(p.stop), C.stop, live ? 0.2 : 0.09);
      rect(x1, y(p.entry), right, y(p.target), C.tp, live ? 0.18 : 0.07);
      line(x1, y(p.entry), right, y(p.entry), C.entry, !live, 1.8);
      line(x1, y(p.stop), right, y(p.stop), C.stop, !live, 1.5);
      line(x1, y(p.target), right, y(p.target), C.tp, !live, 1.5);
      if (p.partial != null) line(x1, y(p.partial), right, y(p.partial), C.tp, true, 0.9);
      /* entry marker: arrow pointing at the exact price */
      out.push({ k: 'arrow', x: x(from), y: y(p.entry), dir: p.dir, size: 11 * unit, color: live ? (p.dir === 1 ? C.tp : C.stop) : C.gold });
      tag(p.entry, live ? E.verdict + ' ENTRY' : 'WATCH ' + (p.dir === 1 ? 'LONG' : 'SHORT'), live ? (p.dir === 1 ? C.tp : C.stop) : C.entry, 11.5, 5);
      tag(p.stop, 'SL', C.stop, 11.5, 4); if (p.beAt != null) tag(p.beAt, 'STOP→ENTRY', C.gold, 10, 3); tag(p.target, `TP 1:${p.rr.toFixed(1)}`, C.tp, 11.5, 4);
    }

    /* price pills: spread apart; the most important keeps its exact height */
    const placed = [];
    for (const t of tags.sort((a, b) => b.pri - a.pri)) {
      const h = t.size * 1.55; let ty = t.y;
      /* a level outside the visible chart keeps its pill on the edge, with an arrow toward the real level */
      if (map.top != null && ty < map.top + h / 2) { ty = map.top + h / 2; t.s = '▲ ' + t.s; t.y = ty; }
      else if (map.bottom != null && ty > map.bottom - h / 2) { ty = map.bottom - h / 2; t.s = '▼ ' + t.s; t.y = ty; }
      for (let k = 0; k < 12; k++) {
        const hit = placed.find(q => Math.abs(q.y - ty) < (q.h + h) / 2);
        if (!hit) break;
        const gap = (hit.h + h) / 2 + unit;
        let side = t.y >= hit.y ? 1 : -1;
        /* at the chart edge, stack the other way instead of leaving the screen */
        if (map.bottom != null && hit.y + side * gap > map.bottom - h / 2) side = -1;
        else if (map.top != null && hit.y + side * gap < map.top + h / 2) side = 1;
        ty = hit.y + side * gap;
      }
      placed.push({ y: Math.round(ty), h, w: t.size * (t.s.length * CHAR + 1), s: t.s, color: t.color, size: t.size });
    }

    /* labels: keep the more important one where two would overlap; pills and the corner card count as taken */
    const boxes = placed.map(q => ({ x0: right - q.w, x1: right, y0: q.y - q.h / 2, y1: q.y + q.h / 2 }));
    const card = infoCard(A, E, set, map, study, L);
    if (card) boxes.push({ x0: card.x, x1: card.x + card.w, y0: card.y, y1: card.y + card.h });
    const pad = 2 * unit, kept = [];
    for (const t of labels.map((q, i) => ({ ...q, i })).sort((a, b) => (b.pri - a.pri) || (a.i - b.i))) {
      const w = t.s.length * t.size * CHAR, h = t.size, x0 = t.align === 'left' ? t.x : t.align === 'right' ? t.x - w : t.x - w / 2;
      const box = { x0: x0 - pad, x1: x0 + w + pad, y0: t.y - h * 0.85 - pad, y1: t.y + h * 0.25 + pad };
      if (map.left != null && (box.x1 < map.left || box.x0 > right)) continue;       /* off the chart anyway */
      if (boxes.some(q => box.x0 < q.x1 && box.x1 > q.x0 && box.y0 < q.y1 && box.y1 > q.y0)) continue;
      boxes.push(box); kept.push(t);
    }
    /* put each kept label back at its place in the drawing order */
    const final = [], by = new Map(); for (const t of kept) { const k = t.at; (by.get(k) || by.set(k, []).get(k)).push(t); }
    const flush = (k) => (by.get(k) || []).sort((a, b) => a.i - b.i).forEach(({ at, i, pri, ...s }) => final.push(s));
    out.forEach((s, i) => { flush(i); final.push(s); }); flush(out.length);
    if (card) final.push(...card.shapes);
    for (const q of placed) final.push({ k: 'tag', x: right, y: q.y, s: q.s, color: q.color, size: q.size });
    return map.left == null ? final : clip(final, map.left, right);
  }

  /* The call and the indicator's own readout, in one small card in the chart's top-left corner. */
  function infoCard(A, E, set, map, study, L) {
    if (!E || map.top == null || map.left == null) return null;
    const unit = map.unit, p = E.plan, rows = [];
    const call = E.verdict !== 'WAIT' ? E.verdict + (E.grade ? ' · ' + E.grade : '') : p ? 'WATCH ' + (p.dir === 1 ? 'LONG' : 'SHORT') : 'WAIT';
    rows.push({ s: call, color: E.verdict === 'LONG' ? C.tp : E.verdict === 'SHORT' ? C.bear : '#ffc861', size: 13 });
    if (E.change && E.change.flip) rows.push({ s: 'changed from ' + E.change.from, color: '#ffc861', size: 9 });
    if (study.name) rows.push({ s: study.name, color: '#93a3c4', size: 8.5 });
    /* the indicator's dashboard: structure on each timeframe, like the table in the TradingView script */
    if (L.has('dash')) for (const d of dash(A, E, set)) rows.push({ s: d.s, color: d.color, size: 9 });
    if (E.dtr) {
      if (E.tag) rows.push({ s: E.tag, color: E.dir === 1 ? C.tp : E.dir === -1 ? C.bear : '#9aa4bd', size: 9 });
      rows.push({ s: E.phase, color: '#9aa4bd', size: 9 });
      rows.push({ s: `${E.dtr.areas.length} M30 area${E.dtr.areas.length === 1 ? '' : 's'}`, color: C.gold, size: 9 });
    }
    /* the ticket in numbers, and what is still missing */
    if (p) {
      const size = map.price && T.store && set.profile ? T.store.contracts(p, map.price.num) : null;
      rows.push({ s: `1:${p.rr.toFixed(1)}` + (size ? ` · ${size.qty} ${set.profile.instrument} · $${Math.round(size.qty * size.per)}` : ''), color: '#dbe4ff', size: 9 });
      if (set.showPlan === false) rows.push({ s: 'Plan lines are off', color: '#ffc861', size: 9 });
    }
    if (E.verdict === 'WAIT') for (const r of (E.rules || []).filter(r => r.required && r.status !== 'pass' && r.status !== 'na').slice(0, 2))
      rows.push({ s: 'Needs: ' + r.name, color: '#ffc861', size: 9 });
    if (!map.price) rows.push({ s: 'Prices not read: set prices', color: '#ff5d73', size: 9 });
    const padX = 7 * unit, padY = 6 * unit, gap = 3 * unit;
    const w = Math.max(...rows.map(r => r.s.length * r.size * unit * CHAR)) + padX * 2;
    let yy = map.top + 6 * unit + padY;
    const x = map.left + 6 * unit, top = map.top + 6 * unit, shapes = [];
    const h = rows.reduce((s, r) => s + r.size * unit * 1.1 + gap, 0) - gap + padY * 2;
    shapes.push({ k: 'panel', x, y: top, w, h, r: 7 * unit, color: C.card, alpha: 0.72 });
    for (const r of rows) { yy += r.size * unit * 0.9; shapes.push({ k: 'text', s: r.s, x: x + padX, y: yy, color: r.color, size: r.size * unit, align: 'left' }); yy += r.size * unit * 0.2 + gap; }
    return { x, y: top, w, h, shapes };
  }

  /* Market structure per timeframe: this chart from the analysis, the others from your last scans of them. */
  function dash(A, E, set) {
    const inst = set.profile && set.profile.instrument, tf = String((E && E.tf) || (set.profile && set.profile.tf) || ''), saved = (set.tfRead && set.tfRead[inst]) || {};
    const at = A.bars.length ? A.bars[A.bars.length - 1].t : null, out = [];
    for (const [name, k] of [['H4', '240'], ['M15', '15'], ['M5', '5'], ['M1', '1']]) {
      let s = null;
      if (k === tf) s = { bias: A.main.bias, streak: A.main.streak };
      else if (saved[k] && at != null && Math.abs(at - saved[k].at) < Math.max(2 * 3600e3, +k * 3 * 60e3)) s = saved[k];
      if (!s && k !== '15' && k !== tf) continue;
      const word = !s ? 'scan it' : s.bias === 1 ? '▲ Bullish' : s.bias === -1 ? '▼ Bearish' : '— Flat';
      const stage = s && s.bias && T.stage ? ' · ' + T.stage(s.bias, s.streak) : '';
      out.push({ s: name + '  ' + word + stage, color: !s ? '#6b7690' : s.bias === 1 ? C.bull : s.bias === -1 ? C.bear : '#9aa4bd' });
    }
    return out;
  }
  /* The analysis covers every remembered candle, most of them off screen after a zoom or scroll.
     Keep only what falls inside the chart so nothing is drawn over the app's own menus. */
  function clip(list, left, right) {
    const out = [], inside = (x) => x >= left - 1 && x <= right + 1;
    for (const s of list) {
      if (s.k === 'tag' || s.k === 'panel') out.push(s);
      else if (s.k === 'text' || s.k === 'arrow') { if (inside(s.x)) out.push(s); }
      else if (s.k === 'rect') { const a = Math.max(left, s.x), b = Math.min(right, s.x + s.w); if (b > a) out.push({ ...s, x: a, w: b - a }); }
      else if (s.k === 'line') {
        if (Math.max(s.x1, s.x2) < left || Math.min(s.x1, s.x2) > right) continue;
        if (s.y1 === s.y2) out.push({ ...s, x1: Math.min(right, Math.max(left, s.x1)), x2: Math.min(right, Math.max(left, s.x2)) });
        else out.push(s);
      } else if (s.k === 'path') {
        const pts = s.pts.filter(q => inside(q[0])).map(q => [Math.round(q[0] * 10) / 10, Math.round(q[1] * 10) / 10]);
        if (pts.length > 1) out.push({ ...s, pts });
      } else out.push(s);
    }
    return out;
  }
  /* Canvas painter (web). The Android overlay paints the same list natively. */
  function draw(ctx, list) {
    const halo = 'rgba(6,9,20,.82)';
    ctx.save(); ctx.lineJoin = 'round'; ctx.textBaseline = 'alphabetic';
    const pill = (x, y, w, h, r) => { ctx.beginPath(); if (ctx.roundRect) ctx.roundRect(x, y, w, h, r); else ctx.rect(x, y, w, h); };
    for (const s of list) {
      ctx.globalAlpha = 1; ctx.setLineDash([]); ctx.shadowColor = 'transparent'; ctx.shadowBlur = 0;
      if (s.k === 'rect') { ctx.globalAlpha = s.alpha; ctx.fillStyle = s.color; ctx.fillRect(s.x, s.y, s.w, s.h); }
      else if (s.k === 'panel') { ctx.globalAlpha = s.alpha; ctx.fillStyle = s.color; pill(s.x, s.y, s.w, s.h, s.r); ctx.fill();
        ctx.globalAlpha = 0.16; ctx.strokeStyle = '#ffffff'; ctx.lineWidth = 1; pill(s.x + 0.5, s.y + 0.5, s.w - 1, s.h - 1, s.r); ctx.stroke(); }
      else if (s.k === 'line') { ctx.strokeStyle = s.color; ctx.lineWidth = s.w; ctx.lineCap = s.dash ? 'butt' : 'round'; if (s.dash) ctx.setLineDash([s.w * 4, s.w * 3]); ctx.beginPath(); ctx.moveTo(s.x1, s.y1); ctx.lineTo(s.x2, s.y2); ctx.stroke(); }
      else if (s.k === 'path') { ctx.strokeStyle = s.color; ctx.lineWidth = s.w; ctx.lineCap = 'round'; ctx.beginPath(); s.pts.forEach((q, i) => i ? ctx.lineTo(q[0], q[1]) : ctx.moveTo(q[0], q[1])); ctx.stroke(); }
      else if (s.k === 'arrow') { const u = s.size, d = s.dir; ctx.beginPath(); ctx.moveTo(s.x, s.y); ctx.lineTo(s.x - u * 0.65, s.y + d * u); ctx.lineTo(s.x + u * 0.65, s.y + d * u); ctx.closePath();
        ctx.strokeStyle = halo; ctx.lineWidth = u * 0.3; ctx.stroke(); ctx.fillStyle = s.color; ctx.fill(); }
      else if (s.k === 'tag') { ctx.font = `700 ${s.size}px ${FONT}`; const w = ctx.measureText(s.s).width + s.size * 1.1, h = s.size * 1.55;
        ctx.shadowColor = 'rgba(0,0,0,.45)'; ctx.shadowBlur = s.size * 0.5; ctx.shadowOffsetY = s.size * 0.12;
        ctx.fillStyle = s.color; pill(s.x - w, s.y - h / 2, w, h, h / 2); ctx.fill(); ctx.shadowColor = 'transparent'; ctx.shadowBlur = 0; ctx.shadowOffsetY = 0;
        ctx.fillStyle = '#080b14'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText(s.s, s.x - w / 2, s.y + s.size * 0.05); ctx.textBaseline = 'alphabetic'; }
      else { ctx.font = `700 ${s.size}px ${FONT}`; ctx.textAlign = s.align; ctx.strokeStyle = halo; ctx.lineWidth = s.size * 0.24; ctx.miterLimit = 2;
        ctx.strokeText(s.s, s.x, s.y); ctx.fillStyle = s.color; ctx.fillText(s.s, s.x, s.y); }
    }
    ctx.restore();
  }
  Object.assign(T, { overlay: { build, draw, clip, dash } });
})(typeof window !== 'undefined' ? (window.T58 = window.T58 || {}) : (global.T58 = global.T58 || {}));
