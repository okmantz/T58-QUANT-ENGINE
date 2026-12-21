// Background running (2026-12-20): timers that keep working, and one running bot per browser.
import test from 'node:test';
import assert from 'node:assert/strict';
import { sleep, every, singleTabEngine } from '../js/util.js';

/** a minimal stand-in for navigator.locks: exclusive, queued, abortable */
function fakeLocks() {
  const held = new Set(), queue = [];
  const grant = (name, cb, resolve, reject) => {
    held.add(name);
    Promise.resolve(cb()).then(resolve, reject).finally(() => {
      held.delete(name);
      const i = queue.findIndex((q) => q.name === name);
      if (i >= 0) { const q = queue.splice(i, 1)[0]; grant(name, q.cb, q.resolve, q.reject); }
    });
  };
  return { request: (name, { signal }, cb) => new Promise((resolve, reject) => {
    if (!held.has(name)) return grant(name, cb, resolve, reject);
    const q = { name, cb, resolve, reject };
    queue.push(q);
    signal?.addEventListener('abort', () => { const i = queue.indexOf(q); if (i >= 0) { queue.splice(i, 1); reject(new Error('aborted')); } });
  }) };
}
const fakeEngine = () => ({ running: false, starts: 0, start() { this.running = true; this.starts++; }, stop() { this.running = false; } });

test('sleep and every still work without a Worker (Node)', async () => {
  let n = 0;
  const stop = every(() => n++, 5);
  await sleep(40);
  stop();
  const seen = n;
  await sleep(20);
  assert.ok(seen >= 2);
  assert.equal(n, seen);
});

test('a second tab cannot run the bot while the first one does', async () => {
  const locks = fakeLocks();
  const a = fakeEngine(), b = fakeEngine();
  let blocked = 0;
  singleTabEngine(a, 'x', { locks, waitMs: 30 });
  singleTabEngine(b, 'x', { locks, waitMs: 30, onBlocked: () => blocked++ });
  a.start(); b.start();
  await sleep(60);
  assert.equal(a.running, true);
  assert.equal(b.running, false);
  assert.equal(blocked, 1);
  a.stop();
  await sleep(5);
  b.start();
  await sleep(5);
  assert.equal(b.running, true);
});

test('stop then start in the same tab restarts, and stop while waiting cancels', async () => {
  const locks = fakeLocks();
  const a = fakeEngine();
  singleTabEngine(a, 'x', { locks, waitMs: 50 });
  a.start(); a.start();
  await sleep(5);
  a.stop(); a.start();
  await sleep(5);
  assert.equal(a.running, true);
  assert.equal(a.starts, 2);
  a.stop(); a.start(); a.stop();
  await sleep(10);
  assert.equal(a.running, false);
});

test('without the Locks API the engine is left exactly as it was', () => {
  const a = fakeEngine(), start = a.start;
  singleTabEngine(a, 'x', { locks: null });
  assert.equal(a.start, start);
});
