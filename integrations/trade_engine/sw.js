const CACHE = 't58-app-v9';
const FILES = ['./', 'index.html', 'styles.css', 'manifest.webmanifest', 'js/engine.js', 'js/strategy.js', 'js/dtr.js', 'js/guide.js', 'js/knowledge.js', 'knowledge/knowledge.js', 'js/vision.js', 'js/axis.js', 'js/overlay.js', 'js/history.js', 'js/store.js', 'js/alerts.js', 'js/push.js', 'js/app.js', 'icons/logo.png', 'tradingview/t58_smc_suite.pine', 'tradingview/t58_orb_alerts.pine', 'tradingview/t58_levels_alerts.pine', 'tradingview/t58_watchlist_alerts.pine', 'icons/icon-192.png', 'icons/icon-512.png', 'icons/icon-maskable-512.png', 'icons/apple-touch-icon.png'];
self.addEventListener('install', (e) => e.waitUntil(caches.open(CACHE).then(c => c.addAll(FILES)).then(() => self.skipWaiting())));
self.addEventListener('activate', (e) => e.waitUntil(caches.keys().then(k => Promise.all(k.filter(n => n.startsWith('t58-app') && n !== CACHE).map(n => caches.delete(n)))).then(() => self.clients.claim())));
self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: 'window' }).then(list => list.length ? list[0].focus() : self.clients.openWindow('./')));
});
self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method === 'POST' && url.pathname.endsWith('/share')) {
    e.respondWith((async () => {
      const file = (await e.request.formData()).get('image');
      if (file) await (await caches.open('t58-share')).put('shared-image', new Response(file));
      return Response.redirect('./?shared=1', 303);
    })());
    return;
  }
  if (e.request.method !== 'GET' || url.origin !== location.origin) return;
  /* network first so repo updates show up; cache for offline */
  e.respondWith(fetch(e.request).then(r => { if (r.ok) { const copy = r.clone(); caches.open(CACHE).then(c => c.put(e.request, copy)); } return r; })
    .catch(() => caches.match(e.request, { ignoreSearch: true })));
});
