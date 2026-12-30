"""Crabville Generator web server (standard library only).

    python -m crabville            # http://127.0.0.1:8096

Environment: CRABVILLE_DATA (data folder, default ~/.crabville), CRABVILLE_LISTEN (host:port, default 127.0.0.1:8096),
CRABVILLE_PASSWORD (optional: turns on HTTP basic auth, user "crab"), CRABVILLE_ALLOWED_HOSTS (extra Host names to accept
when you put it behind a proxy), CRABVILLE_SLICER (PrusaSlicer command if it is not found automatically).

Safety: by default it listens on this computer only. It has no accounts: anyone who can reach the port can use it, store
printer keys and send files to your printers. If you listen on a network address, set CRABVILLE_PASSWORD. State-changing
requests must carry the X-Crabville header (a web page on another site cannot send it), and requests whose Host header is
not this machine are refused (DNS rebinding).
"""
import base64, hmac, json, os, queue, re, secrets, shutil, subprocess, sys, threading, time, urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from . import __version__, STATIC, settings, library, printers
import crabrock as cr

LISTEN = os.environ.get("CRABVILLE_LISTEN", "127.0.0.1:8096")
PASSWORD = os.environ.get("CRABVILLE_PASSWORD", "")
WEB = os.environ.get("CRABVILLE_WEB") == "1"       # the browser build (Pyodide): same routes, no subprocesses, no printers, no slicer
PENDING = []                                        # browser build: jobs created by a request, run right after its response
NOT_IN_BROWSER = "this is the browser version: slicing and sending to printers are in the self-hosted version (see the project page)"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".json": "application/json", ".glb": "model/gltf-binary", ".png": "image/png", ".svg": "image/svg+xml",
         ".stl": "model/stl", ".3mf": "model/3mf"}
SAFE = re.compile(r"^[\w .+()-]{1,120}$")
JOBID = re.compile(r"^[0-9]{6}-[0-9]{6}-[0-9a-f]{4}$")
Q = queue.Queue()
_lock = threading.Lock()
_sync_lock = threading.Lock()          # preview and import checks: one at a time, outside the build queue
MAX_JSON = 4_000_000
MAX_UPLOAD = 250 * 1024 * 1024


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


# ---------- jobs ----------
def job_dir(jid):
    return settings.path("jobs", jid)


def job_state(jid, **kw):
    p = os.path.join(job_dir(jid), "job.json")
    with _lock:
        s = json.load(open(p)) if os.path.exists(p) else {}
        s.update(kw)
        json.dump(s, open(p + ".tmp", "w"), indent=1)
        os.replace(p + ".tmp", p)
    return s


def new_job(req):
    jid = time.strftime("%y%m%d-%H%M%S-") + secrets.token_hex(2)
    os.makedirs(job_dir(jid))
    json.dump(req, open(os.path.join(job_dir(jid), "request.json"), "w"), indent=1)
    job_state(jid, id=jid, kind=req.get("kind", "build"), state="queued", queued=time.time(),
              name=(req.get("layout") or {}).get("name", "") or (req.get("piece") or {}).get("id", ""))
    if WEB:
        PENDING.append(jid)
    else:
        Q.put(jid)
    return jid


