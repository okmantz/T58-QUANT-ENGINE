/* Playground / Arcade: Chess vs computer, 2048 Quant Edition, Block Stacker. Local only. */
(function () {
  var PG = window.PG, CH = PG.chess;
  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }

  /* ------------------------------------------------------------------ Chess */
  PG.register('arcade', 'chess', {
    title: 'Chess vs computer', sub: 'Full rules: castling, en passant, promotion, draws. Drag a piece to its square, or tap a piece and then tap where it goes.',
    mount: function (host) {
      var st, hist, moves, last, level = PG.store.get('chess-level', 2), me = 'w', over = null, thinking = false, dead = false, timer = 0, stack = [];
      var row = PG.el('div', 'pg-row'), left = PG.el('div', 'pg-grow'), side = PG.el('div', 'pg-side'); row.appendChild(left); row.appendChild(side); host.appendChild(row);
      var msg = PG.el('div', 'pg-msg'), list = PG.el('div', 'pg-hint'), rec = PG.el('div', 'pg-hint');
      var bd = PG.mountChessBoard(left, {
        getState: function () { return st; }, flipped: function () { return me === 'b'; }, lastMove: function () { return last; },
        canMove: function () { return !over && !thinking && st.t === me; }, selectable: function () { return !over && !thinking && st.t === me; }, onMove: play
      });
      left.appendChild(msg);
      function newGame(color) {
        clearTimeout(timer); me = color || me; st = CH.start(); hist = [CH.key(st)]; moves = []; last = null; over = null; thinking = false; stack = []; bd.clear(); refresh();
        if (st.t !== me) engine();
      }
      function refresh() {
        bd.render(); var s = CH.status(st, hist);
        if (s.over) {
          if (!over) { var rr = PG.store.get('chess-rec', { w: 0, l: 0, d: 0 }); if (s.winner === me) rr.w++; else if (s.winner) rr.l++; else rr.d++; PG.store.set('chess-rec', rr); }
          over = s; msg.textContent = s.reason === 'checkmate' ? (s.winner === me ? 'Checkmate. You win!' : 'Checkmate. The computer wins.') : 'Draw by ' + (s.reason === 'material' ? 'insufficient material' : s.reason) + '.';
        } else msg.textContent = thinking ? 'Computer is thinking...' : (st.t === me ? (s.check ? 'Check! Your move.' : 'Your move.') : '');
        list.textContent = moves.length ? moves.map(function (m, i) { return (i % 2 ? '' : (i / 2 + 1) + '. ') + m; }).join(' ') : 'No moves yet.';
        var r = PG.store.get('chess-rec', { w: 0, l: 0, d: 0 }); rec.textContent = 'Record vs computer: ' + r.w + ' W / ' + r.d + ' D / ' + r.l + ' L';
      }
      function win() { }
      function play(m) { stack.push({ st: st, hist: hist.slice(), moves: moves.slice(), last: last }); moves.push(CH.san(st, m)); st = CH.apply(st, m); hist.push(CH.key(st)); last = m; refresh(); if (!over && st.t !== me) engine(); }
      function engine() {
        thinking = true; refresh();
        timer = setTimeout(function () {
          if (dead) return; var m = CH.best(st, level); thinking = false; if (!m) { refresh(); return; }
          moves.push(CH.san(st, m)); st = CH.apply(st, m); hist.push(CH.key(st)); last = m; refresh();
        }, 120);
      }
      var bar = PG.el('div', 'pg-bar'); left.appendChild(bar);
      PG.seg(bar, [[1, 'Easy'], [2, 'Casual'], [3, 'Club'], [4, 'Strong']], level, function (v) { level = v; PG.store.set('chess-level', v); });
      PG.button(bar, 'New game (White)', function () { newGame('w'); }, true); PG.button(bar, 'Play Black', function () { newGame('b'); });
      PG.button(bar, 'Undo', function () { if (thinking || !stack.length) return; var k = stack.length > 1 && st.t === me ? 2 : 1; if (st.t !== me) k = 1; var p; while (k-- > 0 && stack.length) p = stack.pop(); if (p) { st = p.st; hist = p.hist; moves = p.moves; last = p.last; over = null; bd.clear(); refresh(); } });
      PG.button(bar, 'Hint', function () { if (over || thinking || st.t !== me) return; var m = CH.best(st, 3, 500); if (m) { last = m; msg.textContent = 'Try ' + CH.san(st, m) + '.'; bd.render(); } });
      side.appendChild(PG.el('div', '', '<b style="color:var(--text)">Moves</b>')); side.appendChild(list); side.appendChild(rec);
      side.appendChild(PG.el('p', 'pg-hint', 'Levels: Easy plays loosely, Casual looks 2 moves ahead, Club about 4, Strong searches up to 5 plies with a time cap.'));
      newGame('w');
      return { destroy: function () { dead = true; clearTimeout(timer); } };
    }
  });

  /* ------------------------------------------------------------------ 2048 Quant Edition */
  var NAMES = { 2: 'Tick', 4: 'Candle', 8: 'Swing', 16: 'Trend', 32: 'Edge', 64: 'Alpha', 128: 'Sharpe', 256: 'Regime', 512: 'Book', 1024: 'Fund', 2048: 'Quant', 4096: 'Legend', 8192: 'Myth' };
  function tileColor(v) { var e = Math.log2(v); return 'hsl(' + (170 + e * 22) % 360 + ' 70% ' + (78 - Math.min(e, 11) * 2.6) + '%)'; }
  PG.register('arcade', '2048', {
    title: '2048 Quant Edition', sub: 'Merge equal tiles up the quant ladder: Tick, Candle, Swing ... Quant. Arrow keys, WASD or swipe.',
    mount: function (host) {
      var box = PG.el('div', 'g48'), grid = PG.el('div', 'g48-grid'), tilesEl = PG.el('div'), over = PG.el('div', 'g48-over');
      for (var i = 0; i < 16; i++) grid.appendChild(PG.el('div', 'g48-cell')); box.appendChild(grid); tilesEl.style.cssText = 'position:absolute;inset:0'; box.appendChild(tilesEl); box.appendChild(over); host.appendChild(box);
      var tiles, score, best = PG.store.get('g48-best', 0), nid = 0, prev = null, won = false, ended = false;
      var bar = PG.el('div', 'pg-bar'); host.appendChild(bar);
      var sc = PG.el('span', 'pg-stat'), bs = PG.el('span', 'pg-stat'); bar.appendChild(sc); bar.appendChild(bs);
      PG.button(bar, 'New game', start, true); PG.button(bar, 'Undo', function () { if (prev) { tiles = prev.t; score = prev.s; prev = null; ended = false; over.classList.remove('on'); draw(); } });
      var msg = PG.el('div', 'pg-msg'); host.appendChild(msg);
      function emptyCells() { var o = []; for (var r = 0; r < 4; r++) for (var c = 0; c < 4; c++) if (!tiles.some(function (t) { return t.r === r && t.c === c; })) o.push([r, c]); return o; }
      function spawn() { var e = emptyCells(); if (!e.length) return; var p = e[Math.floor(Math.random() * e.length)]; tiles.push({ id: ++nid, r: p[0], c: p[1], v: Math.random() < .9 ? 2 : 4, isNew: true }); }
      function start() { tiles = []; score = 0; prev = null; won = false; ended = false; over.classList.remove('on'); msg.textContent = ''; spawn(); spawn(); draw(); }
      function draw() {
        tilesEl.innerHTML = '';
        tiles.forEach(function (t) {
          var d = PG.el('div', 'g48-tile' + (t.v >= 1024 ? ' big' : '') + (t.isNew || t.merged ? ' pop' : ''), '<span>' + t.v + '</span><i>' + (NAMES[t.v] || '') + '</i>');
          d.style.setProperty('--r', t.r); d.style.setProperty('--c', t.c); d.style.background = tileColor(t.v); tilesEl.appendChild(d); t.isNew = false; t.merged = false;
        });
        if (score > best) { best = score; PG.store.set('g48-best', best); }
        sc.innerHTML = 'Score <b>' + score + '</b>'; bs.innerHTML = 'Best <b>' + best + '</b>';
      }
      function move(dir) {   // 0 left 1 up 2 right 3 down
        if (ended) return; var snap = { t: tiles.map(function (t) { return { id: t.id, r: t.r, c: t.c, v: t.v }; }), s: score }, moved = false, gained = 0;
        var grid2 = []; for (var r = 0; r < 4; r++) { grid2.push([null, null, null, null]); } tiles.forEach(function (t) { grid2[t.r][t.c] = t; });
        var out = [];
        for (var line = 0; line < 4; line++) {
          var cells = []; for (var k = 0; k < 4; k++) { var rr = dir === 0 || dir === 2 ? line : (dir === 1 ? k : 3 - k), cc = dir === 1 || dir === 3 ? line : (dir === 0 ? k : 3 - k); cells.push([rr, cc]); }
          var seq = cells.map(function (p) { return grid2[p[0]][p[1]]; }).filter(Boolean), res = [];
          for (var i = 0; i < seq.length; i++) {
            if (i + 1 < seq.length && seq[i].v === seq[i + 1].v) { var m = seq[i]; m.v *= 2; m.merged = true; gained += m.v; res.push(m); i++; } else res.push(seq[i]);
          }
          res.forEach(function (t, idx) { var p = cells[idx]; if (t.r !== p[0] || t.c !== p[1]) moved = true; t.r = p[0]; t.c = p[1]; out.push(t); });
          if (res.length !== seq.length) moved = true;
        }
        if (!moved) return; prev = snap; tiles = out; score += gained; spawn(); draw();
        if (!won && tiles.some(function (t) { return t.v >= 2048; })) { won = true; msg.textContent = 'Quant! You reached 2048. Keep going for Legend.'; }
        if (!emptyCells().length && !canMove()) { ended = true; over.innerHTML = '<div>No more merges<br><small>Score ' + score + '</small></div>'; over.classList.add('on'); }
      }
      function canMove() { var g = {}; tiles.forEach(function (t) { g[t.r + ',' + t.c] = t.v; }); return tiles.some(function (t) { return g[t.r + ',' + (t.c + 1)] === t.v || g[(t.r + 1) + ',' + t.c] === t.v; }); }
      var KEYS = { ArrowLeft: 0, a: 0, ArrowUp: 1, w: 1, ArrowRight: 2, d: 2, ArrowDown: 3, s: 3 };
      var off = PG.keyHandler(function (e) { if (e.ctrlKey || e.metaKey || e.altKey) return; var d = KEYS[e.key]; if (d !== undefined) { e.preventDefault(); move(d); } });
      var sx = 0, sy = 0;
      box.addEventListener('pointerdown', function (e) { sx = e.clientX; sy = e.clientY; });
      box.addEventListener('pointerup', function (e) { var dx = e.clientX - sx, dy = e.clientY - sy; if (Math.max(Math.abs(dx), Math.abs(dy)) < 24) return; if (Math.abs(dx) > Math.abs(dy)) move(dx < 0 ? 0 : 2); else move(dy < 0 ? 1 : 3); });
      start();
      return { destroy: function () { off(); } };
    }
  });

  /* ------------------------------------------------------------------ Block Stacker
     A real falling-block game: seven coloured pieces from a shuffled bag, standard wall kicks, hold, ghost piece, lock delay,
     line-clear flash, levels and a local top-5. The rules live in Engine (no DOM) so they can be tested on their own. */
  var SHAPES = {
    I: [[0, 1], [1, 1], [2, 1], [3, 1]], O: [[1, 0], [2, 0], [1, 1], [2, 1]], T: [[1, 0], [0, 1], [1, 1], [2, 1]], S: [[1, 0], [2, 0], [0, 1], [1, 1]],
    Z: [[0, 0], [1, 0], [1, 1], [2, 1]], J: [[0, 0], [0, 1], [1, 1], [2, 1]], L: [[2, 0], [0, 1], [1, 1], [2, 1]]
  };
  var SIZE = { I: 4, O: 4, T: 3, S: 3, Z: 3, J: 3, L: 3 };
  var COLOR = { I: '#35d7e8', O: '#f5d142', T: '#a86bff', S: '#4ee06b', Z: '#ff5d73', J: '#4d7cff', L: '#ff9a3c' };
  /* Standard wall kicks, written with y pointing UP as in the guideline tables; the engine flips y for the screen. Key = "from>to" rotation state. */
  var KICK = {
    JLSTZ: { '0>1': [[0, 0], [-1, 0], [-1, 1], [0, -2], [-1, -2]], '1>0': [[0, 0], [1, 0], [1, -1], [0, 2], [1, 2]], '1>2': [[0, 0], [1, 0], [1, -1], [0, 2], [1, 2]], '2>1': [[0, 0], [-1, 0], [-1, 1], [0, -2], [-1, -2]],
      '2>3': [[0, 0], [1, 0], [1, 1], [0, -2], [1, -2]], '3>2': [[0, 0], [-1, 0], [-1, -1], [0, 2], [-1, 2]], '3>0': [[0, 0], [-1, 0], [-1, -1], [0, 2], [-1, 2]], '0>3': [[0, 0], [1, 0], [1, 1], [0, -2], [1, -2]] },
    I: { '0>1': [[0, 0], [-2, 0], [1, 0], [-2, -1], [1, 2]], '1>0': [[0, 0], [2, 0], [-1, 0], [2, 1], [-1, -2]], '1>2': [[0, 0], [-1, 0], [2, 0], [-1, 2], [2, -1]], '2>1': [[0, 0], [1, 0], [-2, 0], [1, -2], [-2, 1]],
      '2>3': [[0, 0], [2, 0], [-1, 0], [2, 1], [-1, -2]], '3>2': [[0, 0], [-2, 0], [1, 0], [-2, -1], [1, 2]], '3>0': [[0, 0], [1, 0], [-2, 0], [1, -2], [-2, 1]], '0>3': [[0, 0], [-1, 0], [2, 0], [-1, 2], [2, -1]] }
  };
  function cellsFor(t, rot) { var c = SHAPES[t], n = SIZE[t]; for (var k = 0; k < rot; k++) c = c.map(function (p) { return [n - 1 - p[1], p[0]]; }); return c; }
  function Engine(rng) {
    var W = 10, H = 20, e = { W: W, H: H, rng: rng || Math.random };
    function bagFill() { var b = Object.keys(SHAPES); for (var i = b.length - 1; i > 0; i--) { var j = Math.floor(e.rng() * (i + 1)), t = b[i]; b[i] = b[j]; b[j] = t; } return b; }
    e.bag = []; e.queue = [];
    function draw() { if (!e.bag.length) e.bag = bagFill(); return e.bag.pop(); }
    function fill() { while (e.queue.length < 5) e.queue.push(draw()); }
    e.reset = function () { e.field = []; for (var y = 0; y < H; y++) e.field.push(new Array(W).fill('')); e.score = 0; e.lines = 0; e.level = 1; e.hold = null; e.canHold = true; e.over = false; e.combo = -1; e.bag = []; e.queue = []; e.cleared = []; e.lockResets = 0; fill(); e.spawn(); };
    e.fits = function (t, rot, x, y) { return cellsFor(t, rot).every(function (q) { var X = x + q[0], Y = y + q[1]; return X >= 0 && X < W && Y < H && (Y < 0 || !e.field[Y][X]); }); };
    e.spawn = function (type) { var t = type || e.queue.shift(); fill(); e.cur = { t: t, rot: 0, x: t === 'O' || t === 'I' ? 3 : 3, y: t === 'I' ? -1 : 0 }; e.canHold = true; e.lockResets = 0; if (!e.fits(t, 0, e.cur.x, e.cur.y)) e.over = true; return e.cur; };
    e.cells = function () { return cellsFor(e.cur.t, e.cur.rot).map(function (q) { return [e.cur.x + q[0], e.cur.y + q[1]]; }); };
    e.grounded = function () { return !e.fits(e.cur.t, e.cur.rot, e.cur.x, e.cur.y + 1); };
    e.move = function (dx) { if (e.over) return false; if (e.fits(e.cur.t, e.cur.rot, e.cur.x + dx, e.cur.y)) { e.cur.x += dx; e.lockResets++; return true; } return false; };
    e.rotate = function (dir) {
      if (e.over || e.cur.t === 'O') return false; var from = e.cur.rot, to = (from + (dir > 0 ? 1 : 3)) % 4, tab = (e.cur.t === 'I' ? KICK.I : KICK.JLSTZ)[from + '>' + to];
      for (var i = 0; i < tab.length; i++) { var nx = e.cur.x + tab[i][0], ny = e.cur.y - tab[i][1]; if (e.fits(e.cur.t, to, nx, ny)) { e.cur.rot = to; e.cur.x = nx; e.cur.y = ny; e.lockResets++; return true; } }
      return false;
    };
    e.softDrop = function () { if (e.over) return false; if (!e.grounded()) { e.cur.y++; e.score += 1; return true; } return false; };
    e.gravityStep = function () { if (!e.grounded()) { e.cur.y++; return true; } return false; };
    e.ghostY = function () { var y = e.cur.y; while (e.fits(e.cur.t, e.cur.rot, e.cur.x, y + 1)) y++; return y; };
    e.hardDrop = function () { if (e.over) return 0; var gy = e.ghostY(), d = gy - e.cur.y; e.cur.y = gy; e.score += d * 2; return e.lock(); };
    e.doHold = function () { if (e.over || !e.canHold) return false; var t = e.cur.t; if (e.hold) { var h = e.hold; e.hold = t; e.spawn(h); } else { e.hold = t; e.spawn(); } e.canHold = false; return true; };
    /* locks the piece and finds full rows; the rows stay in place (flagged in e.cleared) until collapse() so the UI can flash them */
    e.lock = function () {
      e.cells().forEach(function (q) { if (q[1] >= 0) e.field[q[1]][q[0]] = e.cur.t; else e.over = true; });
      var full = []; for (var y = 0; y < H; y++) if (e.field[y].every(Boolean)) full.push(y);
      e.cleared = full;
      if (full.length) { e.combo++; e.lines += full.length; e.score += [0, 100, 300, 500, 800][full.length] * e.level + (e.combo > 0 ? 50 * e.combo * e.level : 0); e.level = 1 + Math.floor(e.lines / 10); }
      else e.combo = -1;
      if (!full.length && !e.over) e.spawn();
      return full.length;
    };
    e.collapse = function () { var rows = e.cleared; e.cleared = []; if (!rows.length) return; var keep = e.field.filter(function (r, y) { return rows.indexOf(y) < 0; }); while (keep.length < H) keep.unshift(new Array(W).fill('')); e.field = keep; if (!e.over) e.spawn(); };
    e.interval = function () { return Math.max(0.05, Math.pow(0.8 - (e.level - 1) * 0.007, e.level - 1)); };   // seconds per row, the guideline curve
    e.reset();
    return e;
  }
  PG._test = PG._test || {}; PG._test.tetris = { Engine: Engine, SHAPES: SHAPES, cellsFor: cellsFor, KICK: KICK };

  function bevel(g, x, y, s, col, a) {
    g.globalAlpha = a == null ? 1 : a; g.fillStyle = col; g.fillRect(x, y, s, s);
    var b = Math.max(2, s * 0.16);
    g.fillStyle = 'rgba(255,255,255,.38)'; g.beginPath(); g.moveTo(x, y); g.lineTo(x + s, y); g.lineTo(x + s - b, y + b); g.lineTo(x + b, y + b); g.lineTo(x + b, y + s - b); g.lineTo(x, y + s); g.closePath(); g.fill();
    g.fillStyle = 'rgba(0,0,0,.32)'; g.beginPath(); g.moveTo(x + s, y + s); g.lineTo(x, y + s); g.lineTo(x + b, y + s - b); g.lineTo(x + s - b, y + s - b); g.lineTo(x + s - b, y + b); g.lineTo(x + s, y); g.closePath(); g.fill();
    g.fillStyle = 'rgba(255,255,255,.14)'; g.fillRect(x + b, y + b, s - 2 * b, (s - 2 * b) * 0.45);
    g.strokeStyle = 'rgba(0,0,0,.55)'; g.lineWidth = 1; g.strokeRect(x + .5, y + .5, s - 1, s - 1); g.globalAlpha = 1;
  }
  PG.register('arcade', 'tetris', {
    title: 'Block Stacker', sub: '← → move · ↑ or X rotate (Z the other way) · ↓ soft drop · Space hard drop · C hold · P pause. On a touch screen use the pad, or tap the board to rotate and drag sideways to move.',
    mount: function (host) {
      var box = PG.el('div'); box.style.cssText = 'max-width:430px;margin:0 auto'; host.appendChild(box);
      var cv = PG.canvas(box, 0.8), g = cv.ctx, dead = false, E = Engine(), state = 'play', acc = 0, lockT = 0, flashT = 0, best = PG.store.get('tetris-best', { scores: [] }), keys = {}, msg = '', msgT = 0, prevScore = 0, started = false;
      function end() { state = 'over'; var s = best.scores.concat([E.score]).sort(function (a, b) { return b - a; }).slice(0, 5); best = { scores: s }; PG.store.set('tetris-best', best); hsr(); }
      function newGame() { E.reset(); state = 'play'; acc = 0; lockT = 0; flashT = 0; msg = ''; keys = {}; started = true; }
      function afterLock(n) { if (E.over) { end(); return; } if (n) { state = 'clear'; flashT = 0.28; msg = ['', 'SINGLE', 'DOUBLE', 'TRIPLE', 'STACKER!'][n]; msgT = 1.1; } lockT = 0; acc = 0; }
      var act = {
        left: function () { if (state === 'play' && E.move(-1)) lockT = 0; }, right: function () { if (state === 'play' && E.move(1)) lockT = 0; },
        rotL: function () { if (state === 'play' && E.rotate(-1)) lockT = 0; }, rotR: function () { if (state === 'play' && E.rotate(1)) lockT = 0; },
        soft: function () { if (state === 'play') { if (!E.softDrop()) { lockT += 0.05; } else lockT = 0; } },
        drop: function () { if (state === 'play') afterLock(E.hardDrop()); },
        hold: function () { if (state === 'play' && E.doHold()) { lockT = 0; acc = 0; if (E.over) end(); } },
        pause: function () { if (state === 'play') state = 'pause'; else if (state === 'pause') state = 'play'; }
      };
      var pad = PG.el('div', 'tt-pad'); box.appendChild(pad);
      [['◀', 'left', 1], ['⟲', 'rotL'], ['⟳', 'rotR'], ['▶', 'right', 1], ['▼', 'soft', 1], ['⤓', 'drop'], ['Hold', 'hold']].forEach(function (b) {
        var el = PG.el('button', '', b[0]); el.type = 'button'; el.setAttribute('aria-label', b[1]);
        if (b[2]) { var t = 0; el.addEventListener('pointerdown', function (ev) { ev.preventDefault(); act[b[1]](); clearInterval(t); t = setInterval(act[b[1]], 90); }); ['pointerup', 'pointerleave', 'pointercancel'].forEach(function (n) { el.addEventListener(n, function () { clearInterval(t); }); }); }
        else el.addEventListener('pointerdown', function (ev) { ev.preventDefault(); act[b[1]](); });
        pad.appendChild(el);
      });
      /* tap the board to rotate, drag sideways to slide, flick down to drop */
      var tp = null;
      cv.cv.addEventListener('pointerdown', function (e) { tp = { x: e.clientX, y: e.clientY, t: performance.now(), cx: e.clientX, moved: false }; try { cv.cv.setPointerCapture(e.pointerId); } catch (x) {} });
      cv.cv.addEventListener('pointermove', function (e) { if (!tp) return; var dx = e.clientX - tp.cx, cw = cv.w / 15.5 * (cv.cv.getBoundingClientRect().width / cv.w); while (Math.abs(dx) > cw * 0.9) { (dx > 0 ? act.right : act.left)(); tp.cx += dx > 0 ? cw * 0.9 : -cw * 0.9; dx = e.clientX - tp.cx; tp.moved = true; } });
      cv.cv.addEventListener('pointerup', function (e) { if (!tp) return; var dy = e.clientY - tp.y, dt = performance.now() - tp.t; if (!tp.moved && Math.abs(dy) < 14 && dt < 350) { if (state === 'over') newGame(); else act.rotR(); } else if (dy > 70 && dt < 400 && !tp.moved) act.drop(); tp = null; });
      cv.cv.addEventListener('pointercancel', function () { tp = null; });
      var bar = PG.el('div', 'pg-bar'); box.appendChild(bar); PG.button(bar, 'New game', newGame, true); PG.button(bar, 'Pause', act.pause);
      var hs = PG.el('span', 'pg-stat'); bar.appendChild(hs);
      function hsr() { hs.innerHTML = 'Top scores: <b>' + (best.scores.length ? best.scores.join(' · ') : 'none yet') + '</b>'; } hsr();
      /* keyboard with delayed auto-repeat (DAS) for left, right and soft drop */
      var rep = {};
      function press(k) { var m = { ArrowLeft: 'left', a: 'left', ArrowRight: 'right', d: 'right', ArrowDown: 'soft', s: 'soft' }[k]; if (!m || rep[m]) return !!m; act[m](); rep[m] = { t: 0, first: true }; return true; }
      function release(k) { var m = { ArrowLeft: 'left', a: 'left', ArrowRight: 'right', d: 'right', ArrowDown: 'soft', s: 'soft' }[k]; if (m) delete rep[m]; }
      var off = PG.keyHandler(function (e) {
        if (e.ctrlKey || e.metaKey || e.altKey) return; var k = e.key, used = true;
        if (e.repeat && (k === ' ' || k === 'ArrowUp' || k === 'x' || k === 'z' || k === 'c')) { e.preventDefault(); return; }
        if (press(k)) { /* handled */ } else if (k === 'ArrowUp' || k === 'w' || k === 'x' || k === 'X') act.rotR(); else if (k === 'z' || k === 'Z') act.rotL();
        else if (k === ' ') act.drop(); else if (k === 'c' || k === 'C' || k === 'Shift') act.hold(); else if (k === 'p' || k === 'P' || k === 'Escape') act.pause(); else if (k === 'Enter' && state === 'over') newGame(); else used = false;
        if (used) e.preventDefault();
      });
      function up(e) { release(e.key); } window.addEventListener('keyup', up); window.addEventListener('blur', function () { rep = {}; });
      var fl = 0;
      function side(c, x, y, w, label, type) {
        g.fillStyle = 'rgba(255,255,255,.55)'; g.font = '600 ' + Math.round(c * .5) + 'px system-ui'; g.textAlign = 'left'; g.fillText(label, x, y);
        g.fillStyle = 'rgba(255,255,255,.05)'; g.fillRect(x, y + c * .25, w, c * 2.3); if (!type) return;
        var cells = SHAPES[type], n = SIZE[type], s = c * .62, minX = 9, maxX = -1, minY = 9, maxY = -1; cells.forEach(function (q) { minX = Math.min(minX, q[0]); maxX = Math.max(maxX, q[0]); minY = Math.min(minY, q[1]); maxY = Math.max(maxY, q[1]); });
        var ox = x + (w - (maxX - minX + 1) * s) / 2, oy = y + c * .25 + (c * 2.3 - (maxY - minY + 1) * s) / 2; cells.forEach(function (q) { bevel(g, ox + (q[0] - minX) * s, oy + (q[1] - minY) * s, s, COLOR[type], E.canHold || label !== 'HOLD' ? 1 : .4); });
      }
      var lp = PG.loop(function (dt) {
        if (dead) return;
        if (state === 'play') {
          Object.keys(rep).forEach(function (m) { var r = rep[m]; r.t += dt; var delay = r.first ? 0.15 : 0.04; if (r.t >= delay) { r.t -= delay; r.first = false; act[m](); } });
          acc += dt; var iv = E.interval(); while (acc >= iv && state === 'play') { acc -= iv; if (!E.gravityStep()) break; }
          if (E.grounded()) { lockT += dt; if (lockT >= 0.5 || E.lockResets > 15) { afterLock(E.lock()); } } else lockT = 0;
        } else if (state === 'clear') { flashT -= dt; if (flashT <= 0) { E.collapse(); if (E.over) end(); else state = 'play'; } }
        msgT = Math.max(0, msgT - dt);
        var w = cv.w, h = cv.h, c = Math.floor(Math.min(h / 20, w / 15.5)), bx = Math.round((w - c * 15.5) / 2), by = Math.round((h - c * 20) / 2);
        g.fillStyle = '#05080d'; g.fillRect(0, 0, w, h);
        g.fillStyle = '#0b1420'; g.fillRect(bx, by, c * 10, c * 20); g.strokeStyle = 'rgba(255,255,255,.05)'; g.lineWidth = 1; g.beginPath();
        for (var i = 1; i < 10; i++) { g.moveTo(bx + i * c + .5, by); g.lineTo(bx + i * c + .5, by + c * 20); } for (i = 1; i < 20; i++) { g.moveTo(bx, by + i * c + .5); g.lineTo(bx + c * 10, by + i * c + .5); } g.stroke();
        for (var y = 0; y < 20; y++) for (var x = 0; x < 10; x++) { var t = E.field[y][x]; if (t) bevel(g, bx + x * c, by + y * c, c, COLOR[t]); }
        if (state === 'clear') { var a = Math.abs(Math.sin(flashT * 22)) * .85; g.fillStyle = 'rgba(255,255,255,' + a + ')'; E.cleared.forEach(function (ry) { g.fillRect(bx, by + ry * c, c * 10, c); }); }
        if (state !== 'over' && state !== 'clear' && !E.over) {
          var gy = E.ghostY(), cc = cellsFor(E.cur.t, E.cur.rot);
          cc.forEach(function (q) { var X = E.cur.x + q[0], Y = gy + q[1]; if (Y >= 0) { g.strokeStyle = COLOR[E.cur.t]; g.globalAlpha = .55; g.lineWidth = 2; g.strokeRect(bx + X * c + 1.5, by + Y * c + 1.5, c - 3, c - 3); g.globalAlpha = 1; } });
          cc.forEach(function (q) { var X = E.cur.x + q[0], Y = E.cur.y + q[1]; if (Y >= 0) bevel(g, bx + X * c, by + Y * c, c, COLOR[E.cur.t]); });
        }
        g.strokeStyle = 'rgba(255,255,255,.18)'; g.lineWidth = 2; g.strokeRect(bx - 1, by - 1, c * 10 + 2, c * 20 + 2);
        var sx = bx + c * 10.6, sw = c * 4.4; side(c, sx, by + c * .6, sw, 'NEXT', E.queue[0]); side(c, sx, by + c * 3.9, sw, 'HOLD', E.hold);
        g.textAlign = 'left'; g.fillStyle = 'rgba(255,255,255,.55)'; g.font = '600 ' + Math.round(c * .5) + 'px system-ui';
        [['SCORE', E.score], ['LINES', E.lines], ['LEVEL', E.level], ['BEST', best.scores[0] || 0]].forEach(function (r, k) { var yy = by + c * (8 + k * 2.6); g.fillStyle = 'rgba(255,255,255,.55)'; g.font = '600 ' + Math.round(c * .5) + 'px system-ui'; g.fillText(r[0], sx, yy); g.fillStyle = '#fff'; g.font = '700 ' + Math.round(c * .95) + 'px ui-monospace, monospace'; g.fillText(String(r[1]), sx, yy + c * 1.05); });
        if (msgT > 0 && msg) { g.textAlign = 'center'; g.fillStyle = 'rgba(255,255,255,' + Math.min(1, msgT * 2) + ')'; g.font = '800 ' + Math.round(c * 1.1) + 'px system-ui'; g.fillText(msg, bx + c * 5, by + c * 6 - (1.1 - msgT) * c * 2); }
        if (state === 'pause' || state === 'over') {
          g.fillStyle = 'rgba(3,7,12,.72)'; g.fillRect(bx, by, c * 10, c * 20); g.textAlign = 'center'; g.fillStyle = '#fff'; g.font = '800 ' + Math.round(c * 1.2) + 'px system-ui';
          g.fillText(state === 'pause' ? 'PAUSED' : 'GAME OVER', bx + c * 5, by + c * 9); g.font = '600 ' + Math.round(c * .6) + 'px system-ui'; g.fillStyle = 'rgba(255,255,255,.7)';
          g.fillText(state === 'pause' ? 'press P to resume' : 'score ' + E.score + ' · tap or press Enter', bx + c * 5, by + c * 10.4);
        }
        g.textAlign = 'left';
      });
      return { destroy: function () { dead = true; lp.stop(); off(); window.removeEventListener('keyup', up); cv.destroy(); } };
    }
  });
})();
