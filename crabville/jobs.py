"""One background job, run by the server as its own process so generation never blocks the page:

    python -m crabville.jobs JOBDIR        JOBDIR/request.json in; JOBDIR/log.txt and JOBDIR/result.json out

request kinds:
  build    {"layout": {...}, "profile": id}  every piece generated (or read from the library), verified, packed onto plates,
                                              written as 3MF, sliced
  export   {"piece": {id, style, var, tunnels}} full-resolution piece written as STL + 3MF in its assembled orientation
  layout3mf {"layout": {...}}                 the whole layout as one assembled 3MF
  catalog  {"ids": [...]}                     previews of the built-in pieces
  preview  {"id", "style", "var", "tunnels", "out"}  tunnel editor preview
"""
import hashlib, json, os, shutil, sys, time, traceback
import numpy as np
import trimesh
from . import settings, library, meshio, verify
import crabrock as cr

JOB = None
LOG = None
PROGRESS = None          # browser build: called with each log line so the page can show progress while the job runs


def log(*a):
    if PROGRESS:
        PROGRESS(" ".join(str(x) for x in a))
    if LOG:
        LOG.write(time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a) + "\n")
    else:
        print(*a)


# ---------- pieces ----------
class Info:
    """What the build needs to know about a piece (built-in module or library piece)."""
    def __init__(self, pid):
        self.id = pid
        if pid in cr.MODULES:
            m = cr.MODULES[pid]
            self.builtin, self.mod = True, m
            self.kind, self.seat, self.pads, self.split, self.style, self.name = m.kind, m.seat, [list(p) for p in m.pads], m.split, m.style, m.name
            self.supports = "enforcers"
        else:
            p = library.get(pid)
            if not p:
                raise ValueError(f"unknown piece {pid!r}")
            self.builtin, self.mod, self.rec = False, None, p
            self.kind, self.seat, self.pads, self.split, self.style, self.name = p["kind"], p.get("seat"), p.get("pads") or [], p.get("split"), p.get("style") or "strata", p["name"]
            self.supports = p.get("supports", "none")


def tunnels_key(t):
    return hashlib.sha1(json.dumps(t, sort_keys=True).encode()).hexdigest()[:8] if t else ""


def generate(pid, style, var, tun):
    """Built-in piece: full-resolution export, cached. Returns (cache dir, meta)."""
    mod = cr.MODULES[pid]
    style = style or mod.style
    if style not in ("strata", "smooth"):
        raise ValueError(f"unknown style {style!r}")
    var = int(var or 0)
    cdir = settings.path("cache", f"{pid}_{style}_v{var}_r{cr.VERSION}" + (f"_t{tunnels_key(tun)}" if tun else ""))
    mj = os.path.join(cdir, f"{pid}.json")
    if os.path.exists(mj):
        log(f"{pid} ({style}, variation {var}): from cache")
        return cdir, json.load(open(mj))
    log(f"{pid} ({style}, variation {var}): generating (about 1-3 min)")
    t0 = time.time()
    meta = cr.export(mod, cdir + ".tmp", var=var, style=style, log=log, tunnels=tun or None)
    if os.path.isdir(cdir):
        shutil.rmtree(cdir)
    os.replace(cdir + ".tmp", cdir)
    log(f"  done in {time.time() - t0:.0f}s")
    return cdir, meta


def world_parts(spec):
    """spec {id, style, var, tunnels} -> (parts {name: mesh in piece frame}, enforcers {name: mesh}, Info, meta).
    Parts are in the assembled (world) orientation, bottom at z = 0."""
    info = Info(spec["id"])
    if info.builtin:
        cdir, meta = generate(spec["id"], spec.get("style"), spec.get("var"), spec.get("tunnels"))
        parts, enf = {}, {}
        for k, f in meta["files"].items():
            m = trimesh.load(os.path.join(cdir, f["stl"]), process=False)
            Tinv = np.linalg.inv(np.array(f["T"]))
            m.apply_transform(Tinv)
            parts[k] = m
            if f.get("enforcer"):
                e = trimesh.load(os.path.join(cdir, f["enforcer"]), process=False)
                e.apply_transform(Tinv)
                enf[k] = e
        return parts, enf, info, meta
    parts, enf = library.load_parts(info.rec)
    return parts, enf, info, {}


