// Page side of the browser build: starts the worker, answers the service worker's forwarded requests with it,
// and keeps the job table (the worker is busy while a job runs, so job-status polls are answered here).
const JOBID = /^[0-9]{6}-[0-9]{6}-[0-9a-f]{4}$/;

export function startEngine({ onStatus, onFatal }) {
  const worker = new Worker('/web/worker.js', { type: 'module' });
  const jobs = new Map();                       // id -> {id, kind, state, name, queued, ended, result, log[]}
  const waiting = new Map();                    // request id -> resolve
  let seq = 0, dead = false;
  const ready = new Promise((resolve, reject) => {
    worker.onmessage = (e) => {
      const m = e.data;
      if (m.type === 'status') onStatus(m.text);
      else if (m.type === 'ready') resolve();
      else if (m.type === 'fatal') { dead = true; onFatal(m.error); reject(new Error(m.error)); }
      else if (m.type === 'debug') console.log('[cv debug]', m.out);
      else if (m.type === 'response') { const r = waiting.get(m.id); waiting.delete(m.id); r && r(m); }
      else if (m.type === 'jobs-queued') for (const j of m.jobs) jobs.set(j.id, { ...j, state: 'queued', log: [] });
      else if (m.type === 'job-start') { const j = jobs.get(m.id); if (j) { j.state = 'running'; j.started = Date.now() / 1000; } }
      else if (m.type === 'job-log') { const j = jobs.get(m.id); if (j) { j.log.push(m.line); if (j.log.length > 400) j.log.splice(0, 100); } }
      else if (m.type === 'job-done') { const j = jobs.get(m.id); if (j) Object.assign(j, { state: m.view.state, result: m.view.result, ended: Date.now() / 1000 }); }
    };
    worker.onerror = (e) => { dead = true; const msg = 'The engine stopped (' + (e.message || 'out of memory?') + '). Reload the page to restart it.'; onFatal(msg); reject(new Error(msg)); };
    worker.postMessage({ type: 'start', base: location.origin + '/' });
  });

  const json = (obj, status = 200) => ({ status, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }, body: new TextEncoder().encode(JSON.stringify(obj)).buffer });

  function jobView(j) {
    const ahead = j.state === 'queued' ? [...jobs.values()].filter((o) => o.state === 'queued' && o.id < j.id).length + [...jobs.values()].filter((o) => o.state === 'running').length : 0;
    return { id: j.id, kind: j.kind, state: j.state, name: j.name, queued: j.queued, started: j.started, ended: j.ended, result: j.result, log: j.log.slice(-200), queue_ahead: ahead || undefined };
  }

  async function handle(req) {
    await ready;
    const u = new URL(req.url, location.origin);
    if (dead) return json({ error: 'the engine stopped: reload the page' }, 503);
    let m;
    if (req.method === 'GET' && u.pathname === '/api/jobs')
      return json([...jobs.values()].sort((a, b) => (a.id < b.id ? 1 : -1)).slice(0, 15).map((j) => ({ id: j.id, kind: j.kind, state: j.state, name: j.name, queued: j.queued, ended: j.ended })));
    if (req.method === 'GET' && (m = u.pathname.match(/^\/api\/job\/([^/]+)$/))) {
      if (!JOBID.test(m[1])) return json({ error: 'no such job' }, 404);
      const j = jobs.get(m[1]);
      return json(j ? jobView(j) : { id: m[1], state: 'queued', log: [] });          // the job is announced a moment after the request that made it
    }
    return new Promise((resolve) => {
      const id = ++seq;
      waiting.set(id, resolve);
      const hdr = Object.fromEntries(req.headers || []);
      worker.postMessage({ type: 'request', id, method: req.method, url: u.pathname + u.search, headers: hdr, body: req.body }, req.body ? [req.body] : []);
    });
  }

  // the service worker forwards intercepted fetches to this page
  navigator.serviceWorker.addEventListener('message', async (e) => {
    const m = e.data;
    if (m.type === 'cv-ping') return e.ports[0].postMessage({ engine: true });
    if (m.type !== 'cv-request') return;
    let r;
    try { r = await handle(m); } catch (err) { r = json({ error: String(err.message || err) }, 500); }
    e.ports[0].postMessage({ status: r.status, headers: r.headers, body: r.body }, r.body ? [r.body] : []);
  });
  window.cvDebug = (code) => worker.postMessage({ type: 'debug', id: 0, code });   // for troubleshooting: cvDebug("import sys; sys.version") logs the result
  return { ready };
}
