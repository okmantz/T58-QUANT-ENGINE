// The win-rate check must load and agree with the live tick-floor rule (it imported a function tickfloor.js did not export).
import test from 'node:test';
import assert from 'node:assert/strict';
import { tickFloorSide } from '../js/tickfloor.js';
import { winrateReport, tickFloorBets, formatReport } from '../js/winrate.js';

test('tick-floor side on a quote', () => {
  assert.deepEqual(tickFloorSide({ bid: 0.01, ask: 0.05 }), { side: 'no', price: 0.99 });
  assert.deepEqual(tickFloorSide({ bid: 0.95, ask: 0.99 }), { side: 'yes', price: 0.99 });
  assert.equal(tickFloorSide({ bid: 0.02, ask: 0.05 }), null);
});

test('the win-rate report runs on stored rows and counts the floor bets', () => {
  const rows = [
    { ticker: 'A', event: 'E1', bid: 0.01, ask: 0.04, result: 0, closeTs: 1 },
    { ticker: 'B', event: 'E2', bid: 0.96, ask: 0.99, result: 1, closeTs: 2 },
    { ticker: 'C', event: 'E3', bid: 0.01, ask: 0.04, result: 1, closeTs: 3 },
    { ticker: 'D', event: 'E4', bid: 0.01, ask: 0.40, result: 0, closeTs: 4 }, // spread too wide for the rule
  ];
  assert.deepEqual(tickFloorBets(rows).map((b) => b.win), [true, true, false]);
  assert.match(formatReport(winrateReport(rows)), /Tick floor/);
});
