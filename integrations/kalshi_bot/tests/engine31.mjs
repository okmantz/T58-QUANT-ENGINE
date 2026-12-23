// overnight weather wired into the engine: paper-only until its own record passes, never below the floor, fillers stay off real money.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Engine } from '../js/engine.js';
import { MemStore } from '../js/store.js';
import { DEFAULTS } from '../js/config.js';

const NOW = Date.parse('2026-12-22T03:00:00Z');
const market = { ticker: 'KXHIGHNY-26DEC22-B62.5', series: 'KXHIGHNY', event: 'KXHIGHNY-26DEC22', title: 'NY high above 50', category: 'Climate and Weather', bid: 0.39, ask: 0.41, askSize: 500, bidSize: 500, strikeType: 'between', floor: 62, cap: 63, closeMs: NOW + 20 * 3600_000 };
const fc = { times: Array.from({ length: 24 }, (_, h) => `2026-12-22T${String(h).padStart(2, '0')}:00`), rows: Object.fromEntries(['gfs_seamless', 'ecmwf_ifs025', 'icon_seamless', 'gem_seamless'].map((m, i) => [m, Array(24).fill(57 + [-4, 0, 0, 4][i])])) };

function engine(bankroll, extra = {}) {
  const s = structuredClone(DEFAULTS); s.autoTrade = true; s.paperBankroll = bankroll; Object.assign(s, extra);
  const e = new Engine({ settings: s, store: new MemStore(), fetchImpl: async () => { throw new Error('offline'); }, now: () => NOW });
  e.running = true;
  e.sources.leanForecast = async () => fc;
  e.markets.set(market.ticker, { ...market });
  return e;
}

test('a qualifying market is bought on paper, held under the overnight tag, and leaves at least $5', async () => {
  const e = engine(100);
  assert.equal(await e.overnightBets(), 1, JSON.stringify(e.executor.journal.at(-1) || e.overnightStatus));
  const p = [...e.ledger.positions.values()][0];
  assert.equal(p.family, 'overnight');
  assert.ok(e.ledger.snapshot(e.markets, NOW).cash >= 5);
  assert.equal(await e.overnightBets(), 0, 'one bet per event');
});

test('outside 00:00-08:00 UTC nothing is bought', async () => {
  const e = engine(100); e.now = () => NOW + 12 * 3600_000;
  assert.equal(await e.overnightBets(), 0);
});

test('at the floor nothing is bought', async () => {
  const e = engine(5);
  assert.equal(await e.overnightBets(), 0);
});
