"""Browser build: the self-hosted server's own routes, called in-process (no sockets, no subprocesses).

web/js/worker.js boots Pyodide with this module on the path, then calls handle() for every request the page's service
worker intercepts, and run_job() for the long jobs a request queued. Everything else (library, layouts, settings,
verification, import, export) is the same code the self-hosted version runs.
"""
import io, json, os, shutil, sys, time, traceback, urllib.parse

os.environ["CRABVILLE_WEB"] = "1"
os.environ.setdefault("CRABVILLE_DATA", "/data")           # IndexedDB-backed: settings, library, layouts, exports
os.environ.setdefault("CRABVILLE_TMP", "/tmp/cv")          # memory only: previews, cache, imports, catalog
os.environ["CRAB_WORKERS"] = "1"                           # one thread: the grid is computed in-process

from crabville import server, settings, jobs               # noqa: E402  (after the environment is set)

KEEP_EXPORTS = 6
KEEP_JOBS = 8
CACHE_LIMIT = 400 * 1024 * 1024


class _Headers(dict):
    def __init__(self, items):
        super().__init__({str(k).lower(): v for k, v in dict(items).items()})

    def get(self, k, d=None):
        return super().get(str(k).lower(), d)


def boot(catalog_index_json):
    """Called once after the data folder is mounted: make the folders, give the server its built-in piece index,
    and drop old exports (they are large)."""
    settings.ensure_dirs()
    with open(settings.path("catalog", "index.json"), "w") as f:
        f.write(catalog_index_json)
    d = settings.path("exports")
    old = sorted((os.path.getmtime(os.path.join(d, t)), t) for t in os.listdir(d))
    for _, t in old[:-KEEP_EXPORTS]:
        shutil.rmtree(os.path.join(d, t), ignore_errors=True)
    return True


def handle(method, url, headers, body):
    """-> (status, {header: value}, bytes). Mirrors server.H.do_GET / do_POST."""
    h = server.H.__new__(server.H)
    h.path = url
    h.headers = _Headers(headers)
    h.headers["content-length"] = str(len(body))
    h.rfile = io.BytesIO(bytes(body))
    out = {}

    def send(code, payload, ctype="text/html; charset=utf-8", extra=None):
        b = payload.encode() if isinstance(payload, str) else payload
        out.update(status=code, headers=dict({"Content-Type": ctype}, **(extra or {})), body=b)

    h.send = send
    h.allowed = lambda: True
    try:
        if url.split("?")[0] == "/api/backup" and method.upper() == "GET":
            send(200, backup_zip(), "application/zip", {"Content-Disposition": 'attachment; filename="crabville-backup.zip"'})
        elif url.split("?")[0] == "/api/restore" and method.upper() == "POST":
            try:
                send(200, json.dumps({"ok": True, "files": restore_zip(body)}), "application/json")
            except Exception as e:
                send(400, json.dumps({"ok": False, "error": str(e)[:300]}), "application/json")
        else:
            (h.do_POST if method.upper() == "POST" else h.do_GET)()
    except Exception as e:                                 # the real server answers 500 the same way
        traceback.print_exc()
        send(500, f"Server error: {str(e)[:300]}", "text/plain")
    if not out:
        send(500, "no response", "text/plain")
    return out["status"], out["headers"], out["body"]


def _tree_size(d):
    n = 0
    for dp, _, fs in os.walk(d):
        for f in fs:
            try:
                n += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return n


def tidy():
    """Memory is the limit in a browser tab: drop old job output and cached pieces (both can be regenerated)."""
    jd = settings.path("jobs")
    for t in sorted(os.listdir(jd))[:-KEEP_JOBS]:
        shutil.rmtree(os.path.join(jd, t), ignore_errors=True)
    if _tree_size(settings.path("cache")) > CACHE_LIMIT:
        free_space()


def backup_zip():
    """settings, layouts and your own pieces, as one zip (exports are large and can be made again)."""
    import zipfile
    buf = io.BytesIO()
    root = settings.DATA
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for part in ("settings.json", "layouts", "library"):
            p = os.path.join(root, part)
            if os.path.isfile(p):
                z.write(p, part)
            for dp, dn, fs in os.walk(p) if os.path.isdir(p) else []:
                dn[:] = [d for d in dn if d != ".history"]
                for f in fs:
                    z.write(os.path.join(dp, f), os.path.relpath(os.path.join(dp, f), root))
    return buf.getvalue()


def restore_zip(data):
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(bytes(data)))
    names = [n for n in z.namelist() if not n.endswith("/")]
    ok = ("settings.json",)
    for n in names:
        if n.startswith("/") or ".." in n.split("/") or not (n in ok or n.split("/")[0] in ("layouts", "library")):
            raise ValueError("this does not look like a Crabville backup")
    if not names:
        raise ValueError("the backup is empty")
    for part in ("layouts", "library"):
        shutil.rmtree(os.path.join(settings.DATA, part), ignore_errors=True)
    for n in names:
        dst = os.path.join(settings.DATA, n)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as f:
            f.write(z.read(n))
    settings.ensure_dirs()
    return len(names)


def take_pending():
    """Ids of the jobs the last request queued (the page runs them one after another)."""
    ids = list(server.PENDING)
    server.PENDING.clear()
    return ids


def job_info(jid):
    s = json.load(open(os.path.join(server.job_dir(jid), "job.json")))
    return {k: s.get(k) for k in ("id", "kind", "state", "name", "queued", "started", "ended", "result")}


def run_job(jid, on_line):
    """Run one queued job here (it blocks until done) and return its final view."""
    tidy()
    server.job_state(jid, state="running", started=time.time())
    jobs.PROGRESS = lambda line: on_line(jid, line)
    try:
        server.run_module("crabville.jobs", server.job_dir(jid), 0)
    finally:
        jobs.PROGRESS = None
    rp = os.path.join(server.job_dir(jid), "result.json")
    res = json.load(open(rp)) if os.path.exists(rp) else dict(ok=False, error="the job stopped without a result")
    server.job_state(jid, state="done" if res.get("ok") else "failed", ended=time.time(), result=res)
    return server.job_view(jid)


def free_space(prefix=("cache",)):
    """Forget cached full-resolution pieces (they can be regenerated) to give memory back."""
    for p in prefix:
        shutil.rmtree(settings.path(p), ignore_errors=True)
        os.makedirs(settings.path(p), exist_ok=True)


# ---- the entry points worker.js calls (JavaScript objects in, JavaScript objects out) ----
def handle_js(method, url, headers, body):
    from pyodide.ffi import to_js
    import js
    st, hd, b = handle(method, url, headers.to_py(), bytes(body.to_py()) if hasattr(body, "to_py") else b"")
    return to_js([st, hd, b], dict_converter=js.Object.fromEntries)


def pending_js():
    from pyodide.ffi import to_js
    import js
    return to_js([job_info(j) for j in take_pending()], dict_converter=js.Object.fromEntries)


def run_job_js(jid, on_line):
    from pyodide.ffi import to_js
    import js
    return to_js(run_job(jid, lambda j, l: on_line(j, l)), dict_converter=js.Object.fromEntries)
