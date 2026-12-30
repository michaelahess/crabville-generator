// Runs the browser build's Python stack under Node (same Pyodide, same WASM kernel, same Python sources) and exercises
// the routes the page uses. Usage: node web/tests/node_smoke.mjs [quick|full]
import { loadPyodide } from 'pyodide';
import ManifoldModule from 'manifold-3d';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { bootPython } from '../js/pyboot.js';
const here = path.dirname(fileURLToPath(import.meta.url)), web = path.join(here, '..');
const mode = process.argv[2] || 'quick';
const t0 = Date.now(), T = () => ((Date.now() - t0) / 1000).toFixed(1) + 's';
const wheel = fs.readdirSync(path.join(web, 'vendor')).find((f) => f.startsWith('trimesh') && f.endsWith('.whl'));
const catalogJson = fs.readFileSync(process.env.CATALOG || path.join(process.env.HOME, '.crabville/catalog/index.json'), 'utf8');
let py;
try { py = await bootPython({
  loadPyodide, indexURL: path.join(path.dirname(fileURLToPath(import.meta.resolve('pyodide'))), '/'), ManifoldModule,
  wheelName: wheel, wheelBytes: fs.readFileSync(path.join(web, 'vendor', wheel)), pySource: fs.readFileSync(path.join(web, 'py.zip')), catalogJson, persist: false,
  onStatus: (s) => console.log(T(), s),
}); } catch (e) { console.log('BOOT FAILED:', String(e.message || e).slice(-1500)); process.exit(1); }
console.log(T(), 'booted');

// ---- helpers: call a route the way the service worker will ----
py.runPython(`
import json, webbackend as wb
def call(method, url, obj=None, raw=None, headers=None):
    body = raw if raw is not None else (json.dumps(obj).encode() if obj is not None else b"")
    h = {"X-Crabville": "1"}; h.update(headers or {})
    st, hd, b = wb.handle(method, url, h, body)
    return st, hd.get("Content-Type", ""), bytes(b)
def jcall(method, url, obj=None, **k):
    st, ct, b = call(method, url, obj, **k)
    return st, json.loads(b)
def run_all_jobs():
    out = []
    for jid in wb.take_pending():
        lines = []
        v = wb.run_job(jid, lambda j, l: lines.append(l))
        out.append((jid, v, lines))
    return out
`);
const run = (code) => JSON.parse(py.runPython(`json.dumps(${code.trim().replace(/\n/g, '\n')})`));
const ok = (c, m) => { console.log(c ? 'PASS' : 'FAIL', m); if (!c) process.exitCode = 1; };

let r = run(`jcall("GET", "/api/settings")`);
ok(r[0] === 200 && r[1]['web'] === true, 'GET /api/settings web=true');
r = run(`jcall("GET", "/catalog/index.json")`);
ok(r[0] === 200 && r[1]['modules'].length >= 13, 'catalog index has built-in modules');
r = run(`jcall("POST", "/api/build", {"layout": {"pieces": [1]}})`);
ok(r[0] === 400, 'build is refused in the browser version');

const piece = process.argv[3] || 'C1';
console.log(T(), `export ${piece} ...`);
r = run(`jcall("POST", "/api/export", {"piece": {"id": "${piece}"}})`);
ok(r[0] === 200 && r[1]['job'], 'export queued: ' + JSON.stringify(r[1]));
py.runPython(`
def _run_jobs():
    return [(jid, v["state"], json.dumps(v.get("result")), lines[-6:]) for jid, v, lines in run_all_jobs()]
`);
const jobs = run(`_run_jobs()`);
for (const j of jobs) console.log(T(), 'job', j[0], j[1], String(j[2]).slice(0, 400), '\n   log tail:', j[3]);
ok(jobs.length === 1 && jobs[0][1] === 'done', 'export job done');
const files = JSON.parse(jobs[0][2]).files;
console.log(T(), 'files', files);
const jid = jobs[0][0];
py.runPython(`
def _size(url):
    st, ct, b = call("GET", url)
    return (st, ct, len(b))
`);
r = run(`_size("/files/${jid}/${files.find((f) => f.endsWith('.3mf'))}")`);
ok(r[0] === 200 && r[2] > 1000, '3MF downloadable, ' + r[2] + ' bytes');
globalThis.exp = { jid, file: files.find((f) => f.endsWith('.3mf')) };

if (mode === 'full') {
  console.log(T(), 'tunnel preview ...');
  r = run(`jcall("POST", "/api/preview", {"id": "C1"})`);
  ok(r[0] === 200 && r[1]['glb'], 'preview built: ' + JSON.stringify(r[1]).slice(0, 200));
  const g = run(`_size(jcall("POST", "/api/preview", {"id": "C1"})[1]["glb"])`);
  ok(g[0] === 200 && g[2] > 1000, 'preview GLB served ' + g[2]);
}

if (mode === 'full') {
  py.runPython(`
def _upload(jid, f):
    st, ct, b = call("GET", f"/files/{jid}/{f}")
    return jcall("POST", "/api/import/upload", raw=b, headers={"X-Filename": f})
`);
  console.log(T(), 'import round trip ...');
  r = run(`_upload("${exp.jid}", "${exp.file}")`);
  console.log(T(), 'upload/check ->', JSON.stringify(r[1]).slice(0, 700));
  ok(r[0] === 200 && r[1].token, 'upload accepted');
  const tok = r[1].token;
  r = run(`jcall("POST", "/api/import/commit", {"token": "${tok}", "options": {"name": "Smoke piece", "kind": "base"}})`);
  console.log(T(), 'commit ->', JSON.stringify(r[1]).slice(0, 500));
  r = run(`jcall("GET", "/api/library")`);
  ok(r[1].some((p) => p.origin === 'user'), 'library lists the saved piece');
  r = run(`jcall("GET", "/catalog/index.json")`);
  ok(r[1].modules.some((m) => m.origin === 'user' || m.origin === 'import' || m.origin === 'mine'), 'catalog index includes it (origins: ' + [...new Set(r[1].modules.map((m) => m.origin))] + ')');
  const lib = run(`jcall("GET", "/api/library")`)[1].find((p) => p.origin === 'user');
  if (lib) { const t = run(`_size("${lib.thumb}")`); ok(t[0] === 200 && t[2] > 500, 'library thumbnail served'); }
}
console.log(T(), 'done');
