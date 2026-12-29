// Syntax-checks every JS file (browser modules + CLI + tests) and checks that every named import exists, so a typo can never ship. usage: npm run check
import { execFileSync } from 'node:child_process';
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
const walk = (d) => readdirSync(d).flatMap((f) => { if (['node_modules', '.git', 'www', 'android'].includes(f)) return []; const p = join(d, f); return statSync(p).isDirectory() ? walk(p) : /\.(m?js)$/.test(f) ? [p] : []; });
let bad = 0;
for (const f of walk('.')) { try { execFileSync(process.execPath, ['--check', f], { stdio: 'pipe' }); } catch (e) { bad++; console.log('✗', f, '\n', String(e.stderr)); } }
// A named import that the target file does not export only fails when the page or command is opened, so check them all here.
const strip = (s) => s.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
const exportsOf = (f, seen = new Set()) => {
  if (seen.has(f)) return new Set(); seen.add(f);
  const s = strip(readFileSync(f, 'utf8')), out = new Set();
  for (const m of s.matchAll(/^\s*export\s+(?:async\s+)?(?:function\*?|class|const|let|var)\s+([A-Za-z_$][\w$]*)/gm)) out.add(m[1]);
  for (const m of s.matchAll(/^\s*export\s+(?:const|let|var)\s+([^;\n]+)/gm)) for (const n of m[1].matchAll(/(?:^|,)\s*([A-Za-z_$][\w$]*)\s*=/g)) out.add(n[1]);
  for (const m of s.matchAll(/export\s*\{([^}]*)\}/g)) for (const n of m[1].split(',')) { const k = n.trim().split(/\s+as\s+/).pop(); if (k) out.add(k); }
  for (const m of s.matchAll(/export\s*\*\s*from\s*['"]([^'"]+)['"]/g)) for (const n of exportsOf(resolve(dirname(f), m[1]), seen)) out.add(n);
  return out;
};
for (const f of walk('.')) {
  for (const m of strip(readFileSync(f, 'utf8')).matchAll(/(?:^|\n)\s*(?:import|export)\s*(?:[\w$]+\s*,\s*)?\{([^}]*)\}\s*from\s*['"](\.[^'"]+)['"]/g)) {
    const t = resolve(dirname(f), m[2].split('?')[0]);
    if (!existsSync(t)) { bad++; console.log('✗', f, 'imports a missing file', m[2]); continue; }
    const have = exportsOf(t);
    for (const n of m[1].split(',')) { const k = n.trim().split(/\s+as\s+/)[0]; if (k && !have.has(k)) { bad++; console.log('✗', f, 'imports', k, 'which', m[2], 'does not export'); } }
  }
}
console.log(bad ? `${bad} problem(s) found` : 'all JS files parse cleanly and every import exists');
process.exit(bad ? 1 : 0);
