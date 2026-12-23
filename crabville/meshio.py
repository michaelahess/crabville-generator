"""Read STL / 3MF files into named objects (millimetres, transforms applied) and write 3MF files.

load(path_or_bytes, filename) -> [{"name", "mesh": trimesh.Trimesh, "kind": "part"|"enforcer"|"blocker"|"modifier"}]

The 3MF reader handles what slicers write: PrusaSlicer (volumes with a type, names in Metadata/Slic3r_PE_model.config),
Bambu Studio / OrcaSlicer (component objects stored in separate model files, names in Metadata/model_settings.config),
and plain 3MF (units, build item transforms, components). Only real model parts are returned as "part"; support
enforcers/blockers/modifiers are reported separately so the importer can ignore them.
"""
import io, os, re, zipfile
import xml.etree.ElementTree as ET
import numpy as np
import trimesh

MAX_UNZIPPED = 600 * 1024 * 1024
UNITS = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _mat(s):
    """3MF transform 'm00 m01 m02 m10 ... m32' (row vectors: p' = p @ R + t) -> 4x4 column-vector matrix."""
    v = [float(x) for x in s.split()]
    if len(v) != 12:
        raise ValueError("bad 3MF transform")
    M = np.eye(4)
    M[:3, :3] = np.array(v[:9]).reshape(3, 3).T
    M[:3, 3] = v[9:12]
    return M


def _read_model(xml_bytes):
    """-> (unit_scale, {id: obj}, [items]); obj = dict(name, type, mesh=(V,F,volumes) | None, comps=[(path,id,M)])."""
    objs, items, scale = {}, [], 1.0
    for ev, el in ET.iterparse(io.BytesIO(xml_bytes), events=("end",)):
        t = _local(el.tag)
        if t == "model":
            scale = UNITS.get(el.get("unit", "millimeter"), 1.0)
        elif t == "object":
            oid = el.get("id")
            o = dict(name=el.get("name"), type=el.get("type", "model"), mesh=None, comps=[])
            for ch in el:
                ct = _local(ch.tag)
                if ct == "mesh":
                    V = F = None
                    for g in ch:
                        gt = _local(g.tag)
                        if gt == "vertices":
                            V = np.array([[float(v.get("x")), float(v.get("y")), float(v.get("z"))] for v in g], float).reshape(-1, 3)
                        elif gt == "triangles":
                            F = np.array([[int(v.get("v1")), int(v.get("v2")), int(v.get("v3"))] for v in g], np.int64).reshape(-1, 3)
                    if V is not None and F is not None:
                        o["mesh"] = (V, F)
                elif ct == "components":
                    for c in ch:
                        path = [v for k, v in c.attrib.items() if _local(k) == "path"]
                        o["comps"].append((path[0] if path else None, c.get("objectid"),
                                           _mat(c.get("transform")) if c.get("transform") else np.eye(4)))
            objs[oid] = o
            el.clear()
        elif t == "item":
            items.append(dict(id=el.get("objectid"), M=_mat(el.get("transform")) if el.get("transform") else np.eye(4),
                              printable=el.get("printable", "1") != "0"))
    return scale, objs, items


def _slic3r_volumes(z):
    """PrusaSlicer: {object id: {"name", "vols": [(first, last, type)]}} from Metadata/Slic3r_PE_model.config."""
    out = {}
    if "Metadata/Slic3r_PE_model.config" not in z.namelist():
        return out
    try:
        root = ET.fromstring(z.read("Metadata/Slic3r_PE_model.config"))
    except ET.ParseError:
        return out
    for ob in root:
        if _local(ob.tag) != "object":
            continue
        name, vols = None, []
        for ch in ob:
            if _local(ch.tag) == "metadata" and ch.get("key") == "name":
                name = ch.get("value")
            elif _local(ch.tag) == "volume":
                vt = "ModelPart"
                for m in ch:
                    if _local(m.tag) == "metadata" and m.get("key") == "volume_type":
                        vt = m.get("value")
                vols.append((int(ch.get("firstid")), int(ch.get("lastid")), vt))
        out[ob.get("id")] = dict(name=name, vols=vols)
    return out


def _bambu_names(z):
    out = {}
    for n in ("Metadata/model_settings.config", "Metadata/Slic3r_PE_model.config"):
        if n in z.namelist() and "model_settings" in n:
            try:
                root = ET.fromstring(z.read(n))
            except ET.ParseError:
                continue
            for ob in root:
                if _local(ob.tag) == "object":
                    for ch in ob:
                        if _local(ch.tag) == "metadata" and ch.get("key") == "name":
                            out[ob.get("id")] = ch.get("value")
    return out


KIND = {"ModelPart": "part", "SupportEnforcer": "enforcer", "SupportBlocker": "blocker",
        "ParameterModifier": "modifier", "NegativeVolume": "modifier"}