# ---------- build ----------
def pins_mesh(n, d, length=14.0):
    """n loose pins, d x length, 0.5 mm chamfer at both ends, standing in a row (one object)."""
    import manifold3d as mf
    r = d / 2
    one = (mf.Manifold.cylinder(0.5, r - 0.5, r, 64) + mf.Manifold.cylinder(length - 1.0, r, r, 64).translate([0, 0, 0.5])
           + mf.Manifold.cylinder(0.5, r, r - 0.5, 64).translate([0, 0, length - 0.5]))
    allp = mf.Manifold()
    for i in range(n):
        allp += one.translate([(i % 4) * (d + 6), (i // 4) * (d + 6), 0])
    mg = allp.to_mesh()
    return trimesh.Trimesh(np.asarray(mg.vert_properties)[:, :3], np.asarray(mg.tri_verts), process=True)


def count_pins(pieces):
    n = 0
    for p in pieces:
        i = Info(p["id"])
        n += (2 if p.get("parent") else 0) + (2 if i.split is not None else 0)
    return n


def part_name(p, info, k):
    s = p["id"]
    if p.get("tunnels"):
        s += " t" + tunnels_key(p["tunnels"])[:4]
    if k != "main":
        s += " " + k
    if info.builtin:
        if p.get("style") and p["style"] != info.style:
            s += " " + p["style"]
        if int(p.get("var") or 0):
            s += f" s{int(p['var'])}"
    return s


def check_piece(parts, info, spec, bed, results, name):
    """Verify one piece's parts and log what is wrong; collect it in the build result."""
    rep = verify.verify_piece(parts, dict(seat=info.seat, pads=info.pads), bed=bed)
    bad = [c for c in rep["checks"] if c["level"] in ("fail", "warn")]
    for c in bad:
        log(f"  CHECK {c['level'].upper()} {name}: {c['title']}" + (f" ({c['detail']})" if c["detail"] else ""))
    if not bad:
        log(f"  checks: {verify.summarize(rep)}")
    results.append(dict(piece=name, level=rep["level"], problems=[dict(level=c["level"], title=c["title"], detail=c["detail"]) for c in bad]))


def build(req):
    import plates
    s = settings.load()
    prof = settings.get_profile(s, req.get("profile"))
    plates.configure(ini=settings.profile_ini(prof), bed=(prof["bed_w"], prof["bed_d"]), binary=prof.get("binary", True),
                     lean=prof.get("lean", True), slicer=plates.find_slicer(s["slicer"].get("cmd", "")))
    lay = req["layout"]
    pieces = lay.get("pieces") or []
    if not pieces:
        raise ValueError("the layout has no pieces")
    for p in pieces:
        Info(p["id"])
    parts, checks = [], []
    bed = (prof["bed_w"], prof["bed_d"])
    for p in pieces:
        pm, enf, info, meta = world_parts(p)
        if meta.get("tunnels"):
            log(f"  {len(meta['tunnels'])} drawn tunnel(s); ends open/closed: {[t.get('open') for t in meta['tunnels']]}")
        for w in meta.get("tunnel_warnings") or []:
            log("  WARNING: " + w)
        check_piece(pm, info, p, bed, checks, p["id"] + (" (variation)" if (p.get("var") or p.get("tunnels")) else ""))
        for k, m in pm.items():
            T = library.print_transform(k, m)
            pm_ = m.copy()
            pm_.apply_transform(T)
            e = enf.get(k)
            if e is not None:
                e = e.copy()
                e.apply_transform(T)
            parts.append(dict(name=part_name(p, info, k), mesh=pm_, enforcer=e,
                              auto_support=(not info.builtin and info.supports == "auto")))
    pins = lay.get("pins") or {}
    npins = count_pins(pieces) if pins.get("on") else 0
    if npins:
        d = float(pins.get("d") or 7.9)
        if not 7.0 <= d <= 8.2:
            raise ValueError("pin diameter should be 7.0-8.2 mm (sockets are 8.2)")
        parts.append(dict(name=f"pins {npins}x{d:g}", mesh=pins_mesh(npins, d), enforcer=None))
        log(f"pins: {npins} x {d:g} mm")
    log(f"{len(parts)} parts -> plates")
    res = plates.build_plates(parts, JOB, colour=lay.get("colour") or s.get("colour") or "#FF8000", log=log)
    return dict(plates=res, parts=[p["name"] for p in parts], pins=npins, checks=checks, profile=prof["id"],
                ext=(".bgcode" if prof.get("binary", True) else ".gcode"))


# ---------- export ----------
def export_piece(req):
    spec = req["piece"]
    parts, enf, info, meta = world_parts(spec)
    token = os.urandom(4).hex()
    d = settings.path("exports", token)
    os.makedirs(d)
    label = info.id + (f" s{int(spec['var'])}" if int(spec.get("var") or 0) else "") + (" tunnels" if spec.get("tunnels") else "")
    objs = []
    for k, m in parts.items():
        m.export(os.path.join(d, f"{k}.stl"))
        objs.append(dict(name=f"{label} {k} [cv:{token}:{k}]" if k != "main" else f"{label} [cv:{token}:main]", mesh=m))
    out_dir = JOB
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in label)
    for k, m in parts.items():
        m.export(os.path.join(out_dir, f"{safe}{'' if k == 'main' else '_' + k}.stl"))
    meshio.write_3mf(os.path.join(out_dir, f"{safe}.3mf"), objs, {"Title": f"Crabville piece {label}", "Application": "Crabville Generator"})
    json.dump(dict(token=token, spec=spec, decl=dict(kind=info.kind, seat=info.seat, pads=info.pads, split=info.split, style=info.style),
                   name=label, base_name=info.name, at=time.time(), parts=list(parts)), open(os.path.join(d, "ref.json"), "w"))
    rep = verify.verify_piece(parts, dict(seat=info.seat, pads=info.pads))
    log(f"checks: {verify.summarize(rep)}")
    return dict(token=token, files=sorted(f for f in os.listdir(out_dir) if f.endswith((".stl", ".3mf"))), label=label,
                level=rep["level"], problems=[dict(level=c["level"], title=c["title"], detail=c["detail"])
                                              for c in rep["checks"] if c["level"] in ("fail", "warn")])


def layout_3mf(req):
    """The whole layout as one assembled 3MF: every piece at its place in the tank (millimetres, tank front-left corner = 0)."""
    lay = req["layout"]
    pieces = lay.get("pieces") or []
    by = {p["uid"]: p for p in pieces}
    cache = {}

    def frame(p):
        if not p.get("parent"):
            return dict(x=p["x"], y=p["y"], z=0.0, rot=p.get("rot") or 0)
        par = by[p["parent"]]
        t = frame(par)
        pad = Info(par["id"]).pads[p["pad"]]
        a = np.radians(t["rot"])
        dx, dy = pad[1] * np.cos(a) - pad[2] * np.sin(a), pad[1] * np.sin(a) + pad[2] * np.cos(a)
        return dict(x=t["x"] + dx, y=t["y"] + dy, z=t["z"] + pad[3], rot=t["rot"])
    objs = []
    for p in pieces:
        pm, _, info, _ = world_parts(p)
        t = frame(p)
        for k, m in pm.items():
            m = m.copy()
            R = trimesh.transformations.rotation_matrix(np.radians(t["rot"]), [0, 0, 1])
            R[:3, 3] = [t["x"], t["y"], t["z"]]
            m.apply_transform(R)
            objs.append(dict(name=f"{p['id']}{'' if k == 'main' else ' ' + k} ({p['uid']})", mesh=m))
    name = "".join(c if c.isalnum() or c in "-_ " else "_" for c in (lay.get("name") or "layout")).strip() or "layout"
    meshio.write_3mf(os.path.join(JOB, f"{name}.3mf"), objs, {"Title": f"Crabville layout {name}", "Application": "Crabville Generator"})
    files = [f"{name}.3mf"]
    pins = lay.get("pins") or {}
    npins = count_pins(pieces) if pins.get("on") else 0
    if npins:                                  # the pins that join the pieces, as their own file (they are not part of the assembled model)
        d = float(pins.get("d") or 7.9)
        if not 7.0 <= d <= 8.2:
            raise ValueError("pin diameter should be 7.0-8.2 mm (sockets are 8.2)")
        fn = f"pins {npins}x{d:g}.stl"
        pins_mesh(npins, d).export(os.path.join(JOB, fn))
        files.append(fn)
        log(f"pins: {npins} x {d:g} mm")
    return dict(files=files, objects=len(objs), pins=npins)


# ---------- catalog / preview ----------
def catalog(req):
    import subprocess
    out = settings.path("catalog")
    cmd = [sys.executable, os.path.join(settings.GEN, "catalog.py"), out] + list(req.get("ids") or [])
    st = os.path.join(out, "stats.json")
    if os.path.exists(st):
        cmd += ["--stats", st]
    log("building catalog previews (about 1 min)")
    r = subprocess.run(cmd, capture_output=True, text=True)
    for l in (r.stdout + r.stderr).splitlines():
        log(l)
    if r.returncode:
        raise RuntimeError("catalog.py failed")
    return dict(catalog=True)


def preview(req):
    import catalog as catmod
    t0 = time.time()
    log(f"preview {req['id']} ({len(req.get('tunnels') or [])} drawn tunnels)")
    meta = catmod.preview_glb(req["id"], req["out"], style=req.get("style"), var=int(req.get("var") or 0), tunnels=req.get("tunnels"))
    log(f"  done in {time.time() - t0:.0f}s")
    return dict(tunnels=meta.get("tunnels") or [], warnings=meta.get("tunnel_warnings") or [], parts=meta.get("parts"))


def main(jobdir):
    global JOB, LOG
    JOB = jobdir
    LOG = open(os.path.join(JOB, "log.txt"), "a", buffering=1)
    req = json.load(open(os.path.join(JOB, "request.json")))
    try:
        fn = {"catalog": catalog, "preview": preview, "export": export_piece, "layout3mf": layout_3mf}.get(req.get("kind"), build)
        res = fn(req)
        res["ok"] = True
    except Exception as e:
        log("FAILED:", e)
        LOG.write(traceback.format_exc())
        res = dict(ok=False, error=str(e)[:500])
    json.dump(res, open(os.path.join(JOB, "result.json"), "w"), indent=1)
    log("finished" if res.get("ok") else "finished with an error")


if __name__ == "__main__":
    main(sys.argv[1])
