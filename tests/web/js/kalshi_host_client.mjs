// Drives the Kalshi bot's REAL browser-side clients (integrations/kalshi_bot/js) against the Quant Engine's server.
// usage: node kalshi_host_client.mjs <base url of the Quant Engine, e.g. http://localhost:5555>
import assert from 'node:assert/strict';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { dirname, join } from 'node:path';

const base = process.argv[2].replace(/\/+$/, '');
const kalshiJs = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..', 'integrations', 'kalshi_bot', 'js');
const mod = (f) => import(pathToFileURL(join(kalshiJs, f)).href);

// what the page the server served would give these modules
const cfg = { v: 'embedded', relay: 'kalshi', sync: 'sync', api: 'desktop/api', computer: 'test', local: true, os: 'linux', https: false, chromebook: false, port: 0 };
globalThis.window = { KQE_DESKTOP: cfg };
globalThis.location = { href: `${base}/kalshi-bot/app/` };
const store = new Map();
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)) };

const { desktopRelayUrl, desktopSyncUrl, desktopApi, createLease, LeaseError, desktopInfo, qrUrl } = await mod('desktop.js');
assert.equal(desktopRelayUrl(), `${base}/kalshi-bot/app/kalshi`);
assert.equal(desktopSyncUrl(), `${base}/kalshi-bot/app/sync`);
assert.equal(desktopApi('lease'), `${base}/kalshi-bot/app/desktop/api/lease`);

// ---- relay health, info, QR
const health = await (await fetch(`${desktopRelayUrl()}/health`)).json();
assert.deepEqual(health, { relay: 'kalshi', ok: true, desktop: true });
const info = await desktopInfo();
assert.ok(info.computer && info.urls && info.tailscale && 'lease' in info);
const qr = await fetch(qrUrl('https://example.com/x', 120));
assert.equal(qr.status, 200); assert.match(await qr.text(), /<svg/);

// ---- live lease: only one device trades live
const fetchAs = (host) => (url, init = {}) => fetch(url, init);
const pc = createLease({ fetchImpl: fetchAs(), id: 'd-pc', label: 'the computer' });
const phone = createLease({ fetchImpl: fetchAs(), id: 'd-phone', label: 'an iPhone' });
assert.equal(await pc.peek(), null);
const got = await pc.claim('demo');
assert.equal(got.device, 'd-pc');
await assert.rejects(() => phone.claim('demo'), (e) => e instanceof LeaseError && /the computer/.test(e.lease.label));
assert.equal(await pc.beat('demo'), true);
const lost = await phone.beat('demo');
assert.equal(typeof lost, 'object');                    // the phone is told who holds it
await phone.claim('demo', { force: true });
assert.equal((await pc.peek()).device, 'd-phone');
await phone.release();
assert.equal(await pc.peek(), null);

// ---- account sync with the bot's own crypto
const { createSync, SyncError } = await mod('sync.js');
const sync = createSync({ url: desktopSyncUrl(), iter: 1000 });
const backup = JSON.stringify({ kqe: 'account-backup', user: { salt: 'abc' }, vault: 'ciphertext-only' });
const email = `bot${Date.now()}@example.com`;
const created = await sync.push(email, 'correct horse', backup);
assert.equal(created.rev, 1); assert.equal(created.created, true);
const pulled = await sync.pull(email, 'correct horse');
assert.equal(pulled.rev, 1); assert.equal(pulled.backup, backup);
assert.equal((await sync.push(email, 'correct horse', backup, { rev: 1 })).rev, 2);
await assert.rejects(() => sync.push(email, 'correct horse', backup, { rev: 1 }), (e) => e instanceof SyncError && e.status === 409);
await assert.rejects(() => sync.pull(email, 'wrong password'), (e) => e instanceof SyncError && e.status === 401);
await sync.remove(email, 'correct horse');
await assert.rejects(() => sync.pull(email, 'correct horse'), (e) => e instanceof SyncError && e.status === 404);

// ---- phone watch mode
const { createMirror } = await mod('mirror.js');
const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
const url = desktopApi('mirror');
const pcMirror = createMirror({ key, url, device: 'pc' });
const watcher = createMirror({ key, url, device: 'phone' });
assert.equal(await watcher.read(), null);
await watcher.send('pause');
const cmds = await pcMirror.publish({ armed: true, balance: 12.5 });
assert.equal(cmds.length, 1); assert.equal(cmds[0].cmd, 'pause');
const seen = await watcher.read();
assert.equal(seen.balance, 12.5); assert.equal(seen.from, 'pc');
assert.deepEqual(await pcMirror.publish({ armed: true }), []);       // commands are handed over once
assert.equal(await createMirror({ key: await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']), url, device: 'x' }).read().then((s) => s.foreign), true);

console.log('kalshi host client: all checks passed');