def load_3mf(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
        raise ValueError("3MF is too large when unpacked")
    names = z.namelist()
    root_path = "3D/3dmodel.model"
    if "_rels/.rels" in names:
        m = re.search(r'Target="/?([^"]+\.model)"', z.read("_rels/.rels").decode(errors="replace"))
        if m:
            root_path = m.group(1)
    scale, objs, items = _read_model(z.read(root_path))
    slic = _slic3r_volumes(z)
    bnames = _bambu_names(z)
    ext_cache = {}

    def resolve(oid, path):
        """-> object dict, looking in an external model file when the component has a path."""
        if not path:
            return objs.get(oid), scale
        p = path.lstrip("/")
        if p not in ext_cache:
            ext_cache[p] = _read_model(z.read(p))
        sc, ob, _ = ext_cache[p]
        return ob.get(oid), sc

    def geometry(oid, path, depth=0):
        """-> [(V, F, type)] in the object's frame."""
        if depth > 8:
            raise ValueError("3MF components nested too deeply")
        o, _ = resolve(oid, path)
        if o is None:
            return []
        out = []
        if o["mesh"] is not None:
            V, F = o["mesh"]
            vols = slic.get(oid, {}).get("vols") if not path else None
            if vols:
                for a, b, vt in vols:
                    out.append((V, F[a:b + 1], KIND.get(vt, "part")))
            else:
                out.append((V, F, "modifier" if o["type"] in ("support", "solidsupport", "surface") else "part"))
        for p2, id2, M in o["comps"]:
            for V, F, k in geometry(id2, p2 or path, depth + 1):
                out.append(((np.c_[V, np.ones(len(V))] @ M.T)[:, :3], F, k))
        return out

    res = []
    for it in items:
        o, _ = resolve(it["id"], None)
        if o is None:
            continue
        nm = slic.get(it["id"], {}).get("name") or bnames.get(it["id"]) or o["name"] or f"object {it['id']}"
        for V, F, kind in geometry(it["id"], None):
            if len(F) == 0:
                continue
            V2 = (np.c_[V, np.ones(len(V))] @ it["M"].T)[:, :3] * scale
            used = np.unique(F)
            remap = -np.ones(len(V2), np.int64)
            remap[used] = np.arange(len(used))
            m = trimesh.Trimesh(V2[used], remap[F], process=False)
            m.merge_vertices(digits_vertex=5)
            res.append(dict(name=nm, mesh=m, kind=kind))
    # one object may have several volumes of one kind (a part + its enforcers): keep names unique per kind
    seen = {}
    for r in res:
        k = (r["name"], r["kind"])
        seen[k] = seen.get(k, 0) + 1
        if seen[k] > 1:
            r["name"] = f"{r['name']} ({seen[k]})"
    return res


def load(data, filename="model.stl"):
    ext = os.path.splitext(filename)[1].lower()
    if isinstance(data, str):
        data = open(data, "rb").read()
    if ext == ".3mf":
        objs = load_3mf(data)
    elif ext == ".stl":
        m = trimesh.load(io.BytesIO(data), file_type="stl", process=False)
        if isinstance(m, trimesh.Scene):
            m = trimesh.util.concatenate(list(m.geometry.values()))
        m.merge_vertices(digits_vertex=5)          # STL repeats every vertex per triangle
        objs = [dict(name=os.path.splitext(os.path.basename(filename))[0], mesh=m, kind="part")]
    else:
        raise ValueError("only .stl and .3mf files can be imported")
    if not any(o["kind"] == "part" for o in objs):
        raise ValueError("no printable model found in the file")
    return objs


def write_3mf(path, objects, metadata=None):
    """objects: [{"name", "mesh"}] (already placed, millimetres). Writes a 3MF PrusaSlicer, Orca, Bambu and Cura read."""
    def esc(s):
        return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))
    res, build, cfg = [], [], []
    for i, o in enumerate(objects, 1):
        m = o["mesh"].copy()
        m.merge_vertices(digits_vertex=5)
        m.remove_unreferenced_vertices()
        vs = "".join(f'<vertex x="{a:.5f}" y="{b:.5f}" z="{c:.5f}"/>' for a, b, c in m.vertices)
        fs = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in m.faces)
        res.append(f'<object id="{i}" name="{esc(o["name"])}" type="model"><mesh><vertices>{vs}</vertices>'
                   f'<triangles>{fs}</triangles></mesh></object>')
        build.append(f'<item objectid="{i}"/>')
        cfg.append(f'<object id="{i}" instances_count="1"><metadata type="object" key="name" value="{esc(o["name"])}"/>'
                   f'<volume firstid="0" lastid="{len(m.faces) - 1}"><metadata type="volume" key="name" value="{esc(o["name"])}"/>'
                   f'<metadata type="volume" key="volume_type" value="ModelPart"/></volume></object>')
    meta = "".join(f'<metadata name="{esc(k)}">{esc(v)}</metadata>' for k, v in (metadata or {}).items())
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">' + meta +
             "<resources>" + "".join(res) + "</resources><build>" + "".join(build) + "</build></model>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", model)
        z.writestr("Metadata/Slic3r_PE_model.config", '<?xml version="1.0" encoding="utf-8"?>\n<config>' + "".join(cfg) + "</config>")
    return path
