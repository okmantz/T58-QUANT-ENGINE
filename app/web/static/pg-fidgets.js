/* Playground / Fidgets: Infinity Cube (a 2x2x2 or 3x3x3 you can twist slice by slice, with six secret combos), Liquid Playground, Particle Field.
   All canvas, all local, no network. Each mount() returns {destroy()}. */
(function () {
  var PG = window.PG;
  var TAU = Math.PI * 2;
  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }

  /* ------------------------------------------------------------------ Infinity Cube */
  var FACE_COL = ['#35e0b0', '#4d90ff', '#9b8cff', '#f5b83d', '#ff6b8a', '#e8eef5'];   // +x, -x, +y, -y, +z, -z
  var FACES = [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]];
  var SECRETS = [
    { id: 'circle', name: 'Full circle', hint: 'Turn one face four times in a row.' },
    { id: 'trigger', name: 'The trigger', hint: 'A famous four-move shortcut: R U R′ U′.' },
    { id: 'wiggle', name: 'Wiggle', hint: 'Turn the top face back and forth twice.' },
    { id: 'stairs', name: 'Staircase', hint: 'Climb it: U R F U R F.' },
    { id: 'dizzy', name: 'Dizzy', hint: 'Spin the whole cube with the mouse until it makes you dizzy.' },
    { id: 'rewind', name: 'Rewind', hint: 'Scramble it, then undo every single move.' }
  ];
  /* 3x3 integer rotation about axis a by k quarter turns (k = +1 / -1); frot is the same with a free angle. */
  function qrot(a, k) { var M = [[1, 0, 0], [0, 1, 0], [0, 0, 1]], i = (a + 1) % 3, j = (a + 2) % 3; M[i][i] = 0; M[i][j] = -k; M[j][i] = k; M[j][j] = 0; return M; }
  function frot(a, th) { var c = Math.cos(th), s = Math.sin(th), M = [[1, 0, 0], [0, 1, 0], [0, 0, 1]], i = (a + 1) % 3, j = (a + 2) % 3; M[i][i] = c; M[i][j] = -s; M[j][i] = s; M[j][j] = c; return M; }
  function mm(A, B) { var R = [[0, 0, 0], [0, 0, 0], [0, 0, 0]]; for (var i = 0; i < 3; i++) for (var j = 0; j < 3; j++) R[i][j] = A[i][0] * B[0][j] + A[i][1] * B[1][j] + A[i][2] * B[2][j]; return R; }
  function mv(A, v) { return [A[0][0] * v[0] + A[0][1] * v[1] + A[0][2] * v[2], A[1][0] * v[0] + A[1][1] * v[1] + A[1][2] * v[2], A[2][0] * v[0] + A[2][1] * v[1] + A[2][2] * v[2]]; }
  function tr(A) { return [[A[0][0], A[1][0], A[2][0]], [A[0][1], A[1][1], A[2][1]], [A[0][2], A[1][2], A[2][2]]]; }
  function rnd3(M) { return M.map(function (r) { return r.map(Math.round); }); }
  /* Named moves: [axis, layer sign (-1 / 0 / +1 across the cube), direction]. The screen has y pointing down, so U is the y = -1 layer. */
  var MOVES = { U: [1, -1, 1], D: [1, 1, -1], L: [0, -1, -1], R: [0, 1, 1], F: [2, -1, -1], B: [2, 1, 1], M: [0, 0, -1], E: [1, 0, -1], S: [2, 0, -1] };

  /* The cube itself, with no drawing: cubies hold a position p (doubled coordinates: -1/1 for 2x2, -2/0/2 for 3x3), an orientation matrix m and the
     position they started at (o). turn(axis, layer, k) rotates every cubie on that slice by k quarter turns. */
  function CubeModel(N) {
    var ext = N === 2 ? 1 : 2, vals = N === 2 ? [-1, 1] : [-2, 0, 2], M = { N: N, ext: ext, vals: vals, cubies: [] };
    M.reset = function () { M.cubies = []; vals.forEach(function (x) { vals.forEach(function (y) { vals.forEach(function (z) { M.cubies.push({ p: [x, y, z], m: [[1, 0, 0], [0, 1, 0], [0, 0, 1]], o: [x, y, z] }); }); }); }); };
    M.turn = function (ax, layer, k) { var R = qrot(ax, k < 0 ? -1 : 1), n = Math.abs(k) || 1; for (var t = 0; t < n; t++) M.cubies.forEach(function (cb) { if (cb.p[ax] === layer) { cb.p = mv(R, cb.p).map(Math.round); cb.m = rnd3(mm(R, cb.m)); } }); };
    M.layerOf = function (name) { var d = MOVES[name]; return d[1] * ext; };
    /* the colour index of the sticker that currently faces world direction n on cubie cb, or -1 when that face is hidden inside the cube */
    M.stickerAt = function (cb, n) {
      var ln = mv(tr(cb.m), n).map(Math.round);                              // the cubie's own face that now points along n
      for (var a = 0; a < 3; a++) if (ln[a] && cb.o[a] === ln[a] * ext) { var fi = a * 2 + (ln[a] > 0 ? 0 : 1); return fi; }
      return -1;
    };
    M.isSolved = function () {
      for (var fi = 0; fi < 6; fi++) {
        var n = FACES[fi], a = fi >> 1, want = -2;
        for (var c = 0; c < M.cubies.length; c++) { var cb = M.cubies[c]; if (cb.p[a] !== n[a] * ext) continue; var s = M.stickerAt(cb, n); if (s < 0) return false; if (want === -2) want = s; else if (s !== want) return false; }
      }
      return true;
    };
    M.reset(); return M;
  }
  /* Which slice a drag turns. normal = the world direction of the face that was grabbed, drag = the 2-D drag on screen, V = current view matrix.
     Returns {axis, k}: turn the slice that contains the grabbed cubie around `axis` by k quarter turns (k = +1 or -1). */
  function dragToTurn(normal, drag, V) {
    var na = normal.map(Math.abs).indexOf(1), best = null;
    for (var a = 0; a < 3; a++) {
      if (a === na) continue;
      var e = [0, 0, 0]; e[a] = 1; var s = mv(V, e), len = Math.hypot(s[0], s[1]);   // how the tangent axis a appears on screen
      var dot = len > 1e-6 ? (s[0] * drag[0] + s[1] * drag[1]) / len : 0;
      if (!best || Math.abs(dot) > Math.abs(best.dot)) best = { t: a, dot: dot };
    }
    var rot = 3 - na - best.t, tv = [0, 0, 0]; tv[best.t] = best.dot >= 0 ? 1 : -1;       // rotate around the axis that is neither the normal nor the dragged one
    var d = mv(qrot(rot, 1), normal);                                                       // where a +1 turn pushes the grabbed face
    return { axis: rot, k: (d[0] * tv[0] + d[1] * tv[1] + d[2] * tv[2]) > 0 ? 1 : -1 };
  }
  PG._test = PG._test || {}; PG._test.cube = { CubeModel: CubeModel, MOVES: MOVES, dragToTurn: dragToTurn, qrot: qrot, frot: frot, mm: mm, mv: mv };

  PG.register('fidgets', 'cube', {
    title: 'Infinity Cube', sub: 'Drag a sticker to twist that slice. Drag the dark background to spin the whole cube. Or use the buttons and the keys U D L R F B (Shift reverses; M E S for the middle slices of the 3×3).',
    mount: function (host) {
      var cv = PG.canvas(host, 1.7), ctx = cv.ctx, dead = false;
      var N = PG.store.get('cube-size', 3) === 2 ? 2 : 3, model = CubeModel(N);
      var yaw = -0.7, pitch = 0.5, vyaw = 0.003, vpitch = 0, hist = [], queue = [], turn = null, scrambled = 0, spun = 0, hits = [], grab = null, view = null, userSpun = false;
      var found = PG.store.get('cube-secrets', []);
      function V() { return mm(frot(0, pitch), frot(1, yaw)); }
      function moveName(ax, layer, k) {   // "R", "U'", "M" ... for the history trail and the secret combos
        for (var nm in MOVES) { var d = MOVES[nm]; if (d[0] === ax && layer === d[1] * model.ext && (N === 3 || d[1] !== 0)) return nm + (k === d[2] ? '' : "'"); }
        return '?';
      }
      function fromName(nm) { var d = MOVES[nm[0]], inv = nm.slice(-1) === "'"; return { ax: d[0], layer: d[1] * model.ext, k: inv ? -d[2] : d[2] }; }
      function startTurn(ax, layer, k, opts) { turn = Object.assign({ ax: ax, layer: layer, ang: 0, target: k * Math.PI / 2, k: k, drag: false }, opts || {}); }
      function commit(t) {   // a finished turn is applied to the model; record it unless it was an undo or a scramble step
        var steps = Math.round(t.target / (Math.PI / 2)); if (!steps) return;
        model.turn(t.ax, t.layer, steps);
        if (!t.silent) { var nm = moveName(t.ax, t.layer, steps > 0 ? 1 : -1); for (var i = 0; i < Math.abs(steps); i++) hist.push(nm); while (hist.length > 300) hist.shift(); trail(); check(); }
        if (model.isSolved() && (hist.length || scrambled)) { msg.textContent = scrambled ? 'Solved! Every face is one colour again.' : msg.textContent; if (scrambled && !t.silent === false) { } }
      }
      function draw() {
        var w = cv.w, h = cv.h, g = ctx; g.clearRect(0, 0, w, h);
        var bg = g.createRadialGradient(w / 2, h / 2, 10, w / 2, h / 2, Math.max(w, h) * .6); bg.addColorStop(0, '#0f1c2b'); bg.addColorStop(1, '#05080d'); g.fillStyle = bg; g.fillRect(0, 0, w, h);
        view = V(); var sc = Math.min(w, h) * (N === 2 ? 0.2 : 0.15), polys = [], A = null, pos = N === 2 ? 1 : .5, e = model.ext;
        if (turn) A = frot(turn.ax, turn.ang);
        model.cubies.forEach(function (cb, ci) {
          var moving = turn && cb.p[turn.ax] === turn.layer;
          FACES.forEach(function (n, fi) {
            var u = n[0] ? [0, 1, 0] : [1, 0, 0], v = n[2] ? [0, 1, 0] : [0, 0, 1], pts = [], q;
            [[-1, -1], [1, -1], [1, 1], [-1, 1]].forEach(function (qq) {
              var l = [n[0] * .47 + u[0] * qq[0] * .47 + v[0] * qq[1] * .47, n[1] * .47 + u[1] * qq[0] * .47 + v[1] * qq[1] * .47, n[2] * .47 + u[2] * qq[0] * .47 + v[2] * qq[1] * .47];
              var wv = mv(cb.m, l); wv = [wv[0] + cb.p[0] * pos, wv[1] + cb.p[1] * pos, wv[2] + cb.p[2] * pos];
              if (moving) wv = mv(A, wv); pts.push(mv(view, wv));
            });
            var nw = mv(cb.m, n); if (moving) nw = mv(A, nw); var nwv = mv(view, nw);
            if (nwv[2] > 0.02) return;
            var col = '#161f2b', fi2 = -1;
            for (var a = 0; a < 3; a++) if (n[a] && cb.o[a] === n[a] * e) { col = FACE_COL[fi]; fi2 = fi; }
            var cz = (pts[0][2] + pts[1][2] + pts[2][2] + pts[3][2]) / 4;
            polys.push({ pts: pts, z: cz, n: nwv, col: col, sticker: fi2 >= 0, ci: ci, nw: nw.map(Math.round) });
          });
        });
        polys.sort(function (a, b) { return b.z - a.z; });
        var cam = 6.2; hits = [];
        polys.forEach(function (p) {
          var sp = p.pts.map(function (q) { var f = cam / (cam + q[2]); return [w / 2 + q[0] * sc * f, h / 2 + q[1] * sc * f]; });
          g.beginPath(); sp.forEach(function (q, i) { if (i) g.lineTo(q[0], q[1]); else g.moveTo(q[0], q[1]); }); g.closePath();
          var lit = clamp(0.92 - p.n[1] * 0.14 - p.n[0] * 0.1, 0.66, 1); g.fillStyle = p.col; g.fill();
          g.fillStyle = 'rgba(0,0,0,' + (1 - lit) * 0.9 + ')'; g.fill();
          g.lineJoin = 'round'; g.lineWidth = Math.max(1.2, sc * .05); g.strokeStyle = 'rgba(2,6,10,.95)'; g.stroke();
          if (p.sticker) hits.push({ poly: sp, ci: p.ci, normal: p.nw });
        });
        hits.reverse();   // front-most first for picking
      }
      function inPoly(pt, poly) { var c = false; for (var i = 0, j = poly.length - 1; i < poly.length; j = i++) { if (((poly[i][1] > pt.y) !== (poly[j][1] > pt.y)) && (pt.x < (poly[j][0] - poly[i][0]) * (pt.y - poly[i][1]) / (poly[j][1] - poly[i][1]) + poly[i][0])) c = !c; } return c; }
      function pick(pt) { for (var i = 0; i < hits.length; i++) if (inPoly(pt, hits[i].poly)) return hits[i]; return null; }
      var last = null;
      PG.drag(cv.cv, {
        hover: false,
        down: function (e) {
          var pt = cv.pos(e); last = { x: e.clientX, y: e.clientY }; vyaw = 0; vpitch = 0; userSpun = true;
          var hit = (e.shiftKey || e.button === 2 || turn) ? null : pick(pt);
          grab = hit ? { hit: hit, x: pt.x, y: pt.y, dx: 0, dy: 0, sel: null } : null;
        },
        move: function (e, down) {
          if (!down) return; var dx = e.clientX - last.x, dy = e.clientY - last.y; last = { x: e.clientX, y: e.clientY };
          if (grab) {
            var scale = cv.cv.getBoundingClientRect().width / cv.w; grab.dx += dx / scale; grab.dy += dy / scale;
            if (!grab.sel && Math.hypot(grab.dx, grab.dy) > 10) {
              var d = dragToTurn(grab.hit.normal, [grab.dx, grab.dy], view), cb = model.cubies[grab.hit.ci];
              grab.sel = { ax: d.axis, layer: cb.p[d.axis], k: d.k, pxPerTurn: Math.min(cv.w, cv.h) * 0.3, start: { x: grab.dx, y: grab.dy }, dir: [grab.dx, grab.dy] };
              startTurn(d.axis, cb.p[d.axis], 0, { drag: true });
              var len = Math.hypot(grab.dx, grab.dy) || 1; grab.sel.ux = grab.dx / len; grab.sel.uy = grab.dy / len;
            }
            if (grab.sel && turn && turn.drag) { var along = grab.dx * grab.sel.ux + grab.dy * grab.sel.uy; turn.ang = clamp(along / grab.sel.pxPerTurn, -2, 2) * (Math.PI / 2) * grab.sel.k; }
          } else { yaw += dx * .009; pitch = clamp(pitch + dy * .009, -1.45, 1.45); vyaw = dx * .0006; vpitch = dy * .0003; spun += Math.abs(dx) * .01 + Math.abs(dy) * .01; if (spun > 40) unlock('dizzy'); }
        },
        up: function () {
          if (grab && grab.sel && turn && turn.drag) { var q = Math.round(turn.ang / (Math.PI / 2)); turn.drag = false; turn.target = clamp(q, -2, 2) * Math.PI / 2; turn.k = Math.sign(turn.target) || 1; }
          else if (grab && turn && turn.drag) turn = null;
          grab = null;
        }
      });
      cv.cv.addEventListener('contextmenu', function (e) { e.preventDefault(); });
      var msg = PG.el('div', 'pg-msg'), trailEl = PG.el('div', 'cube-trail'), secEl = PG.el('div', 'cube-secrets');
      function trail() { trailEl.innerHTML = hist.length ? '<span>Moves (' + hist.length + '):</span>' : '<span>Make a move to start your trail.</span>'; hist.slice(-16).forEach(function (m) { trailEl.appendChild(PG.el('i', '', m.replace("'", '′'))); }); }
      function chips() {
        secEl.innerHTML = '<div class="hd"><b>Secrets <span style="color:var(--text-muted);font-weight:500">' + found.length + ' / ' + SECRETS.length + '</span></b></div><div class="chips"></div>';
        var c = secEl.querySelector('.chips'); SECRETS.forEach(function (s) { var ok = found.indexOf(s.id) >= 0, d = PG.el('div', 'chip' + (ok ? ' ok' : ''), '<b>' + (ok ? s.name : '???') + '</b><small>' + (ok ? 'Found. ' : '') + s.hint + '</small>'); c.appendChild(d); });
      }
      function unlock(id) { if (found.indexOf(id) >= 0) return; found.push(id); PG.store.set('cube-secrets', found); var s = SECRETS.filter(function (x) { return x.id === id; })[0]; msg.textContent = 'Secret found: ' + s.name + '!'; chips(); }
      function check() {
        var n = hist.length, last4 = function (k) { return hist.slice(-k).join(' '); };
        if (n >= 4 && hist.slice(-4).every(function (m) { return m === hist[n - 1]; })) unlock('circle');
        if (last4(4) === "R U R' U'") unlock('trigger'); if (last4(4) === "U U' U U'" || last4(4) === "U' U U' U") unlock('wiggle'); if (last4(6) === 'U R F U R F') unlock('stairs');
      }
      function doMove(nm, dir, silent, fast) { var d = fromName(nm), k = dir < 0 ? -d.k : d.k; queue.push({ ax: d.ax, layer: d.layer, k: k, silent: silent, fast: fast }); }
      function step(dt) {
        if (!turn && queue.length) { var q = queue.shift(); startTurn(q.ax, q.layer, q.k, { silent: q.silent, fast: q.fast }); }
        if (turn && !turn.drag) {
          var speed = (turn.fast ? 14 : 6.2) * (Math.PI / 2), d = turn.target - turn.ang, stepA = speed * dt;
          if (Math.abs(d) <= stepA || PG.reducedMotion()) { turn.ang = turn.target; var t = turn; turn = null; commit(t); if (model.isSolved() && scrambled && !queue.length) { scrambled = 0; msg.textContent = 'Solved! Every face is one colour again.'; } }
          else turn.ang += Math.sign(d) * stepA * (0.35 + 0.65 * Math.min(1, Math.abs(d) / (Math.PI / 4)));
        }
      }
      var bar = PG.el('div', 'pg-bar'); host.appendChild(bar);
      function moveButtons() {
        bar.innerHTML = ''; Object.keys(MOVES).forEach(function (k) {
          if (N === 2 && MOVES[k][1] === 0) return;
          var grp = PG.el('div', 'pg-seg'); [[k, 1], [k + "'", -1]].forEach(function (d) { var b = PG.el('button', '', d[0].replace("'", '′')); b.type = 'button'; b.setAttribute('aria-label', 'Turn ' + d[0]); b.onclick = function () { doMove(k, d[1]); }; grp.appendChild(b); }); bar.appendChild(grp);
        });
      }
      var bar2 = PG.el('div', 'pg-bar'); host.appendChild(bar2);
      PG.seg(bar2, [[2, '2×2'], [3, '3×3']], N, function (v) { N = v; PG.store.set('cube-size', v); model = CubeModel(N); hist = []; queue = []; turn = null; scrambled = 0; msg.textContent = ''; trail(); moveButtons(); });
      PG.button(bar2, 'Scramble', function () {
        if (queue.length || turn) return; var names = Object.keys(MOVES).filter(function (k) { return N === 3 || MOVES[k][1] !== 0; }), prev = '';
        for (var i = 0; i < (N === 2 ? 9 : 16); i++) { var k; do { k = names[Math.floor(Math.random() * names.length)]; } while (k === prev); prev = k; doMove(k, Math.random() < .5 ? 1 : -1, false, true); }
        scrambled = 10; msg.textContent = 'Scrambled. Drag the stickers to put it back, or press Undo all.';
      });
      PG.button(bar2, 'Undo move', function () { if (!hist.length || queue.length || turn) return; var m = hist.pop(), d = fromName(m); queue.push({ ax: d.ax, layer: d.layer, k: -d.k, silent: true }); trail(); if (!hist.length && scrambled) unlock('rewind'); });
      PG.button(bar2, 'Undo all', function () {
        if (queue.length || turn) return; var n = hist.length, had = scrambled && n >= 8;
        hist.slice().reverse().forEach(function (m) { var d = fromName(m); queue.push({ ax: d.ax, layer: d.layer, k: -d.k, silent: true, fast: true }); });
        hist = []; trail(); if (had) setTimeout(function () { unlock('rewind'); }, n * 90 + 100);
      });
      PG.button(bar2, 'Reset', function () { model.reset(); hist = []; queue = []; turn = null; scrambled = 0; msg.textContent = ''; trail(); });
      host.appendChild(msg); host.appendChild(trailEl); host.appendChild(secEl); chips(); trail(); moveButtons();
      var off = PG.keyHandler(function (e) { var k = e.key.toUpperCase(); if (MOVES[k] && !e.ctrlKey && !e.metaKey && !e.altKey && (N === 3 || MOVES[k][1] !== 0)) { doMove(k, e.shiftKey ? -1 : 1); e.preventDefault(); } });
      var lp = PG.loop(function (dt) {
        if (dead) return; step(dt);
        if (!PG.reducedMotion() && !grab) { yaw += vyaw; pitch = clamp(pitch + vpitch, -1.45, 1.45); if (userSpun) { vyaw *= 0.985; vpitch *= 0.9; } }
        draw();
      });
      return { destroy: function () { dead = true; lp.stop(); off(); cv.destroy(); }, _model: function () { return model; }, _queue: function () { return queue.length + (turn ? 1 : 0); } };
    }
  });

  /* ------------------------------------------------------------------ Liquid Playground
     A ring of liquid light: N points joined by springs, integrated with small fixed steps so it cannot blow up however long a frame takes. */
  function liquidStep(r, v, N, dt, push) {
    /* stiffness, neighbour coupling and damping chosen so the explicit step stays stable at dt <= 1/120 (checked by the tests) */
    var K = 55, C = 260, D = 3.4, i, l, rr;
    for (i = 0; i < N; i++) { l = r[(i + N - 1) % N]; rr = r[(i + 1) % N]; v[i] += (-K * r[i] + C * (l + rr - 2 * r[i]) - D * v[i] + (push ? push[i] : 0)) * dt; }
    for (i = 0; i < N; i++) { v[i] = clamp(v[i], -900, 900); r[i] += v[i] * dt; }
  }
  PG._test.liquidStep = liquidStep;
  PG.register('fidgets', 'liquid', {
    title: 'Liquid Playground', sub: 'A ring of liquid light. Push it with the pointer, click for a ripple, hold to stir.',
    mount: function (host) {
      var cv = PG.canvas(host, 1.7), ctx = cv.ctx, N = 160, r = new Float32Array(N), v = new Float32Array(N), push = new Float32Array(N), ptr = null, held = false, hue = 160, mode = 'light', prevPtr = null;
      function ang(i) { return i / N * TAU; }
      PG.drag(cv.cv, { hover: true, down: function (e) { held = true; ptr = cv.pos(e); ripple(ptr); }, move: function (e) { ptr = cv.pos(e); }, up: function () { held = false; } });
      cv.cv.addEventListener('pointerleave', function () { if (!held) ptr = null; });
      function ripple(p) {
        var cx = cv.w / 2, cy = cv.h / 2, a = Math.atan2(p.y - cy, p.x - cx), i0 = Math.round((a < 0 ? a + TAU : a) / TAU * N), inside = Math.hypot(p.x - cx, p.y - cy) < Math.min(cv.w, cv.h) * .3;
        for (var k = -8; k <= 8; k++) v[(i0 + k + N * 2) % N] += 140 * Math.exp(-k * k / 14) * (inside ? -1 : 1);
      }
      var b = PG.el('div', 'pg-bar'); host.appendChild(b); PG.seg(b, [['light', 'Light'], ['ink', 'Ink'], ['ember', 'Ember']], 'light', function (m) { mode = m; });
      PG.button(b, 'Splash', function () { for (var i = 0; i < N; i++) v[i] += (Math.random() - .5) * 260; });
      var acc = 0;
      function pathTo(g, cx, cy, R, scale) { g.beginPath(); for (var i = 0; i <= N; i++) { var k = i % N, a = ang(k), p = R + r[k] * scale; if (i) g.lineTo(cx + Math.cos(a) * p, cy + Math.sin(a) * p); else g.moveTo(cx + Math.cos(a) * p, cy + Math.sin(a) * p); } g.closePath(); }
      var lp = PG.loop(function (dt, t) {
        var w = cv.w, h = cv.h, cx = w / 2, cy = h / 2, R = Math.min(w, h) * .3, g = ctx, i;
        /* pointer force, spread over the nearby points, then fixed 1/240 s steps (never one big step) */
        for (i = 0; i < N; i++) {
          var a = ang(i), f = Math.sin(a * 3 + t * 1.3) * 7 + Math.sin(a * 5 - t * .9) * 4;          // a slow breathing so it is never dead still
          if (ptr) { var px = cx + Math.cos(a) * (R + r[i]), py = cy + Math.sin(a) * (R + r[i]), dx = px - ptr.x, dy = py - ptr.y, s = Math.max(34, R * .3), d2 = dx * dx + dy * dy;
            if (d2 < s * s * 9) { var kk = Math.exp(-d2 / (s * s)), radial = (Math.cos(a) * dx + Math.sin(a) * dy) / (Math.sqrt(d2) + 1); f += (held ? -1 : 1) * 520 * kk * radial; } }
          push[i] = f;
        }
        acc += Math.min(dt, 0.05); while (acc >= 1 / 240) { acc -= 1 / 240; liquidStep(r, v, N, 1 / 240, push); }
        var lim = R * .6; for (i = 0; i < N; i++) { if (r[i] > lim) { r[i] = lim; v[i] *= .5; } else if (r[i] < -lim) { r[i] = -lim; v[i] *= .5; } }
        hue = (hue + dt * 18) % 360;
        var ink = mode === 'ink'; g.globalCompositeOperation = 'source-over'; g.fillStyle = ink ? '#f3efe6' : '#05080d'; g.fillRect(0, 0, w, h); g.lineJoin = 'round';
        var pal = mode === 'ember' ? [12, 48] : ink ? [220, 250] : [hue, hue + 120];
        g.globalCompositeOperation = ink ? 'source-over' : 'lighter';
        /* glow, body and core as three whole-ring strokes (3 draw calls a frame instead of hundreds) */
        var grad = g.createConicGradient ? g.createConicGradient(t * .25, cx, cy) : null;
        function col(l, a) { return ink ? 'hsla(' + pal[0] + ',45%,' + (l - 52) + '%,' + a + ')' : 'hsla(' + pal[0] + ',95%,' + l + '%,' + a + ')'; }
        if (grad) { for (var s = 0; s <= 4; s++) grad.addColorStop(s / 4, ink ? 'hsla(' + (pal[0] + (pal[1] - pal[0]) * (s % 2 ? 1 : 0)) + ',50%,22%,1)' : 'hsla(' + (pal[0] + (pal[1] - pal[0]) * (s % 2 ? 1 : 0)) + ',95%,64%,1)'); }
        [[22, .07], [11, .16], [3.4, .95]].forEach(function (L) { pathTo(g, cx, cy, R, 1); g.lineWidth = L[0]; g.globalAlpha = L[1]; g.strokeStyle = grad || col(64, 1); g.stroke(); });
        if (!ink) { pathTo(g, cx, cy, R, 1); var rg = g.createRadialGradient(cx, cy, R * .5, cx, cy, R * 1.1); rg.addColorStop(0, 'hsla(' + pal[1] + ',90%,60%,0)'); rg.addColorStop(1, 'hsla(' + pal[1] + ',90%,60%,.08)'); g.globalAlpha = 1; g.fillStyle = rg; g.fill(); }
        g.globalAlpha = 1; g.globalCompositeOperation = 'source-over';
      });
      return { destroy: function () { lp.stop(); cv.destroy(); }, _ring: function () { return { r: r, v: v }; } };
    }
  });

  /* ------------------------------------------------------------------ Particle Field (also the old Particle Storm: pick Storm)
     Typed arrays, particles batched by colour so a frame is a dozen draw calls, and the particle count adapts to how fast the device is. */
  PG.register('fidgets', 'field', {
    title: 'Particle Field', sub: 'Particles drifting on a flow. Your pointer attracts, repels or swirls them; Storm turns them into a glowing vortex (click to fire a burst).',
    mount: function (host) {
      var cv = PG.canvas(host, 1.7), ctx = cv.ctx, MAX = 1400, N = 600, x = new Float32Array(MAX), y = new Float32Array(MAX), vx = new Float32Array(MAX), vy = new Float32Array(MAX), life = new Float32Array(MAX), hu = new Float32Array(MAX), ptr = null, mode = 'attract', down = false, i;
      function seed(k) { x[k] = Math.random() * cv.w; y[k] = Math.random() * cv.h; vx[k] = vy[k] = 0; hu[k] = Math.random(); life[k] = 3 + Math.random() * 6; }
      for (i = 0; i < MAX; i++) seed(i);
      function clearBg() { ctx.fillStyle = '#05080d'; ctx.fillRect(0, 0, cv.w, cv.h); } cv.onresize = clearBg; clearBg();
      function burst(p) { for (var k = 0; k < 90; k++) { var q = (Math.random() * N) | 0, a = Math.random() * TAU, s = 120 + Math.random() * 420; x[q] = p.x; y[q] = p.y; vx[q] = Math.cos(a) * s; vy[q] = Math.sin(a) * s; } }
      PG.drag(cv.cv, { hover: true, down: function (e) { down = true; ptr = cv.pos(e); if (mode === 'storm') burst(ptr); }, move: function (e) { ptr = cv.pos(e); }, up: function () { down = false; } });
      cv.cv.addEventListener('pointerleave', function () { if (!down) ptr = null; });
      var b = PG.el('div', 'pg-bar'); host.appendChild(b);
      PG.seg(b, [['attract', 'Attract'], ['repel', 'Repel'], ['swirl', 'Swirl'], ['storm', 'Storm']], 'attract', function (m) { mode = m; });
      PG.button(b, 'Scatter', function () { for (var k = 0; k < N; k++) { vx[k] += (Math.random() - .5) * 600; vy[k] += (Math.random() - .5) * 600; } });
      var ft = 0, nf = 0, BUCKETS = 10, paths = []; for (i = 0; i < BUCKETS; i++) paths.push(new Path2D());
      var lp = PG.loop(function (dt, t) {
        var g = ctx, w = cv.w, h = cv.h, storm = mode === 'storm', k;
        /* adapt: if frames take longer than ~22 ms on average, shed particles; if they are comfortably quick, bring some back */
        ft += dt; nf++; if (nf === 45) { var avg = ft / nf; if (avg > 0.022 && N > 220) N = Math.max(220, (N * .85) | 0); else if (avg < 0.0185 && N < MAX) N = Math.min(MAX, (N * 1.1 + 4) | 0); ft = 0; nf = 0; }
        g.globalCompositeOperation = 'source-over'; g.fillStyle = 'rgba(5,8,13,' + (PG.reducedMotion() ? .5 : storm ? .14 : .08) + ')'; g.fillRect(0, 0, w, h);
        for (k = 0; k < BUCKETS; k++) paths[k] = new Path2D();
        var tt = t * .25, sx = 6 / w, sy = 4 / h;
        for (k = 0; k < N; k++) {
          var px = x[k], py = y[k], fa = storm ? (Math.sin(px * sx + tt * 2) * Math.cos(py * sy * 1.3 - tt * 1.2) * 2 + Math.sin(py * sy * 2.1 + px * sx * .7 + tt * .8) * 1.2) : (Math.sin(px * .008 + tt) * 3 + Math.cos(py * .009 - tt * .8) * 3), amp = storm ? 260 : 120, ax = Math.cos(fa) * amp, ay = Math.sin(fa) * amp;
          if (ptr) {
            var dx = ptr.x - px, dy = ptr.y - py, d = Math.sqrt(dx * dx + dy * dy) + 10, kk = Math.min(storm ? 2.5 : 1, 160 / d) * (down ? (storm ? 2.4 : 2.6) : 1), nx = dx / d, ny = dy / d;
            if (mode === 'attract') { ax += nx * 900 * kk; ay += ny * 900 * kk; } else if (mode === 'repel') { ax -= nx * 1100 * kk; ay -= ny * 1100 * kk; }
            else if (mode === 'swirl') { ax += -ny * 1000 * kk + nx * 180 * kk; ay += nx * 1000 * kk + ny * 180 * kk; }
            else { var kz = Math.min(2.5, 240 / d) * (down ? 2.4 : 1); ax += (-ny * 900 + nx * (down ? 700 : 200)) * kz; ay += (nx * 900 + ny * (down ? 700 : 200)) * kz; }
          }
          var damp = storm ? .96 : .975; vx[k] = (vx[k] + ax * dt) * damp; vy[k] = (vy[k] + ay * dt) * damp;
          var ox = px, oy = py; px += vx[k] * dt; py += vy[k] * dt; life[k] -= dt;
          if (storm) { if (life[k] <= 0 || px < 0 || px > w || py < 0 || py > h) { seed(k); continue; } }
          else { if (px < 0) px += w; else if (px > w) px -= w; if (py < 0) py += h; else if (py > h) py -= h; if (Math.abs(px - ox) > w / 2 || Math.abs(py - oy) > h / 2) { x[k] = px; y[k] = py; continue; } }
          x[k] = px; y[k] = py;
          var sp = Math.min(.999, Math.sqrt(vx[k] * vx[k] + vy[k] * vy[k]) / 420), bkt = (sp * BUCKETS) | 0, pa = paths[bkt]; pa.moveTo(ox, oy); pa.lineTo(px, py);
        }
        g.lineWidth = storm ? 1.7 : 2; g.lineCap = 'round'; g.globalCompositeOperation = storm ? 'lighter' : 'source-over';
        for (k = 0; k < BUCKETS; k++) { var s = (k + .5) / BUCKETS, hue = storm ? 205 + s * 60 : 165 + s * 130; g.strokeStyle = 'hsla(' + hue + ',95%,' + (storm ? 52 + s * 26 : 60 + s * 20) + '%,' + (.35 + s * .6) + ')'; g.stroke(paths[k]); }
        g.globalCompositeOperation = 'source-over';
      });
      return { destroy: function () { lp.stop(); cv.destroy(); }, _count: function () { return N; } };
    }
  });
})();
