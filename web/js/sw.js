// Service worker of the browser build. It answers the app's own requests (/api/..., your pieces, downloads) by
// handing them to the page that runs the engine; everything else (pages, scripts, catalog images) is plain static files.
const FORWARD = /^\/(api\/|lib\/|previews\/|imports\/|files\/|healthz$|catalog\/index\.json$)/;
let engineId = null;

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));

async function findEngine(prefer) {
  const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
  if (engineId && all.some((c) => c.id === engineId)) return all.find((c) => c.id === engineId);
  const ordered = all.sort((a, b) => (a.id === prefer ? -1 : b.id === prefer ? 1 : 0));
  for (const c of ordered) {
    const ok = await new Promise((resolve) => {
      const ch = new MessageChannel();
      const t = setTimeout(() => resolve(false), 600);
      ch.port1.onmessage = (e) => { clearTimeout(t); resolve(!!(e.data && e.data.engine)); };
      c.postMessage({ type: 'cv-ping' }, [ch.port2]);
    });
    if (ok) { engineId = c.id; return c; }
  }
  return null;
}

self.addEventListener('fetch', (e) => {
  const u = new URL(e.request.url);
  if (u.origin !== self.location.origin || !FORWARD.test(u.pathname)) return;
  e.respondWith(forward(e));
});

async function forward(e) {
  const req = e.request, u = new URL(req.url);
  const client = await findEngine(e.clientId);
  if (!client) return new Response(JSON.stringify({ error: 'the Crabville engine is not running: open the app page' }), { status: 503, headers: { 'Content-Type': 'application/json' } });
  const body = req.method === 'GET' || req.method === 'HEAD' ? null : await req.arrayBuffer();
  const ch = new MessageChannel();
  const answer = new Promise((resolve) => { ch.port1.onmessage = (ev) => resolve(ev.data); });
  const transfer = body ? [ch.port2, body] : [ch.port2];
  client.postMessage({ type: 'cv-request', method: req.method, url: u.pathname + u.search, headers: [...req.headers], body }, transfer);
  const r = await answer;
  return new Response(r.body, { status: r.status, headers: r.headers });
}
