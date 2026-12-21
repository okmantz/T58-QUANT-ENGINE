/* Keeps the Kalshi bot running while you use the rest of the app (2026-12-20).
 *
 * The bot runs inside the frame on /kalshi-bot, so opening another page used to destroy it. While it is running, other pages now open in a
 * full-screen frame on top of this one. The address is kept as /kalshi-bot#at=<page>, so Back works and a reload brings the bot back first.
 * When the bot is stopped, links behave normally. Sign-in / sign-out pages and downloads always navigate normally.
 */
(function () {
  'use strict';
  var bot = document.getElementById('t58-embedded-app');
  if (!bot) return;
  /* This page was opened inside another copy's overlay: never load a second bot, just return to the first. */
  try { if (window.parent !== window && window.parent.__t58Keepalive) { window.parent.__t58Keepalive.home(); return; } } catch (e) { /* cross-origin parent */ }
  bot.src = bot.getAttribute('data-src');

  var over = document.getElementById('t58-over'), frame = document.getElementById('t58-over-frame'), back = document.getElementById('t58-over-back');
  var HOME = location.pathname, homeTitle = document.title, shown = '';
  var SKIP = /^\/(logout|login|activate|license|static\/|kalshi-bot\/app|trade-engine\/(app|download))/;

  function running() {
    try { var k = bot.contentWindow.KQE; return !!(k && k.engine && k.engine.running); } catch (e) { return false; }
  }
  function wanted() {                                   /* the page named in the address bar, or '' */
    var m = /^#at=(.+)$/.exec(location.hash);
    if (!m) return '';
    try { var u = new URL(decodeURIComponent(m[1]), location.origin); return u.origin === location.origin && u.pathname !== HOME ? u.pathname + u.search + u.hash : ''; } catch (e) { return ''; }
  }
  function hashFor(path) { return HOME + location.search + '#at=' + encodeURIComponent(path); }
  function sync() {
    var path = wanted();
    if (!path) { over.style.display = 'none'; document.title = homeTitle; if (shown) { shown = ''; frame.contentWindow.location.replace('about:blank'); } return; }
    over.style.display = 'block';
    if (path !== shown) { shown = path; frame.contentWindow.location.replace(path); }
  }
  function open(path) { if (wanted() === path) return sync(); history.pushState(null, '', hashFor(path)); sync(); }
  function home() { if (wanted()) history.pushState(null, '', HOME + location.search); sync(); }

  /* the address to take over, or null to let the browser navigate as usual */
  function takeOver(href) {
    var u;
    try { u = new URL(href, location.href); } catch (e) { return null; }
    if (u.origin !== location.origin || SKIP.test(u.pathname) || u.pathname === HOME) return null;
    return u.pathname + u.search + u.hash;
  }

  document.addEventListener('click', function (e) {
    if (e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var a = e.target && e.target.closest && e.target.closest('a[href]');
    if (!a || a.hasAttribute('download') || (a.target && a.target !== '_self') || a.getAttribute('href').charAt(0) === '#') return;
    var path = takeOver(a.href);
    if (path && running()) { e.preventDefault(); open(path); }
  });
  /* buttons and shortcuts that set location.href (browsers with the Navigation API) */
  if (window.navigation && window.navigation.addEventListener) {
    window.navigation.addEventListener('navigate', function (e) {
      if (!e.cancelable || e.hashChange || e.formData || e.downloadRequest != null || (e.navigationType !== 'push' && e.navigationType !== 'replace')) return;
      if (e.destination.sameDocument) return;
      var path = takeOver(e.destination.url);
      if (path && running()) { e.preventDefault(); setTimeout(function () { open(path); }, 0); }
    });
  }

  frame.addEventListener('load', function () {
    if (!shown) return;
    var loc;
    try { loc = frame.contentWindow.location; if (loc.href === 'about:blank') return; } catch (e) { return; }
    if (loc.pathname === HOME) return home();
    if (SKIP.test(loc.pathname)) { location.assign(loc.pathname + loc.search); return; }     /* signed out: leave the shell */
    shown = loc.pathname + loc.search + loc.hash;
    history.replaceState(null, '', hashFor(shown));
    try { document.title = frame.contentWindow.document.title; } catch (e) { /* ignore */ }
  });

  back.addEventListener('click', home);
  window.addEventListener('popstate', sync);
  window.addEventListener('hashchange', sync);
  window.__t58Keepalive = { home: home };
  bot.addEventListener('load', sync);                   /* a reload on /kalshi-bot#at=... shows that page again, over the restarted bot */
})();
