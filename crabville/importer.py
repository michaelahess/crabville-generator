"""Import a model you changed elsewhere (STL / 3MF) as a Crabville piece, or save a variation as a new piece.

    python -m crabville.importer DIR        DIR/request.json in, DIR/result.json out (run by the server, one at a time)

DIR = DATA/imports/<token>/ holds the upload (upload.bin) and what was parsed from it (objs/). A request is
    {"action": "check" | "commit" | "from_export", "options": {...}}
"check" parses, puts every part back into the piece's own frame, verifies it and writes a preview. "commit" does the
same and, if it passes, saves the piece to the library. "from_export" saves an export made by this app as a new piece
without a round trip (a random variation with tunnels added, say) after verifying it the same way.

options: roles {"<object index>": "main"|"walls"|"lid"|"enforcer"|"ignore"}, reference "auto"|"none"|<piece id>,
         floor (bool: stands on the tank floor), seat (null|"S"|"M"|"L"), pads [[fp, cx, cy, z, "recess"|"flat"]],
         nudge {dx, dy, dz, rz}, name, desc, style, supports "none"|"auto", replace <piece id>|null, standalone (bool),
         bed [w, d]
"""
import json, os, re, sys, time, traceback
import numpy as np
import trimesh
from . import settings, library, meshio, verify, register
import crabrock as cr

TOKEN_RE = re.compile(r"\[cv:([0-9a-f]{8}):(main|walls|lid)\]")
MAX_UPLOAD = 250 * 1024 * 1024


def _dir(token):
    if not re.match(r"^[0-9a-f]{12}$", token):
        raise ValueError("bad import token")
    return settings.path("imports", token)


def parse_objects(d):
    """Parse the upload once; later checks read the per-object STLs."""
    oj = os.path.join(d, "objs.json")
    if os.path.exists(oj):
        meta = json.load(open(oj))
        return meta, [trimesh.load(os.path.join(d, "objs", f"{i}.stl"), process=False) for i in range(len(meta))]
    fname = json.load(open(os.path.join(d, "meta.json")))["filename"]
    objs = meshio.load(os.path.join(d, "upload.bin"), fname)
    os.makedirs(os.path.join(d, "objs"), exist_ok=True)
    meta, meshes = [], []
    for i, o in enumerate(objs):
        o["mesh"].export(os.path.join(d, "objs", f"{i}.stl"))
        meshes.append(o["mesh"])
        meta.append(dict(i=i, name=o["name"], kind=o["kind"], faces=int(len(o["mesh"].faces))))
    json.dump(meta, open(oj, "w"))
    return meta, meshes


def guess_roles(meta):
    roles = {}
    parts = [m for m in meta if m["kind"] == "part"]
    for m in meta:
        t = TOKEN_RE.search(m["name"])
        if m["kind"] != "part":
            roles[str(m["i"])] = "enforcer" if m["kind"] == "enforcer" else "ignore"
        elif t:
            roles[str(m["i"])] = t.group(2)
        elif len(parts) == 1:
            roles[str(m["i"])] = "main"
    if not any(r in ("main", "walls", "lid") for r in roles.values()):
        # several parts and no tokens: guess lid/walls from names, otherwise the biggest is the piece
        lid = [m for m in parts if "lid" in m["name"].lower()]
        if lid and len(parts) >= 2:
            for m in parts:
                roles[str(m["i"])] = "lid" if m in lid else "walls" if m is max((p for p in parts if p not in lid), key=lambda p: p["faces"]) else "ignore"
        else:
            big = max(parts, key=lambda p: p["faces"])
            for m in parts:
                roles[str(m["i"])] = "main" if m is big else "ignore"
    return roles


def reference_for(meta, roles, opts):
    """-> (reference parts {name: mesh} | None, decl dict | None, label)"""
    token = None
    for m in meta:
        t = TOKEN_RE.search(m["name"])
        if t:
            token = t.group(1)
            break
    ref = opts.get("reference", "auto")
    if ref in ("auto",) and token:
        d = settings.path("exports", token)
        if os.path.exists(os.path.join(d, "ref.json")):
            rj = json.load(open(os.path.join(d, "ref.json")))
            return ({k: trimesh.load(os.path.join(d, f"{k}.stl"), process=False) for k in rj["parts"]}, rj["decl"],
                    f"your export {rj['name']}")
    if ref not in ("auto", "none", None, ""):
        p = library.get(ref)
        if p:
            parts, _ = library.load_parts(p)
            return parts, dict(kind=p["kind"], seat=p.get("seat"), pads=p.get("pads") or [], split=p.get("split"), style=p.get("style")), p["name"]
        if ref in cr.MODULES:
            from . import jobs
            parts, _, info, _ = jobs.world_parts(dict(id=ref))
            return parts, dict(kind=info.kind, seat=info.seat, pads=info.pads, split=info.split, style=info.style), info.name
    return None, None, None


