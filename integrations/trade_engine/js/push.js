/* Phone push through ntfy (https://ntfy.sh), a free push service with an Android and iPhone app.
   T58 posts each alert to your own private topic; the ntfy app on your phone shows it as a
   notification, even with T58 closed. Nothing else is sent: only the alert's title and text. */
(function (T) {
  'use strict';
  const SERVER = 'https://ntfy.sh';
  /* a long random topic name is what keeps the channel private, so never shorten it */
  function newTopic() {
    const a = new Uint8Array(20);
    (typeof crypto !== 'undefined' && crypto.getRandomValues ? crypto.getRandomValues(a) : a.forEach((_, i) => { a[i] = Math.random() * 256; }));
    return 't58-' + Array.from(a, b => 'abcdefghijkmnpqrstuvwxyz23456789'[b % 32]).join('');
  }
  const valid = (t) => /^[A-Za-z0-9_-]{16,64}$/.test(t || '');
  const link = (topic) => SERVER + '/' + topic;
  /* priority: entry / stop / target alerts ring louder than general notes */
  function priorityOf(title) { return /STOP|TARGET|entry reached/i.test(title) ? 5 : /LONG|SHORT|above|below|breakout/i.test(title) ? 4 : 3; }
  function tagsOf(title) { return /SHORT|below|STOP/i.test(title) ? ['small_red_triangle_down'] : /LONG|above|TARGET/i.test(title) ? ['chart_with_upwards_trend'] : ['bell']; }
  /* JSON to the server root needs no custom headers, so the browser sends it without a preflight */
  async function send(d, title, body) {
    const p = d.push || {};
    if (!p.on) return false;
    if (!valid(p.topic)) throw new Error('Set up your push channel first');
    const r = await fetch(SERVER + '/', { method: 'POST', body: JSON.stringify({ topic: p.topic, title: 'T58 · ' + title, message: body, priority: priorityOf(title), tags: tagsOf(title) }) });
    if (!r.ok) throw new Error('Push service answered ' + r.status);
    return true;
  }
  T.push = { newTopic, valid, link, send, SERVER };
})(typeof window !== 'undefined' ? (window.T58 = window.T58 || {}) : (global.T58 = global.T58 || {}));
