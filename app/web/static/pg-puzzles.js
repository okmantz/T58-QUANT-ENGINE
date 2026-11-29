/* Playground / Daily Puzzles: Infinite Maze, Daily chess puzzle (mate in 1-2, verified by the engine), Chart analyzer. Same set for everyone each day. */
(function () {
  var PG = window.PG, CH = PG.chess;
  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }
  function dayNum(s) { var p = s.split('-'); return Math.round(Date.UTC(+p[0], +p[1] - 1, +p[2]) / 864e5); }
  /* a streak counts consecutive days with something solved; key = store key holding {last, n} */
  function bumpStreak(key) {
    var t = PG.today(), s = PG.store.get(key, { last: '', n: 0 }); if (s.last === t) return s;
    s = { last: t, n: s.last && dayNum(t) - dayNum(s.last) === 1 ? s.n + 1 : 1 }; PG.store.set(key, s); return s;
  }
  function streakNow(key) { var s = PG.store.get(key, { last: '', n: 0 }); return s.last && dayNum(PG.today()) - dayNum(s.last) <= 1 ? s.n : 0; }
  /* mate puzzles generated offline by random engine play, then every one re-checked by the rules engine */
var P1 = ["3rkbnr/p4pp1/2n5/qpp4p/4PPb1/P7/1PP1N1PP/RNK2B1R b - - 0 1", "r3k2r/2p2ppp/6n1/pP2b3/2q3P1/2P1Pp1B/1P1K1P2/1RB5 b kq - 0 1", "r6r/p1pknppp/8/3bp3/4p2P/PP2Kn2/4NP2/R1B4q b - - 0 1", "r6r/p2k1p1p/2p5/3bpnP1/4pN2/PP3n2/4KP2/R1B4q b - - 0 1", "r4rk1/p4pp1/R1p3qp/1p1pB3/1PPP4/5P2/1P4PP/4QbK1 b - - 0 1", "rn1kr3/pb3Qp1/2p1p1N1/3pB2p/1b1P4/2p2P2/PP1N1KPP/R4B1R w - - 0 1", "r5nr/1pp1Bpkp/8/p3p3/7N/1P3q2/P1PQ1PPP/1R2KB1R w K - 0 1", "r3k1nr/pp3pp1/1b2p2p/1P6/P3PPq1/1P6/3Q2P1/2B1R2K b kq - 0 1", "1k3b1r/1ppr2pp/5p2/p2q1p2/8/1P2K3/P1P2P1P/5R1R b - - 0 1", "r1b2nk1/1pp3rp/2P4p/p7/P1Pqp2P/3p1P2/RP5K/1N4NR b - - 0 1", "r2qkb1r/2pnp1p1/pp2pn2/3p3p/3P4/2NBP3/PPPB1PPP/R2QK2R w KQkq h6 0 1", "r1b2b1r/pp2k1p1/2p1pn1p/5P2/3p2PK/3Pp2P/PP2q3/R1B2B1R b - - 0 1", "r1b3kr/pp2Bpp1/2p4p/1B1n2P1/8/1Pq1Pp1P/P4P2/R4KR1 b - - 0 1", "r3k2B/p1p5/2b3pp/1p3n1P/3P2P1/1B1KpP2/PPP2q2/R5N1 b - - 0 1", "r1b1kbnr/ppp2ppp/8/3pP3/Pn5q/6PP/1PPPP3/RNBQKBNR b KQkq - 0 1", "r1b1k3/1pn1r3/7p/p2p2p1/P2P1q1P/2PK4/2P2p2/1R3BNR b q - 0 1", "r1b2knr/1pp2ppp/3b4/pB1N4/5nPQ/4KP2/PPPB3P/R5NR w - - 0 1", "r1b1k3/2pn4/p3p1Np/3p1pp1/1KnP4/2P2P2/PP4PP/3q4 b - - 0 1", "r3kb1r/pQ1bpppp/2P4n/8/4P3/p1q5/P2N1PPP/R3KBNR w KQkq - 0 1", "rn2k1nr/ppp2pp1/8/4p2p/4P2q/N2P1b2/P1Pb3P/RQ3BKR b kq - 0 1", "r2qk2r/2pb1ppp/Qp2p3/3p1n2/p2n1P1P/K1P2N2/PP1N1PP1/R4B1R b kq - 0 1", "6kr/1pp2pp1/p1b1r3/3p4/3PqPKp/N1B4R/PPP2P2/R7 b - - 0 1", "6kr/1pp1r1p1/p1b2p2/3p4/3PqPKp/2B5/PPP2P1R/RN6 b - - 0 1", "r2k1r2/p2n3p/1pp2Pp1/P2p1Q2/2NP4/5p1N/1PP3q1/1RB1K1b1 b - - 0 1", "R3b1k1/1pp2ppp/8/1PP1p1B1/8/1K2nN2/1PP2PPP/8 w - - 0 1", "2r1kb1r/p1p1p2p/5p2/1p3n2/1P1nqp2/P4N2/1KP1PPPP/R4B1R b - - 0 1", "r3kb1r/pp3ppp/n7/2P1p3/7q/1PN1p2P/P1P1PP2/R2QKBNR b KQkq - 0 1", "2k2b1r/p1p1pp1p/6pn/1B1Q4/3P4/4P3/PPP2PPP/RNB1K1NR w KQ - 0 1", "rn1k3r/p3bp1p/4q3/1K4pP/2p1p1n1/8/PPPB4/RN6 b - - 0 1", "r1b3kr/1p3ppp/7n/p1B1Q3/6P1/2P1P3/P3KP1P/R4BNR w - - 0 1", "rn2kb1r/pp1b1ppp/2p1p2n/6q1/2pP4/4P2K/PPQ2PPP/RNB2BNR b kq - 0 1", "5k1r/rpp2ppp/2B5/5b1n/pb6/5NPP/PBP1KP2/R2Q1N1R w - - 0 1", "r3k2r/p1p5/7p/1PP1Pp2/3Pp2q/4P3/P1QB4/R4RK1 b - - 0 1", "4qb2/r1pbk1p1/1p2p2r/3p4/3PnPK1/P2Q3P/1PP1N1P1/R4R2 b - - 0 1", "rnb1k1nr/ppp2ppp/4p3/3p4/3b1P1q/1P6/P1PNPNP1/1RBQKB1R b Kkq - 0 1", "r1b2k1r/pp2n1pp/1qp1p1Q1/1B1pNp2/3P4/4P3/PPPB1PPP/R3K2R w KQ - 0 1", "r3kb1r/pppnppp1/8/1B1p1q1p/3PP3/6K1/PPP3PP/RNB3NR b kq - 0 1", "2b2rk1/1pp2pnp/rn1b1qQK/3p2p1/3P3P/2P1P1N1/PP3PP1/R1B4R b - - 0 1", "r1bqk1nr/ppp3pN/8/4p3/1bp1p2P/4P3/PP1BKPP1/R4B1R b kq h3 0 1", "rnb1kbnr/1pp3pp/p7/3pppq1/1P3P2/2N4P/P1PPP1P1/R1BQKB1R b KQkq f3 0 1"];
  var P2 = ["r3kbnr/p4pp1/2n5/qpp4p/4PPb1/P7/1PP1N1PP/RN1K1B1R b - - 0 1", "r1b2nk1/1pp2r1p/2P4p/p7/P1Pqp2P/3p1PK1/RP6/1N4NR b - - 0 1", "r1b1k3/2pn4/p3p1Np/3p1pp1/1K1P4/2P1nP2/PP4PP/3q4 b - - 0 1", "r1b1k3/2pn4/p3p1Np/K2p1pp1/3P4/2P1nP2/PP4PP/3q4 b - - 0 1", "Q1bk3r/p5pp/np1N1p2/2bPP3/3N4/6K1/PP4PP/2R4R w - - 0 1", "r1b1k2r/pp1n1ppp/2n1p3/1Kpp4/3P1P2/NP1BPN2/P1P3PP/R1B4R b kq - 0 1", "3rk2r/2p2p1p/1p2p2p/p3PP2/Pb1Nb1P1/8/2P4P/2RK1B1R b k - 0 1", "r2k3r/pp2qppp/2p1p2n/3p3K/1n1PPP1P/N2P4/PP3P2/R1B3NR b - - 0 1", "4k2N/1pP3pp/4Pp2/p7/2B5/4B3/PP1K1PPP/1N2n3 w - - 0 1", "5k2/1p3p2/7b/pn2p3/4p1r1/8/1PP1nP2/4K3 b - - 0 1", "7B/p3kp1p/2Q3p1/8/1r2p2P/R3K1P1/2P2P2/6NR w - - 0 1", "1rb2b2/Qp1n1kpr/8/2p2K1p/P3PB2/1PN2P1P/2P5/1R3BNR b - - 0 1", "r2k2nr/pp1b1p2/4p1p1/K2p3p/2pPPq2/7P/PPP2PP1/1R1Q1BNR b - - 0 1", "rnb2bnr/1p3pp1/3kp3/1Bp3qp/2KPp3/1P6/P1P2PPP/RN4NR b - - 0 1", "4k1r1/2p1qp2/4b3/3pQ3/2pP4/p1P5/Pr3PPP/1R4KR b - - 0 1"];

  /* ------------------------------------------------------------------ Infinite Maze */
  function makeMaze(n, seed) {
    var R = PG.rng(seed), W = [], i, j; for (i = 0; i < n * n; i++) W.push(15);   // bits: 1 N, 2 E, 4 S, 8 W
    var seen = new Uint8Array(n * n), stack = [0]; seen[0] = 1;
    var D = [[0, -1, 1, 4], [1, 0, 2, 8], [0, 1, 4, 1], [-1, 0, 8, 2]];
    while (stack.length) {
      var c = stack[stack.length - 1], x = c % n, y = (c / n) | 0, opts = [];
      D.forEach(function (d) { var nx = x + d[0], ny = y + d[1]; if (nx >= 0 && ny >= 0 && nx < n && ny < n && !seen[ny * n + nx]) opts.push(d); });
      if (!opts.length) { stack.pop(); continue; }
      var d = opts[Math.floor(R() * opts.length)], nc = (y + d[1]) * n + x + d[0]; W[c] &= ~d[2]; W[nc] &= ~d[3]; seen[nc] = 1; stack.push(nc);
    }
    for (j = 0; j < n * n * 0.04; j++) { var q = Math.floor(R() * n * n), dd = D[Math.floor(R() * 4)], qx = q % n + dd[0], qy = ((q / n) | 0) + dd[1]; if (qx >= 0 && qy >= 0 && qx < n && qy < n) { W[q] &= ~dd[2]; W[qy * n + qx] &= ~dd[3]; } }   // a few loops so it is not a pure tree
    return W;
  }
  var DIRS = [[0, -1, 1, 4], [1, 0, 2, 8], [0, 1, 4, 1], [-1, 0, 8, 2]];   // dx, dy, wall bit on this side, wall bit on the far side
  function mazeSolve(W, n) {   // shortest path from the top-left to the bottom-right cell (used to prove every level is solvable)
    var prev = new Int32Array(n * n).fill(-1), q = [0], h = 0; prev[0] = 0;
    while (h < q.length) { var c = q[h++], x = c % n, y = (c / n) | 0; if (c === n * n - 1) break; DIRS.forEach(function (d) { if (W[c] & d[2]) return; var nc = (y + d[1]) * n + x + d[0]; if (prev[nc] < 0) { prev[nc] = c; q.push(nc); } }); }
    if (prev[n * n - 1] < 0) return null; var out = [], c2 = n * n - 1; while (c2 !== 0) { out.push(c2); c2 = prev[c2]; } return out.reverse();
  }
  PG._test = PG._test || {}; PG._test.maze = { makeMaze: makeMaze, solve: mazeSolve };
  PG.register('puzzles', 'maze', {
    title: 'Infinite Maze', sub: 'Reach the glowing exit. Arrow keys or WASD (hold to glide), swipe to run down a corridor, or tap a spot to walk there. Every level is the same for everyone today and grows bigger.',
    mount: function (host) {
      var wrapEl = PG.el('div'); wrapEl.style.cssText = 'max-width:620px;margin:0 auto'; host.appendChild(wrapEl);
      var cv = PG.canvas(wrapEl, 1), ctx = cv.ctx, dead = false, walls = null, wallsFor = '';
      var level = 1, n, W, pos, vx, vy, queue = [], trail, t0, finished, fog = PG.store.get('maze-fog', false), moves = 0, held = null, holdT = 0, best = PG.store.get('maze-best', { level: 0 });
      var bar = PG.el('div', 'pg-bar'); host.appendChild(bar);
      var info = PG.el('span', 'pg-stat'), strk = PG.el('span', 'pg-stat'); bar.appendChild(info); bar.appendChild(strk);
      PG.seg(bar, [[false, 'Clear view'], [true, 'Fog of war']], fog, function (v) { fog = v; PG.store.set('maze-fog', v); });
      PG.button(bar, 'Restart level', function () { load(level); });
      var next = PG.button(bar, 'Next level', function () { load(level + 1); }, true); next.hidden = true;
      var msg = PG.el('div', 'pg-msg'); host.appendChild(msg);
      function load(l) { level = l; n = Math.min(7 + l * 2, 31); W = makeMaze(n, PG.dailySeed() * 100 + l); pos = 0; vx = .5; vy = .5; queue = []; trail = { 0: 1 }; t0 = performance.now(); finished = false; moves = 0; next.hidden = true; msg.textContent = ''; walls = null; stats(); }
      function stats() { info.innerHTML = 'Level <b>' + level + '</b> · ' + n + '×' + n + (best.level ? ' · best <b>' + best.level + '</b>' : ''); strk.innerHTML = 'Daily streak <b>' + streakNow('maze-streak') + '</b>'; }
      function open(c, d) { return !(W[c] & d[2]); }
      function step(d) {      // one cell in direction d, if the wall allows; the picture glides there, so the logic can run ahead of it
        if (finished) return false; var c = queue.length ? queue[queue.length - 1] : pos, x = c % n, y = (c / n) | 0; if (!open(c, d)) return false;
        var nc = (y + d[1]) * n + x + d[0]; queue.push(nc); return true;
      }
      function run(d) {       // swipe: keep going while the corridor has no side turn
        var k = 0, c = queue.length ? queue[queue.length - 1] : pos; while (k++ < 60 && step(d)) { c = queue[queue.length - 1]; var exits = 0; DIRS.forEach(function (e) { if (open(c, e)) exits++; }); if (exits !== 2 || c === n * n - 1) break; }
      }
      function arrive(c) { pos = c; trail[c] = 1; moves++; if (c === n * n - 1) done(); }
      function done() {
        finished = true; queue = []; var secs = (performance.now() - t0) / 1000; if (level > best.level) { best = { level: level }; PG.store.set('maze-best', best); } bumpStreak('maze-streak');
        msg.textContent = 'Level ' + level + ' cleared in ' + PG.fmtTime(secs) + ' with ' + moves + ' steps. Next one is ' + Math.min(7 + (level + 1) * 2, 31) + '×' + Math.min(7 + (level + 1) * 2, 31) + '.'; next.hidden = false; stats();
      }
      function bfs(from, to) {
        var prev = new Int32Array(n * n).fill(-1), q = [from], h = 0; prev[from] = from;
        while (h < q.length) { var c = q[h++]; if (c === to) break; var x = c % n, y = (c / n) | 0; DIRS.forEach(function (d) { if (!open(c, d)) return; var nc = (y + d[1]) * n + x + d[0]; if (prev[nc] < 0) { prev[nc] = c; q.push(nc); } }); }
        if (prev[to] < 0) return []; var out = [], c2 = to; while (c2 !== from) { out.push(c2); c2 = prev[c2]; } return out.reverse();
      }
      var down = null;
      cv.cv.addEventListener('pointerdown', function (e) { var p = cv.pos(e); down = { x: p.x, y: p.y, t: performance.now() }; try { cv.cv.setPointerCapture(e.pointerId); } catch (x) {} });
      cv.cv.addEventListener('pointerup', function (e) {
        if (!down || finished) { down = null; return; } var p = cv.pos(e), dx = p.x - down.x, dy = p.y - down.y; down = null;
        if (Math.hypot(dx, dy) > 22) { var d = Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? DIRS[1] : DIRS[3]) : (dy > 0 ? DIRS[2] : DIRS[0]); run(d); return; }
        var cs = cv.w / n, c = clamp(Math.floor(p.x / cs), 0, n - 1), r = clamp(Math.floor(p.y / cs), 0, n - 1), cur = queue.length ? queue[0] : pos; queue = (queue.length ? [queue[0]] : []).concat(bfs(cur, r * n + c));
      });
      cv.cv.addEventListener('pointercancel', function () { down = null; });
      var KEYS = { ArrowUp: 0, w: 0, ArrowRight: 1, d: 1, ArrowDown: 2, s: 2, ArrowLeft: 3, a: 3 };
      var off = PG.keyHandler(function (e) { if (e.ctrlKey || e.metaKey || e.altKey) return; var d = KEYS[e.key]; if (d === undefined) return; e.preventDefault(); if (!e.repeat) { held = d; holdT = 0; if (queue.length > 2) queue.length = 2; step(DIRS[d]); } });
      function ku(e) { if (KEYS[e.key] === held) held = null; } window.addEventListener('keyup', ku);
      function buildWalls() {
        var key = n + ':' + cv.w + ':' + level; if (walls && wallsFor === key) return; wallsFor = key; var dpr = cv.dpr, w = cv.w; walls = document.createElement('canvas'); walls.width = Math.round(w * dpr); walls.height = Math.round(cv.h * dpr);
        var g = walls.getContext('2d'), cs = w / n; g.setTransform(dpr, 0, 0, dpr, 0, 0); g.strokeStyle = '#5b87a8'; g.lineWidth = Math.max(1.5, cs * .08); g.lineCap = 'round'; g.beginPath();
        for (var i = 0; i < n * n; i++) { var x = i % n, y = (i / n) | 0, X = x * cs, Y = y * cs; if (W[i] & 1) { g.moveTo(X, Y); g.lineTo(X + cs, Y); } if (W[i] & 8) { g.moveTo(X, Y); g.lineTo(X, Y + cs); } if (x === n - 1 && (W[i] & 2)) { g.moveTo(X + cs, Y); g.lineTo(X + cs, Y + cs); } if (y === n - 1 && (W[i] & 4)) { g.moveTo(X, Y + cs); g.lineTo(X + cs, Y + cs); } }
        g.stroke();
      }
      load(1);
      var lp = PG.loop(function (dt, t) {
        if (dead) return;
        /* hold a key to keep gliding: refill the buffer as soon as the picture catches up */
        if (held !== null && !finished) { holdT += dt; if (queue.length < 2 && holdT > 0.12) step(DIRS[held]); }
        /* glide toward the next queued cell; faster when more cells are waiting so the picture never lags behind your fingers */
        var speed = (7 + queue.length * 5) * dt;
        if (queue.length) {
          var tc = queue[0], tx = (tc % n) + .5, ty = ((tc / n) | 0) + .5, ddx = tx - vx, ddy = ty - vy, dd = Math.hypot(ddx, ddy);
          if (dd <= speed) { vx = tx; vy = ty; arrive(queue.shift()); } else { vx += ddx / dd * speed; vy += ddy / dd * speed; }
        }
        buildWalls();
        var g = ctx, w = cv.w, cs = w / n, px = vx * cs, py = vy * cs;
        g.fillStyle = '#05080d'; g.fillRect(0, 0, w, cv.h);
        for (var i = 0; i < n * n; i++) if (trail[i]) { g.fillStyle = 'rgba(53,224,176,.10)'; g.fillRect((i % n) * cs, ((i / n) | 0) * cs, cs, cs); }
        var ex = (n - .5) * cs, pulse = 0.5 + 0.5 * Math.sin(t * 3); var gr = g.createRadialGradient(ex, ex, 1, ex, ex, cs * (1.1 + pulse * .4)); gr.addColorStop(0, 'rgba(245,184,61,.95)'); gr.addColorStop(1, 'rgba(245,184,61,0)'); g.fillStyle = gr; g.fillRect(ex - cs * 2, ex - cs * 2, cs * 4, cs * 4);
        g.drawImage(walls, 0, 0, w, cv.h);
        var pg = g.createRadialGradient(px, py, 1, px, py, cs * .9); pg.addColorStop(0, 'rgba(53,224,176,.7)'); pg.addColorStop(1, 'rgba(53,224,176,0)'); g.fillStyle = pg; g.fillRect(px - cs, py - cs, cs * 2, cs * 2);
        g.fillStyle = '#35e0b0'; g.beginPath(); g.arc(px, py, cs * .26, 0, 7); g.fill();
        if (fog && !finished) { var fg = g.createRadialGradient(px, py, cs * 1.6, px, py, cs * 4.2); fg.addColorStop(0, 'rgba(5,8,13,0)'); fg.addColorStop(1, 'rgba(5,8,13,.97)'); g.fillStyle = fg; g.fillRect(0, 0, w, cv.h); }
      });
      return { destroy: function () { dead = true; lp.stop(); off(); window.removeEventListener('keyup', ku); cv.destroy(); } };
    }
  });

  /* ------------------------------------------------------------------ Daily chess puzzle */
  PG.register('puzzles', 'chess', {
    title: 'Daily chess puzzle', sub: 'Three mating puzzles a day, the same for everyone. Find the move that forces checkmate in the number of moves shown.',
    mount: function (host) {
      var R = PG.rng(PG.dailySeed() * 7 + 3), pick = function (arr, k) { var c = arr.slice(), o = []; while (o.length < k && c.length) o.push(c.splice(Math.floor(R() * c.length), 1)[0]); return o; };
      var set = pick(P1, 2).map(function (f) { return { fen: f, n: 1 }; }).concat(pick(P2, 1).map(function (f) { return { fen: f, n: 2 }; }));
      set = set.filter(function (p) { try { return CH.mateMoves(CH.fromFEN(p.fen), p.n).length > 0; } catch (e) { return false; } });
      var day = PG.store.get('puzzle-day', { date: '', solved: [] }); if (day.date !== PG.today()) day = { date: PG.today(), solved: [] };
      var idx = 0, st, remaining, tries, last = null, locked = false, dead = false, timer = 0;
      var tabs = PG.el('div', 'pg-seg'); host.appendChild(tabs);
      var row = PG.el('div', 'pg-row'); host.appendChild(row); var left = PG.el('div', 'pg-grow'), side = PG.el('div', 'pg-side'); row.appendChild(left); row.appendChild(side);
      var msg = PG.el('div', 'pg-msg'), info = PG.el('div'), strk = PG.el('div', 'pg-stat');
      var bd = PG.mountChessBoard(left, {
        getState: function () { return st; }, flipped: function () { return set[idx] && CH.fromFEN(set[idx].fen).t === 'b'; }, lastMove: function () { return last; },
        canMove: function () { return !locked && !day.solved[idx]; }, selectable: function () { return !locked && !day.solved[idx]; }, onMove: attempt
      });
      left.appendChild(msg); side.appendChild(info); side.appendChild(strk);
      function same(a, b) { return a.from === b.from && a.to === b.to && (a.promo || '') === (b.promo || ''); }
      function load(i) {
        clearTimeout(timer); idx = i; var p = set[i]; st = CH.fromFEN(p.fen); remaining = p.n; tries = 0; last = null; locked = false; bd.clear();
        [].forEach.call(tabs.children, function (b, k) { b.classList.toggle('on', k === i); });
        info.innerHTML = '<b style="color:var(--text)">' + (st.t === 'w' ? 'White' : 'Black') + ' to move: mate in ' + p.n + '</b><p>' + (p.n === 1 ? 'One move ends the game.' : 'Your first move must leave the opponent no defence.') + '</p>';
        msg.textContent = day.solved[i] ? 'Solved today. Nice.' : 'Your move.'; bd.render(); stat();
      }
      function stat() { var n = day.solved.filter(Boolean).length; strk.innerHTML = 'Today <b>' + n + ' / ' + set.length + '</b> · streak <b>' + streakNow('puzzle-streak') + '</b>'; }
      function attempt(m) {
        var sol = CH.mateMoves(st, remaining);
        if (!sol.some(function (s) { return same(s, m); })) { tries++; msg.textContent = tries > 2 ? 'Not that one. Try the Hint button.' : 'That does not force mate. Try again.'; bd.clear(); bd.render(); return; }
        st = CH.apply(st, m); last = m; remaining--;
        if (remaining <= 0 || !CH.legal(st).length) { day.solved[idx] = true; day.date = PG.today(); PG.store.set('puzzle-day', day); bumpStreak('puzzle-streak'); msg.textContent = 'Checkmate! Puzzle solved' + (tries ? ' (after ' + tries + ' miss' + (tries > 1 ? 'es' : '') + ')' : ' first try') + '.'; locked = true; bd.render(); stat(); if (idx + 1 < set.length) { var nb = PG.button(msg, 'Next puzzle', function () { load(idx + 1); }, true); nb.style.marginLeft = '10px'; } return; }
        locked = true; msg.textContent = 'Correct. Opponent replies...'; bd.render();
        timer = setTimeout(function () { if (dead) return; var r = CH.best(st, 2, 300); if (r) { st = CH.apply(st, r); last = r; } locked = false; msg.textContent = 'Now deliver mate.'; bd.render(); }, 450);
      }
      set.forEach(function (p, i) { var b = PG.el('button', '', 'Puzzle ' + (i + 1) + (p.n === 2 ? ' · mate in 2' : '')); b.type = 'button'; b.onclick = function () { load(i); }; tabs.appendChild(b); });
      var bar = PG.el('div', 'pg-bar'); left.appendChild(bar);
      PG.button(bar, 'Hint', function () { if (locked || day.solved[idx]) return; var s = CH.mateMoves(st, remaining)[0]; if (s) msg.textContent = 'Look at the ' + { p: 'pawn', n: 'knight', b: 'bishop', r: 'rook', q: 'queen', k: 'king' }[st.b[s.from].toLowerCase()] + ' on ' + CH.sqName(s.from) + '.'; });
      PG.button(bar, 'Show solution', function () { if (locked || day.solved[idx]) return; var s = CH.mateMoves(st, remaining)[0]; if (s) msg.textContent = 'Solution: ' + CH.san(st, s) + '. Reset the puzzle to try it yourself.'; });
      PG.button(bar, 'Reset', function () { load(idx); });
      side.appendChild(PG.el('p', 'pg-hint', 'The streak counts consecutive days with at least one puzzle solved. Positions are checked by the rules engine, so every listed solution is a true forced mate.'));
      if (!set.length) { host.innerHTML = '<p class="pg-hint">No puzzles available.</p>'; return {}; }
      load(day.solved.length && day.solved.filter(Boolean).length < set.length ? day.solved.findIndex(function (v, k) { return !v; }) : 0);
      return { destroy: function () { dead = true; clearTimeout(timer); } };
    }
  });

  /* ------------------------------------------------------------------ Chart analyzer
     A practice chart that plays forward one candle at a time (each candle forms tick by tick). Add indicators, draw on it, and paper-trade it.
     The indicator maths is plain functions (below) so it can be tested; everything uses data up to the current candle only, never the future. */
  function sma(a, n) { var out = [], s = 0, i; for (i = 0; i < a.length; i++) { s += a[i]; if (i >= n) s -= a[i - n]; out.push(i >= n - 1 ? s / n : null); } return out; }
  function ema(a, n) { var out = [], k = 2 / (n + 1), p = null, i; for (i = 0; i < a.length; i++) { if (a[i] == null) { out.push(null); continue; } p = p == null ? a[i] : a[i] * k + p * (1 - k); out.push(i >= n - 1 ? p : null); } return out; }
  function boll(a, n, k) { var m = sma(a, n); return m.map(function (mu, i) { if (mu == null) return null; var v = 0, j; for (j = i - n + 1; j <= i; j++) v += (a[j] - mu) * (a[j] - mu); var sd = Math.sqrt(v / n); return { mid: mu, up: mu + k * sd, lo: mu - k * sd }; }); }
  function rsi(a, n) {   // Wilder smoothing
    var out = [null], g = 0, l = 0, i; for (i = 1; i < a.length; i++) { var d = a[i] - a[i - 1], up = Math.max(d, 0), dn = Math.max(-d, 0);
      if (i <= n) { g += up / n; l += dn / n; out.push(i === n ? (l === 0 ? 100 : 100 - 100 / (1 + g / l)) : null); } else { g = (g * (n - 1) + up) / n; l = (l * (n - 1) + dn) / n; out.push(l === 0 ? 100 : 100 - 100 / (1 + g / l)); } }
    return out;
  }
  function macd(a) { var f = ema(a, 12), sl = ema(a, 26), m = a.map(function (_, i) { return f[i] != null && sl[i] != null ? f[i] - sl[i] : null; }), sig = ema(m, 9); return { line: m, sig: sig, hist: m.map(function (v, i) { return v != null && sig[i] != null ? v - sig[i] : null; }) }; }
  /* a believable series: regimes of trend / chop / spike every 30-90 bars, four intrabar points per candle (the open, two excursions, the close) so wicks are real and the candle can be replayed tick by tick */
  function genCandles(rng, n) {
    function gauss() { var u = rng() || 1e-9, v = rng(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v); }
    var out = [], p = 100, left = 0, drift = 0, vol = .004, i;
    for (i = 0; i < n; i++) {
      if (left <= 0) { left = 30 + Math.floor(rng() * 60); var r = rng(); drift = r < .35 ? .0012 : r < .7 ? -.0012 : (rng() - .5) * .0004; vol = r > .9 ? .009 : .0035 + rng() * .003; }
      left--; var o = p, path = [o], q = o, k;
      for (k = 0; k < 3; k++) { q *= Math.exp(drift / 3 + vol * .55 * gauss()); path.push(q); }
      var c = q, hi = Math.max.apply(null, path), lo = Math.min.apply(null, path); p = c;
      out.push({ o: o, h: hi, l: lo, c: c, v: Math.round(800 * (1 + Math.abs(Math.log(c / o)) / vol * .9) * Math.exp(.35 * gauss())), path: path.concat([c]) });
    }
    return out;
  }
  function partial(c, f) {   // the candle after fraction f (0..1) of its life: open, running high/low, and the price right now
    var seg = c.path.length - 1, x = Math.min(seg - 1e-9, f * seg), k = Math.floor(x), now = c.path[k] + (c.path[k + 1] - c.path[k]) * (x - k), hi = c.o, lo = c.o, j;
    for (j = 0; j <= k; j++) { hi = Math.max(hi, c.path[j]); lo = Math.min(lo, c.path[j]); } hi = Math.max(hi, now); lo = Math.min(lo, now); return { o: c.o, h: hi, l: lo, c: now };
  }
  PG._test = PG._test || {}; PG._test.chart = { sma: sma, ema: ema, boll: boll, rsi: rsi, macd: macd, genCandles: genCandles, partial: partial };

  PG.register('puzzles', 'chart', {
    title: 'Chart analyzer', sub: 'A practice chart that plays forward one candle at a time. Press Play or Step, add indicators, draw trend lines, and paper-trade it. Drag on the chart with a tool selected; Space = play/pause, → = step.',
    mount: function (host) {
      var cv = PG.canvas(host, 1.9), ctx = cv.ctx, dead = false, N = 420, START = 120, seedMix = PG.dailySeed(), C, idx, frac = 0, playing = false, speed = 2, mx = -1, my = -1, tool = 'cross', draws = [], drag = null;
      var ind = { sma: true, ema: false, bb: false, vol: true, rsi: false, macd: false }, I = {}, pos = null, real = { n: 0, wins: 0, pct: 0 }, scroll = 0;
      function build(seed) { C = genCandles(PG.rng(seed), N); var cl = C.map(function (c) { return c.c; }); I = { sma: sma(cl, 20), ema: ema(cl, 50), bb: boll(cl, 20, 2), rsi: rsi(cl, 14), macd: macd(cl) }; idx = START; frac = 0; playing = false; draws = []; pos = null; real = { n: 0, wins: 0, pct: 0 }; refresh(); }
      var bar1 = PG.el('div', 'pg-bar'), bar2 = PG.el('div', 'pg-bar'), bar3 = PG.el('div', 'pg-bar'); host.appendChild(bar1); host.appendChild(bar2); host.appendChild(bar3);
      var playB = PG.button(bar1, 'Play', function () { toggle(); }, true);
      PG.button(bar1, 'Step ›', function () { stepOne(); }); PG.button(bar1, '10 ›', function () { for (var k = 0; k < 10; k++) stepOne(true); });
      PG.seg(bar1, [[1, '1×'], [3, '3×'], [8, '8×'], [24, 'Max']], 2 === speed ? 1 : speed, function (v) { speed = v; }); speed = 1;
      PG.button(bar1, 'New chart', function () { seedMix = Math.floor(Math.random() * 1e9); build(seedMix); });
      PG.button(bar1, "Today's chart", function () { seedMix = PG.dailySeed(); build(seedMix); });
      var buyB = PG.button(bar2, 'Buy', function () { trade(1); }), sellB = PG.button(bar2, 'Sell', function () { trade(-1); }), closeB = PG.button(bar2, 'Close', function () { trade(0); });
      var info = PG.el('span', 'pg-stat'); bar2.appendChild(info);
      var tools = PG.seg(bar3, [['cross', 'Crosshair'], ['trend', 'Trend line'], ['hline', 'Level'], ['measure', 'Measure']], 'cross', function (v) { tool = v; drag = null; });
      PG.button(bar3, 'Clear drawings', function () { draws = []; });
      var togs = {}; [['sma', 'SMA 20'], ['ema', 'EMA 50'], ['bb', 'Bollinger'], ['vol', 'Volume'], ['rsi', 'RSI'], ['macd', 'MACD']].forEach(function (d) { var b = PG.button(bar3, d[1], function () { ind[d[0]] = !ind[d[0]]; sync(); }); togs[d[0]] = b; });
      function sync() { Object.keys(togs).forEach(function (k) { togs[k].classList.toggle('pri', !!ind[k]); }); }
      sync();
      var msg = PG.el('div', 'pg-msg'); host.appendChild(msg);
      function price() { return idx < N ? partial(C[idx], frac).c : C[N - 1].c; }
      function refresh() { playB.textContent = playing ? 'Pause' : 'Play'; var p = price(), open = pos ? pos.side * (p / pos.e - 1) * 100 : 0;
        info.innerHTML = (pos ? (pos.side > 0 ? 'Long' : 'Short') + ' @ ' + pos.e.toFixed(2) + ' · open <b style="color:' + (open >= 0 ? '#35e0b0' : '#ff6b8a') + '">' + (open >= 0 ? '+' : '') + open.toFixed(2) + '%</b>' : 'Flat') + ' · trades <b>' + real.n + '</b> · won <b>' + (real.n ? Math.round(real.wins / real.n * 100) : 0) + '%</b> · net <b>' + (real.pct >= 0 ? '+' : '') + real.pct.toFixed(2) + '%</b>';
        buyB.disabled = sellB.disabled = idx >= N; closeB.disabled = !pos; }
      function trade(side) {
        if (idx >= N) return; var p = price();
        if (pos && (side === 0 || side !== pos.side)) { var pct = pos.side * (p / pos.e - 1) * 100; real.n++; real.pct += pct; if (pct > 0) real.wins++; pos = null; bumpStreak('chart-streak'); msg.textContent = 'Closed at ' + p.toFixed(2) + ': ' + (pct >= 0 ? '+' : '') + pct.toFixed(2) + '%.'; }
        if (side !== 0 && !pos) { pos = { side: side, e: p }; msg.textContent = (side > 0 ? 'Bought' : 'Sold short') + ' at ' + p.toFixed(2) + '.'; }
        refresh();
      }
      function stepOne(quiet) { if (idx >= N) return; idx++; frac = 0; if (idx >= N) { playing = false; msg.textContent = 'End of the data. Press New chart to practise on another.'; } refresh(); }
      function toggle() { if (idx >= N) return; playing = !playing; refresh(); }
      var off = PG.keyHandler(function (e) { if (e.ctrlKey || e.metaKey || e.altKey) return; if (e.key === ' ') { e.preventDefault(); toggle(); } else if (e.key === 'ArrowRight') { e.preventDefault(); stepOne(); } else if (e.key === 'b' || e.key === 'B') trade(1); else if (e.key === 's' || e.key === 'S') trade(-1); else if (e.key === 'c' || e.key === 'C') trade(0); });
      /* layout: price pane plus whichever indicator panes are on; the same maths maps pointer <-> bar/price */
      var L = null;
      function layout() {
        var w = cv.w, h = cv.h, padL = 6, padR = 58, padB = 16, panes = [{ id: 'price', wt: 1 }]; if (ind.vol) panes.push({ id: 'vol', wt: .22 }); if (ind.rsi) panes.push({ id: 'rsi', wt: .3 }); if (ind.macd) panes.push({ id: 'macd', wt: .3 });
        var tot = panes.reduce(function (a, p) { return a + p.wt; }, 0), y = 4, H = h - padB - 4; panes.forEach(function (p) { p.y = y; p.h = H * p.wt / tot - 3; y += H * p.wt / tot; });
        var nVis = w < 520 ? 55 : 90, step = (w - padL - padR) / nVis, last = Math.min(idx, N - 1), start = Math.max(0, last + 1 - nVis); L = { w: w, h: h, padL: padL, padR: padR, panes: panes, nVis: nVis, step: step, start: start, last: last };
      }
      function bx(i) { return L.padL + (i - L.start + .5) * L.step; }
      function barAt(x) { return Math.round((x - L.padL) / L.step - .5 + L.start); }
      var PS = null;   // price-pane scale for the current frame
      function py(v) { var p = L.panes[0]; return p.y + p.h - (v - PS.lo) / (PS.hi - PS.lo) * p.h; }
      function priceAt(y) { var p = L.panes[0]; return PS.lo + (p.y + p.h - y) / p.h * (PS.hi - PS.lo); }
      function pt(e) { var r = cv.pos(e); return { x: r.x, y: r.y, i: barAt(r.x), p: PS ? priceAt(r.y) : 0 }; }
      cv.cv.style.touchAction = 'none';
      cv.cv.addEventListener('pointermove', function (e) { var q = cv.pos(e); mx = q.x; my = q.y; if (drag) { var p = pt(e); drag.b = { i: p.i, p: p.p }; } });
      cv.cv.addEventListener('pointerleave', function () { if (!drag) { mx = my = -1; } });
      cv.cv.addEventListener('pointerdown', function (e) {
        var p = pt(e); try { cv.cv.setPointerCapture(e.pointerId); } catch (x) {} mx = p.x; my = p.y;
        if (tool === 'hline') draws.push({ t: 'h', p: p.p }); else if (tool === 'trend' || tool === 'measure') drag = { t: tool === 'trend' ? 't' : 'm', a: { i: p.i, p: p.p }, b: { i: p.i, p: p.p } };
      });
      function endDrag() { if (!drag) return; if (drag.t === 't' && (drag.a.i !== drag.b.i || Math.abs(drag.a.p - drag.b.p) > 0)) draws.push(drag); if (drag.t === 'm') { measure = drag; } drag = null; }
      var measure = null; cv.cv.addEventListener('pointerup', function () { if (drag && drag.t === 'm') { measure = drag; drag = null; } else endDrag(); }); cv.cv.addEventListener('pointercancel', function () { drag = null; });
      cv.cv.addEventListener('pointerdown', function () { if (tool !== 'measure') measure = null; else measure = null; });
      function seriesPane(g, pane, vals, color, lw) { g.strokeStyle = color; g.lineWidth = lw || 1.4; g.beginPath(); var on = false; for (var i = Math.max(L.start, 0); i < Math.min(L.last, idx - 1 + 1); i++) { var v = vals[i]; if (v == null || i >= idx) { on = false; continue; } var x = bx(i), y = pane(v); if (!on) { g.moveTo(x, y); on = true; } else g.lineTo(x, y); } g.stroke(); }
      function draw() {
        layout(); var g = ctx, w = L.w, h = L.h, i, bw = Math.max(2, L.step * .68), vis = [], cur = idx < N ? partial(C[idx], frac) : null;
        g.fillStyle = '#05080d'; g.fillRect(0, 0, w, h);
        for (i = L.start; i <= L.last; i++) vis.push(i === idx && cur ? cur : C[i]);
        var lo = Infinity, hi = -Infinity; vis.forEach(function (c) { lo = Math.min(lo, c.l); hi = Math.max(hi, c.h); });
        if (ind.bb) for (i = L.start; i < idx; i++) { var b = I.bb[i]; if (b) { lo = Math.min(lo, b.lo); hi = Math.max(hi, b.up); } }
        var pad = (hi - lo) * .08 || 1; PS = { lo: lo - pad, hi: hi + pad };
        var P = L.panes[0]; g.font = '10px system-ui'; g.lineWidth = 1;
        for (var k = 0; k <= 4; k++) { var v = PS.lo + (PS.hi - PS.lo) * k / 4, y = py(v); g.strokeStyle = 'rgba(255,255,255,.06)'; g.beginPath(); g.moveTo(L.padL, y); g.lineTo(w - L.padR + 6, y); g.stroke(); g.fillStyle = 'rgba(255,255,255,.45)'; g.fillText(v.toFixed(2), w - L.padR + 10, y + 3); }
        L.panes.forEach(function (p, pi) { if (pi) { g.strokeStyle = 'rgba(255,255,255,.1)'; g.beginPath(); g.moveTo(L.padL, p.y - 1.5); g.lineTo(w - L.padR + 6, p.y - 1.5); g.stroke(); } });
        if (ind.bb) { g.fillStyle = 'rgba(155,140,255,.07)'; g.beginPath(); var started = false; for (i = L.start; i < idx; i++) { var bb = I.bb[i]; if (!bb) continue; if (!started) { g.moveTo(bx(i), py(bb.up)); started = true; } else g.lineTo(bx(i), py(bb.up)); } for (i = idx - 1; i >= L.start; i--) { var b2 = I.bb[i]; if (b2) g.lineTo(bx(i), py(b2.lo)); } g.fill();
          seriesPane(g, py, I.bb.map(function (q) { return q && q.up; }), 'rgba(155,140,255,.7)', 1); seriesPane(g, py, I.bb.map(function (q) { return q && q.lo; }), 'rgba(155,140,255,.7)', 1); }
        vis.forEach(function (c, j) { var i2 = L.start + j, up = c.c >= c.o, col = up ? '#35e0b0' : '#ff6b8a', x = bx(i2); g.strokeStyle = col; g.fillStyle = col; g.lineWidth = 1; g.beginPath(); g.moveTo(x, py(c.h)); g.lineTo(x, py(c.l)); g.stroke(); var y1 = py(Math.max(c.o, c.c)), y2 = py(Math.min(c.o, c.c)); g.fillRect(x - bw / 2, y1, bw, Math.max(1, y2 - y1)); });
        if (ind.sma) seriesPane(g, py, I.sma, '#f5b83d', 1.5); if (ind.ema) seriesPane(g, py, I.ema, '#4d90ff', 1.5);
        draws.concat(drag && drag.t === 't' ? [drag] : []).forEach(function (d) {
          g.strokeStyle = '#ffffff'; g.lineWidth = 1.4; g.beginPath();
          if (d.t === 'h') { g.moveTo(L.padL, py(d.p)); g.lineTo(w - L.padR + 6, py(d.p)); g.stroke(); g.fillStyle = '#fff'; g.fillText(d.p.toFixed(2), w - L.padR + 10, py(d.p) + 3); }
          else { var x1 = bx(d.a.i), y1 = py(d.a.p), x2 = bx(d.b.i), y2 = py(d.b.p), sl = x2 === x1 ? 0 : (y2 - y1) / (x2 - x1); g.moveTo(x1, y1); g.lineTo(x2 + (x2 >= x1 ? 1 : -1) * 0, y2); g.stroke(); if (x2 !== x1) { g.globalAlpha = .35; g.beginPath(); g.moveTo(x2, y2); var xe = x2 > x1 ? w - L.padR : L.padL; g.lineTo(xe, y2 + sl * (xe - x2)); g.stroke(); g.globalAlpha = 1; } g.fillStyle = '#fff'; g.beginPath(); g.arc(x1, y1, 3, 0, 7); g.arc(x2, y2, 3, 0, 7); g.fill(); }
        });
        if (pos) { var ey = py(pos.e); g.setLineDash([5, 4]); g.strokeStyle = pos.side > 0 ? '#35e0b0' : '#ff6b8a'; g.beginPath(); g.moveTo(L.padL, ey); g.lineTo(w - L.padR + 6, ey); g.stroke(); g.setLineDash([]); g.fillStyle = g.strokeStyle; g.fillText((pos.side > 0 ? 'LONG ' : 'SHORT ') + pos.e.toFixed(2), L.padL + 4, ey - 4); }
        var nowP = cur ? cur.c : C[N - 1].c, ny = py(nowP); g.fillStyle = cur && cur.c >= cur.o ? '#35e0b0' : '#ff6b8a'; g.fillRect(w - L.padR + 6, ny - 8, L.padR - 6, 16); g.fillStyle = '#05080d'; g.font = '600 10px system-ui'; g.fillText(nowP.toFixed(2), w - L.padR + 10, ny + 3.5);
        var pi2 = 1;
        if (ind.vol) { var pv = L.panes[pi2++], vm = 0; vis.forEach(function (c, j) { vm = Math.max(vm, C[L.start + j].v); }); vis.forEach(function (c, j) { var i3 = L.start + j, f = i3 === idx ? frac : 1; g.fillStyle = c.c >= c.o ? 'rgba(53,224,176,.5)' : 'rgba(255,107,138,.5)'; var hh = C[i3].v * f / vm * pv.h; g.fillRect(bx(i3) - bw / 2, pv.y + pv.h - hh, bw, hh); }); g.fillStyle = 'rgba(255,255,255,.4)'; g.font = '10px system-ui'; g.fillText('Volume', L.padL + 4, pv.y + 10); }
        if (ind.rsi) { var pr = L.panes[pi2++], ry = function (v) { return pr.y + pr.h - v / 100 * pr.h; }; g.strokeStyle = 'rgba(255,255,255,.12)'; [30, 70].forEach(function (lv) { g.beginPath(); g.moveTo(L.padL, ry(lv)); g.lineTo(w - L.padR + 6, ry(lv)); g.stroke(); }); seriesPane(g, ry, I.rsi, '#c7a6ff', 1.4); g.fillStyle = 'rgba(255,255,255,.4)'; g.fillText('RSI 14', L.padL + 4, pr.y + 10); g.fillText('70', w - L.padR + 10, ry(70) + 3); g.fillText('30', w - L.padR + 10, ry(30) + 3); }
        if (ind.macd) { var pm = L.panes[pi2++], mm2 = 1e-9; for (i = L.start; i < idx; i++) { [I.macd.line[i], I.macd.sig[i], I.macd.hist[i]].forEach(function (v) { if (v != null) mm2 = Math.max(mm2, Math.abs(v)); }); } var my2 = function (v) { return pm.y + pm.h / 2 - v / mm2 * pm.h / 2 * .92; };
          for (i = L.start; i < idx; i++) { var hv = I.macd.hist[i]; if (hv == null) continue; g.fillStyle = hv >= 0 ? 'rgba(53,224,176,.45)' : 'rgba(255,107,138,.45)'; g.fillRect(bx(i) - bw / 2, Math.min(my2(0), my2(hv)), bw, Math.abs(my2(hv) - my2(0))); } seriesPane(g, my2, I.macd.line, '#4d90ff', 1.2); seriesPane(g, my2, I.macd.sig, '#f5b83d', 1.2); g.fillStyle = 'rgba(255,255,255,.4)'; g.fillText('MACD 12,26,9', L.padL + 4, pm.y + 10); }
        /* crosshair + readout */
        if (mx >= L.padL && mx <= w - L.padR && my >= 0 && my <= h && tool !== 'x') {
          var hb = clamp(barAt(mx), L.start, L.last), c = hb === idx && cur ? cur : C[hb]; g.strokeStyle = 'rgba(255,255,255,.28)'; g.setLineDash([3, 4]); g.lineWidth = 1; g.beginPath(); g.moveTo(bx(hb), 0); g.lineTo(bx(hb), h - 16); g.moveTo(L.padL, my); g.lineTo(w - L.padR, my); g.stroke(); g.setLineDash([]);
          if (my >= P.y && my <= P.y + P.h) { g.fillStyle = '#243447'; g.fillRect(w - L.padR + 6, my - 8, L.padR - 6, 16); g.fillStyle = '#fff'; g.font = '10px system-ui'; g.fillText(priceAt(my).toFixed(2), w - L.padR + 10, my + 3.5); }
          var chg = (c.c / c.o - 1) * 100; g.fillStyle = 'rgba(255,255,255,.75)'; g.font = '600 11px ui-monospace, monospace'; g.fillText('O ' + c.o.toFixed(2) + '  H ' + c.h.toFixed(2) + '  L ' + c.l.toFixed(2) + '  C ' + c.c.toFixed(2) + '  ' + (chg >= 0 ? '+' : '') + chg.toFixed(2) + '%  bar ' + (hb + 1), L.padL + 6, P.y + 12);
        }
        var md = drag && drag.t === 'm' ? drag : measure; if (md) { var ax = bx(md.a.i), ay = py(md.a.p), bx2 = bx(md.b.i), by2 = py(md.b.p), dp = (md.b.p / md.a.p - 1) * 100; g.fillStyle = dp >= 0 ? 'rgba(53,224,176,.16)' : 'rgba(255,107,138,.16)'; g.fillRect(Math.min(ax, bx2), Math.min(ay, by2), Math.abs(bx2 - ax), Math.abs(by2 - ay)); g.strokeStyle = dp >= 0 ? '#35e0b0' : '#ff6b8a'; g.strokeRect(Math.min(ax, bx2), Math.min(ay, by2), Math.abs(bx2 - ax), Math.abs(by2 - ay)); g.fillStyle = '#fff'; g.font = '600 11px system-ui'; g.fillText((dp >= 0 ? '+' : '') + dp.toFixed(2) + '%  ·  ' + Math.abs(md.b.i - md.a.i) + ' bars', Math.min(ax, bx2) + 4, Math.min(ay, by2) - 5); }
        g.fillStyle = 'rgba(255,255,255,.35)'; g.font = '10px system-ui'; g.fillText('bar ' + Math.min(idx + 1, N) + ' / ' + N, L.padL + 4, h - 4);
      }
      build(seedMix);
      var lp = PG.loop(function (dt) {
        if (dead) return;
        if (playing && idx < N) { var bps = [0, 1.2, 3.5, 8, 24][[1, 3, 8, 24].indexOf(speed) + 1] || 1.2; frac += dt * bps; while (frac >= 1 && idx < N) { frac -= 1; idx++; if (idx >= N) { playing = false; frac = 0; msg.textContent = 'End of the data. Press New chart to practise on another.'; } } refresh(); }
        draw();
      });
      return { destroy: function () { dead = true; lp.stop(); off(); cv.destroy(); } };
    }
  });
})();
