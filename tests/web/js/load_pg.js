/* Loads the Playground scripts into a bare Node context (no browser) so their rules code can be tested on its own.
   Usage: const PG = require('./load_pg.js')(['pg-arcade.js']);  -> window.PG with PG._test populated. */
const fs = require('fs'), path = require('path'), vm = require('vm');
const STATIC = path.resolve(__dirname, '..', '..', '..', 'app', 'web', 'static');
module.exports = function (files) {
  const store = {};
  const ctx = { console, Math, Date, JSON, Object, Array, Number, String, Float32Array, Uint8Array, Int32Array, Map, Set, setTimeout, clearTimeout,
    performance: { now: () => Number(process.hrtime.bigint() / 1000000n) },
    localStorage: { getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; } },
    document: { addEventListener() {}, removeEventListener() {}, createElement: () => ({ style: {}, appendChild() {}, classList: { add() {}, remove() {}, toggle() {} } }), hidden: false },
    navigator: {}, requestAnimationFrame: () => 0, cancelAnimationFrame() {}, addEventListener() {}, removeEventListener() {},
    matchMedia: () => ({ matches: false }) };
  ctx.window = ctx; vm.createContext(ctx);
  ['pg-common.js', 'pg-chess-core.js'].concat(files || []).forEach(f => vm.runInContext(fs.readFileSync(path.join(STATIC, f), 'utf8'), ctx, { filename: f }));
  return ctx.PG;
};