def run(d, req):
    opts = dict(req.get("options") or {})
    meta, meshes = parse_objects(d)
    roles = {**guess_roles(meta), **{str(k): v for k, v in (opts.get("roles") or {}).items()}}
    ref_parts, ref_decl, ref_label = reference_for(meta, roles, opts)
    out = dict(objects=[dict(m, role=roles.get(str(m["i"]), "ignore"),
                             size=[round(float(v), 1) for v in meshes[m["i"]].extents]) for m in meta],
               reference=dict(label=ref_label, decl=ref_decl) if ref_label else None, notes=[])
    chosen = {}
    for m in meta:
        r = roles.get(str(m["i"]), "ignore")
        if r in ("main", "walls", "lid") and r not in chosen:
            chosen[r] = m["i"]
    if "main" in chosen and ("walls" in chosen or "lid" in chosen):
        out["notes"].append("A piece is either one part (main) or walls + lid, not both: ignoring the walls/lid choice.")
        chosen = {"main": chosen["main"]}
    if not chosen:
        out["error"] = "Choose which object is the piece (role main, or walls and lid)."
        return out
    if ("walls" in chosen) != ("lid" in chosen):
        out["error"] = "A two-part piece needs both a walls object and a lid object."
        return out
    # declaration (what the piece promises): reference first, then what the user set
    decl = dict(ref_decl or {})
    if "floor" in opts or "seat" in opts or "pads" in opts or not decl:
        seat = opts.get("seat", decl.get("seat"))
        decl = dict(kind="base" if opts.get("floor", decl.get("kind", "base") == "base") else "stack",
                    seat=seat or None, pads=[list(p) for p in opts.get("pads", decl.get("pads") or [])],
                    split=decl.get("split"), style=opts.get("style") or decl.get("style") or "strata")
    decl["style"] = opts.get("style") or decl.get("style") or "strata"
    if decl["kind"] == "stack" and not decl["seat"]:
        out["error"] = "A piece that does not stand on the tank floor needs a seat size (S, M or L)."
        return out
    # put every chosen part into the piece frame
    placed, infos, anchor = {}, {}, None
    for part, i in chosen.items():
        mesh = meshes[i].copy()
        M, info = None, None
        if ref_parts and part in ref_parts and opts.get("frame", "register") != "asis":
            M, info = register.align_to_reference(mesh, ref_parts[part])
            info["method"] = "matched to " + ref_label
            if not info["ok"]:
                out["notes"].append(f"The {part} does not match {ref_label} closely (typical distance {info['median']} mm). "
                                    "Pick the right piece under 'Compare with' or set the seat/pads by hand.")
        elif opts.get("frame") == "asis":
            M, info = np.eye(4), dict(method="coordinates as in the file", ok=True)
        elif decl.get("seat") and part in ("main", "walls"):
            M, info = register.auto_seat(mesh, decl["seat"])
            if M is not None:
                info["method"] = f"lined up the bottom with the {decl['seat']} footprint"
                anchor = M
        if M is None:
            if anchor is not None:
                M, info = anchor, dict(method="same move as the walls", ok=True)
            else:   # nothing to go by: centre on the origin, bottom at z = 0
                b = mesh.bounds
                M = np.eye(4)
                M[:3, 3] = [-(b[0][0] + b[1][0]) / 2, -(b[0][1] + b[1][1]) / 2, -b[0][2]]
                info = dict(method="centred on the origin, bottom at z = 0", ok=True)
        nd = opts.get("nudge") or {}
        if nd:
            R = np.eye(4)
            R[:3, :3] = register._rotz(float(nd.get("rz") or 0))
            R[:3, 3] = [float(nd.get("dx") or 0), float(nd.get("dy") or 0), float(nd.get("dz") or 0)]
            M = R @ M
        mesh.apply_transform(M)
        placed[part] = mesh
        infos[part] = dict(info, M=M.tolist())
    # support enforcers travel with the object of the same name
    enf = {}
    for m in meta:
        if roles.get(str(m["i"])) == "enforcer":
            base = re.sub(r" \(\d+\)$", "", m["name"])
            for part, i in chosen.items():
                if re.sub(r" \(\d+\)$", "", meta[i]["name"]) == base:
                    e = meshes[m["i"]].copy()
                    e.apply_transform(np.array(infos[part]["M"]))
                    enf[part] = e if part not in enf else trimesh.util.concatenate([enf[part], e])
    if "lid" in placed and decl.get("split") is None:
        decl["split"] = round(float(placed["lid"].bounds[0][2]), 1)
    if "main" in placed:
        decl["split"] = None
    bed = opts.get("bed") or [250, 210]
    rep = verify.verify_piece(placed, dict(seat=decl.get("seat"), pads=decl.get("pads")), bed=tuple(bed))
    out.update(decl=decl, registration={k: {kk: vv for kk, vv in v.items() if kk != "M"} for k, v in infos.items()}, report=rep,
               summary=verify.summarize(rep), level=rep["level"], stackable=rep["stackable"])
    if opts.get("preview", True):
        library._simplified_glb(placed, os.path.join(d, "preview.glb"), max_faces=90000)
        out["preview"] = True
    return out, placed, enf, decl, rep, infos, ref_label


