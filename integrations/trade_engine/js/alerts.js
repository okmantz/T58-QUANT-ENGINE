/* Alerts: your price levels, plus any number of tracked setups (one card per strategy and instrument).
   Shared by the web app and the Android scanner. The caller shows the returned messages.

   A "watch" is one setup being tracked: instrument, strategy, side, entry, stop, target and its stage
   (pending -> open -> target / stop / breakeven, or missed / expired / cancelled). Prices are only ever
   compared within the same instrument. */
(function (T) {
  'use strict';
  const uid = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  const LIVE = (w) => w.stage === 'pending' || w.stage === 'open';
  const KEEP_DONE = 40, KEEP_LOG = 120;
  const side = (w) => w.dir === 1 ? 'LONG' : 'SHORT';
  const title = (w) => `${w.inst} ${side(w)}${w.sname ? ' · ' + w.sname : ''}`;

  function addPrice(d, inst, level, cond, note) {
    const a = { id: uid(), inst, level: +level, cond, note: note || '', at: Date.now(), active: true, firedAt: null };
    d.priceAlerts.push(a); return a;
  }

  /* Older versions kept a single tracked trade in d.trade: carry it over. */
  function upgrade(d) {
    if (!d.watches) d.watches = [];
    if (!d.alertLog) d.alertLog = [];
    if (!d.seenSetups) d.seenSetups = {};
    if (d.trade) {
      const t = d.trade;
      d.watches.push({ id: uid(), inst: t.inst, sid: '', sname: '', dir: t.dir, entry: t.entry, stop: t.stop, target: t.target, beAt: t.beAt == null ? null : t.beAt,
        stage: t.stage === 'open' ? 'open' : 'pending', from: 'above', manual: true, at: t.at, seen: t.seen || 0 });
      if (t.dir === -1) d.watches[d.watches.length - 1].from = 'below';
      d.trade = null;
    }
    return d;
  }

  /* o: {inst, sid, sname, tf, dir, entry, stop, target, beAt, partial, ref (price now), market, manual, confirm:'close', group}
     ref decides which way price has to travel to reach the entry, so a breakout entry above the market
     is not reported as reached the moment it is armed. */
  function arm(d, o) {
    upgrade(d);
    const now = o.now || Date.now(), ref = o.ref == null ? null : +o.ref;
    const from = ref == null ? (o.dir === 1 ? 'above' : 'below') : ref > o.entry ? 'above' : ref < o.entry ? 'below' : (o.dir === 1 ? 'above' : 'below');
    const near = (a, b) => Math.abs(a - b) <= Math.abs(o.entry - o.stop) * 0.15;
    const same = d.watches.find(w => LIVE(w) && w.inst === o.inst && w.sid === (o.sid || '') && w.dir === o.dir && near(w.entry, o.entry));
    if (same) { if (o.manual) same.manual = true; return same; }
    /* a newer automatic plan from the same strategy replaces its own waiting one; yours are never replaced */
    if (!o.manual) for (const w of d.watches)
      if (w.stage === 'pending' && !w.manual && w.inst === o.inst && w.sid === (o.sid || '') && !(o.group && w.group === o.group)) { w.stage = 'replaced'; w.closedAt = now; }
    const w = { id: uid(), inst: o.inst, sid: o.sid || '', sname: o.sname || '', tf: o.tf || '', dir: o.dir, entry: o.entry, stop: o.stop, target: o.target,
      beAt: o.beAt == null ? null : o.beAt, partial: o.partial == null ? null : o.partial, stage: o.market ? 'open' : 'pending', from, manual: !!o.manual,
      confirm: o.confirm || '', group: o.group || '', at: now, seen: 0, openedAt: o.market ? now : null };
    d.watches.push(w); trim(d); return w;
  }
  function cancel(d, id) { upgrade(d); const w = d.watches.find(x => x.id === id); if (w && LIVE(w)) { w.stage = 'cancelled'; w.closedAt = Date.now(); } trim(d); }
  function cancelAll(d, inst) { upgrade(d); for (const w of d.watches) if (LIVE(w) && (!inst || w.inst === inst)) { w.stage = 'cancelled'; w.closedAt = Date.now(); } trim(d); }
  const live = (d, inst) => { upgrade(d); return d.watches.filter(w => LIVE(w) && (!inst || w.inst === inst)); };
  function trim(d) {
    const done = d.watches.filter(w => !LIVE(w));
    if (done.length > KEEP_DONE) { const drop = new Set(done.slice(0, done.length - KEEP_DONE)); d.watches = d.watches.filter(w => !drop.has(w)); }
    if (d.alertLog.length > KEEP_LOG) d.alertLog = d.alertLog.slice(-KEEP_LOG);
  }

  /* One strategy's result: announce a new valid setup once, and start tracking it. */
  function announce(d, s, r, now, push) {
    const E = r.E, P = s.price, p = E && E.plan;
    const day = T.tradeDay(now);
    if (E && E.verdict !== 'WAIT' && p) {
      const key = [s.inst, r.sid, E.verdict, day].join('|'), stop = P ? P.num(p.stop) : 0, seen = d.seenSetups[key];
      /* the same setup read again (a tick of pixel noise) is not a new one */
      const tol = P ? Math.abs(P.num(p.entry) - stop) * 0.2 : 0;
      if (seen == null || Math.abs(seen - stop) > tol) {
        d.seenSetups[key] = stop;
        const head = `${E.verdict} ${s.inst}${r.sname ? ' · ' + r.sname : ''} · grade ${E.grade}`;
        push(head, P ? `Entry ${P(p.entry)} · SL ${P(p.stop)} · TP ${P(p.target)} · 1:${p.rr.toFixed(1)}`
          : `Setup found (1:${p.rr.toFixed(1)}). Price scale not readable: set prices to get levels.`);
        if (P && d.autoTrade) arm(d, watchFrom(s.inst, r, p, P, s.close, { now, tf: s.tf }));
      }
    }
    /* ORB before the break: alert on both sides of the range, and cancel the other once one fills */
    const o = E && E.orb;
    if (o && !o.forming && !p && o.levels && P && d.autoTrade && E.live !== false) {
      const group = [s.inst, r.sid, day].join('|');
      if (!d.seenSetups['orb|' + group]) {
        d.seenSetups['orb|' + group] = 1;
        for (const l of o.levels) arm(d, { inst: s.inst, sid: r.sid, sname: r.sname, tf: s.tf, dir: l.dir, entry: P.num(l.entry), stop: P.num(l.stop), target: P.num(l.target),
          ref: s.close, group, confirm: o.confirm, now });
        push(`${s.inst} · ${r.sname || 'ORB'}: range set`, `Watching ${P(o.high)} above and ${P(o.low)} below`);
      }
    }
  }
  function watchFrom(inst, r, p, P, ref, more) {
    const n = (v) => v == null ? null : P.num(v), be = p.beAt != null ? p.beAt : p.breakeven;
    return { inst, sid: r.sid || '', sname: r.sname || '', dir: p.dir, entry: n(p.entry), stop: n(p.stop), target: n(p.target),
      beAt: n(be), partial: p.beAt == null ? n(p.partial) : null, market: !!p.market, ref, ...more };
  }

  /* s: {E, results:[{E,sid,sname}], inst, tf, price (pricer), bars, now}. Returns [{title, body}] and updates d. */
  function check(d, s) {
    upgrade(d);
    const out = [], P = s.price, bars = s.bars;
    if (!bars.length) return out;
    const lastBar = bars[bars.length - 1], now = s.now || Date.now();
    const push = (t, body) => { out.push({ title: t, body }); d.alertLog.push({ at: now, inst: s.inst, title: t, body }); };
    const results = s.results || [{ E: s.E, sid: s.sid || '', sname: s.sname || '' }];
    const close = P ? P.num(lastBar.c) : null;

    if (P) {
      /* Every candle that started after the alert counts (the candle memory keeps the ones that closed
         between scans), so a touch is not missed. The candle the alert was set in counts by its close only. */
      const after = (at) => bars.filter(b => b.t > at);
      for (const a of d.priceAlerts) {
        if (!a.active || a.inst !== s.inst) continue;
        const hit = after(a.at), hi = Math.max(close, ...hit.map(b => P.num(b.h))), lo = Math.min(close, ...hit.map(b => P.num(b.l)));
        if (a.cond === 'above' ? hi >= a.level : lo <= a.level) {
          a.active = false; a.firedAt = now;
          push(`${a.inst} ${a.cond} ${P.fmt(a.level)}`, `Price is ${P.fmt(close)}${a.note ? ' · ' + a.note : ''}`);
        }
      }
      for (const w of d.watches) if (LIVE(w) && w.inst === s.inst) walk(d, w, { P, bars, close, now, lastBar, push, day: T.tradeDay(now) });
    }
    for (const r of results) announce(d, { inst: s.inst, tf: s.tf, price: P, close }, r, now, push);
    trim(d);
    return out;
  }

  function walk(d, w, c) {
    const { P, bars, close, now, lastBar, push } = c, up = w.dir === 1, name = title(w);
    const end = (stage) => { w.stage = stage; w.closedAt = now; };
    if (T.tradeDay(w.at) !== c.day) {
      if (w.stage === 'open') push(`${name}: session over`, 'The trading day ended with this still open. Check your position.');
      return end('expired');
    }
    const forming = lastBar.t;
    const steps = bars.filter(b => b.t > Math.max(w.at, w.seen || 0))
      .map(b => ({ t: b.t, hi: P.num(b.h), lo: P.num(b.l), c: P.num(b.c), closed: b.t < forming }))
      .concat([{ t: forming, hi: close, lo: close, c: close, closed: false, now: true }]);
    const levels = () => `Entry ${P.fmt(w.entry)} · SL ${P.fmt(w.stop)} · TP ${P.fmt(w.target)}`;
    for (const r of steps) {
      if (!LIVE(w)) break;
      /* the candle that filled the entry is only judged by the live price afterwards: its wick may be older */
      if (!r.now && w.openBar != null && r.t <= w.openBar) continue;
      const toTarget = up ? r.hi >= w.target : r.lo <= w.target, toStop = up ? r.lo <= w.stop : r.hi >= w.stop;
      if (w.stage === 'pending') {
        let touched;
        if (w.confirm === 'close') touched = r.closed && (up ? r.c > w.entry : r.c < w.entry);
        else touched = w.from === 'above' ? r.lo <= w.entry : r.hi >= w.entry;
        if (touched) {
          w.stage = 'open'; w.openedAt = now; w.openBar = r.t;
          push(`${name}: entry reached`, levels() + (w.confirm === 'close' ? ' · candle closed outside the range' : ''));
          if (w.group) for (const o of d.watches) if (o !== w && o.group === w.group && o.stage === 'pending') { o.stage = 'cancelled'; o.closedAt = now; }
          if (toStop && w.confirm !== 'close' && w.from === (up ? 'above' : 'below')) { end('stop'); push(`${name}: STOP hit`, `Stop ${P.fmt(w.stop)} in the same candle as the entry`); }
          continue;
        }
        /* a pullback entry that price left behind: the target traded first */
        if (w.from === (up ? 'above' : 'below') && toTarget) { end('missed'); push(`${name}: missed`, 'Price reached the target without filling the entry. Cancel the order.'); break; }
        if (!w.warned && d.headsUp !== false && r.now && Math.abs(close - w.entry) <= Math.abs(w.entry - w.stop) * 0.25) {
          w.warned = true; push(`${name}: price is near the entry`, `Price ${P.fmt(close)} · ${levels()}`);
        }
      } else {
        if (toStop) { end(w.moved ? 'breakeven' : 'stop'); push(`${name}: ${w.moved ? 'BREAKEVEN stop' : 'STOP hit'}`, `Stop ${P.fmt(w.stop)} · price ${P.fmt(close)}`); break; }
        if (toTarget) { end('target'); push(`${name}: TARGET hit`, `Target ${P.fmt(w.target)} · price ${P.fmt(close)}`); break; }
        const reached = (v) => v != null && (up ? r.hi >= v : r.lo <= v);
        const half = !w.halved && reached(w.partial), be = !w.moved && reached(w.beAt);
        if (half) w.halved = true;
        if (be) { w.moved = true; w.stop = w.entry;
          const mid = Math.abs(w.beAt - (w.entry + w.target) / 2) <= Math.abs(w.target - w.entry) * 0.05;
          push(`${name}: ${mid ? 'halfway to target, ' : ''}move stop to entry`, `${half ? 'Take partial profit. ' : ''}Stop to ${P.fmt(w.entry)} · TP ${P.fmt(w.target)}`); }
        else if (half) push(`${name}: partial target`, `Take partial profit at ${P.fmt(w.partial)} if that is your plan`);
      }
    }
    if (LIVE(w)) w.seen = lastBar.t - 1;   /* candles already walked are not walked again */
  }

  /* Email goes through your own Google Apps Script (see email/Code.gs). */
  async function email(d, title, body) {
    const e = d.email;
    if (!e.url) throw new Error('Add your email script URL first');
    if (!/^https:\/\/script\.google\.com\//.test(e.url)) throw new Error('The URL must start with https://script.google.com/');
    const r = await fetch(e.url, { method: 'POST', body: JSON.stringify({ token: e.token, subject: 'T58: ' + title, body }) });
    const j = await r.json().catch(() => null);
    if (!j || !j.ok) throw new Error(j && j.error ? j.error : 'The script did not confirm the send');
  }

  /* Text for tradingview/t58_watchlist_alerts.pine: one line per live setup, so one TradingView
     alert can watch them all with the phone locked. */
  const tvLines = (d) => live(d).map(w => [w.inst, side(w), w.entry, w.stop, w.target, (w.sname || 'T58').replace(/[,\n]/g, ' ')].join(','))
    .concat(d.priceAlerts.filter(a => a.active).map(a => [a.inst, a.cond.toUpperCase(), a.level, '', '', (a.note || 'Level').replace(/[,\n]/g, ' ')].join(','))).join('\n');

  T.alerts = { addPrice, check, email, arm, watchFrom, cancel, cancelAll, live, upgrade, tvLines, isLive: LIVE };
})(typeof window !== 'undefined' ? (window.T58 = window.T58 || {}) : (global.T58 = global.T58 || {}));
