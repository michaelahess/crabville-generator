"""Is this piece still a usable Crabville piece?

A piece is usable when (1) every part is a sound solid mesh and (2) it still honours the *interface contract* that
lets pieces stack: a stacking piece has a flat bottom at z = 0 whose plug fits inside its seat footprint (S, M or L)
with two socket holes for the pins; a piece with pads has, at each pad, a clear recess or flat top of that footprint
with socket holes below it. The contract is geometric, so it is checked on the mesh itself: it does not matter
whether the piece came from the generator, was drawn in CAD or was edited in a slicer.

    report = verify_piece(parts, decl, bed=(250, 210))

parts: {"main": Trimesh} or {"walls": Trimesh, "lid": Trimesh}, all in the piece's own frame (assembled orientation,
bottom at z = 0, footprints centred on the origin). decl: {"kind", "seat", "pads": [[fp, cx, cy, z, "recess"|"flat"]]}.
report = {"level": "pass"|"warn"|"fail", "stackable": bool, "checks": [{"id", "level", "title", "detail"}]}.
Levels: pass / info / warn / fail. A "fail" in the interface checks means the piece cannot be registered as stacking
(it can still be saved as a stand-alone decoration).
"""
import numpy as np
import trimesh
import manifold3d as mf
import crabrock as cr

RECESS = cr.RECESS
SOCK_R, SOCK_DEPTH = cr.SOCK_D / 2, cr.SOCK_DEPTH
# tolerances (mm / fractions), calibrated on the generator's own pieces (tests/test_verify.py)
PLUG_TOL = 0.30          # plug may poke this far outside the footprint outline
SOCKET_CORE = 3.2        # radius of the cylinder that must be empty inside a socket (socket radius is 4.1)
SOCKET_FILL = 0.03       # at most this fraction of that cylinder may contain solid
FLOOR_MIN = 0.70         # pad floor / plug: share of the footprint that must be solid
PAD_CLEAR = 0.40         # recess: shrink the footprint by this much before testing for protrusions
PAD_VOL = 25.0           # mm3 of solid tolerated in a recess (rounding, mesh simplification)
PLUG_VOL = 25.0


def _merged(mesh):
    m = mesh.copy()
    m.merge_vertices(digits_vertex=5)          # STL stores every triangle's corners separately: join the shared ones
    m.remove_unreferenced_vertices()
    return m


def _manifold(mesh):
    m = _merged(mesh)
    v = np.asarray(m.vertices, np.float32)
    f = np.asarray(m.faces, np.uint32)
    return mf.Manifold(mf.Mesh(vert_properties=v, tri_verts=f))


def _ccw(poly):
    p = np.asarray(poly, float)
    a = 0.5 * np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1])
    return p if a > 0 else p[::-1]


def _cross(fp, cx=0.0, cy=0.0, grow=0.0):
    cs = mf.CrossSection([_ccw(cr.fp_outline(fp, cx, cy, n=180)).tolist()])
    return cs.offset(grow, mf.JoinType.Round) if grow else cs


def _slab(cs, z0, z1):
    return mf.Manifold.extrude(cs, max(z1 - z0, 1e-3)).translate([0, 0, z0])


def _fp_area(fp):
    return float(_cross(fp).area())


def _cyl(x, y, z0, z1, r):
    return mf.Manifold.cylinder(z1 - z0, r, r, 48).translate([x, y, z0])


def _vol(m, region):
    return float((m ^ region).volume())


