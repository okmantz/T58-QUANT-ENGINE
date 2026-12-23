/* Keeps the Kalshi bot and the Trade Engine running while you use the rest of the app.
 *
 * Each of them runs inside a frame on its own page, so opening another page used to destroy it. While one is running, other pages now open in a
 * full-screen frame on top of it, and the OTHER app gets a frame of its own that is never unloaded. So both stay alive until the app is closed.
 * The address is kept as <first app page>#at=<page>, so Back works and a reload brings the running app back first.
 * When nothing is running, links behave normally. Sign-in / sign-out pages and downloads always navigate normally.
 */
(function () {
  'use strict';
  var bot = document.getElementById('t58-embedded-app');
  if (!bot) return;
  var APPS = { '/kalshi-bot': true, '/trade-engine': true };
  var HOME = location.pathname, OTHER = HOME === '/kalshi-bot' ? '/trade-engine' : '/kalshi-bot';

  /* Loaded inside another copy of this shell? */
  try {
    var outer = window.parent !== window && window.parent.__t58Keepalive;
    if (outer) {
      if (window.frameElement && window.frameElement.id === 't58-other-frame') { bot.src = bot.getAttribute('data-src'); return; }
      outer.route(location.pathname);                     /* never start a second copy of an app */
      return;
    }
  } catch (e) { /* cross-origin parent */ }
  bot.src = bot.getAttribute('data-src');

  var over = document.getElementById('t58-over'), frame = document.getElementById('t58-over-frame'), back = document.getElementById('t58-over-back');
  var other = document.getElementById('t58-other-frame');
  var homeTitle = document.title, shown = '', otherLoaded = false;
  var SKIP = /^\/(logout|login|activate|license|static\/|kalshi-bot\/app|trade-engine\/(app|download))/;

  function appRunning(win) {
    try {
      var el = win.document.getElementById('t58-embedded-app'), app = el && el.contentWindow;
      if (!app) return false;
      if (app.KQE) return !!(app.KQE.engine && app.KQE.engine.running);
      return !!(app.T58LiveRunning && app.T58LiveRunning());
    } catch (e) { return false; }
  }
  function running() { return appRunning(window) || (otherLoaded && appRunning(other.contentWindow)); }
  function wanted() {                                   /* the page named in the address bar, or '' */
    var m = /^#at=(.+)$/.exec(location.hash);
    if (!m) return '';
    try { var u = new URL(decodeURIComponent(m[1]), location.origin); return u.origin === location.origin && u.pathname !== HOME ? u.pathname + u.search + u.hash : ''; } catch (e) { return ''; }
  }
  function hashFor(path) { return HOME + location.search + '#at=' + encodeURIComponent(path); }
  function isOther(path) { return path.split(/[?#]/)[0] === OTHER; }
  function sync() {
    var path = wanted();
    over.style.display = path ? 'block' : 'none';
    if (!path) { document.title = homeTitle; return; }
    if (isOther(path)) {
      frame.style.display = 'none'; other.style.display = 'block';
      if (!otherLoaded) { otherLoaded = true; other.src = OTHER; }
    } else {
      other.style.display = 'none'; frame.style.display = 'block';
      if (path !== shown) { shown = path; frame.contentWindow.location.replace(path); }
    }
  }
  function open(path) { if (wanted() === path) return sync(); history.pushState(null, '', hashFor(path)); sync(); }
  function home() { if (wanted()) history.pushState(null, '', HOME + location.search); sync(); }
  function route(path) { return path === HOME ? home() : open(path); }

  /* the address to take over, or null to let the browser navigate as usual */
  function takeOver(win, href) {
    var u;
    try { u = new URL(href, win.location.href); } catch (e) { return null; }
    if (u.origin !== location.origin || SKIP.test(u.pathname)) return null;
    if (win === window) return !running() ? null : u.pathname === HOME ? HOME : u.pathname + u.search + u.hash;    /* a link to this page must not reload it and drop the connection */
    return APPS[u.pathname] ? u.pathname : null;        /* inside a frame only the two app pages need the shell */
  }

  /* intercept links and scripted navigations in the shell itself and in each frame it hosts */
  function watch(win) {
    var doc = win.document;
    if (doc.__t58Watched) return;
    doc.__t58Watched = true;
    doc.addEventListener('click', function (e) {
      if (e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      var a = e.target && e.target.closest && e.target.closest('a[href]');
      if (!a || a.hasAttribute('download') || (a.target && a.target !== '_self') || a.getAttribute('href').charAt(0) === '#') return;
      var path = takeOver(win, a.href);
      if (path) { e.preventDefault(); route(path); }
    });
    if (win.navigation && win.navigation.addEventListener) {
      win.navigation.addEventListener('navigate', function (e) {
        if (!e.cancelable || e.hashChange || e.formData || e.downloadRequest != null || (e.navigationType !== 'push' && e.navigationType !== 'replace')) return;
        if (e.destination.sameDocument) return;
        var path = takeOver(win, e.destination.url);
        if (path) { e.preventDefault(); setTimeout(function () { route(path); }, 0); }
      });
    }
  }
  watch(window);

  frame.addEventListener('load', function () {
    var loc;
    try { loc = frame.contentWindow.location; if (loc.href === 'about:blank') return; watch(frame.contentWindow); } catch (e) { return; }
    if (SKIP.test(loc.pathname)) { location.assign(loc.pathname + loc.search); return; }     /* signed out: leave the shell */
    if (APPS[loc.pathname]) return route(loc.pathname);
    shown = loc.pathname + loc.search + loc.hash;
    if (wanted() && !isOther(wanted())) history.replaceState(null, '', hashFor(shown));
    try { document.title = frame.contentWindow.document.title; } catch (e) { /* ignore */ }
  });
  other.addEventListener('load', function () { try { if (otherLoaded) watch(other.contentWindow); } catch (e) { /* ignore */ } });

  back.addEventListener('click', home);
  window.addEventListener('popstate', sync);
  window.addEventListener('hashchange', sync);
  /* closing or reloading the whole app is the one thing that stops them: ask first */
  window.addEventListener('beforeunload', function (e) { if (running()) { e.preventDefault(); e.returnValue = ''; } });
  window.__t58Keepalive = { home: home, route: route };
  bot.addEventListener('load', sync);                   /* a reload on <app>#at=... shows that page again, over the restarted app */
})();
