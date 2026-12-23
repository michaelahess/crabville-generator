"""Send a sliced plate to a printer. Three kinds are supported:

  prusalink   Prusa printers (MK4/MK4S/MK3.9/XL/Mini/Core One ...) running PrusaLink. Accepts .gcode and .bgcode.
  octoprint   OctoPrint. Accepts .gcode.
  moonraker   Klipper through Moonraker (Mainsail / Fluidd). Accepts .gcode.

Files are uploaded and NEVER started: you check the plate on the printer (and assign filament) and press print there.
The API key is read from the secrets folder only inside the request, sent only in the X-Api-Key header, and never
logged or returned. PrusaLink was used for real; OctoPrint and Moonraker are written to their documented upload APIs
and covered by tests against a mock server, not yet by a real printer of each kind.
"""
import json, os, re, time, urllib.error, urllib.parse, urllib.request, uuid
from . import settings

TYPES = {
    "prusalink": dict(label="PrusaLink (Prusa)", exts=(".bgcode", ".gcode"), port=80, storage=True),
    "octoprint": dict(label="OctoPrint", exts=(".gcode",), port=80, storage=False),
    "moonraker": dict(label="Moonraker (Klipper)", exts=(".gcode",), port=7125, storage=False),
}


def base_url(p):
    """http://host[:port] from what the user typed (an IP, a name, or a full URL)."""
    h = str(p.get("host") or "").strip().rstrip("/")
    if not h:
        raise ValueError("no host set")
    if "://" not in h:
        h = "http://" + h
    u = urllib.parse.urlparse(h)
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.path not in ("", "/"):
        raise ValueError("host must look like 192.168.1.50 or http://printer.local:7125 (no path, no login in the URL)")
    return f"{u.scheme}://{u.hostname}" + (f":{u.port}" if u.port else "")


def check(p):
    """Validate a printer record from the settings page. Returns the cleaned record."""
    if p.get("type") not in TYPES:
        raise ValueError("unknown printer type")
    name = str(p.get("name") or "").strip()
    if not name or len(name) > 40:
        raise ValueError("give the printer a name (up to 40 characters)")
    out = dict(id=p.get("id"), name=name, type=p["type"], host=str(p.get("host") or "").strip(),
               profile=str(p.get("profile") or ""), storage=str(p.get("storage") or "usb")[:20] or "usb")
    base_url(out)
    if not re.match(r"^[\w.-]+$", out["storage"]):
        raise ValueError("storage must be a plain name such as usb or local")
    return out


def remote_name(job_id, fname, ext):
    """Short printer file name (some printers reject long paths): crab_<MMDDHHMM>_P<n>_<tail>.<ext>, <= 60 chars."""
    base = os.path.splitext(fname)[0]
    m = re.match(r"(?:P|plate )(\d+)(?: -)? Crab (.*)", base)
    tail = re.sub(r"[^A-Za-z0-9]+", "_", m.group(2) if m else base).strip("_")
    stem = f"crab_{job_id[2:6]}{job_id[7:11]}_P{m.group(1) if m else 0}_{tail}"
    return stem[:52].rstrip("_") + ext


def _headers(p, extra=None):
    h = {"User-Agent": "crabville-generator", **(extra or {})}
    k = settings.get_key(p["id"])
    if k:
        h["X-Api-Key"] = k
    return h


def _open(req, timeout):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(65536)
    except urllib.error.HTTPError as e:
        return e.code, e.read(2000)
    except urllib.error.URLError as e:
        raise RuntimeError(f"cannot reach {req.full_url.split('/api')[0].split('/server')[0]}: {e.reason}")


def _multipart(fields, fname, data):
    b = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{fname}"\r\n'
                 f"Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={b}"


def test(p):
    """Ask the printer who it is. Returns {"ok", "message"}."""
    try:
        base = base_url(p)
        path = {"prusalink": "/api/version", "octoprint": "/api/version", "moonraker": "/server/info"}[p["type"]]
        code, body = _open(urllib.request.Request(base + path, headers=_headers(p)), 10)
    except Exception as e:
        return dict(ok=False, message=str(e)[:300])
    if code in (401, 403):
        return dict(ok=False, message=f"{base} answered, but the API key was refused (HTTP {code}).")
    if code != 200:
        return dict(ok=False, message=f"{base} answered HTTP {code}; is this the right type of printer?")
    try:
        j = json.loads(body)
    except ValueError:
        return dict(ok=False, message=f"{base} answered, but not like a {TYPES[p['type']]['label']} printer.")
    who = j.get("hostname") or j.get("server") or j.get("text") or (j.get("result") or {}).get("klippy_state") or "ok"
    return dict(ok=True, message=f"Connected: {who}")


def send(p, path, name):
    """Upload `path` as `name`; never starts the print. Returns {"ok", "name", "http"}."""
    ext = os.path.splitext(name)[1]
    if ext not in TYPES[p["type"]]["exts"]:
        raise RuntimeError(f"{TYPES[p['type']]['label']} printers do not take {ext} files; use a print profile that makes "
                           f"{' or '.join(TYPES[p['type']]['exts'])}")
    data = open(path, "rb").read()
    base = base_url(p)
    if p["type"] == "prusalink":
        url = f"{base}/api/v1/files/{urllib.parse.quote(p.get('storage') or 'usb')}/{urllib.parse.quote(name)}"
        req = urllib.request.Request(url, data=data, method="PUT", headers=_headers(
            p, {"Content-Type": "application/octet-stream", "Print-After-Upload": "?0", "Overwrite-File": "?0"}))
    elif p["type"] == "octoprint":
        body, ct = _multipart({"select": "false", "print": "false"}, name, data)
        req = urllib.request.Request(base + "/api/files/local", data=body, method="POST", headers=_headers(p, {"Content-Type": ct}))
    else:
        body, ct = _multipart({"root": "gcodes", "print": "false"}, name, data)
        req = urllib.request.Request(base + "/server/files/upload", data=body, method="POST", headers=_headers(p, {"Content-Type": ct}))
    code, resp = _open(req, 900)
    if code == 409:
        raise RuntimeError(f"{p['name']} already has {name} (or has it open). Delete it on the printer first.")
    if code in (401, 403):
        raise RuntimeError(f"{p['name']} refused the API key (HTTP {code}). Check it on the Settings page.")
    if code not in (200, 201, 204):
        raise RuntimeError(f"{p['name']} answered HTTP {code}")
    return dict(ok=True, name=name, http=code)
