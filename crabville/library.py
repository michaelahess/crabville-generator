"""Your own pieces: stored on disk, listed in the catalog next to the built-in ones.

DATA/library/<id>/
    piece.json        id, name, desc, kind, seat, pads, style, origin, parts, bbox, verify, rev, created, supports
    main.stl          (or walls.stl + lid.stl) in the piece's own frame: assembled orientation, bottom at z = 0
    main-enforcer.stl optional support enforcers, same frame
    preview.glb       coarse model for the page, thumb.png the catalog picture
    .history/<ts>/    earlier revisions (replacing a piece keeps the old files here)

A piece's printed orientation is derived: a lid prints upside down (print_transform), everything else prints as stored.
"""
import json, os, re, shutil, time
import numpy as np
import trimesh
import manifold3d as mf
from . import settings

PIECE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,23}$")
PART_NAMES = ("main", "walls", "lid")


def lib_dir(pid=None):
    return settings.path("library", pid) if pid else settings.path("library")


def valid_id(pid):
    return bool(PIECE_ID.match(str(pid)))


def print_transform(name, mesh):
    """4x4 that turns a stored (assembled) part into its printing orientation. Lids print upside down: a rotation of
    180 degrees about X (never a mirror), dropped back onto z = 0."""
    if name == "lid":
        top = float(mesh.bounds[1][2])
        return np.array([[1, 0, 0, 0], [0, -1, 0, 0], [0, 0, -1, top], [0, 0, 0, 1]], float)
    return np.eye(4)


def get(pid):
    p = os.path.join(lib_dir(pid), "piece.json")
    if not valid_id(pid) or not os.path.exists(p):
        return None
    return json.load(open(p))


def all_pieces():
    out = []
    d = lib_dir()
    for pid in sorted(os.listdir(d)):
        piece = get(pid)
        if piece:
            out.append(piece)
    return out


def load_parts(piece):
    """{part name: Trimesh} in the piece frame, and {part name: enforcer Trimesh}."""
    d = lib_dir(piece["id"])
    parts, enf = {}, {}
    for k, f in piece["parts"].items():
        parts[k] = trimesh.load(os.path.join(d, f["stl"]), process=False)
        if f.get("enforcer"):
            enf[k] = trimesh.load(os.path.join(d, f["enforcer"]), process=False)
    return parts, enf


def new_id(name, taken):
    """A short unique id from a name: letters/digits, up to 14 characters + a 4 character tail when taken."""
    base = re.sub(r"[^A-Za-z0-9]+", "", name)[:14] or "piece"
    pid, n = base, 2
    while pid in taken:
        pid = f"{base[:14]}{n}"
        n += 1
    return pid


def _simplified_glb(parts, out_glb, max_faces=140000):
    scene = trimesh.Scene()
    total = sum(len(m.faces) for m in parts.values())
    tol = 0.05
    from .verify import _merged
    for k, m in parts.items():
        m = _merged(m)
        try:                       # a broken (non-manifold) model still gets a preview, just not a simplified one
            man = mf.Manifold(mf.Mesh(vert_properties=np.asarray(m.vertices, np.float32), tri_verts=np.asarray(m.faces, np.uint32)))
            t = tol
            while man.num_tri() > max_faces * len(m.faces) / max(total, 1) and t < 3:
                man = man.simplify(t)
                t *= 2
            mg = man.to_mesh()
            t3 = trimesh.Trimesh(np.asarray(mg.vert_properties)[:, :3], np.asarray(mg.tri_verts), process=False)
        except Exception:
            t3 = m
        t3.visual.face_colors = [205, 160, 110, 255] if k != "lid" else [180, 140, 105, 255]
        scene.add_geometry(t3, node_name=k, geom_name=k)
    scene.export(out_glb)


def save(piece, parts, enforcers=None, replace=False):
    """Write a piece to the library. parts: {name: Trimesh} in the piece frame. Returns the piece record.
    replace=True keeps the old files under .history/ (the id stays, so layouts that use it still work)."""
    import catalog
    pid = piece["id"]
    if not valid_id(pid):
        raise ValueError("bad piece id")
    from .verify import _merged
    parts = {k: _merged(m) for k, m in parts.items()}
    enforcers = {k: _merged(m) for k, m in (enforcers or {}).items()}
    d = lib_dir(pid)
    old = get(pid)
    if old and not replace:
        raise ValueError(f"a piece with id {pid} already exists")
    tmp = d + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    files = {}
    for k, m in parts.items():
        if k not in PART_NAMES:
            raise ValueError(f"unknown part {k!r}")
        m.export(os.path.join(tmp, f"{k}.stl"))
        files[k] = dict(stl=f"{k}.stl")
        e = (enforcers or {}).get(k)
        if e is not None and len(e.faces):
            e.export(os.path.join(tmp, f"{k}-enforcer.stl"))
            files[k]["enforcer"] = f"{k}-enforcer.stl"
    _simplified_glb(parts, os.path.join(tmp, "preview.glb"))
    scene = trimesh.Scene(list(parts.values()))
    catalog.thumbnail(scene.to_geometry() if hasattr(scene, "to_geometry") else scene.dump(concatenate=True),
                      os.path.join(tmp, "thumb.png"))
    rec = dict(piece)
    rec.update(parts=files, rev=(old["rev"] + 1) if old else 1, created=(old or {}).get("created", time.time()), updated=time.time())
    allv = np.vstack([m.bounds for m in parts.values()])
    rec["bbox"] = [round(float(v), 1) for v in (*allv.min(0), *allv.max(0))]
    rec["part_bbox"] = {k: [round(float(v), 1) for v in m.bounds.ravel()] for k, m in parts.items()}
    json.dump(rec, open(os.path.join(tmp, "piece.json"), "w"), indent=1)
    if old:
        hist = os.path.join(d + ".new", ".history")
        os.makedirs(hist, exist_ok=True)
        if os.path.isdir(os.path.join(d, ".history")):
            for h in os.listdir(os.path.join(d, ".history")):
                shutil.move(os.path.join(d, ".history", h), os.path.join(hist, h))
        keep = os.path.join(hist, time.strftime("%Y%m%d-%H%M%S"))
        os.makedirs(keep)
        for f in os.listdir(d):
            if f != ".history":
                shutil.move(os.path.join(d, f), os.path.join(keep, f))
        shutil.rmtree(d)
    os.replace(tmp, d)
    return rec


def delete(pid):
    d = lib_dir(pid)
    if valid_id(pid) and os.path.isdir(d):
        shutil.rmtree(d)
        return True
    return False


def index_entry(p):
    """The piece as the page's catalog sees it (same shape as a built-in module)."""
    base = f"/lib/{p['id']}/"
    return dict(id=p["id"], name=p["name"], kind=p["kind"], seat=p.get("seat"), pads=p.get("pads") or [],
                style=p.get("style") or "strata", desc=p.get("desc") or "", split=p.get("split"),
                parts=p.get("part_bbox") or {}, preview_url=f"{base}preview.glb?v={p['rev']}",
                thumb_url=f"{base}thumb.png?v={p['rev']}", est=p.get("est"), origin="user", rev=p["rev"],
                verify=p.get("verify", {}).get("level"), supports=p.get("supports", "none"),
                lineage=p.get("origin"), stackable=bool(p.get("seat") or p.get("pads")))
