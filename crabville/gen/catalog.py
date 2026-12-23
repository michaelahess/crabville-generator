"""Build the web app's piece catalog: a coarse world-oriented preview (GLB) per module + index.json.

  python catalog.py OUTDIR [IDS...] [--h 1.0] [--stats stats.json]

index.json = {version, tank, footprints{S,M,L: outline [[x,y]...] + sockets}, modules[{id, name, kind, seat, pads,
style, desc, split, parts{name: bbox (world)}, preview, est}]}.
Coordinates: each module's own frame (seated modules: footprint centred at 0,0, bottom at z 0). A child sits on a
parent's pad at (cx, cy, z) in the parent's frame, unrotated relative to the parent. est comes from --stats (grams /
print time from real slices at print resolution), keyed by module id.
"""
import sys, os, json
import numpy as np
import trimesh
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crabrock as cr

def thumbnail(mesh, path, W=360, H=240, az=-28.0, el=24.0):
    """Small PNG of a module (world orientation) for the page's piece list: a point-splat z-buffer (fast enough for
    ~300k triangles, no GL needed), sandstone shading, transparent background."""
    from PIL import Image
    V, F = np.asarray(mesh.vertices, float), np.asarray(mesh.faces)
    a, e = np.radians(az), np.radians(el)
    Rz = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
    Rx = np.array([[1, 0, 0], [0, np.cos(e), -np.sin(e)], [0, np.sin(e), np.cos(e)]])
    P = V @ Rz.T @ Rx.T
    tri = P[F]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    L = np.array([-0.4, -0.8, 0.6]); L /= np.linalg.norm(L)
    sh = np.clip(np.abs(n @ L) * 0.75 + 0.25, 0, 1)
    wts = np.array([[1, 0, 0], [0, 1, 0], [0, 0, 1], [.5, .5, 0], [0, .5, .5], [.5, 0, .5], [1/3, 1/3, 1/3],
                    [2/3, 1/6, 1/6], [1/6, 2/3, 1/6], [1/6, 1/6, 2/3]])
    pts = np.einsum("kj,tjd->tkd", wts, tri).reshape(-1, 3)
    shp = np.repeat(sh, len(wts))
    lo, hi = pts.min(0), pts.max(0)
    s = 0.94 * min(W / (hi[0] - lo[0]), H / (hi[2] - lo[2]))
    px = ((pts[:, 0] - (lo[0] + hi[0]) / 2) * s + W / 2).astype(int).clip(0, W - 1)
    py = (H / 2 - (pts[:, 2] - (lo[2] + hi[2]) / 2) * s).astype(int).clip(0, H - 1)
    idx = py * W + px
    o = np.lexsort((pts[:, 1], idx))                 # nearest (smallest depth) first within each pixel
    u, first = np.unique(idx[o], return_index=True)
    val = np.zeros(W * H); a_ = np.zeros(W * H)
    val[u] = shp[o][first]; a_[u] = 1
    val, a_ = val.reshape(H, W), a_.reshape(H, W)
    for _ in range(2):                               # fill pinholes from filled neighbours
        k = sum(np.roll(np.roll(a_, dy, 0), dx, 1) for dy in (-1, 0, 1) for dx in (-1, 0, 1))
        sv = sum(np.roll(np.roll(val * a_, dy, 0), dx, 1) for dy in (-1, 0, 1) for dx in (-1, 0, 1))
        fill = (a_ == 0) & (k >= 5)
        val[fill] = sv[fill] / k[fill]; a_[fill] = 1
    rgb = np.array([0.85, 0.66, 0.42])[None, None] * val[..., None]
    img = np.dstack([rgb * 255, a_[..., None] * 255]).clip(0, 255).astype(np.uint8)
    Image.fromarray(img, "RGBA").save(path, optimize=True)


def preview_glb(mid, out_glb, style=None, var=0, tunnels=None, h=None):
    """Quick coarse build of one piece (with drawn tunnels) as a world-oriented GLB for the page's tunnel editor.
    Returns the build meta (tunnels with open/closed ends, warnings)."""
    mod = cr.MODULES[mid]
    h = h or max(1.0, mod.h * 3)
    r = cr.build(mod, h=h, var=var, style=style, log=lambda *x: None, tunnels=tunnels)
    scene = trimesh.Scene()
    for k, (m, T) in r["parts"].items():
        t = cr.to_trimesh(m)
        t.visual.face_colors = [205, 160, 110, 255] if k != "lid" else [180, 140, 105, 255]
        scene.add_geometry(t, node_name=k, geom_name=f"{mid}_{k}")
    scene.export(out_glb)
    return r["meta"]


TANK = {"name": "20 gal long", "w": 762, "d": 305, "note": "outside 30 x 12 in; inside is a little smaller"}


def main():
    a = sys.argv[1:]
    out = a.pop(0)
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    h = float(opt("--h", 1.0))
    stats = json.load(open(opt("--stats"))) if opt("--stats") else {}
    ids = [x for x in a if x in cr.MODULES] or list(cr.MODULES)
    os.makedirs(out, exist_ok=True)
    idx_path = os.path.join(out, "index.json")
    old = {m["id"]: m for m in json.load(open(idx_path))["modules"]} if os.path.exists(idx_path) else {}
    mods = []
    for mid in cr.MODULES:
        if mid not in ids and mid in old:
            m = old[mid]
            if not os.path.exists(os.path.join(out, f"{mid}.png")) and os.path.exists(os.path.join(out, m["preview"])):
                thumbnail(trimesh.load(os.path.join(out, m["preview"])).to_geometry(), os.path.join(out, f"{mid}.png"))
            m["thumb"] = f"{mid}.png"
            if mid in stats:
                m["est"] = stats[mid]
            mods.append(m); continue
        if mid not in ids:
            continue
        mod = cr.MODULES[mid]
        r = cr.build(mod, h=h, log=lambda *x: None)
        scene = trimesh.Scene()
        parts = {}
        for k, (m, T) in r["parts"].items():
            t = cr.to_trimesh(m)                     # world orientation (no print transform)
            t.visual.face_colors = [205, 160, 110, 255] if k != "lid" else [180, 140, 105, 255]
            scene.add_geometry(t, node_name=k, geom_name=f"{mid}_{k}")
            parts[k] = [round(float(v), 1) for v in t.bounds.ravel()]
        scene.export(os.path.join(out, f"{mid}.glb"))
        thumbnail(scene.to_geometry(), os.path.join(out, f"{mid}.png"))
        mods.append(dict(id=mid, name=mod.name, kind=mod.kind, seat=mod.seat,
                         pads=[list(p) for p in mod.pads], style=mod.style, desc=mod.desc, split=mod.split,
                         parts=parts, preview=f"{mid}.glb", thumb=f"{mid}.png", est=stats.get(mid)))
        print(mid, {k: v for k, v in parts.items()}, flush=True)
    fps = {n: dict(outline=[[round(float(x), 2), round(float(y), 2)] for x, y in cr.fp_outline(n, n=180)],
                   sockets=cr.FP[n]["sockets"]) for n in cr.FP}
    json.dump(dict(version=cr.VERSION, tank=TANK, footprints=fps, styles=["strata", "smooth"], modules=mods),
              open(idx_path, "w"), indent=1)


if __name__ == "__main__":
    main()