def mesh_checks(name, mesh, out, bed=None):
    """Sound-solid checks on one part. Returns the Manifold if the part is usable for the interface checks."""
    def add(i, level, title, detail=""):
        out.append(dict(id=f"{i}:{name}", level=level, title=title, detail=detail, part=name))
    mesh = _merged(mesh)
    n_tri = len(mesh.faces)
    if n_tri < 12:
        add("mesh", "fail", "Almost empty mesh", f"{n_tri} triangles")
        return None
    ext = mesh.extents
    if ext.max() < 8:
        add("size", "fail", "Tiny model: wrong units?", f"largest side {ext.max():.2f} mm. Export in millimetres (an inch or metre export looks like this).")
        return None
    if ext.max() > 1500:
        add("size", "fail", "Huge model: wrong units?", f"largest side {ext.max():.0f} mm. Export in millimetres.")
        return None
    add("size", "info", "Size", f"{ext[0]:.1f} x {ext[1]:.1f} x {ext[2]:.1f} mm, {n_tri:,} triangles")
    m = None
    try:
        m = _manifold(mesh)
        ok = m.status() == mf.Error.NoError and not m.is_empty()
    except Exception:
        ok = False
    if not ok:
        wt = bool(mesh.is_watertight)
        add("solid", "fail", "Not a closed solid",
            ("The mesh has holes or edges shared by more than two faces" if not wt else "The mesh is closed but self-intersecting or inside-out")
            + ". Repair it in your slicer (PrusaSlicer: right-click > Fix through Netfabb / 'Repair') or CAD, then import again.")
        return None
    if m.volume() <= 0:
        add("solid", "fail", "Inside-out mesh", "Negative volume: the faces point inward. Flip the normals.")
        return None
    add("solid", "pass", "Closed solid", f"volume {m.volume() / 1000:.1f} cm3")
    bodies = m.decompose()
    if len(bodies) > 1:
        vols = sorted((b.volume() for b in bodies), reverse=True)
        small = sum(vols[1:])
        add("bodies", "warn" if small > 0.01 * vols[0] else "info", f"{len(bodies)} separate bodies",
            f"largest {vols[0] / 1000:.1f} cm3, the rest {small / 1000:.2f} cm3 together. Floating pieces will print loose or fall off.")
    else:
        add("bodies", "pass", "One connected body")
    if bed:
        fits = any(ext[0] <= bw - 6 and ext[1] <= bd - 6 for bw, bd in (bed, bed[::-1]))
        add("bed", "pass" if fits else "fail", "Fits the print bed" if fits else "Too big for the print bed",
            f"{ext[0]:.0f} x {ext[1]:.0f} mm in the plan view against a {bed[0]:.0f} x {bed[1]:.0f} mm bed." if not fits else "")
    return m


def seat_checks(parts_m, seat, out):
    part = "walls" if "walls" in parts_m else "main"
    m = parts_m.get(part)
    if m is None:
        return
    bb = m.bounding_box()
    def add(i, level, title, detail=""):
        out.append(dict(id=f"seat-{i}", level=level, title=f"Seat {seat}: " + title, detail=detail, part=part, iface=True))
    zmin = bb[2]
    if abs(zmin) > 0.25:
        add("floor", "fail", "bottom is not at z = 0", f"The lowest point is {zmin:+.2f} mm. The piece must stand on z = 0 in its own frame so its seat lines up with the pad it sits on.")
        return
    add("floor", "pass", "bottom is at z = 0")
    # the plug (z 0..RECESS) must fit inside the footprint
    fp = _cross(seat)
    outside = mf.CrossSection.square([3000, 3000], True) - fp.offset(PLUG_TOL, mf.JoinType.Round)
    v = _vol(m, _slab(outside, 0.2, RECESS))
    if v > PLUG_VOL:
        add("plug", "fail", "plug is wider than the footprint",
            f"{v:.0f} mm3 of the bottom {RECESS:g} mm sticks out of the {seat} footprint (more than {PLUG_TOL:g} mm), so it will not drop into the pad. Keep the bottom {RECESS:g} mm inside the outline.")
    else:
        add("plug", "pass", f"bottom {RECESS:g} mm fits the footprint")
    area = _fp_area(seat)
    fill = _vol(m, _slab(fp, 0.5, 1.5)) / (area * 1.0)
    if fill < FLOOR_MIN - 0.15:
        add("fill", "fail", "bottom is mostly hollow", f"only {fill:.0%} of the footprint is solid at 1 mm height; it needs to sit on the pad.")
    else:
        add("fill", "pass", "bottom is solid", f"{fill:.0%} of the footprint")
    for k, (sx, sy) in enumerate(cr.FP[seat]["sockets"], 1):
        core = _cyl(sx, sy, 0.3, SOCK_DEPTH - 0.5, SOCKET_CORE)
        used = _vol(m, core) / core.volume()
        ring = _slab(_cross_circle(sx, sy, 5.6) - _cross_circle(sx, sy, 4.6), 0.5, SOCK_DEPTH - 1)
        wall = _vol(m, ring) / ring.volume()
        if used > SOCKET_FILL:
            add(f"sock{k}", "fail", f"pin socket {k} is missing or blocked",
                f"At ({sx:g}, {sy:g}) the {2 * SOCK_R:.1f} mm hole, {SOCK_DEPTH:g} mm deep, is {used:.0%} filled.")
        elif wall < 0.45:
            add(f"sock{k}", "warn", f"pin socket {k} has thin walls", f"only {wall:.0%} of the ring around the hole at ({sx:g}, {sy:g}) is solid.")
        else:
            add(f"sock{k}", "pass", f"pin socket {k} in place")


