// Runs Python (Pyodide) off the page's main thread. One request at a time: a long job blocks this thread, so progress
// goes out as messages (they are delivered while Python is busy) and the page answers job-status polls itself.
import { bootPython, flush } from './pyboot.js';

const PYODIDE = 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/';
const plain = (v) => (v && v.toJs ? v.toJs({ dict_converter: Object.fromEntries }) : v);
let py = null, wb = null, flushing = false, dirty = false, timer = null;

function scheduleFlush() {
  dirty = true;
  clearTimeout(timer);
  timer = setTimeout(async () => {
    if (flushing) return scheduleFlush();
    flushing = true; dirty = false;
    try { await flush(py); } catch (e) { /* storage full or blocked: the session still works */ }
    flushing = false;
    if (dirty) scheduleFlush();
  }, 400);
}

async function start() {
  const here = new URL('./', import.meta.url).href, root = new URL('/', import.meta.url).href;
  const post = (status) => postMessage({ type: 'status', text: status });
  const { loadPyodide } = await import(PYODIDE + 'pyodide.mjs');
  const { default: ManifoldModule } = await import(here + 'vendor/manifold.js');
  const get = async (u, text) => { const r = await fetch(u, { cache: 'no-cache' }); if (!r.ok) throw new Error(`could not load ${u} (HTTP ${r.status})`); return text ? r.text() : r.arrayBuffer(); };
  const wheel = 'trimesh-5.2.6-py3-none-any.whl';
  const [pySource, wheelBytes, catalogJson] = await Promise.all([get(here + 'py.zip'), get(here + 'vendor/' + wheel), get(root + 'catalog/index.static.json', true)]);
  py = await bootPython({ loadPyodide, indexURL: PYODIDE, ManifoldModule, wheelName: wheel, wheelBytes, pySource, catalogJson, persist: true, onStatus: post });
  wb = py.pyimport('webbackend');
  globalThis.onJobLine = (jid, line) => postMessage({ type: 'job-log', id: jid, line });
  postMessage({ type: 'ready' });
}

async function request(m) {
  const mutating = m.method !== 'GET';
  let out;
  try {
    const [status, headers, body] = plain(wb.handle_js(m.method, m.url, m.headers, m.body ? new Uint8Array(m.body) : null));
    out = { status, headers, body };
  } catch (e) {
    out = { status: 500, headers: { 'Content-Type': 'application/json' }, body: new TextEncoder().encode(JSON.stringify({ error: String(e.message || e).slice(-400) })) };
  }
  const buf = out.body.buffer.slice(out.body.byteOffset, out.body.byteOffset + out.body.byteLength);
  postMessage({ type: 'response', id: m.id, status: out.status, headers: out.headers, body: buf }, [buf]);
  if (mutating) scheduleFlush();
  await runPending();
}

async function runPending() {
  const q = plain(wb.pending_js());
  if (!q.length) return;
  postMessage({ type: 'jobs-queued', jobs: q });
  for (const j of q) {
    postMessage({ type: 'job-start', id: j.id });
    await new Promise((r) => setTimeout(r, 0));          // let the message out before Python takes the thread
    let view;
    try { view = plain(wb.run_job_js(j.id, globalThis.onJobLine)); }
    catch (e) { view = { id: j.id, state: 'failed', result: { ok: false, error: 'the engine stopped: ' + String(e.message || e).slice(-300) } }; }
    postMessage({ type: 'job-done', id: j.id, view });
    scheduleFlush();
  }
}

let chain = Promise.resolve();
onmessage = (e) => {
  const m = e.data;
  if (m.type === 'start') chain = chain.then(() => start()).catch((err) => postMessage({ type: 'fatal', error: String(err.message || err) }));
  else if (m.type === 'request') chain = chain.then(() => request(m));
  else if (m.type === 'debug') chain = chain.then(() => { let out; try { out = String(py.runPython(m.code)); } catch (err) { out = 'ERR ' + err.message; } postMessage({ type: 'debug', id: m.id, out }); });
};
