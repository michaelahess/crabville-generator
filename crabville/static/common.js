// Shared by every page: state-changing requests carry X-Crabville (the server refuses POSTs without it, which
// keeps a web page on another site from driving this app), and small helpers.
(function () {
  const f = window.fetch.bind(window);
  window.fetch = (u, o) => {
    o = o || {};
    const same = typeof u === 'string' && (u.startsWith('/') || u.startsWith(location.origin));   // never add the header to other sites
    if (same && (o.method || 'GET').toUpperCase() === 'POST') o.headers = Object.assign({ 'X-Crabville': '1' }, o.headers || {});
    return f(u, o);
  };
  window.esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  window.api = async (url, body) => {
    const r = await fetch(url, { method: 'POST', body: JSON.stringify(body || {}) });
    let j = {}; try { j = await r.json(); } catch (e) { j = { error: 'HTTP ' + r.status }; }
    return j;
  };
})();