def run_module(mod, d, timeout):
    if WEB:                      # no subprocesses in the browser: run the same module in this interpreter
        import importlib
        importlib.import_module(mod).main(d)
        return subprocess.CompletedProcess([], 0, "", "")
    env = dict(os.environ, CRABVILLE_DATA=settings.DATA)
    return subprocess.run([PY, "-m", mod, d], env=env, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def worker():
    while True:
        jid = Q.get()
        try:
            job_state(jid, state="running", started=time.time())
            r = run_module("crabville.jobs", job_dir(jid), 4 * 3600)
            if r.returncode:
                open(os.path.join(job_dir(jid), "log.txt"), "a").write((r.stdout + r.stderr)[-3000:])
            rp = os.path.join(job_dir(jid), "result.json")
            res = json.load(open(rp)) if os.path.exists(rp) else dict(ok=False, error=f"job process exit {r.returncode}")
            job_state(jid, state="done" if res.get("ok") else "failed", ended=time.time(), result=res)
        except Exception as e:
            job_state(jid, state="failed", ended=time.time(), result=dict(ok=False, error=str(e)[:300]))
        log("job", jid, job_state(jid)["state"])


def job_view(jid):
    d = job_dir(jid)
    s = json.load(open(os.path.join(d, "job.json")))
    lp = os.path.join(d, "log.txt")
    s["log"] = open(lp).read().splitlines()[-200:] if os.path.exists(lp) else []
    if s.get("state") == "queued":
        s["queue_ahead"] = Q.qsize()
    return s


def recent_jobs(n=15):
    out = []
    for jid in sorted(os.listdir(settings.path("jobs")), reverse=True)[:n]:
        p = os.path.join(job_dir(jid), "job.json")
        if JOBID.match(jid) and os.path.exists(p):
            s = json.load(open(p))
            out.append({k: s.get(k) for k in ("id", "kind", "state", "name", "queued", "ended")})
    return out


def requeue_unfinished():
    for jid in os.listdir(settings.path("jobs")):
        p = os.path.join(job_dir(jid), "job.json")
        if JOBID.match(jid) and os.path.exists(p) and json.load(open(p)).get("state") in ("queued", "running"):
            job_state(jid, state="failed", result=dict(ok=False, error="server restarted during the job; build again"))


# ---------- tunnel editor preview ----------
_prev_lock = threading.Lock()


def run_preview(b):
    import hashlib
    mid = str(b.get("id") or "")
    if mid not in cr.MODULES:
        raise ValueError("tunnels can be drawn on the built-in pieces only")
    tun = b.get("tunnels") or []
    if not isinstance(tun, list) or len(tun) > 12:
        raise ValueError("at most 12 tunnels")
    req = {"kind": "preview", "id": mid, "style": b.get("style") or None, "var": int(b.get("var") or 0), "tunnels": tun}
    gen_stamp = str(os.path.getmtime(os.path.join(settings.GEN, "crabrock.py")))
    key = hashlib.sha1((json.dumps(req, sort_keys=True) + gen_stamp).encode()).hexdigest()[:16]
    d = settings.path("previews")
    glb, mj = os.path.join(d, key + ".glb"), os.path.join(d, key + ".json")
    if not os.path.exists(mj):
        with _prev_lock:
            if not os.path.exists(mj):
                jd = os.path.join(d, key + ".job")
                os.makedirs(jd, exist_ok=True)
                req["out"] = glb
                json.dump(req, open(os.path.join(jd, "request.json"), "w"))
                r = run_module("crabville.jobs", jd, 900)
                rp = os.path.join(jd, "result.json")
                res = json.load(open(rp)) if os.path.exists(rp) else dict(ok=False, error=(r.stdout + r.stderr)[-500:])
                shutil.rmtree(jd, ignore_errors=True)
                if not res.get("ok"):
                    raise RuntimeError(res.get("error") or "preview failed")
                json.dump(res, open(mj, "w"))
    res = json.load(open(mj))
    res["glb"] = f"/previews/{key}.glb"
    return res


# ---------- catalog / library ----------
def layouts_all():
    d = settings.path("layouts")
    out = []
    for f in sorted(os.listdir(d)):
        if f.endswith(".json"):
            try:
                out.append(json.load(open(os.path.join(d, f))))
            except Exception:
                pass
    return out


def used_in(pid):
    return [l.get("name", "?") for l in layouts_all() if any(p.get("id") == pid for p in l.get("pieces") or [])]


def catalog_index():
    """Built-in index + your own pieces, hidden built-ins split off (layouts that use them keep working)."""
    s = settings.load()
    ip = settings.path("catalog", "index.json")
    if not os.path.exists(ip):
        return None
    idx = json.load(open(ip))
    mods, hidden = [], []
    for m in idx["modules"]:
        m["origin"] = "builtin"
        m["preview_url"] = f"/catalog/{m['preview']}?v={idx['version']}"
        if m.get("thumb"):
            m["thumb_url"] = f"/catalog/{m['thumb']}?v={idx['version']}"
        (hidden if m["id"] in s["hidden"] and m.get("kind") != "finish" else mods).append(m)
    for p in library.all_pieces():
        mods.append(library.index_entry(p))
    idx["modules"], idx["hidden"] = mods, hidden
    t = s["tank"]
    idx["tank"] = dict(name=t["name"], w=t["w"], d=t["d"], inW=t.get("inW"), inD=t.get("inD"))
    idx["builtin_version"] = idx["version"]
    return idx


def library_view():
    s = settings.load()
    ip = settings.path("catalog", "index.json")
    builtin = json.load(open(ip))["modules"] if os.path.exists(ip) else []
    out = []
    for m in builtin:
        out.append(dict(id=m["id"], name=m["name"], origin="builtin", kind=m["kind"], system=m.get("kind") == "finish",
                        hidden=m["id"] in s["hidden"], used_in=used_in(m["id"]), thumb=f"/catalog/{m['thumb']}" if m.get("thumb") else None))
    for p in library.all_pieces():
        out.append(dict(id=p["id"], name=p["name"], origin="user", kind=p["kind"], seat=p.get("seat"), pads=len(p.get("pads") or []),
                        hidden=False, used_in=used_in(p["id"]), thumb=f"/lib/{p['id']}/thumb.png?v={p['rev']}", rev=p["rev"],
                        verify=(p.get("verify") or {}).get("level"), summary=(p.get("verify") or {}).get("summary"),
                        lineage=p.get("origin"), supports=p.get("supports"), files=[k + ".stl" for k in p["parts"]]))
    return out


def public_settings():
    s = settings.load()
    if WEB:
        return dict(tank=s["tank"], slicer=dict(cmd="", found=False, using=""), colour=s["colour"], profiles=s["profiles"], printers=[],
                    types={}, version=__version__, data="this browser", protected=False, web=True)
    pr = [dict(p, has_key=settings.has_key(p["id"])) for p in s["printers"]]
    import plates
    sl = plates.find_slicer(s["slicer"].get("cmd", ""))
    return dict(tank=s["tank"], slicer=dict(cmd=s["slicer"].get("cmd", ""), found=bool(sl), using=" ".join(sl) if sl else ""),
                colour=s["colour"], profiles=s["profiles"], printers=pr, types={k: v["label"] for k, v in printers.TYPES.items()},
                version=__version__, data=settings.DATA, protected=bool(PASSWORD))


# ---------- upload to a printer ----------
def send_plate(jid, fname, printer_id):
    s = settings.load()
    pr = next((p for p in s["printers"] if p["id"] == printer_id), None)
    if not pr:
        raise ValueError("choose a printer")
    p = os.path.join(job_dir(jid), fname)
    if not (fname.endswith((".bgcode", ".gcode")) and os.path.isfile(p)):
        raise ValueError("no such plate file")
    res = (job_state(jid).get("result") or {})
    if res.get("profile") and pr.get("profile") and res["profile"] != pr["profile"]:
        raise ValueError(f"{pr['name']} uses a different print profile than this build ({res['profile']}); "
                         "build again for that printer's profile")
    name = printers.remote_name(jid, fname, os.path.splitext(fname)[1])
    r = printers.send(pr, p, name)
    ups = job_state(jid).get("uploads") or {}
    ups.setdefault(fname, []).append(dict(printer=pr["name"], name=name, at=time.time(), http=r["http"]))
    job_state(jid, uploads=ups)
    log("uploaded", fname, "to", pr["name"], "as", name)
    return dict(ok=True, name=name, printer=pr["name"])


# ---------- import ----------
def import_run(token, req, timeout=900):
    d = settings.path("imports", token)
    rp = os.path.join(d, "result.json")
    if os.path.exists(rp):
        os.remove(rp)
    json.dump(req, open(os.path.join(d, "request.json"), "w"))
    with _sync_lock:
        r = run_module("crabville.importer", d, timeout)
    if not os.path.exists(rp):
        raise RuntimeError("the check failed: " + (r.stdout + r.stderr)[-400:])
    return json.load(open(rp))


def clean_imports(max_age=2 * 86400):
    d = settings.path("imports")
    for t in os.listdir(d):
        p = os.path.join(d, t)
        if os.path.isdir(p) and time.time() - os.path.getmtime(p) > max_age:
            shutil.rmtree(p, ignore_errors=True)


# ---------- HTTP ----------
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, f, *a):
        pass

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (Exception, SystemExit) as e:
            import traceback
            print("request failed:", getattr(self, "path", "?"), flush=True)
            traceback.print_exc()
            try:
                self.send(500, f"Server error: {str(e)[:300]}", "text/plain")
            except Exception:
                pass

    def send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def json(self, obj, code=200):
        self.send(code, json.dumps(obj), "application/json", {"Cache-Control": "no-store"})

    def file(self, p, download=False):
        if not os.path.isfile(p):
            return self.send(404, "not found", "text/plain")
        ext = os.path.splitext(p)[1].lower()
        extra = {"Cache-Control": "no-cache"}
        if download:
            extra["Content-Disposition"] = f'attachment; filename="{os.path.basename(p)}"'
        self.send(200, open(p, "rb").read(), TYPES.get(ext, "application/octet-stream"), extra)

    def allowed(self):
        if PASSWORD:
            h = self.headers.get("Authorization", "")
            ok = False
            if h.startswith("Basic "):
                try:
                    u, _, p = base64.b64decode(h[6:]).decode().partition(":")
                    ok = hmac.compare_digest(u, "crab") & hmac.compare_digest(p, PASSWORD)
                except Exception:
                    pass
            if not ok:
                self.send(401, "password needed", "text/plain", {"WWW-Authenticate": 'Basic realm="Crabville"'})
                return False
        hh = (self.headers.get("Host") or "").strip().lower()
        host = hh[1:hh.index("]")] if hh.startswith("[") and "]" in hh else hh.rsplit(":", 1)[0] if hh.count(":") == 1 else hh
        lh = LISTEN.rsplit(":", 1)[0].strip("[]").lower()
        extra = {h.strip().lower() for h in os.environ.get("CRABVILLE_ALLOWED_HOSTS", "").split(",") if h.strip()}
        loop = lh in ("127.0.0.1", "localhost", "::1")
        if loop and host not in {"127.0.0.1", "localhost", "::1"} | extra:
            self.send(403, "this server only answers on localhost", "text/plain")
            return False
        return True

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_JSON:
            raise ValueError("request too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        if not self.allowed():
            return
        u = urllib.parse.urlparse(self.path)
        p = urllib.parse.unquote(u.path)
        if p == "/":
            return self.file(os.path.join(STATIC, "index.html"))
        if p == "/settings":
            return self.file(os.path.join(STATIC, "settings.html"))
        if p == "/healthz":
            return self.send(200, "ok", "text/plain")
        if p.startswith("/static/"):
            rel = os.path.normpath(p[len("/static/"):])
            if rel.startswith("..") or os.path.isabs(rel):
                return self.send(404, "not found", "text/plain")
            return self.file(os.path.join(STATIC, rel))
        if p.startswith("/previews/"):
            n = p[len("/previews/"):]
            if not re.match(r"^[0-9a-f]{16}\.glb$", n):
                return self.send(404, "not found", "text/plain")
            return self.file(settings.path("previews", n))
        m = re.match(r"^/imports/([0-9a-f]{12})/preview\.glb$", p)
        if m:
            return self.file(settings.path("imports", m.group(1), "preview.glb"))
        if p == "/catalog/index.json":
            idx = catalog_index()
            return self.json(idx) if idx else self.send(404, "no catalog yet", "text/plain")
        if p.startswith("/catalog/"):
            n = p[len("/catalog/"):]
            if not SAFE.match(n) or not n.endswith((".json", ".glb", ".png")):
                return self.send(404, "not found", "text/plain")
            return self.file(settings.path("catalog", n))
        m = re.match(r"^/lib/([\w-]+)/(preview\.glb|thumb\.png|main\.stl|walls\.stl|lid\.stl)$", p)
        if m and library.valid_id(m.group(1)):
            return self.file(settings.path("library", m.group(1), m.group(2)), download=m.group(2).endswith(".stl"))
        if p == "/api/layouts":
            return self.json(layouts_all())
        if p == "/api/jobs":
            return self.json(recent_jobs())
        if p == "/api/settings":
            return self.json(public_settings())
        if p == "/api/library":
            return self.json(library_view())
        m = re.match(r"^/api/job/([^/]+)$", p)
        if m:
            if not JOBID.match(m.group(1)) or not os.path.isdir(job_dir(m.group(1))):
                return self.json({"error": "no such job"}, 404)
            return self.json(job_view(m.group(1)))
        m = re.match(r"^/files/([^/]+)/([^/]+)$", p)
        if m:
            jid, f = m.groups()
            if not JOBID.match(jid) or not SAFE.match(f) or not f.endswith((".3mf", ".bgcode", ".gcode", ".stl")):
                return self.send(404, "not found", "text/plain")
            return self.file(os.path.join(job_dir(jid), f), download=True)
        self.send(404, "not found", "text/plain")

    def do_POST(self):
        if not self.allowed():
            return
        if self.headers.get("X-Crabville") != "1":
            return self.json({"error": "missing X-Crabville header"}, 403)
        u = urllib.parse.urlparse(self.path)
        p = u.path
        try:
            if p == "/api/import/upload":
                return self.import_upload()
            b = self.body()
        except Exception as e:
            return self.json({"error": f"bad request: {e}"}, 400)
        try:
            self.post(p, b)
        except ValueError as e:
            self.json({"error": str(e)[:400]}, 400)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.json({"error": str(e)[:400]}, 500)

    def import_upload(self):
        n = int(self.headers.get("Content-Length") or 0)
        fname = urllib.parse.unquote(self.headers.get("X-Filename") or "model.stl")
        fname = os.path.basename(fname)
        if os.path.splitext(fname)[1].lower() not in (".stl", ".3mf"):
            return self.json({"error": "only .stl and .3mf files can be imported"}, 400)
        if n <= 0 or n > MAX_UPLOAD:
            return self.json({"error": f"file must be 1 byte to {MAX_UPLOAD // 2**20} MB"}, 400)
        token = secrets.token_hex(6)
        d = settings.path("imports", token)
        os.makedirs(d)
        with open(os.path.join(d, "upload.bin"), "wb") as f:
            left = n
            while left:
                chunk = self.rfile.read(min(left, 1 << 20))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        json.dump(dict(filename=fname), open(os.path.join(d, "meta.json"), "w"))
        clean_imports()
        r = import_run(token, dict(action="check", options={"bed": self.bed()}))
        r["token"] = token
        self.json(r)

    def bed(self):
        s = settings.load()
        pr = settings.get_profile(s, None)
        return [pr["bed_w"], pr["bed_d"]]

    def post(self, p, b):
        s = settings.load()
        if WEB and (p in ("/api/build", "/api/upload", "/api/printers", "/api/printers/delete", "/api/printers/test", "/api/catalog/rebuild")
                    or p.startswith("/api/profiles")):
            return self.json({"error": NOT_IN_BROWSER}, 400)
        if p == "/api/layouts":
            name = str(b.get("name") or "").strip()
            if not name or len(name) > 60 or not re.match(r"^[\w .,+()-]+$", name):
                raise ValueError("name: 1-60 letters, digits, spaces, .,+()-")
            b["saved"] = time.time()
            fn = re.sub(r"[^\w-]+", "_", name) + ".json"
            json.dump(b, open(settings.path("layouts", fn), "w"), indent=1)
            return self.json({"ok": True, "name": name})
        if p == "/api/layouts/delete":
            fn = re.sub(r"[^\w-]+", "_", str(b.get("name") or "")) + ".json"
            fp = settings.path("layouts", fn)
            if os.path.isfile(fp):
                os.remove(fp)
            return self.json({"ok": True})
        if p == "/api/build":
            lay = b.get("layout") or {}
            if not lay.get("pieces"):
                raise ValueError("the layout has no pieces")
            return self.json({"job": new_job({"kind": "build", "layout": lay, "profile": b.get("profile")})})
        if p == "/api/preview":
            try:
                return self.json(run_preview(b))
            except Exception as e:
                return self.json({"error": str(e)[:400]}, 400)
        if p == "/api/catalog/rebuild":
            return self.json({"job": new_job({"kind": "catalog", "ids": b.get("ids") or []})})
        if p == "/api/export":
            sp = b.get("piece") or {}
            if not re.match(r"^[A-Za-z0-9_-]{1,24}$", str(sp.get("id") or "")):
                raise ValueError("bad piece")
            tun = sp.get("tunnels") or None
            if tun is not None and (not isinstance(tun, list) or len(tun) > 12):
                raise ValueError("at most 12 tunnels")
            return self.json({"job": new_job({"kind": "export", "piece": dict(id=sp["id"], style=sp.get("style") or None,
                                                                               var=int(sp.get("var") or 0), tunnels=tun)})})
        if p == "/api/export-layout":
            lay = b.get("layout") or {}
            if not lay.get("pieces"):
                raise ValueError("the layout has no pieces")
            return self.json({"job": new_job({"kind": "layout3mf", "layout": lay})})
        if p == "/api/upload":
            jid, f = str(b.get("job") or ""), str(b.get("file") or "")
            if not JOBID.match(jid) or not SAFE.match(f):
                raise ValueError("bad job/file")
            try:
                return self.json(send_plate(jid, f, str(b.get("printer") or "")))
            except (ValueError,):
                raise
            except Exception as e:
                return self.json({"ok": False, "error": str(e)[:300]}, 502)
        # ----- library -----
        if p == "/api/import/check" or p == "/api/import/commit":
            t = str(b.get("token") or "")
            if not re.match(r"^[0-9a-f]{12}$", t) or not os.path.isdir(settings.path("imports", t)):
                raise ValueError("this upload has expired: upload the file again")
            o = dict(b.get("options") or {}, bed=self.bed())
            r = import_run(t, dict(action="commit" if p.endswith("commit") else "check", options=o))
            r["token"] = t
            return self.json(r, 200 if r.get("ok") or p.endswith("check") else 400)
        if p == "/api/library/from-export":
            with _sync_lock:
                d = settings.path("imports", "x" + secrets.token_hex(5))
                os.makedirs(d)
                try:
                    json.dump(dict(action="from_export", export=str(b.get("export") or ""),
                                   options=dict(b.get("options") or {}, bed=self.bed())), open(os.path.join(d, "request.json"), "w"))
                    r = run_module("crabville.importer", d, 900)
                    rp = os.path.join(d, "result.json")
                    res = json.load(open(rp)) if os.path.exists(rp) else dict(ok=False, error=(r.stdout + r.stderr)[-300:])
                finally:
                    shutil.rmtree(d, ignore_errors=True)
            return self.json(res, 200 if res.get("ok") else 400)
        if p == "/api/library/delete":
            pid = str(b.get("id") or "")
            if not library.get(pid):
                raise ValueError("not one of your pieces (built-in pieces can be hidden instead)")
            library.delete(pid)
            return self.json({"ok": True})
        if p == "/api/library/hide":
            pid = str(b.get("id") or "")
            if pid not in cr.MODULES or cr.MODULES[pid].kind == "finish":
                raise ValueError("only built-in pieces can be hidden (finish caps are always on)")
            h = set(s["hidden"])
            (h.add if b.get("hidden", True) else h.discard)(pid)
            s["hidden"] = sorted(h)
            settings.save(s)
            return self.json({"ok": True})
        if p == "/api/library/update":
            pid = str(b.get("id") or "")
            rec = library.get(pid)
            if not rec:
                raise ValueError("not one of your pieces")
            if "name" in b:
                nm = str(b["name"]).strip()
                if not nm or len(nm) > 60:
                    raise ValueError("name: 1-60 characters")
                rec["name"] = nm
            if "desc" in b:
                rec["desc"] = str(b["desc"])[:600]
            if b.get("supports") in ("none", "auto", "enforcers"):
                rec["supports"] = b["supports"]
            json.dump(rec, open(os.path.join(library.lib_dir(pid), "piece.json"), "w"), indent=1)
            return self.json({"ok": True})
        # ----- settings -----
        if p == "/api/settings":
            if "tank" in b:
                t = b["tank"]
                for k in ("w", "d", "inW", "inD"):
                    v = float(t.get(k))
                    if not 100 <= v <= 3000:
                        raise ValueError("tank sizes must be 100 to 3000 mm")
                    s["tank"][k] = v
                s["tank"]["name"] = str(t.get("name") or "")[:40]
            if "colour" in b:
                if not re.match(r"^#[0-9a-fA-F]{6}$", str(b["colour"])):
                    raise ValueError("colour like #ff8000")
                s["colour"] = b["colour"]
            if "slicer" in b:
                s["slicer"]["cmd"] = str((b["slicer"] or {}).get("cmd") or "")[:400]
            settings.save(s)
            return self.json({"ok": True})
        if p == "/api/printers":
            rec = printers.check(b)
            pid = b.get("id")
            if pid:
                if not any(x["id"] == pid for x in s["printers"]):
                    raise ValueError("no such printer")
            else:
                pid = settings.slug(rec["name"], {x["id"] for x in s["printers"]})
            rec["id"] = pid
            if rec["profile"] and not any(x["id"] == rec["profile"] for x in s["profiles"]):
                raise ValueError("unknown print profile")
            rec["profile"] = rec["profile"] or s["profiles"][0]["id"]
            s["printers"] = [x for x in s["printers"] if x["id"] != pid] + [rec]
            if b.get("key"):
                settings.set_key(pid, str(b["key"]))
            if b.get("clear_key"):
                settings.delete_key(pid)
            settings.save(s)
            return self.json({"ok": True, "id": pid})
        if p == "/api/printers/delete":
            pid = str(b.get("id") or "")
            s["printers"] = [x for x in s["printers"] if x["id"] != pid]
            settings.delete_key(pid)
            settings.save(s)
            return self.json({"ok": True})
        if p == "/api/printers/test":
            pid = str(b.get("id") or "")
            rec = next((x for x in s["printers"] if x["id"] == pid), None)
            if rec is None:
                rec = dict(printers.check(b), id=pid or "_test")
            return self.json(printers.test(rec))
        if p == "/api/profiles":
            text = str(b.get("ini") or "")
            name = str(b.get("name") or "").strip()
            if not name or len(name) > 80:
                raise ValueError("give the profile a name")
            if len(text) > 2_000_000 or "bed_shape" not in text:
                raise ValueError("this does not look like a PrusaSlicer config: in PrusaSlicer use File > Export > Export Config")
            facts = settings.ini_facts(text)
            if not facts["bed"]:
                raise ValueError("could not read the bed size (bed_shape) from the config")
            pid = settings.slug(name, {x["id"] for x in s["profiles"]})
            fn = pid + ".ini"
            open(settings.path("profiles", fn), "w").write("\n".join(l for l in text.splitlines()
                                                              if not l.startswith(("printhost_apikey", "print_host", "printhost_password", "printhost_user"))) + "\n")
            s["profiles"].append(dict(id=pid, name=name, ini=fn, bed_w=round(facts["bed"][0]), bed_d=round(facts["bed"][1]),
                                      binary=facts["binary"], lean=bool(b.get("lean", True)), builtin=False))
            settings.save(s)
            return self.json({"ok": True, "id": pid, "binary": facts["binary"], "bed": facts["bed"], "thumbnails": facts["thumbnails"]})
        if p == "/api/profiles/update":
            pr = next((x for x in s["profiles"] if x["id"] == b.get("id")), None)
            if not pr:
                raise ValueError("no such profile")
            if "lean" in b:
                pr["lean"] = bool(b["lean"])
            if "name" in b and not pr.get("builtin"):
                pr["name"] = str(b["name"])[:80]
            settings.save(s)
            return self.json({"ok": True})
        if p == "/api/profiles/delete":
            pid = str(b.get("id") or "")
            pr = next((x for x in s["profiles"] if x["id"] == pid), None)
            if not pr or pr.get("builtin"):
                raise ValueError("the built-in profile cannot be deleted")
            if any(x.get("profile") == pid for x in s["printers"]):
                raise ValueError("a printer still uses this profile")
            s["profiles"] = [x for x in s["profiles"] if x["id"] != pid]
            try:
                os.remove(settings.path("profiles", os.path.basename(pr["ini"])))
            except OSError:
                pass
            settings.save(s)
            return self.json({"ok": True})
        self.send(404, "not found", "text/plain")


def serve():
    settings.ensure_dirs()
    requeue_unfinished()
    threading.Thread(target=worker, daemon=True).start()
    host, port = LISTEN.rsplit(":", 1)
    if host not in ("127.0.0.1", "localhost", "::1") and not PASSWORD:
        log("WARNING: listening on", host, "without CRABVILLE_PASSWORD: anyone on the network can use this and send files to your printers")
    if not os.path.exists(settings.path("catalog", "index.json")):
        log("no catalog yet: building the built-in piece previews (about a minute)")
        new_job({"kind": "catalog", "ids": []})
    log("Crabville Generator", __version__, "on http://%s:%s" % (host, port), "data", settings.DATA)
    ThreadingHTTPServer((host, int(port)), H).serve_forever()