def _cross_circle(x, y, r):
    return mf.CrossSection.circle(r, 48).translate([x, y])


def pad_checks(parts_m, pads, out):
    key = "lid" if "lid" in parts_m else "main"
    m = parts_m.get(key)
    if m is None:
        return
    top = m.bounding_box()[5]
    for i, pad in enumerate(pads):
        fp, cx, cy, zp, kind = pad[0], pad[1], pad[2], pad[3], pad[4] if len(pad) > 4 else "recess"
        tag = f"pad {i + 1} ({fp} at {cx:g}, {cy:g}, {zp:g} mm, {kind})"
        def add(k, level, title, detail=""):
            out.append(dict(id=f"pad{i}-{k}", level=level, title=f"{tag}: {title}", detail=detail, part=key, iface=True, pad=i))
        if zp < 3 or zp > top:
            add("z", "fail", "height is outside the piece", f"The pad is at {zp:g} mm but the piece spans 0 to {top:.1f} mm.")
            continue
        fpc = _cross(fp, cx, cy)
        area = _fp_area(fp)
        fill = _vol(m, _slab(fpc, zp - 1.5, zp - 0.5)) / (area * 1.0)
        if fill < FLOOR_MIN:
            add("floor", "fail", "floor is not solid", f"{fill:.0%} of the footprint is solid just below the pad (needs {FLOOR_MIN:.0%}): a tunnel or cut-out runs under it, so the piece above would not sit properly.")
        else:
            add("floor", "pass", "floor is solid", f"{fill:.0%} of the footprint")
        if kind == "recess":
            clear = _cross(fp, cx, cy, -PAD_CLEAR)
            v = _vol(m, _slab(clear, zp + 0.3, top + 1))
            if v > PAD_VOL:
                add("clear", "fail", "something sticks into the recess",
                    f"{v:.0f} mm3 of rock sits inside the {fp} footprint above the pad floor, so the piece that stacks here will not fit.")
            else:
                add("clear", "pass", "recess is clear")
        else:
            v = _vol(m, _slab(_cross(fp, cx, cy, -PAD_CLEAR), zp + 0.3, top + 1))
            if v > PAD_VOL:
                add("clear", "fail", "the flat top is not clear", f"{v:.0f} mm3 of solid rises above the flat pad area.")
            else:
                add("clear", "pass", "flat top is clear")
        for k, (sx, sy) in enumerate(cr.FP[fp]["sockets"], 1):
            x, y = cx + sx, cy + sy
            core = _cyl(x, y, zp - SOCK_DEPTH + 0.5, zp - 0.3, SOCKET_CORE)
            used = _vol(m, core) / core.volume()
            if used > SOCKET_FILL:
                add(f"sock{k}", "fail", f"pin socket {k} is missing or blocked", f"At ({x:g}, {y:g}) the hole below the pad is {used:.0%} filled.")
            else:
                add(f"sock{k}", "pass", f"pin socket {k} in place")


def verify_piece(parts, decl, bed=None):
    """parts: {name: Trimesh} in the piece frame. decl: {"seat": None|"S"|"M"|"L", "pads": [...]}. See module doc."""
    out = []
    ms = {}
    for name, mesh in parts.items():
        m = mesh_checks(name, mesh, out, bed)
        if m is not None:
            ms[name] = m
    if len(ms) == len(parts):
        if "walls" in ms and "lid" in ms:
            ov = _vol(ms["walls"], ms["lid"])
            out.append(dict(id="seam", level="pass" if ov < 50 else "fail", title="Lid and walls do not overlap" if ov < 50 else "Lid and walls overlap",
                            detail="" if ov < 50 else f"{ov:.0f} mm3 are shared. Both parts must meet at the seam without intersecting."))
        if decl.get("seat"):
            seat_checks(ms, decl["seat"], out)
        if decl.get("pads"):
            pad_checks(ms, decl["pads"], out)
    levels = [c["level"] for c in out]
    level = "fail" if "fail" in levels else "warn" if "warn" in levels else "pass"
    iface_bad = any(c["level"] == "fail" and c.get("iface") for c in out)
    sound = ms and len(ms) == len(parts) and not any(c["level"] == "fail" and not c.get("iface") for c in out)
    return dict(level=level, stackable=bool(sound and not iface_bad and (decl.get("seat") or decl.get("pads"))),
                sound=bool(sound), checks=out)


def summarize(report):
    n = {k: sum(1 for c in report["checks"] if c["level"] == k) for k in ("pass", "info", "warn", "fail")}
    return f"{n['pass']} passed, {n['warn']} warnings, {n['fail']} failed"
