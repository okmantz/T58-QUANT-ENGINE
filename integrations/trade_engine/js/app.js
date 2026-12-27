/* UI */
(function (T) {
  'use strict';
  const $ = (s) => document.querySelector(s), view = $('#view'), S = T.store;
  let d = S.load(), tab = 'scan', scan = null, live = null, editing = null;
  const esc = (s) => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const TF = [['1', 'M1'], ['3', 'M3'], ['5', 'M5'], ['15', 'M15'], ['30', 'M30'], ['60', 'H1'], ['240', 'H4']];
  const tfName = (v) => (TF.find(t => t[0] === String(v)) || [0, 'M' + v])[1];
  const isDTR = () => S.strategy().type === 'dtr';
  function toast(m) { const t = $('#toast'); t.textContent = m; t.classList.add('show'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), 3200); }
  const commit = () => { if (!S.save()) toast('Could not save: browser storage is unavailable'); };

  /* ---------- input sources ---------- */
  function loadImage(blob) {
    const url = URL.createObjectURL(blob), img = new Image();
    img.onload = () => {
      /* keep the screenshot at full resolution so it stays sharp and the price labels stay readable */
      const k = Math.min(1, 4096 / Math.max(img.width, img.height)), c = document.createElement('canvas');
      c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
      const g = c.getContext('2d', { willReadFrequently: true }); g.drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url);
      scan = { kind: 'image', canvas: c, data: g.getImageData(0, 0, c.width, c.height), end: Date.now(), cal: [], bias: 0, tf: d.profile.tf };
      tab = 'scan'; process(); render(); scrollTo(0, 0);
      /* a fresh screenshot is a look at the market now: check tracked entries and price alerts too */
      runAlerts();
    };
    img.onerror = () => toast('That file is not a readable image');
    img.src = url;
  }
  function process() {
    if (!scan) return;
    if (scan.kind === 'image') {
      const tf = scan.tf || d.profile.tf;
      scan.axis = T.axis.read(scan.data, d.crop);
      const r = T.vision.read(scan.data, d.crop, d.colors, scan.axis && T.vision.plotBox(scan.data, scan.axis.labels));
      scan.read = r; scan.error = null; scan.mismatch = null;
      if (r.bars.length < 30 || r.quality < 0.6) { scan.error = `Chart unclear: ${r.bars.length} candles read. Use a candlestick chart with 60+ candles, adjust the chart area, or pick the candle colors.`; scan.result = null; return; }
      /* a chart of another market must not set off (or be remembered as) the selected instrument */
      const sc = scaleOf(), recent = Math.abs(Date.now() - scan.end) < 15 * 60e3;
      const onScreen = sc ? +(sc.b + sc.m * r.bars[r.bars.length - 1].c).toFixed(2) : NaN;
      scan.price = onScreen;
      scan.mismatch = S.mismatch(d.profile.instrument, onScreen, scan.end);
      if (scan.mismatch) { scan.error = `This does not look like ${d.profile.instrument}: ${scan.mismatch.why}. Alerts are paused for this chart.`; scan.result = null; return; }
      if (recent && sc) { d.lastScan = { inst: d.profile.instrument, tf, price: onScreen }; S.rememberPrice(d.profile.instrument, onScreen, scan.end); }
      /* the candle memory keeps zooming and scrolling from changing the analysis (js/history.js) */
      scan.prep = T.prepare(r.bars, { scale: scaleOf(), tf, now: scan.end });
      scan.bars = scan.prep.bars;
    }
    /* Old data and the demo never overwrite the saved M15 bias. */
    const now = scan.kind === 'image' ? scan.end : scan.bars[scan.bars.length - 1].t;
    scan.now = now;
    scan.result = T.run(scan.bars, { scale: scan.kind === 'image' ? scan.prep.scale : scaleOf(), now, tf: scan.tf, demo: scan.demo, biasOverride: scan.bias || (scan.demo ? 1 : 0), remember: scan.kind === 'image' && Math.abs(Date.now() - now) < 15 * 60e3 });
  }
  /* price = b + m * pixelValue */
  function scaleOf() {
    if (!scan) return null;
    if (scan.kind === 'data') return { m: 1, b: 0, decimals: scan.decimals || 2 };
    const c = scan.cal;
    if (c.length === 2 && c[0].v !== c[1].v && !(scan.live && scan.axis)) {
      const m = (c[1].p - c[0].p) / (c[1].v - c[0].v);
      if (m > 0) return { m, b: c[0].p - c[0].v * m, decimals: scan.calDecimals || 2, manual: true };
    }
    return scan.axis;
  }
  const pricer = () => S.pricer(scan && scan.kind === 'image' && scan.prep ? scan.prep.scale : scaleOf());
  function demo() {
    let seed = 3539, p = 6800; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    const bars = []; const end = Date.UTC(2026, 11, 10, S.strategy().type === 'orb' ? 15 : 14, 15);
    for (let i = 0; i < 260; i++) { const drift = [1.6, -0.7, 1.8, -0.9][Math.floor(i / 22) % 4] + 0.15;
      const o = p, c = o + drift + (rnd() - 0.5) * 6 + (i % 37 === 0 ? 7 : 0); p = c;
      bars.push({ t: end - (259 - i) * 300e3, o, c, h: Math.max(o, c) + rnd() * 2.5, l: Math.min(o, c) - rnd() * 2.5, v: 500 + rnd() * 900 }); }
    scan = { kind: 'data', label: 'Demo data (not a real market)', bars, bias: 0, tf: '5', demo: true }; tab = 'scan'; process(); render();
  }
  function parseCSV(text) {
    const rows = text.trim().split(/\r?\n/).map(r => r.split(/[,;\t]/));
    const head = rows.shift().map(h => h.trim().toLowerCase().replace(/"/g, ''));
    const col = (...n) => head.findIndex(h => n.includes(h));
    const i = { t: col('time', 'date', 'datetime', 'timestamp'), o: col('open'), h: col('high'), l: col('low'), c: col('close'), v: col('volume', 'vol') };
    if ([i.t, i.o, i.h, i.l, i.c].includes(-1)) throw new Error('CSV needs time, open, high, low, close columns');
    const bars = rows.map(r => { const raw = String(r[i.t]).replace(/"/g, ''); const t = /^\d+$/.test(raw) ? +raw * (raw.length > 11 ? 1 : 1000) : Date.parse(raw);
      return { t, o: +r[i.o], h: +r[i.h], l: +r[i.l], c: +r[i.c], v: i.v < 0 ? 0 : +r[i.v] || 0 }; })
      .filter(b => [b.t, b.o, b.h, b.l, b.c].every(Number.isFinite)).sort((a, b) => a.t - b.t).slice(-1500);
    if (bars.length < 30) throw new Error('Need at least 30 rows');
    return bars;
  }
  async function paste() {
    try { for (const item of await navigator.clipboard.read()) { const type = item.types.find(t => t.startsWith('image/')); if (type) return loadImage(await item.getType(type)); }
      toast('No image on the clipboard'); } catch (e) { toast('Clipboard blocked here. Use Upload instead.'); }
  }
  /* A hidden tab slows a page's own timers to about one a minute; a Web Worker's are not slowed. Returns a stop function. */
  function steadyEvery(fn, ms) {
    try {
      const w = new Worker(URL.createObjectURL(new Blob(['onmessage=(e)=>setInterval(()=>postMessage(0),e.data)'], { type: 'text/javascript' })));
      w.onmessage = fn; w.postMessage(ms);
      return () => w.terminate();
    } catch (e) { const t = setInterval(fn, ms); return () => clearInterval(t); }
  }
  window.T58LiveRunning = () => !!live;
  const canCapture = () => !/Android|iPhone|iPad|Mobile/i.test(navigator.userAgent) && !!(navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia);
  async function startLive() {
    let stream; try { stream = await navigator.mediaDevices.getDisplayMedia({ video: true }); } catch (e) { return toast('Screen capture was not allowed'); }
    const video = document.createElement('video'); video.srcObject = stream; video.muted = true; await video.play();
    if (d.alerts) askNotify(true);
    const grab = () => {
      if (!video.videoWidth) return;
      const c = document.createElement('canvas'); c.width = video.videoWidth; c.height = video.videoHeight;
      const g = c.getContext('2d', { willReadFrequently: true }); g.drawImage(video, 0, 0);
      const same = scan && scan.live;
      scan = { kind: 'image', live: true, tf: d.profile.tf, canvas: c, data: g.getImageData(0, 0, c.width, c.height), end: Date.now(), cal: same ? scan.cal : [], calDecimals: same ? scan.calDecimals : 0, bias: same ? scan.bias : 0 };
      process(); runAlerts(); if (tab === 'scan' && !tap) render();
    };
    live = { stream, stopTimer: steadyEvery(grab, d.liveSeconds * 1000) };
    stream.getVideoTracks()[0].onended = stopLive; setTimeout(grab, 500); toast('Live watch on. It keeps running while the app is open.');
  }
  function stopLive() { if (!live) return; live.stopTimer(); live.stream.getTracks().forEach(t => t.stop()); live = null; render(); }

  /* ---------- alerts ---------- */
  const native = () => window.AndroidApp;
  const notifyState = () => native() ? 'granted' : !('Notification' in window) ? 'unsupported' : Notification.permission;
  async function askNotify(quiet) {
    if (native()) return;
    if (!('Notification' in window)) return quiet || toast('This browser has no notifications. On iPhone, add to Home Screen first.');
    const p = await Notification.requestPermission(); if (!quiet) { toast(p === 'granted' ? 'Notifications on' : 'Notifications are blocked in your browser settings'); render(); }
  }
  let audio = null;
  function beep() {
    if (!d.sound) return;
    try { audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      [0, 0.18].forEach((at, i) => { const o = audio.createOscillator(), g = audio.createGain(); o.frequency.value = i ? 1175 : 880; o.connect(g); g.connect(audio.destination);
        g.gain.setValueAtTime(0.18, audio.currentTime + at); g.gain.exponentialRampToValueAtTime(0.001, audio.currentTime + at + 0.16); o.start(audio.currentTime + at); o.stop(audio.currentTime + at + 0.17); });
    } catch (e) { /* no audio on this device */ }
  }
  function notify(title, body) {
    toast(`${title} — ${body}`); beep(); if (navigator.vibrate) navigator.vibrate([150, 80, 150]);
    if (native()) native().notify(title, body);
    else if (notifyState() === 'granted') {
      const o = { body, icon: 'icons/icon-192.png', badge: 'icons/icon-192.png', tag: title, renotify: true };
      if (location.protocol.startsWith('http') && navigator.serviceWorker) navigator.serviceWorker.ready.then(r => r.showNotification(title, o));
      else new Notification(title, o);
    }
    if (d.email.on) T.alerts.email(d, title, body).catch(e => toast('Email not sent: ' + e.message));
    if (d.push.on) T.push.send(d, title, body).catch(e => toast('Push not sent: ' + e.message));
  }
  function runAlerts() {
    if (!d.alerts || !scan || !scan.result || scan.demo || Math.abs(Date.now() - scan.end) > 15 * 60e3) return;
    const events = T.alerts.check(d, { results: scan.result.results, inst: d.profile.instrument, price: pricer(), bars: scan.bars, now: scan.end });
    commit();
    const stop = S.today(Date.now()).stop;
    events.forEach(e => notify(e.title, stop ? `${e.body} · ${stop}` : e.body));
  }

  /* ---------- chart ---------- */
  function paint() {
    const cv = $('#chart'); if (!cv || !scan) return;
    const g = cv.getContext('2d'), r = scan.result;
    let map;
    if (scan.kind === 'image') {
      cv.width = scan.canvas.width; cv.height = scan.canvas.height; g.drawImage(scan.canvas, 0, 0);
      const xs = scan.read.xs, H = cv.height;
      if (!r) { g.strokeStyle = '#e8c268'; g.lineWidth = Math.max(3, cv.width / 250); g.strokeRect(cv.width * d.crop.l, H * d.crop.t, cv.width * (1 - d.crop.l - d.crop.r), H * (1 - d.crop.t - d.crop.b)); return; }
      /* level pills sit just left of the price axis so the axis stays readable */
      /* every remembered candle has a screen x (off-screen ones too) and prices map back through the axis */
      const pr = scan.prep, sc = pr && pr.screen;
      map = { x: T.history.screenX(xs, scan.read.pitch, pr ? pr.offset : 0), y: pr && pr.mode !== 'screen' && sc ? (p) => H - (p - sc.b) / sc.m : (v) => H - v,
        top: H * d.crop.t, bottom: H * (1 - d.crop.b), left: cv.width * d.crop.l, right: cv.width * (1 - d.crop.r), unit: cv.width / Math.min(1100, Math.max(440, cv.width / 2.2)), price: pricer() };
    } else {
      const dpr = Math.min(3, window.devicePixelRatio || 1), cw = $('#wrap').clientWidth || 360, ch = Math.round(Math.min(560, Math.max(340, innerHeight * 0.55)));
      const zoom = $('#wrap').classList.contains('zoom') ? 2.2 : 1, W = cw * zoom;
      cv.width = Math.round(W * dpr); cv.height = Math.round(ch * dpr); cv.style.width = W + 'px'; cv.style.height = ch + 'px';
      g.fillStyle = '#0d0f16'; g.fillRect(0, 0, cv.width, cv.height);
      const bars = scan.bars, show = Math.max(60, Math.min(160, Math.floor(W / 4.5))), from = Math.max(0, bars.length - show), shown = bars.slice(from);
      const p = r && r.E.plan, ys = shown.flatMap(b => [b.h, b.l]).concat(p ? [p.stop, p.target] : []);
      const hi = Math.max(...ys), lo = Math.min(...ys), y = (v) => (20 + (hi - v) / ((hi - lo) || 1) * (ch - 40)) * dpr, step = (W - 12) / (shown.length + 8);
      const x = (i) => (6 + (i - from + 0.5) * step) * dpr, px = (v) => Math.round(v);
      shown.forEach((b, k) => { const i = from + k, col = b.c >= b.o ? '#26a69a' : '#ef5350', bw = Math.max(1, px(step * 0.66 * dpr)), ww = Math.max(1, px(dpr)); g.fillStyle = col;
        g.fillRect(px(x(i) - ww / 2), px(y(b.h)), ww, px(y(b.l) - y(b.h))); g.fillRect(px(x(i) - bw / 2), px(y(Math.max(b.o, b.c))), bw, Math.max(1, px(Math.abs(y(b.o) - y(b.c))))); });
      map = { x, y, right: cv.width - 4 * dpr, unit: dpr, price: pricer() };
    }
    if (r) T.overlay.draw(g, T.overlay.build(r.A, r.E, d, map));
  }
  /* ---------- views ---------- */
  const chips = (act, opts, cur) => `<div class="chips">${opts.map(([v, l]) => `<button data-act="${act}" data-v="${v}" class="${String(v) === String(cur) ? 'on' : ''}">${esc(l)}</button>`).join('')}</div>`;
  function dtrCard() {
    const inst = d.profile.instrument, K = T.dtr.context(d.dtr, inst, Date.now()), m = K.macro;
    const head = (n, done, title) => `<div class="dstep ${done ? 'done' : ''}"><i>${done ? '✓' : n}</i><b>${title}</b></div>`;
    const phases = chips('dtr-h4', [['auto', 'Auto'], ...Object.entries(T.dtr.PHASES)], K.h4 && K.h4.source === 'your call' ? K.h4.phase : 'auto');
    return `<div class="card feature"><h2>DTR · ${esc(inst)}</h2>
      ${chips('inst', Object.keys(S.INSTRUMENTS).map(k => [k, k]), inst)}
      ${head(1, m && K.news, 'Macro and news (your call)')}
      ${chips('dtr-dir', [[1, 'Bullish'], [-1, 'Bearish'], [0, 'Unclear']], m ? m.dir : 0)}
      ${m ? chips('dtr-strength', [['strong', 'Strong bias'], ['weak', 'Weak bias']], m.strength) +
        `<p class="mute">Today's news vs your bias</p>` + chips('dtr-news', [['support', 'Supports'], ['oppose', 'Opposes'], ['none', 'Nothing major']], K.news || '') +
        `<label>Thesis in one sentence<input data-thesis maxlength="140" value="${esc(m.note || '')}" placeholder="Why this direction?"></label>` : '<p class="mute">Gold view: further Fed tightening expected tends to pressure it; further easing tends to support it.</p>'}
      ${head(2, false, 'One screenshot: your M3 chart')}
      ${m ? `<button class="primary wide" data-act="dtr-scan" data-v="3">Scan M3 chart</button>
        <p class="mute" style="margin-top:8px">One screenshot is enough. Zoom out so it shows about 3 hours or more (60+ candles, 120 is better). The M30 midpoints and the H4 phase are read from that same chart.</p>` : '<p class="mute">Set the direction first.</p>'}
      <p class="mute" style="margin-top:10px">Entry style</p>${chips('dtr-entry', [['confirmed', 'Confirmed (beginner)'], ['direct', 'Direct (H4 active)']], d.dtr.entry)}
      ${m ? `<details style="margin-top:12px"><summary>Advanced</summary>
        <p class="mute">H4 phase: Auto estimates it from the last 4 hours. Pick one if you know better.</p>${phases}
        ${K.m30 && K.m30.areas.length ? `<p class="mute">Your own midpoints: ${K.m30.areas.map((z, i) => `<button class="pill" data-act="dtr-rm-mid" data-v="${i}">${z.mid.toFixed(2)} ✕</button>`).join(' ')}</p>` : ''}
        <div class="row nowrap"><input id="dtr-mid" type="number" inputmode="decimal" step="any" placeholder="Add an extra M30 midpoint price"><button data-act="dtr-add-mid">Add</button></div></details>` : ''}</div>`;
  }
  function contextCard() {
    if (isDTR()) return dtrCard();
    const p = d.profile, today = T.ny(Date.now()).day, saved = d.bias[p.instrument];
    const age = saved ? Math.round((Date.now() - saved.at) / 60e3) : null;
    const trend = d.orbTrend[p.instrument], td = T.tradeDay(Date.now());
    const daily = S.strategy().playbook ? `<p class="mute" style="margin-top:10px">Yesterday's close vs its 20-day average (daily chart)</p>${chips('orbtrend', [[1, 'Above: longs'], [-1, 'Below: shorts'], [0, 'Equal']], trend && trend.day === td ? trend.dir : 'unset')}` : '';
    return `<div class="card"><h2>Before you scan</h2>
      <p class="mute">Instrument</p>${chips('inst', Object.keys(S.INSTRUMENTS).map(k => [k, k]), p.instrument)}
      <p class="mute" style="margin-top:10px">Timeframe on your chart</p>${chips('tf', TF, p.tf)}${daily}
      <div class="row between" style="margin-top:12px"><span class="mute">M15 bias: ${saved && age < 120 ? `<b class="${saved.dir === 1 ? 'LONG' : 'SHORT'}">${saved.dir === 1 ? 'Bullish' : 'Bearish'}</b> · ${age}m ago` : 'not scanned'}</span>
      <button class="sm ${d.newsOk === today ? 'primary' : ''}" data-act="news">${d.newsOk === today ? '✓ News is clear' : 'News is clear?'}</button></div></div>`;
  }
  /* countdowns in New York time */
  function sessions() {
    const orb = T.orbSettings(d.orb, d.profile.instrument), m = T.ny(Date.now()).min, o = +orb.open.slice(0, 2) * 60 + +orb.open.slice(3), st = S.strategy();
    const left = (at) => { const k = (at - m + 1440) % 1440; return k >= 60 ? `${Math.floor(k / 60)}h ${k % 60}m` : `${k}m`; };
    const open = T.inWindow(st, Date.now());
    const to = +st.to.slice(0, 2) * 60 + +st.to.slice(3), from = +st.from.slice(0, 2) * 60 + +st.from.slice(3);
    return `<div><span>${open ? 'Window closes' : 'Window opens'}</span><b class="${open ? 'LONG' : ''}">${left(open ? to : from)}</b></div>
      <div><span>London 03:00</span><b>${left(180)}</b></div><div><span>${m >= o && m < o + +orb.minutes ? 'ORB range ends' : 'NY open ' + orb.open}</span><b>${left(m >= o && m < o + +orb.minutes ? o + +orb.minutes : o)}</b></div>`;
  }
  function riskBanner() {
    const t = S.today(Date.now());
    return t.stop ? `<div class="card stopcard"><b>${t.stop}</b><p class="mute">${t.count} trades today, ${t.net >= 0 ? '+' : ''}${t.net.toFixed(1)}R. Close the chart and come back tomorrow.</p></div>`
      : `<p class="mute center">Today: ${t.count}/${d.limits.maxTrades || '∞'} trades · ${t.net >= 0 ? '+' : ''}${t.net.toFixed(1)}R (stop at −${d.limits.maxLossR}R)</p>`;
  }
  function ticket(E, P) {
    const p = E.plan, size = S.contracts(p, P && P.num), valid = E.verdict !== 'WAIT';
    if (!P) return `<div class="card"><h2>${valid ? 'Set prices to get your levels' : 'Plan on watch'}</h2><p>The price axis could not be read. Keep the price labels on the right of your screenshot, or tap two known levels on the chart.</p>
      <button class="primary wide" data-act="cal">Set prices</button></div>`;
    const row = (k, l, v, cls, sub) => `<button class="lvl ${k}" data-act="copy" data-v="${P(v)}"><span>${l}<small>${sub}</small></span><b class="${cls}">${P(v)}</b></button>`;
    const pts = (a, b) => P.fmt(Math.abs(P.num(a) - P.num(b)));
    return `<div class="card ticket"><h2>${valid ? `${E.verdict} trade ticket` : 'Plan on watch · not valid yet'}</h2>
      ${row('entry', 'ENTRY', p.entry, '', p.market ? 'price is here' : 'limit order')}
      ${row('sl', 'STOP LOSS', p.stop, 'SHORT', pts(p.entry, p.stop) + ' pts')}
      ${row('tp', 'TAKE PROFIT', p.target, 'LONG', pts(p.target, p.entry) + ' pts · 1:' + p.rr.toFixed(1))}
      <div class="plan"><div><span>SIZE</span><b>${size ? size.qty + ' ' + esc(d.profile.instrument) : '—'}</b></div><div><span>RISK</span><b>$${size ? Math.round(size.qty * size.per) : 0}</b></div>${p.partial == null ? '<div><span>EXIT</span><b>Target or 16:00</b></div>' : `<div><span>${p.beAt == null ? 'CLOSE 50% AT' : 'STOP TO ENTRY AT'}</span><b>${P(p.partial)}</b></div>`}</div>
      ${size && size.qty === 0 ? `<p class="SHORT" style="margin-top:8px">One contract risks $${Math.round(size.per)}, above your $${Math.round(size.budget)} limit. Skip it or use a micro.</p>` : ''}
      ${p.others && p.others.length ? `<p class="mute" style="margin-top:8px">Further liquidity targets: ${p.others.map(v => P(v)).join(' · ')}</p>` : ''}
      ${p.breakeven == null ? '' : `<p class="mute" style="margin-top:8px">Move stop to breakeven past ${P(p.breakeven)}.</p>`}
      <div class="grid" style="margin-top:12px"><button class="primary" data-act="arm">Alert me on these</button><button data-act="log">Save to journal</button>
      <button data-act="share">Share</button><button data-act="mail">Email me this</button></div></div>`;
  }
  function smcDash(r) {
    const bars = r.A.bars, now = bars[bars.length - 1].t, inst = d.profile.instrument, chartTf = +(scan.tf || d.profile.tf);
    const cls = (v) => v === 1 ? 'LONG' : v === -1 ? 'SHORT' : 'mute', dir = (v) => v === 1 ? 'Bullish' : v === -1 ? 'Bearish' : 'Neutral';
    const line = (tf, c, a, b) => `<div class="row between level"><span>${tf}</span><b class="${c}">${a}</b><span class="mute">${b}</span></div>`;
    const ctx = T.htfContext(bars);
    let h = [['Weekly', ctx.weekly], ['Daily', ctx.daily]].map(([n, c]) => c ? line(n, cls(c.dir), dir(c.dir), c.text) : line(n, 'mute', '—', 'Not enough history on screen')).join('');
    for (const [name, mins] of [['H4', 240], ['M15', 15], ['M1', 1]]) {
      let s = null, note = '';
      if (mins >= chartTf && mins % chartTf === 0) { const agg = mins === chartTf ? bars : T.aggregate(bars, mins); if (agg.length >= 30) s = T.structure(agg); }
      const saved = (d.tfRead[inst] || {})[mins];
      if (!s && saved && Math.abs(now - saved.at) < Math.max(2 * 3600e3, mins * 3 * 60e3)) { s = saved; note = ' · saved scan'; }
      h += s ? line(name, cls(s.bias), dir(s.bias), T.stage(s.bias, s.streak) + note) : line(name, 'mute', '—', `Scan your ${name} chart`);
    }
    return `<div class="card"><h2>SMC dashboard</h2>${h}</div>`;
  }
  function readCards(r, P) {
    const A = r.A, E = r.E, n = A.bars.length, last = A.bars[n - 1], v = last.c;
    const trend = (a) => a == null ? '—' : v > a ? '<b class="LONG">above</b>' : '<b class="SHORT">below</b>';
    const rv = A.rsi[n - 1], atr = A.atr[n - 1];
    let h = `<div class="card"><h2>Market read</h2><div class="plan">
      <div><span>STRUCTURE</span><b class="${A.main.bias === 1 ? 'LONG' : A.main.bias === -1 ? 'SHORT' : ''}">${A.main.bias === 1 ? 'Bullish' : A.main.bias === -1 ? 'Bearish' : 'Flat'}</b></div>
      <div><span>RSI 14</span><b>${rv == null ? '—' : Math.round(rv)}</b></div><div><span>ATR</span><b>${P && atr ? P.fmt(atr * P.pixel) : '—'}</b></div>
      <div><span>20 EMA</span>${trend(A.ema20[n - 1])}</div><div><span>50 EMA</span>${trend(A.ema50[n - 1])}</div><div><span>200 EMA</span>${trend(A.ema200[n - 1])}</div></div></div>`;
    if (P) {
      const lv = {}; for (const l of A.liq.levels) if (l.taken == null) lv[l.name] = l.price;
      if (E.orb) { lv['OR high'] = E.orb.high; lv['OR low'] = E.orb.low; }
      const rows = Object.entries(lv).sort((a, b) => b[1] - a[1]);
      h += smcDash(r);
      if (rows.length) h += `<div class="card"><h2>Key levels</h2>${rows.map(([name, x]) => { const dist = P.num(x) - P.num(v);
        return `<div class="row between level"><span>${esc(name)}</span><span><b>${P(x)}</b> <span class="mute">${dist >= 0 ? '▲' : '▼'} ${P.fmt(Math.abs(dist))}</span></span><button class="sm ghost" data-act="level-alert" data-v="${P(x)}:${dist >= 0 ? 'above' : 'below'}:${esc(name)}">🔔</button></div>`; }).join('')}</div>`;
    }
    return h;
  }
  /* Inside the T58 Quant Engine (window.T58_HOST) the Android app downloads from the same address; standalone it still comes from GitHub Actions */
  function androidInstallHtml() {
    const h = window.T58_HOST;
    if (h && h.apk && h.apkUrl) return `<a class="btn sm" href="${esc(h.apkUrl)}" download>Download the Android app (APK)</a> then open it on your phone. Start the floating scanner from the Scan tab.`;
    if (h && h.releasesUrl) return `<a href="${esc(h.releasesUrl)}" target="_blank" rel="noopener">Get the Android app from the latest release</a>, or see the Android page in the Quant Engine.`;
    return 'GitHub → Actions → Build Android APK → download and install.';
  }
  /* Android app only: start and stop the floating scanner from inside the app */
  function scannerCard() {
    const n = native(); if (!n || !n.startScanner) return '';
    const on = n.isScanning();
    return `<div class="card scanner ${on ? 'on' : ''}"><div class="pulse"><i></i></div><div class="grow"><b>Floating scanner</b><small>${on ? 'Running. Open your chart and tap the bubble.' : 'Reads your chart over any app and alerts you.'}</small></div>
      <button class="sm ${on ? 'danger' : 'primary'}" data-act="${on ? 'scanner-stop' : 'scanner-start'}">${on ? 'Stop' : 'Start'}</button></div>`;
  }
  function scanView() {
    const st = S.strategy();
    if (!scan) return `<h1>${d.profile.name ? 'Ready, ' + esc(d.profile.name) : 'Scan any chart'}</h1>
      ${scannerCard()}
      <div class="plan clockbar" id="sessions">${sessions()}</div>
      ${isDTR() ? dtrCard() : ''}
      <button class="hero primary" data-act="upload">Scan a chart screenshot<small>TradingView, AlphaTrader, MT5, any candlestick chart</small></button>
      <div class="grid" style="margin-bottom:12px"><button data-act="paste">Paste screenshot</button>
      ${canCapture() ? '<button data-act="live">Watch screen live</button>' : '<button data-act="demo">Try the demo</button>'}
      <button data-act="csv">Import price CSV</button>${canCapture() ? '<button data-act="demo">Try the demo</button>' : '<button data-act="help">How it works</button>'}</div>
      ${riskBanner()}
      <div class="card"><div class="row between"><div><h2>Active strategy</h2><b>${esc(st.name)}</b></div><button class="sm" data-act="go" data-v="strategies">Change</button></div></div>
      ${isDTR() ? '' : contextCard()}
      ${d.email.on ? '' : '<button class="wide promo" data-act="go" data-v="alerts">Set up email alerts · 5 minutes</button>'}
      <div class="card"><details><summary>Position size calculator</summary><div class="grid" style="margin-top:10px"><label>Entry<input id="c-entry" type="number" inputmode="decimal" step="any"></label><label>Stop<input id="c-stop" type="number" inputmode="decimal" step="any"></label></div><p id="c-out" class="mute">Uses your account, risk % and ${esc(d.profile.instrument)} point value.</p></details></div>`;
    const r = scan.result, E = r && r.E, P = pricer();
    let h = `<div class="row between" style="margin-bottom:10px"><button class="sm ghost" data-act="clear">← New scan</button>${live ? '<button class="sm danger" data-act="stop">● Stop live watch</button>' : `<span class="badge">${esc(scan.label || (scan.kind === 'image' ? scan.read.bars.length + ' on screen' + (scan.prep && scan.prep.mode !== 'screen' ? ' · ' + scan.bars.length + ' remembered' : '') : ''))}</span>`}</div>`;
    if (S.today(Date.now()).stop) h += riskBanner();
    if (scan.error) h += `<div class="card"><div class="verdict"><b class="WAIT">WAIT</b></div><p style="margin-top:8px">${esc(scan.error)}</p>${scan.mismatch ?
      `<div class="grid" style="margin-top:12px">${scan.mismatch.suggest ? `<button class="primary" data-act="inst" data-v="${scan.mismatch.suggest}">Switch to ${scan.mismatch.suggest}</button>` : ''}<button data-act="accept-inst">It is ${esc(d.profile.instrument)}</button></div>` : ''}</div>`;
    else {
      h += `<div class="card head ${E.verdict}-card"><div class="verdict"><b class="${E.verdict}">${E.verdict}</b><span class="badge">${E.grade ? 'Grade ' + E.grade : E.passed + '/' + E.total + ' rules'}</span></div>
        <div class="meter"><i style="width:${E.total ? E.passed / E.total * 100 : 0}%"></i></div>
        <p>${esc(E.reason)}</p><p class="mute" style="margin-top:6px">${esc(st.name)} · ${esc(E.phase)}${E.tag ? ' · ' + esc(E.tag) : ''}</p>
        ${E.change ? `<p class="change"><b>${esc(E.change.from)} → ${esc(E.change.to)}</b> · ${esc(E.change.why)}</p>` : ''}
        ${scan.prep && scan.prep.note ? `<p class="note">${esc(scan.prep.note)}</p>` : ''}</div>`;
      if (E.plan) h += ticket(E, P);
      if (E.verdict === 'WAIT' && T.knowledge.titlesFor(E, d.profile.instrument).length) h += '<div class="card"><details data-notes><summary>Why wait: from your playbook</summary><div id="notes"></div></details></div>';
      else if (E.orb && P) h += `<div class="card"><h2>Opening range</h2><div class="plan two"><div><span>${E.orb.forming ? 'HIGH SO FAR' : 'BUY ABOVE'}</span><b class="LONG">${P(E.orb.high)}</b></div><div><span>${E.orb.forming ? 'LOW SO FAR' : 'SELL BELOW'}</span><b class="SHORT">${P(E.orb.low)}</b></div></div>
        ${E.orb.forming ? '' : `<button class="primary wide" data-act="orb-alerts">Alert me on the breakout</button>`}</div>`;
      if (P && scan.kind === 'image') { const s = scaleOf(), last = scan.bars[scan.bars.length - 1].c;
        h += `<p class="mute center">${s.manual ? 'Prices set by you' : `Price scale read from ${s.n} axis labels`} · last price <b>${P(last)}</b>. Check it matches your chart (read from pixels, so confirm levels on your platform before ordering).</p>`; }
    }
    h += `<div class="row between tools"><div class="seg"><button data-act="view" data-v="clean" class="${d.view !== 'full' ? 'on' : ''}">Strategy</button><button data-act="view" data-v="full" class="${d.view === 'full' ? 'on' : ''}">All layers</button></div>
      <div class="row"><button class="sm" data-act="zoom">Zoom</button>${scan.kind === 'image' ? '<button class="sm" data-act="cal">Set prices</button>' + (location.protocol === 'file:' ? '' : '<button class="sm" data-act="save-img">Save</button>') : ''}</div></div>
      <div class="chartwrap" id="wrap"><canvas id="chart"></canvas></div>`;
    if (E) h += readCards(r, P) + `<div class="card"><h2>Checklist</h2>${E.rules.map(x => `<div class="rule ${x.status}"><i>${{ pass: '✓', fail: '✕', wait: '…', na: '–' }[x.status]}</i><div>${esc(x.name)}${x.required ? '' : ' <span class="mute">(bonus)</span>'}<small>${esc(x.note)}</small></div></div>`).join('')}</div>`;
    h += contextCard() + (st.type === 'orb' || st.type === 'dtr' ? '' : `<div class="card"><h2>Bias override</h2>${chips('bias', [[0, 'Auto'], [1, 'Bullish'], [-1, 'Bearish']], scan.bias)}</div>`);
    if (scan.kind === 'image') {
      const sl = (k, l) => `<label>${l}<input type="range" min="0" max="0.45" step="0.01" value="${d.crop[k]}" data-crop="${k}"></label>`;
      h += `<div class="card"><details ${scan.error ? 'open' : ''}><summary>Reading looks off?</summary><p class="mute" style="margin:8px 0">Trim away price labels, menus and volume. The price labels are still read from the right edge.</p>
        <div class="grid">${sl('t', 'Top')}${sl('b', 'Bottom')}${sl('l', 'Left')}${sl('r', 'Right')}</div>
        <div class="row"><button class="sm" data-act="colors">Pick candle colors</button><button class="sm" data-act="autocolors">Auto colors</button></div></details></div>`;
    }
    return h;
  }
  function strategiesView() {
    if (editing) {
      const s = editing;
      return `<h1>${s.isNew ? 'New strategy' : 'Edit strategy'}</h1><div class="card">
        <label>Name<input id="s-name" value="${esc(s.name)}"></label>
        <div class="grid3"><label>Min R:R<input id="s-rr" type="number" step="0.5" min="1" value="${s.minRR}"></label><label>From (ET)<input id="s-from" type="time" value="${s.from}"></label><label>To (ET)<input id="s-to" type="time" value="${s.to}"></label></div></div>
        <div class="card"><h2>Rules</h2>${Object.entries(T.RULES).filter(([, r]) => !r.orb && !r.dtr).map(([k, r]) => `<label>${esc(r.name)} <span class="mute">· ${esc(r.hint)}</span><select data-rule="${k}">${[['off', 'Off'], ['req', 'Required'], ['bonus', 'Bonus (raises grade)']].map(([v, l]) => `<option value="${v}" ${(s.rules[k] || 'off') === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>`).join('')}</div>
        <div class="grid"><button data-act="cancel">Cancel</button><button class="primary" data-act="save-strategy">Save</button></div>`;
    }
    const names = { structure: 'Swing structure · BOS / CHoCH', internal: 'Internal structure', ob: 'Order blocks', fvg: 'Fair value gaps', liquidity: 'Liquidity · PDH/PDL · sweeps', sessions: 'Asia / London / NY sessions', fib: 'Fib 0.5 / 0.618 / 0.786', volume: 'Volume profile (CSV data only)' };
    const o = T.orbSettings(d.orb, d.profile.instrument), auto = d.orb.auto !== false, lock = auto ? 'disabled' : '';
    const pick = (k, l, opts, fixed) => `<label>${l}<select data-orb="${k}" ${fixed ? lock : ''}>${opts.map(([v, t]) => `<option value="${v}" ${String(o[k]) === String(v) ? 'selected' : ''}>${t}</option>`).join('')}</select></label>`;
    const orbSettings = `<label class="switch" style="margin-top:8px">Auto settings for ${esc(d.profile.instrument)}<input type="checkbox" data-orb="auto" ${auto ? 'checked' : ''}></label>
      <div class="grid" style="margin-top:12px"><label>Range starts (ET)<input type="time" data-orb="open" value="${o.open}" ${lock}></label>${pick('minutes', 'Range length', [[5, '5 min'], [15, '15 min'], [30, '30 min'], [60, '60 min']], true)}
      ${pick('targetR', 'Take profit', [[1, '1R'], [1.5, '1.5R'], [2, '2R'], [3, '3R']], true)}${pick('entry', 'Entry', [['close', 'Candle close'], ['break', 'Level touch']])}${pick('stop', 'Stop loss', [['range', 'Far side'], ['mid', 'Midpoint']])}</div>
      <label class="switch">Trade the second break if the first one fails<input type="checkbox" data-orb="second" ${o.second ? 'checked' : ''}></label>
      <p class="mute">Auto uses the starting points from public backtests. They are not proof of an edge: forward-test first.</p>
      <button class="sm wide" data-act="orb-reset">Reset ORB settings</button>`;
    return `<h1>Strategies</h1>${S.strategies().map(s => { const on = s.id === d.strategyId; return `<div class="card ${on ? 'active' : ''}"><b>${esc(s.name)}</b><p class="mute">${esc(s.desc || 'Custom strategy')}</p>
      <div class="row" style="margin-top:10px"><button class="sm ${on ? 'primary' : ''}" data-act="use" data-v="${esc(s.id)}">${on ? '✓ Active' : 'Use'}</button>
      ${on ? '' : `<button class="sm ${d.watchStrategies.includes(s.id) ? 'watching' : ''}" data-act="watch-st" data-v="${esc(s.id)}">${d.watchStrategies.includes(s.id) ? '🔔 Alerting' : '🔔 Alert me too'}</button>`}
      ${s.type ? '' : `<button class="sm" data-act="edit" data-v="${esc(s.id)}">${s.builtin ? 'Duplicate' : 'Edit'}</button>`}${s.builtin ? '' : `<button class="sm danger" data-act="del" data-v="${esc(s.id)}">Delete</button>`}</div>${s.type === 'orb' && !s.playbook && on ? orbSettings : ''}${s.playbook && on ? '<p class="mute" style="margin-top:10px">Set the daily trend on the Scan tab, then scan a 1, 3 or 5-minute NQ/MNQ chart between 09:45 and 11:00 ET.</p>' : ''}${s.type === 'dtr' && on ? '<p class="mute" style="margin-top:10px">Set macro and news, then scan one M3 chart on the Scan tab. Full rules are under Resources.</p>' : ''}</div>`; }).join('')}
      <button class="wide" style="margin-bottom:16px" data-act="new">+ Build a strategy</button>
      <div class="card"><h2>Chart layers</h2><p class="mute" style="margin-bottom:6px">Shown when the chart is set to “All layers”.</p>${Object.entries(names).map(([k, l]) => `<label class="switch">${l}<input type="checkbox" data-on="${k}" ${d.on[k] ? 'checked' : ''}></label>`).join('')}
      <label class="switch">Order blocks: bias-aligned only<input type="checkbox" data-set="obAligned" ${d.obAligned ? 'checked' : ''}></label>
      <label class="switch">Entry / SL / TP lines<input type="checkbox" data-set="showPlan" ${d.showPlan ? 'checked' : ''}></label></div>
      <div class="card"><h2>Indicators</h2>${d.indicators.map((i, n) => `<label class="switch"><span style="color:${esc(i.color)}">● ${esc(i.type.toUpperCase())} ${i.period}</span><span class="row"><button class="sm ghost danger" data-act="rm-ind" data-v="${n}">Remove</button><input type="checkbox" data-ind="${n}" ${i.on ? 'checked' : ''}></span></label>`).join('')}
      <div class="grid3" style="margin-top:12px"><label>Type<select id="i-type"><option value="ema">EMA</option><option value="sma">SMA</option><option value="bb">Bollinger</option><option value="donchian">Donchian</option></select></label><label>Length<input id="i-len" type="number" value="100" min="2" max="500"></label><label>Color<input id="i-col" type="color" value="#38bdf8"></label></div>
      <button class="wide" data-act="add-ind">+ Add indicator</button></div>`;
  }
  function alertsView() {
    const P = (x) => Number(x).toLocaleString('en-US', { maximumFractionDigits: 6 }), state = notifyState(), live = T.alerts.live(d), active = S.strategy().id;
    return `<h1>Alerts</h1>
      <div class="card"><h2>Notifications</h2>
      <label class="switch">Alerts on<input type="checkbox" data-set="alerts" ${d.alerts ? 'checked' : ''}></label>
      <label class="switch">Sound<input type="checkbox" data-set="sound" ${d.sound ? 'checked' : ''}></label>
      <label class="switch">Track entry, SL and TP of new setups<input type="checkbox" data-set="autoTrade" ${d.autoTrade ? 'checked' : ''}></label>
      <label class="switch">Heads-up when price is close to an entry<input type="checkbox" data-set="headsUp" ${d.headsUp !== false ? 'checked' : ''}></label>
      <div class="grid" style="margin-top:10px"><button data-act="notify-on">${state === 'granted' ? '✓ Allowed' : 'Allow notifications'}</button><button data-act="notify-test">Send test</button></div>
      <p class="mute" style="margin-top:10px">Alerts fire only while T58 can see your chart: the Android floating scanner on auto watch, or live watch on a computer. For alerts with your phone locked, use TradingView (steps below).</p></div>
      <div class="card ${live.length ? 'active' : ''}"><h2>Tracking${live.length ? ` <span class="badge ok">${live.length}</span>` : ''}</h2>
        ${live.length ? live.map(w => `<div class="watch"><div><b class="${w.dir === 1 ? 'LONG' : 'SHORT'}">${w.dir === 1 ? 'LONG' : 'SHORT'} ${esc(w.inst)}</b> <span class="badge">${w.stage === 'open' ? 'in trade' : 'waiting for entry'}</span>
          <small>${esc(w.sname || 'Manual')} · Entry ${P(w.entry)} · SL ${P(w.stop)} · TP ${P(w.target)}</small></div><button class="sm ghost danger" data-act="untrack" data-v="${w.id}" aria-label="Stop this alert">✕</button></div>`).join('') +
          (live.length > 1 ? '<button class="sm danger wide" data-act="untrack" data-v="">Stop all</button>' : '') : '<p class="mute">Nothing yet. Tap “Alert me on these” on a ticket, or turn on more strategies below.</p>'}</div>
      <div class="card"><h2>Strategies that alert you</h2><p class="mute" style="margin-bottom:6px">Each scan checks all of these on the same chart. Every setup is tracked separately.</p>
        ${S.strategies().map(s => `<label class="switch">${esc(s.name)}${s.id === active ? ' <span class="badge">active</span>' : ''}<input type="checkbox" data-watch="${esc(s.id)}" ${s.id === active || d.watchStrategies.includes(s.id) ? 'checked' : ''} ${s.id === active ? 'disabled' : ''}></label>`).join('')}</div>
      <div class="card"><h2>Price alert</h2><p class="mute">Instrument: ${esc(d.profile.instrument)}</p><div class="grid"><label>Price<input id="a-price" type="number" inputmode="decimal" step="any"></label><label>When price is<select id="a-cond"><option value="above">At or above</option><option value="below">At or below</option></select></label></div>
      <label>Note (optional)<input id="a-note" maxlength="60"></label><button class="primary wide" data-act="add-alert">+ Add alert</button>
      ${d.priceAlerts.length ? [...d.priceAlerts].reverse().map(a => `<div class="row between level"><span class="${a.active ? '' : 'mute'}">${esc(a.inst)} ${a.cond === 'above' ? '▲' : '▼'} <b>${P(a.level)}</b> <small class="mute">${esc(a.note)}${a.active ? '' : ' · triggered'}</small></span><button class="sm ghost danger" data-act="rm-alert" data-v="${a.id}">Remove</button></div>`).join('') : ''}</div>
      ${pushCard()}
      ${levelsCard()}
      ${T.guide.emailCard(d, esc)}
      ${d.alertLog.length ? `<div class="card"><h2>History <button class="sm ghost" data-act="clear-log">Clear</button></h2>${d.alertLog.slice(-25).reverse().map(a => `<div class="level"><b>${esc(a.title)}</b><small class="mute block">${new Date(a.at).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })} · ${esc(a.body)}</small></div>`).join('')}</div>` : ''}`;
  }
  /* ntfy: free push to the phone, works with T58 closed */
  function pushCard() {
    const p = d.push, has = T.push.valid(p.topic);
    return `<div class="card feature"><h2>Phone push alerts ${p.on && has ? '<span class="badge ok">On</span>' : ''}</h2>
      <p class="mute">Free, through the ntfy app. Alerts arrive as normal phone notifications, even with T58 closed.</p>
      <ol class="steps">
      ${T.guide.step(1, 'Install ntfy', 'Get <em>ntfy</em> from the Play Store or App Store and allow its notifications.')}
      ${T.guide.step(2, has ? 'Your private channel' : 'Create your private channel', has ? `<b class="mono">${esc(p.topic)}</b><span class="grid" style="margin-top:8px"><a class="btn sm" href="ntfy://ntfy.sh/${esc(p.topic)}">Open in ntfy</a><button class="sm" data-act="copy" data-v="${esc(p.topic)}">Copy name</button></span><span class="mute small">If “Open in ntfy” does nothing: in the ntfy app tap +, paste the name, Subscribe.</span>` :
        '<button class="primary wide" data-act="push-new">Create channel</button>')}
      ${T.guide.step(3, 'Turn it on and test', `<label class="switch">Send every alert to my phone<input type="checkbox" data-push="on" ${p.on ? 'checked' : ''} ${has ? '' : 'disabled'}></label><button class="wide" data-act="push-test" ${has ? '' : 'disabled'}>Send test push</button>`)}
      </ol>
      <p class="mute">The long random name is what keeps the channel private, so do not share it. Alerts carry only the setup text (instrument, side, prices).${has ? ' <button class="sm ghost" data-act="push-new">New name</button>' : ''}</p></div>`;
  }
  /* TradingView watches the levels on its servers, so this works with the phone locked */
  function levelsCard() {
    return `<div class="card"><h2>Entry alerts with your phone locked</h2>
      <p class="mute">T58 can only check prices while it sees your chart. To be told at your entry even with the screen off, let TradingView watch everything you are tracking.</p>
      <ol class="steps">
      ${T.guide.step(1, 'Copy the watchlist script', '<button class="wide" data-act="copy-file" data-v="tradingview/t58_watchlist_alerts.pine">Copy T58 Watchlist script</button>')}
      ${T.guide.step(2, 'Add it and paste your levels', 'Pine Editor → paste → <em>Add to chart</em>. Then paste your watchlist into its settings.<button class="primary wide" data-act="copy-watchlist">Copy my watchlist</button>')}
      ${T.guide.step(3, 'Create the alert', 'Alert clock → Condition <em>T58 Watchlist</em> → <em>Any alert() function call</em>. Tick <em>Notify in app</em> and <em>Send email</em>. Remake it when your list changes.' + (T.push.valid(d.push.topic) ? ` For ntfy too, tick <em>Webhook URL</em> and paste <b class="mono">${esc(T.push.link(d.push.topic))}</b>.` : ''))}
      </ol><p class="mute">TradingView's free plan limits script alerts; webhooks need a paid plan.</p></div>`;
  }
  function journalView() {
    const j = d.journal, done = j.filter(x => x.result), wins = done.filter(x => x.result === 'win'), losses = done.filter(x => x.result === 'loss');
    const R = (x) => x.result === 'win' ? x.rr : x.result === 'loss' ? -1 : 0, net = done.reduce((s, x) => s + R(x), 0);
    const by = {}; for (const x of done) { const k = by[x.strategy] || (by[x.strategy] = { n: 0, r: 0 }); k.n++; k.r += R(x); }
    const gross = wins.reduce((s, x) => s + x.rr, 0);
    return `<h1>Journal</h1>${riskBanner()}<div class="card"><div class="plan"><div><span>LOGGED</span><b>${j.length}</b></div><div><span>WIN RATE</span><b>${done.length ? Math.round(wins.length / done.length * 100) + '%' : '—'}</b></div><div><span>NET R</span><b>${done.length ? net.toFixed(1) : '—'}</b></div>
      <div><span>PER TRADE</span><b>${done.length ? (net / done.length).toFixed(2) + 'R' : '—'}</b></div><div><span>PROFIT FACTOR</span><b>${losses.length ? (gross / losses.length).toFixed(2) : '—'}</b></div><div><span>CLOSED</span><b>${done.length}</b></div></div>
      <p class="mute" style="margin-top:8px">Before fees and slippage.${done.length < 30 ? ' Under 30 closed trades is too few to judge a strategy.' : ''}</p>
      ${Object.entries(by).map(([k, v]) => `<div class="row between level"><span>${esc(k)}</span><span>${v.n} trades · <b class="${v.r >= 0 ? 'LONG' : 'SHORT'}">${v.r >= 0 ? '+' : ''}${v.r.toFixed(1)}R</b></span></div>`).join('')}
      ${j.length && location.protocol !== 'file:' ? '<button class="sm wide" data-act="export-csv">Export CSV</button>' : ''}</div>
      ${j.length ? [...j].reverse().map(x => `<div class="card"><div class="row between"><b class="${x.verdict}">${x.verdict} ${esc(x.inst)} · ${esc(tfName(x.tf))}</b><span class="mute">${new Date(x.at).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}</span></div>
      <p class="mute">${esc(x.strategy)} · 1:${x.rr.toFixed(1)}${x.entry ? ` · ${x.entry} / ${x.stop} / ${x.target}` : ''}</p>
      <div class="chips" style="margin-top:8px">${['win', 'loss', 'be'].map(v => `<button data-act="result" data-v="${x.at}:${v}" class="${x.result === v ? 'on' : ''}">${v === 'be' ? 'Breakeven' : v[0].toUpperCase() + v.slice(1)}</button>`).join('')}<button data-act="rm-log" data-v="${x.at}">Delete</button></div></div>`).join('') : '<div class="card mute">Save a setup from a scan and mark how it went. That is how you find out whether the strategy actually pays.</div>'}`;
  }
  function settingsView() {
    const p = d.profile, f = (k, l, type, extra = '') => `<label>${l}<input type="${type}" data-profile="${k}" value="${esc(p[k])}" ${extra}></label>`;
    const lim = (k, l) => `<label>${l}<input type="number" min="0" step="0.5" data-limit="${k}" value="${d.limits[k]}"></label>`;
    return `<h1>Settings</h1>
      <div class="card"><h2>You</h2>${f('name', 'Name', 'text')}<div class="grid">${f('account', 'Account size ($)', 'number', 'min="0"')}${f('riskPct', 'Risk per trade (%)', 'number', 'min="0" step="0.05"')}</div></div>
      <div class="card"><h2>Daily guardrails</h2><div class="grid">${lim('maxTrades', 'Max trades a day')}${lim('maxLossR', 'Max loss a day (R)')}</div><p class="mute">Counted from your journal. 0 turns a limit off.</p></div>
      <div class="card"><h2>News calendar</h2><p class="mute" style="margin-bottom:8px">Add CPI / NFP / FOMC days (blocks the day), or retail sales / core PCE with the release time (blocks until then, ET).</p>
      ${d.news.map((n, i) => `<div class="row between"><span>${esc(n.date)} · ${n.before ? 'until ' + esc(n.before) + ' ET' : 'all day'}</span><button class="sm ghost danger" data-act="rm-news" data-v="${i}">Remove</button></div>`).join('')}
      <div class="grid"><label>Date<input type="date" id="n-date"></label><label>Release time (optional)<input type="time" id="n-time"></label></div><button class="wide" data-act="add-news">+ Add news day</button></div>
      <div class="card"><h2>Engine</h2><label>Order block detection<select data-set="obMode"><option value="script" ${d.obMode === 'script' ? 'selected' : ''}>Match my SMC script</option><option value="classic" ${d.obMode === 'classic' ? 'selected' : ''}>Classic: impulse is the middle candle</option></select></label>
      <label>Watch interval (seconds)<input type="number" min="10" data-set="liveSeconds" value="${d.liveSeconds}"></label>
      <label class="switch">Refine order blocks (last candle only)<input type="checkbox" data-set="refine" ${d.refine ? 'checked' : ''}></label>
      <div class="row between" style="margin-top:10px"><span class="mute">Candle memory: ${Object.keys(d.hist || {}).length} chart(s). Keeps zoom and scroll from changing the read.</span><button class="sm" data-act="forget">Clear</button></div></div>
      <div class="card"><h2>Install</h2><p class="mute"><b>Android overlay on any app:</b> ${androidInstallHtml()}<br><b>Android web app:</b> browser menu → Install app, then Screenshot → Share → T58.<br><b>iPhone:</b> Safari → Share → Add to Home Screen. iPhone does not allow overlays.</p></div>
      <div class="card"><h2>Your data</h2><p class="mute" style="margin-bottom:10px">Stored only on this device. Screenshots are never uploaded. Backups include your email token.</p><div class="row">${location.protocol === 'file:' ? '' : '<button class="sm" data-act="export">Export backup</button>'}<button class="sm" data-act="import">Import backup</button><button class="sm danger" data-act="reset">Reset all</button></div></div>
      <p class="mute center">Analysis only. It never places orders. Not financial advice.</p>`;
  }
  const entry = (e) => `<details class="kb"><summary>${esc(e[1])}<small> · ${esc(e[0])}</small></summary><p>${esc(e[3])}</p></details>`;
  /* playbook entries are loaded only when opened or searched */
  function fillKB(box, pick) {
    box.innerHTML = '<p class="mute">Loading…</p>';
    T.knowledge.load().then(kb => { const list = pick(kb); box.innerHTML = list.length ? list.map(entry).join('') : '<p class="mute">No entry matches.</p>'; },
      (e) => { box.innerHTML = `<p class="mute">${esc(e.message)}</p>`; });
  }
  function kbSearch() { const q = $('#kb-q').value.trim(), box = $('#kb-out'); if (!q) { box.innerHTML = ''; return; } fillKB(box, kb => T.knowledge.search(kb, q)); }
  document.addEventListener('toggle', (e) => { if (e.target.matches && e.target.matches('[data-notes]') && e.target.open && scan && scan.result)
    fillKB($('#notes'), kb => T.knowledge.byTitle(kb, T.knowledge.titlesFor(scan.result.E, d.profile.instrument))); }, true);
  let kbWait = 0;
  document.addEventListener('input', (e) => { if (e.target.id === 'kb-q') { clearTimeout(kbWait); kbWait = setTimeout(() => { if ($('#kb-q')) kbSearch(); }, 250); } });
  function render() {
    const wrap = $('#wrap'), zoomed = wrap && wrap.classList.contains('zoom');
    view.innerHTML = { scan: scanView, resources: T.guide.resourcesView, strategies: strategiesView, alerts: alertsView, journal: journalView, settings: settingsView }[tab]();
    document.querySelectorAll('nav button').forEach(b => b.classList.toggle('on', b.dataset.tab === tab));
    if (tab === 'scan' && scan) { if (zoomed) $('#wrap').classList.add('zoom'); paint(); if (zoomed) $('#wrap').scrollLeft = $('#wrap').scrollWidth; }
  }
  /* script text is fetched ahead of the tap so the clipboard write happens inside the tap */
  const files = {};
  if (location.protocol.startsWith('http')) for (const p of ['tradingview/t58_smc_suite.pine', 'tradingview/t58_orb_alerts.pine', 'tradingview/t58_levels_alerts.pine', 'tradingview/t58_watchlist_alerts.pine'])
    fetch(p).then(r => r.ok ? r.text() : null).then(t => { if (t) files[p] = t; }).catch(() => {});
  function copyText(text, done) {
    const old = () => { const a = document.createElement('textarea'); a.value = text; document.body.appendChild(a); a.select();
      let ok = false; try { ok = document.execCommand('copy'); } catch (e) { /* not supported */ } a.remove(); toast(ok ? done : 'Copy was blocked by this browser'); };
    navigator.clipboard ? navigator.clipboard.writeText(text).then(() => toast(done), old) : old();
  }
  function download(name, href) { const a = document.createElement('a'); a.href = href; a.download = name; a.click(); }

  /* ---------- chart taps: price calibration and color picking ---------- */
  let tap = null;
  function chartTap(e) {
    if (!tap || e.target.id !== 'chart') return;
    const cv = e.target, r = cv.getBoundingClientRect(), x = (e.clientX - r.left) * cv.width / r.width, y = (e.clientY - r.top) * cv.height / r.height;
    if (tap.type === 'cal') {
      const raw = prompt('Price at the level you tapped:'), price = parseFloat(String(raw).replace(/,/g, ''));
      if (!Number.isFinite(price)) { tap = null; return toast('Cancelled'); }
      tap.points.push({ v: cv.height - y, p: price }); tap.decimals = Math.max(tap.decimals || 0, (String(raw).split('.')[1] || '').length);
      if (tap.points.length < 2) return toast('Now tap a second level, far from the first');
      const [a, b] = tap.points;
      if ((b.p - a.p) / (b.v - a.v) <= 0 || !Number.isFinite((b.p - a.p) / (b.v - a.v))) { tap = null; return toast('Those two do not fit: the higher point must have the higher price. Try again.'); }
      scan.cal = tap.points; scan.calDecimals = tap.decimals; scan.live = false; tap = null; process(); render(); toast('Prices set for this chart');
    } else {
      const px = scan.data.data, k = (Math.round(y) * cv.width + Math.round(x)) * 4, col = [px[k], px[k + 1], px[k + 2]];
      if (!tap.up) { tap.up = col; return toast('Now tap the body of a DOWN candle'); }
      d.colors = { up: tap.up, down: col }; tap = null; commit(); process(); render(); toast('Colors saved');
    }
  }
  const ticketText = () => { const E = scan.result.E, p = E.plan, P = pricer();
    return { title: `${E.verdict === 'WAIT' ? 'Watch' : E.verdict} ${d.profile.instrument}`, body: `Entry ${P(p.entry)} | SL ${P(p.stop)} | TP ${P(p.target)} | 1:${p.rr.toFixed(1)} | ${S.strategy().name}` }; };

  /* after a DTR setting changes, re-evaluate only an execution chart so a scan is never re-labelled */
  const refresh = () => { commit(); if (scan) process(); render(); };
  const actions = {
    upload: () => $('#file').click(), csv: () => $('#csv').click(), paste, demo, live: startLive, stop: stopLive,
    help: () => toast('Screenshot a chart with the price labels showing, then tap Scan.'),
    go: (v) => { tab = v; render(); }, clear: () => { stopLive(); scan = null; tap = null; render(); },
    inst: (v) => { S.setInstrument(v); process(); if (scan && !scan.demo) runAlerts(); render(); },
    'accept-inst': () => { S.acceptPrice(d.profile.instrument, scan.price); process(); runAlerts(); render(); },
    tf: (v) => { d.profile.tf = v; commit(); if (scan && scan.kind === 'image') { scan.tf = v; process(); } render(); },
    bias: (v) => { scan.bias = +v; process(); render(); },
    view: (v) => { d.view = v; commit(); render(); },
    news: () => { const t = T.ny(Date.now()).day; d.newsOk = d.newsOk === t ? null : t; commit(); process(); render(); },
    zoom: () => { const w = $('#wrap'); w.classList.toggle('zoom'); paint(); w.scrollLeft = w.scrollWidth; },
    cal: () => { tap = { type: 'cal', points: [] }; toast('Tap a price level on the chart'); $('#wrap').scrollIntoView({ behavior: 'smooth' }); },
    colors: () => { tap = { type: 'color' }; toast('Tap the body of an UP candle'); $('#wrap').scrollIntoView({ behavior: 'smooth' }); },
    autocolors: () => { d.colors = null; commit(); process(); render(); },
    'save-img': () => download('t58-scan.png', $('#chart').toDataURL('image/png')),
    copy: (v) => { navigator.clipboard ? navigator.clipboard.writeText(v).then(() => toast('Copied ' + v), () => toast(v)) : toast(v); },
    arm: () => { const P = pricer(), x = scan.result.results[0], last = P.num(scan.bars[scan.bars.length - 1].c);
      T.alerts.arm(d, { ...T.alerts.watchFrom(d.profile.instrument, x, x.E.plan, P, last, { tf: scan.tf || d.profile.tf }), manual: true });
      d.alerts = true; commit(); askNotify(true); toast(d.push.on ? 'Tracking entry, stop and target. Push goes to your phone when T58 sees it.' : 'Tracking entry, stop and target. For alerts with T58 closed, see Alerts.'); },
    share: () => { const t = ticketText(), text = `${t.title}: ${t.body}`; if (navigator.share) navigator.share({ text }).catch(() => {}); else actions.copy(text); },
    mail: () => { const t = ticketText(); toast('Sending…'); T.alerts.email(d, t.title, t.body).then(() => toast('Email sent'), e => toast(e.message)); },
    'orb-alerts': () => { const o = scan.result.E.orb, P = pricer(), inst = d.profile.instrument, st = S.strategy();
      const last = P.num(scan.bars[scan.bars.length - 1].c), group = inst + '|orb|' + T.tradeDay(Date.now());
      if (o.levels) for (const l of o.levels) T.alerts.arm(d, { inst, sid: st.id, sname: st.name, dir: l.dir, entry: P.num(l.entry), stop: P.num(l.stop), target: P.num(l.target), ref: last, group, confirm: o.confirm, manual: true });
      else { T.alerts.addPrice(d, inst, P.num(o.high), 'above', 'ORB breakout up'); T.alerts.addPrice(d, inst, P.num(o.low), 'below', 'ORB breakout down'); }
      d.alerts = true; commit(); askNotify(true); toast('Breakout alerts added'); },
    'level-alert': (v) => { const [level, cond, name] = v.split(':'); T.alerts.addPrice(d, d.profile.instrument, level, cond, name); d.alerts = true; commit(); askNotify(true); toast(`Alert added at ${level}`); },
    'add-alert': () => { const v = parseFloat($('#a-price').value); if (!Number.isFinite(v)) return toast('Enter a price');
      T.alerts.addPrice(d, d.profile.instrument, v, $('#a-cond').value, $('#a-note').value.trim()); d.alerts = true; commit(); askNotify(true); render(); },
    'rm-alert': (v) => { d.priceAlerts = d.priceAlerts.filter(a => a.id !== v); commit(); render(); },
    untrack: (v) => { v ? T.alerts.cancel(d, v) : T.alerts.cancelAll(d); commit(); render(); },
    'watch-st': (v) => { const on = d.watchStrategies.includes(v); d.watchStrategies = on ? d.watchStrategies.filter(x => x !== v) : d.watchStrategies.concat(v);
      commit(); process(); if (!on) askNotify(true); render(); },
    'clear-log': () => { d.alertLog = []; commit(); render(); },
    'copy-watchlist': () => { const t = T.alerts.tvLines(d); t ? copyText(t, 'Watchlist copied. Paste it into the T58 Watchlist script.') : toast('Nothing is being tracked yet'); },
    'scanner-start': () => native().startScanner(), 'scanner-stop': () => { native().stopScanner(); setTimeout(render, 500); },
    'notify-on': () => askNotify(false),
    'push-new': () => { if (T.push.valid(d.push.topic) && !confirm('Make a new channel name? You will need to subscribe to the new one in ntfy.')) return;
      d.push.topic = T.push.newTopic(); commit(); render(); toast('Channel created. Now open it in ntfy.'); },
    'push-test': () => { const was = d.push.on; d.push.on = true; T.push.send(d, 'test', 'Phone push is working.').then(() => toast('Test sent. It should arrive in ntfy within seconds.'), e => toast('Not sent: ' + e.message)).finally(() => { d.push.on = was; }); },
    forget: () => { T.history.forget(d); commit(); if (scan && scan.kind === 'image') process(); render(); toast('Remembered candles cleared'); },
    'notify-test': () => notify('T58 test', 'Notifications are working'),
    'mail-test': () => { toast('Sending…'); T.alerts.email(d, 'test', 'Email alerts are working.').then(() => { d.email.on = true; commit(); render(); toast('Sent. Email alerts are now on. Check your inbox.'); }, e => toast('Not confirmed: ' + e.message + '. Check your inbox.')); },
    'copy-script': () => { if (!d.email.token || d.email.token.length < 12) { d.email.token = T.guide.newToken(); commit(); }
      copyText(T.guide.code(d.email.token), 'Script copied. Now do step 2.'); },
    'copy-file': (v) => files[v] ? copyText(files[v], 'Script copied') : window.open('https://github.com/okmantz/T58-TRADE-ENGINE/blob/main/' + v, '_blank'),
    'dtr-dir': (v) => { const i = d.profile.instrument; if (+v === 0) delete d.dtr.macro[i]; else d.dtr.macro[i] = { strength: 'strong', note: '', ...d.dtr.macro[i], dir: +v, at: Date.now() }; refresh(); },
    'dtr-strength': (v) => { d.dtr.macro[d.profile.instrument].strength = v; refresh(); },
    'dtr-news': (v) => { d.dtr.news[d.profile.instrument] = { day: T.ny(Date.now()).day, v }; refresh(); },
    'dtr-h4': (v) => { const i = d.profile.instrument; if (v === 'auto') { delete d.dtr.h4[i]; return refresh(); } d.dtr.h4[i] = { phase: v, dir: d.dtr.macro[i].dir, at: Date.now(), source: 'your call' }; refresh(); },
    'dtr-entry': (v) => { d.dtr.entry = v; refresh(); },
    'dtr-add-mid': () => { const v = parseFloat($('#dtr-mid').value), i = d.profile.instrument; if (!Number.isFinite(v)) return toast('Enter a price');
      const K = T.dtr.context(d.dtr, i, Date.now());
      d.dtr.m30[i] = { dir: K.dir, at: Date.now(), swings: K.m30 ? K.m30.swings : [], areas: (K.m30 ? K.m30.areas : []).concat({ mid: v, half: (S.strategy() && (['GC', 'MGC'].includes(i) ? 1.5 : ['NQ', 'MNQ'].includes(i) ? 10 : ['ES', 'MES'].includes(i) ? 2 : v * 0.0005)) }) }; refresh(); },
    'dtr-rm-mid': (v) => { d.dtr.m30[d.profile.instrument].areas.splice(+v, 1); refresh(); },
    /* set the timeframe and open the file picker in one tap; a chart already loaded is not re-read as another timeframe */
    'dtr-scan': (v) => { d.profile.tf = v; commit(); $('#file').click(); },
    log: () => { const E = scan.result.E, p = E.plan, P = pricer();
      d.journal.push({ at: Date.now(), verdict: E.verdict, inst: d.profile.instrument, tf: scan.tf || d.profile.tf, strategy: S.strategy().name, rr: p.rr, entry: P && P(p.entry), stop: P && P(p.stop), target: P && P(p.target) });
      commit(); toast(S.today(Date.now()).stop || 'Saved to journal'); },
    result: (v) => { const [at, res] = v.split(':'), x = d.journal.find(j => j.at === +at); x.result = x.result === res ? null : res; commit(); render(); },
    'rm-log': (v) => { d.journal = d.journal.filter(j => j.at !== +v); commit(); render(); },
    'export-csv': () => { const cols = ['at', 'verdict', 'inst', 'tf', 'strategy', 'entry', 'stop', 'target', 'rr', 'result'];
      const q = (v) => { let s = String(v == null ? '' : v); if (/^[=+\-@]/.test(s)) s = "'" + s; return '"' + s.replace(/"/g, '""') + '"'; };
      download('t58-journal.csv', URL.createObjectURL(new Blob([[cols.join(',')].concat(d.journal.map(x => cols.map(k => q(k === 'at' ? new Date(x.at).toISOString() : x[k])).join(','))).join('\n')], { type: 'text/csv' }))); },
    orbtrend: (v) => { d.orbTrend[d.profile.instrument] = { day: T.tradeDay(Date.now()), dir: +v }; commit(); process(); render(); },
    'orb-reset': () => { d.orb = { ...T.ORB_DEFAULTS }; commit(); process(); render(); },
    use: (v) => { d.strategyId = v; commit(); process(); render(); },
    new: () => { editing = { id: 'c' + Date.now(), isNew: true, name: 'My strategy', rules: { trigger: 'req', zone: 'req', rr: 'req' }, minRR: 2, from: '02:00', to: '10:00' }; render(); },
    edit: (v) => { const s = S.strategies().find(s => s.id === v); editing = JSON.parse(JSON.stringify(s)); if (s.builtin) Object.assign(editing, { id: 'c' + Date.now(), builtin: false, isNew: true, name: s.name + ' (copy)', desc: '' }); render(); scrollTo(0, 0); },
    cancel: () => { editing = null; render(); },
    'save-strategy': () => {
      const rules = {}; document.querySelectorAll('[data-rule]').forEach(e => { if (e.value !== 'off') rules[e.dataset.rule] = e.value; });
      if (!Object.values(rules).includes('req')) return toast('Make at least one rule Required');
      const s = { id: editing.id, name: $('#s-name').value.trim() || 'My strategy', minRR: +$('#s-rr').value || 2, from: $('#s-from').value || '00:00', to: $('#s-to').value || '23:59', rules };
      d.custom = d.custom.filter(c => c.id !== s.id).concat(s); d.strategyId = s.id; editing = null; commit(); process(); render(); },
    del: (v) => { if (!confirm('Delete this strategy?')) return; d.custom = d.custom.filter(c => c.id !== v); d.watchStrategies = d.watchStrategies.filter(x => x !== v); if (d.strategyId === v) d.strategyId = 'm15pro'; commit(); process(); render(); },
    'add-ind': () => { const period = Math.max(2, Math.min(500, Math.round(+$('#i-len').value || 20))); d.indicators.push({ type: $('#i-type').value, period, color: $('#i-col').value, on: true }); commit(); render(); },
    'rm-ind': (v) => { d.indicators.splice(+v, 1); commit(); render(); },
    'add-news': () => { const date = $('#n-date').value; if (!date) return toast('Pick a date'); d.news.push({ date, before: $('#n-time').value || null }); d.news.sort((a, b) => a.date.localeCompare(b.date)); commit(); process(); render(); },
    'rm-news': (v) => { d.news.splice(+v, 1); commit(); process(); render(); },
    export: () => download('t58-backup.json', URL.createObjectURL(new Blob([JSON.stringify(d)], { type: 'application/json' }))),
    import: () => $('#backup').click(),
    reset: () => { if (confirm('Erase settings, strategies and journal?')) { d = S.reset(); scan = null; render(); } }
  };

  document.addEventListener('click', (e) => {
    const nav = e.target.closest('[data-tab]'); if (nav) { tab = nav.dataset.tab; editing = null; tap = null; render(); scrollTo(0, 0); return; }
    const b = e.target.closest('[data-act]'); if (b) { e.preventDefault(); actions[b.dataset.act](b.dataset.v); return; }
    chartTap(e);
  });
  document.addEventListener('input', (e) => {
    if (e.target.id !== 'c-entry' && e.target.id !== 'c-stop') return;
    const a = parseFloat($('#c-entry').value), b = parseFloat($('#c-stop').value);
    if (!Number.isFinite(a) || !Number.isFinite(b) || a === b) return;
    const size = S.contracts({ entry: a, stop: b }, (x) => x);
    $('#c-out').innerHTML = `<b>${size.qty} ${esc(d.profile.instrument)}</b> · risk $${Math.round(size.qty * size.per)} of $${Math.round(size.budget)} · $${Math.round(size.per)} per contract`;
  });
  document.addEventListener('change', (e) => {
    const t = e.target, val = t.type === 'checkbox' ? t.checked : t.value;
    if (t.id === 'file' && t.files[0]) { loadImage(t.files[0]); t.value = ''; }
    else if (t.id === 'csv' && t.files[0]) { t.files[0].text().then(x => { const bars = parseCSV(x); scan = { kind: 'data', label: bars.length + ' CSV candles', bars, bias: 0 };
      scan.tf = String(Math.max(1, Math.round(Math.min(...bars.slice(-20).slice(1).map((b, i) => b.t - bars.slice(-20)[i].t)) / 60e3)));
      scan.decimals = Math.min(6, Math.max(2, ...bars.slice(-50).map(b => (String(b.c).split('.')[1] || '').length))); process(); tab = 'scan'; render(); }).catch(err => toast(err.message)); t.value = ''; }
    else if (t.id === 'backup' && t.files[0]) { t.files[0].text().then(x => { const o = JSON.parse(x); if (!o.profile) throw 0; d = S.replace(o); render(); toast('Backup restored'); }).catch(() => toast('Not a T58 backup file')); t.value = ''; }
    else if (t.dataset.watch) { actions['watch-st'](t.dataset.watch); }
    else if (t.dataset.on) { d.on[t.dataset.on] = val; commit(); }
    else if (t.dataset.ind) { d.indicators[+t.dataset.ind].on = val; commit(); }
    else if (t.dataset.thesis !== undefined) { d.dtr.macro[d.profile.instrument].note = val.trim(); commit(); }
    else if (t.dataset.set) { d[t.dataset.set] = t.dataset.set === 'liveSeconds' ? Math.max(10, +val || 15) : val; commit(); process(); }
    else if (t.dataset.orb) { const k = t.dataset.orb;
      /* turning Auto off starts from the numbers you were just looking at */
      if (k === 'auto' && !val) d.orb = { ...T.orbSettings(d.orb, d.profile.instrument) };
      d.orb[k] = k === 'minutes' || k === 'targetR' ? +val : t.type === 'checkbox' ? val : val || d.orb[k]; commit(); process(); render(); }
    else if (t.dataset.limit) { d.limits[t.dataset.limit] = Math.max(0, +val || 0); commit(); }
    else if (t.dataset.push) { d.push[t.dataset.push] = val; commit(); render(); }
    else if (t.dataset.email) { d.email[t.dataset.email] = t.type === 'checkbox' ? val : val.trim(); commit(); }
    else if (t.dataset.profile) { const k = t.dataset.profile; d.profile[k] = t.type === 'number' ? Math.max(0, +val || 0) : val; commit(); }
    else if (t.dataset.crop) { d.crop[t.dataset.crop] = +val; commit(); process(); render(); }
  });
  /* the Android overlay writes settings too (saved bias, alerts, journal): pick them up on return */
  T.refresh = () => { d = S.load(); if (!tap && !editing && !(document.activeElement && /INPUT|SELECT/.test(document.activeElement.tagName))) render(); };
  document.addEventListener('visibilitychange', () => { if (!document.hidden) T.refresh(); });
  window.addEventListener('paste', (e) => { const f = [...e.clipboardData.files].find(f => f.type.startsWith('image/')); if (f) loadImage(f); });
  let width = innerWidth;
  window.addEventListener('resize', () => { if (innerWidth !== width) { width = innerWidth; if (tab === 'scan' && scan) paint(); } });
  const tick = () => { const t = new Date().toLocaleTimeString('en-US', { timeZone: 'America/New_York', hour: 'numeric', minute: '2-digit' });
    const open = T.inWindow(S.strategy(), Date.now());
    $('#clock').innerHTML = `<b>${t} ET</b><span class="${open ? 'LONG' : ''}">${open ? '● window open' : 'window closed'}</span>`;
    const s = $('#sessions'); if (s) s.innerHTML = sessions(); };
  setInterval(tick, 1000);

  /* Screenshot shared to the installed app (Android share sheet) */
  async function takeShared() {
    if (!location.search.includes('shared') || !window.caches) return;
    const c = await caches.open('t58-share'), r = await c.match('shared-image');
    if (r) { loadImage(await r.blob()); await c.delete('shared-image'); }
    history.replaceState(null, '', location.pathname);
  }
  if ('serviceWorker' in navigator && location.protocol.startsWith('http')) navigator.serviceWorker.register('sw.js');
  tick(); render(); takeShared();
})(window.T58);
