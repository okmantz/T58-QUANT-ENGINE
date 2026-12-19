/* Your knowledge base inside the app: search, plus the entries that explain what is blocking the current call.
   The text (knowledge/knowledge.js, about 1.6 MB) is loaded the first time it is needed. */
(function (T) {
  'use strict';
  /* rule that is not met -> entry titles that explain it */
  const NOTES = {
    bias: ['Structure on M15 bias timeframe', 'Failure stale bias two hours'],
    aoi: ['Failure no sweep no trade', 'Order block with BOS strong POI'],
    sweep: ['Liquidity sweep vs breakout', 'Failure acceptance breakout shorted'],
    trigger: ['No entry without trigger', 'Failure sweep without CHoCH'],
    zone: ['No entry without zone', 'Failure zone too far 6 ATR'],
    rr: ['Failure target beyond nearer pool', 'Opposing liquidity target selection'],
    cost: ['Failure ignoring spread and costs', 'Stop sizing and position size'],
    window: ['Execution window M15 playbook', 'Failure session window outside hours'],
    news: ['Failure news spike sweep', 'Structure after news spike'],
    idm: ['Internal liquidity sweep IDM'],
    bos: ['Order block with BOS strong POI', 'Failure weak displacement break'],
    dtrMacro: ['Macro Is Direction Authority', 'Unclear Macro Means Wait'],
    dtrNews: ['WAIT Reason News Unmarked', 'Strong Bias Opposing News'],
    dtrDisp: ['M3 Displacement Definition'],
    dtrRetrace: ['WAIT Reason Not Retraced', 'Retracement To 0.50 Required'],
    dtrClose: ['WAIT Reason Stale Or Ran Signal', 'Confirmed Execution Default'],
    dtrRoom: ['WAIT Reason No Room To Target'],
    orbRange: ['ORB Definition Opening Range Breakout'],
    orbRisk: ['ORB Range Width And Risk Unit']
  };
  let loading = null;
  function load() {
    if (T.KB) return Promise.resolve(T.KB);
    return loading || (loading = new Promise((ok, bad) => {
      const s = document.createElement('script'); s.src = 'knowledge/knowledge.js';
      s.onload = () => ok(T.KB); s.onerror = () => { loading = null; s.remove(); bad(new Error('Knowledge base could not load')); };
      document.head.appendChild(s);
    }));
  }
  /* titles for the unmet required rules of a result, plus the tick value of the selected market */
  function titlesFor(E, inst) {
    const open = (E.rules || []).filter(r => r.required && r.status !== 'pass' && r.status !== 'na');
    const out = open.flatMap(r => NOTES[r.key] || []);
    if (/^(M?ES|M?NQ|M?GC|M?CL)$/.test(inst || '') && open.some(r => r.key === 'cost' || r.key === 'orbRisk')) out.push(inst + ' Slippage Cost in Sizing');
    return [...new Set(out)].slice(0, 4);
  }
  const byTitle = (kb, titles) => titles.map(t => kb.find(e => e[1] === t)).filter(Boolean);
  /* every word must appear; a hit in the title counts most, then keywords, then the text */
  function search(kb, q, max = 20) {
    const words = String(q).toLowerCase().split(/\s+/).filter(w => w.length > 1);
    if (!words.length) return [];
    const hits = [];
    for (const e of kb) {
      const t = e[1].toLowerCase(), k = e[2].toLowerCase(), body = e[3].toLowerCase();
      let score = 0;
      for (const w of words) { const s = (t.includes(w) ? 6 : 0) + (k.includes(w) ? 3 : 0) + (body.includes(w) ? 1 : 0); if (!s) { score = 0; break; } score += s; }
      if (score) hits.push([score, e]);
    }
    return hits.sort((a, b) => b[0] - a[0]).slice(0, max).map(h => h[1]);
  }
  T.knowledge = { NOTES, load, titlesFor, byTitle, search };
})(typeof window !== 'undefined' ? (window.T58 = window.T58 || {}) : (global.T58 = global.T58 || {}));