def commit(d, req, check_out):
    out, placed, enf, decl, rep, infos, ref_label = check_out
    opts = req.get("options") or {}
    name = str(opts.get("name") or "").strip()
    if not name or len(name) > 60:
        raise ValueError("give the piece a name (up to 60 characters)")
    if not rep["sound"]:
        raise ValueError("The model has problems that must be fixed first (see the report): " + "; ".join(
            c["title"] for c in rep["checks"] if c["level"] == "fail" and not c.get("iface"))[:300])
    stack_ok = rep["stackable"]
    standalone = False
    if (decl.get("seat") or decl.get("pads")) and not stack_ok:
        if not opts.get("standalone"):
            raise ValueError("The piece does not fit the stacking interface (see the failed checks). Fix it, or tick "
                             "'import without stacking' to keep it as a stand-alone piece.")
        standalone = True
    taken = {p["id"] for p in library.all_pieces()} | set(cr.MODULES)
    replace = opts.get("replace")
    if replace:
        if not library.get(replace):
            raise ValueError("can only replace one of your own pieces")
        pid = replace
    else:
        pid = library.new_id(name, taken)
    kind = decl["kind"]
    seat, pads = decl.get("seat"), decl.get("pads") or []
    if standalone:
        kind, seat, pads = "base", None, []
    rec = dict(id=pid, name=name, desc=str(opts.get("desc") or "")[:600], kind=kind, seat=seat, pads=pads,
               style=decl.get("style") or "strata", split=decl.get("split"), supports=opts.get("supports") or "none",
               origin=dict(type="import", file=json.load(open(os.path.join(d, "meta.json")))["filename"] if os.path.exists(os.path.join(d, "meta.json")) else None,
                           compared_with=ref_label, at=time.time()),
               verify=dict(level=rep["level"], summary=verify.summarize(rep), standalone=standalone,
                           checks=[c for c in rep["checks"] if c["level"] != "pass"]))
    saved = library.save(rec, placed, enf, replace=bool(replace))
    return dict(piece=library.index_entry(saved), standalone=standalone)


def from_export(d_unused, req):
    """Save an export of this app (a variation, tunnels...) as a library piece, verified like any import."""
    opts = req.get("options") or {}
    token = str(req.get("export") or "")
    if not re.match(r"^[0-9a-f]{8}$", token):
        raise ValueError("bad export token")
    ed = settings.path("exports", token)
    rj = json.load(open(os.path.join(ed, "ref.json")))
    parts = {k: trimesh.load(os.path.join(ed, f"{k}.stl"), process=False) for k in rj["parts"]}
    decl = rj["decl"]
    if decl.get("kind") == "finish":
        raise ValueError("finish caps are added automatically and cannot be saved as pieces")
    rep = verify.verify_piece(parts, dict(seat=decl.get("seat"), pads=decl.get("pads")), bed=tuple(opts.get("bed") or [250, 210]))
    spec = rj["spec"]
    name = str(opts.get("name") or "").strip()
    if not name or len(name) > 60:
        raise ValueError("give the piece a name (up to 60 characters)")
    stack_ok = rep["stackable"]
    keep = (decl.get("seat") or decl.get("pads")) and stack_ok
    taken = {p["id"] for p in library.all_pieces()} | set(cr.MODULES)
    pid = library.new_id(name, taken)
    rec = dict(id=pid, name=name, desc=str(opts.get("desc") or f"Variation of {rj['base_name']}.")[:600],
               kind=decl["kind"] if keep or not (decl.get("seat") or decl.get("pads")) else "base",
               seat=decl.get("seat") if keep else None, pads=decl.get("pads") if keep else [],
               style=spec.get("style") or decl.get("style") or "strata", split=decl.get("split"), supports="enforcers",
               origin=dict(type="variation", base=spec["id"], style=spec.get("style"), var=int(spec.get("var") or 0),
                           tunnels=spec.get("tunnels") or None, at=time.time()),
               verify=dict(level=rep["level"], summary=verify.summarize(rep), standalone=not keep and bool(decl.get("seat") or decl.get("pads")),
                           checks=[c for c in rep["checks"] if c["level"] != "pass"]))
    # generator pieces carry their support enforcers; keep them with the new piece
    from . import jobs
    enf = {}
    try:
        _, e, _, _ = jobs.world_parts(spec)
        enf = e
    except Exception:
        pass
    saved = library.save(rec, parts, enf)
    return dict(piece=library.index_entry(saved), level=rep["level"], summary=verify.summarize(rep),
                problems=[dict(level=c["level"], title=c["title"], detail=c["detail"]) for c in rep["checks"] if c["level"] in ("fail", "warn")])


def main(d):
    req = json.load(open(os.path.join(d, "request.json")))
    try:
        if req["action"] == "from_export":
            res = from_export(d, req)
        else:
            r = run(d, req)
            if isinstance(r, dict):          # an early error from the check
                res = r
            elif req["action"] == "commit":
                res = dict(r[0], **commit(d, req, r))
            else:
                res = r[0]
        res["ok"] = "error" not in res
    except Exception as e:
        traceback.print_exc()
        res = dict(ok=False, error=str(e)[:500])
    json.dump(res, open(os.path.join(d, "result.json"), "w"))


if __name__ == "__main__":
    main(sys.argv[1])
