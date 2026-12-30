"""Settings, data folders and secrets.

Everything the app stores lives under one data folder (CRABVILLE_DATA, default ~/.crabville):

  settings.json     tank, slicer, print profiles, printers, hidden built-in pieces
  secrets/<id>.key  one file per printer API key (0600). Keys are write-only through the API: they are never
                    returned by any endpoint, never logged and never put on a command line.
  profiles/         print profiles you uploaded (PrusaSlicer config .ini)
  library/<id>/     your own pieces (imported or saved from a variation)
  catalog/          previews of the built-in pieces (rebuilt on demand)
  cache/ jobs/ layouts/ previews/ exports/
"""
import json, os, re, shutil, stat, threading, time
from . import GEN

DATA = os.path.abspath(os.path.expanduser(os.environ.get("CRABVILLE_DATA", "~/.crabville")))
# Browser build only: folders that are rebuilt on demand live in a separate, non-persistent location (CRABVILLE_TMP),
# so the browser keeps just the user's own data (settings, library, layouts, exports for the round trip).
TMP = os.environ.get("CRABVILLE_TMP", "")
EPHEMERAL = ("catalog", "cache", "jobs", "previews", "imports")
LOCK = threading.RLock()
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
SUBDIRS = ("catalog", "cache", "jobs", "layouts", "previews", "library", "exports", "imports", "profiles", "secrets")

BUILTIN_PROFILE = dict(id="prusa-mk4s-petg", name="Prusa MK4S, 0.4 mm HF nozzle, Prusament PETG (0.20 SPEED)",
                       ini="builtin:prusa-mk4s-petg", bed_w=250, bed_d=210, binary=True, lean=True, builtin=True)

DEFAULTS = {
    "version": 1,
    "tank": {"name": "20 gal long", "w": 762, "d": 305, "inW": 750, "inD": 293,
             "note": "outside 30 x 12 in; set the inside size on the plan"},
    "slicer": {"cmd": ""},                   # empty = look for PrusaSlicer automatically
    "colour": "#ff8000",
    "profiles": [BUILTIN_PROFILE],
    "printers": [],
    "hidden": [],                            # built-in piece ids hidden from the catalog
}


def path(*a):
    if TMP and a and a[0] in EPHEMERAL:
        return os.path.join(TMP, *a)
    return os.path.join(DATA, *a)


def ensure_dirs():
    for d in SUBDIRS:
        os.makedirs(path(d), exist_ok=True)
    try:
        os.chmod(path("secrets"), 0o700)
    except OSError:
        pass


def load():
    ensure_dirs()
    p = path("settings.json")
    s = json.load(open(p)) if os.path.exists(p) else {}
    out = json.loads(json.dumps(DEFAULTS))
    out.update({k: v for k, v in s.items() if k in DEFAULTS})
    if not any(x["id"] == BUILTIN_PROFILE["id"] for x in out["profiles"]):
        out["profiles"].insert(0, dict(BUILTIN_PROFILE))
    return out


def save(s):
    with LOCK:
        ensure_dirs()
        tmp = path("settings.json.tmp")
        json.dump(s, open(tmp, "w"), indent=1)
        os.replace(tmp, path("settings.json"))


def slug(text, taken=()):
    base = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:30] or "item"
    out, n = base, 2
    while out in taken:
        out, n = f"{base}-{n}", n + 1
    return out


# ---------- secrets ----------
def key_path(printer_id):
    if not ID_RE.match(printer_id):
        raise ValueError("bad printer id")
    return path("secrets", printer_id + ".key")


def set_key(printer_id, key):
    p = key_path(printer_id)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key.strip())
    os.chmod(p, 0o600)


def get_key(printer_id):
    p = key_path(printer_id)
    return open(p).read().strip() if os.path.exists(p) else ""


def has_key(printer_id):
    return os.path.exists(key_path(printer_id))


def delete_key(printer_id):
    p = key_path(printer_id)
    if os.path.exists(p):
        os.remove(p)


# ---------- profiles ----------
def profile_ini(prof):
    """Absolute path of a profile's slicer config."""
    ini = prof["ini"]
    if ini.startswith("builtin:"):
        return os.path.join(GEN, "profiles", ini[8:] + ".ini")
    p = path("profiles", os.path.basename(ini))
    if not os.path.isfile(p):
        raise FileNotFoundError(f"profile file {ini} is missing")
    return p


def get_profile(s, pid):
    for p in s["profiles"]:
        if p["id"] == pid:
            return p
    return s["profiles"][0]


def ini_facts(text):
    """Pull what the app needs from a PrusaSlicer config: bed size, whether it makes binary G-code."""
    kv = {}
    for l in text.splitlines():
        if "=" in l and not l.lstrip().startswith(("#", ";")):
            k, v = l.split("=", 1)
            kv[k.strip()] = v.strip()
    bed = None
    m = re.findall(r"(-?[\d.]+)x(-?[\d.]+)", kv.get("bed_shape", ""))
    if m:
        xs, ys = [float(a) for a, b in m], [float(b) for a, b in m]
        bed = (max(xs) - min(xs), max(ys) - min(ys))
    return dict(bed=bed, binary=kv.get("binary_gcode", "0") == "1", thumbnails=kv.get("thumbnails", ""),
                printer_model=kv.get("printer_model", ""), keys=len(kv))
