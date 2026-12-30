"""Vampire Crab Village - SDF rock generator, v4 (2026-12-20).

v4 changes (see NOTES.md):
  * Chunked grid evaluation (memory ~ grid size, not 20x it), so modules
    can be generated on a small server.
  * Texture styles: "strata" (slate ledges, v1-v3 look) and "smooth"
    (rounded rock, fine grit, no ledges).
  * Every module is a Mod record: seat footprint, pads, parts, enforcers.
  * Two-part modules (grottos): walls + lid split at a rim height H. The lid
    prints upside down, so its stalactites and the lintel over the mouth
    print as spikes/blocks pointing up: no supports.
  * Tunnel apex: a 4 mm flat crown (short bridge) instead of a point.
  * A1 mouths: round roof for the first 18 mm behind the mouth (supported).
v5 (2026-12-20): every side opening on every piece is an A1-style mouth
  (Ctx.cave: irregular blob + round roof, supports enforced automatically from
  the face position found by probing the piece), C2 crevice cap, F_S/F_M/F_L
  finish caps that take the texture of the piece they sit on.
v6 (2026-12-20): A1 front face curves in round U4 (between U3 and U5) with a
  gentle overhang up to the unchanged top lip, and carries on down past L4/L5
  shallower and drifting left, like an outwash (A1_REC, a1_recess). U4 deeper.
v7 (2026-12-20): A1 side tunnels (E1/E2 in at floor level on the short ends,
  climbing straight through the chimneys - A1_RAMPS - out on the back at the
  upper level as X1/X2) and two small back caves BS1/BS2.
v8 (2026-12-20): every part mesh simplified to within SIMPLIFY (0.05 mm):
  A1 1.9M -> ~0.6M triangles, mean change 0.003 mm, same slice.

Usage: python crabrock.py OUTDIR [IDS...] [--h 0.35] [--seed N] [--style strata|smooth] [--tag X]
"""
import sys, os, time, math, json
from dataclasses import dataclass, field
import numpy as np
from scipy.ndimage import map_coordinates, distance_transform_edt, binary_fill_holes
import manifold3d as mf
import trimesh

VERSION = 8
SIMPLIFY = 0.05     # mm: mesh simplification tolerance (prints use 0.2 mm layers / 0.45 mm lines)
MAXOVH = 50.0                                   # max roof overhang from vertical (deg)
SL = math.tan(math.radians(90 - MAXOVH))        # min roof slope dz/du
U0 = SL / math.sqrt(1 + SL * SL)                # tangent point on the circle (fraction of R)
ZC = math.sqrt(1 - U0 * U0)
CROWN = 0.0                                     # flat tunnel crown half-width (2.0 gave 'floating bridge anchors' on T1; v3 apex kept)
SOCK_D, SOCK_DEPTH = 8.2, 8.0
RECESS, CLEAR = 3.0, 0.4
LID_GAP = 0.2                                   # clearance on lid seams (lintel sides, rim)


# ---------- standard footprints ----------
FP = {
    "S": dict(kind="ell", a=32.0, b=26.0, harm=[(0.045, 3, 1.0), (0.035, 5, 2.3), (0.02, 8, 0.4)],
              sockets=[(-20.0, 0.0), (20.0, 0.0)]),
    "M": dict(kind="sup", a=46.0, b=33.0, n=4.0, harm=[(0.03, 3, 0.3), (0.025, 5, 1.7), (0.015, 9, 2.2)],
              sockets=[(-20.0, 0.0), (20.0, 0.0)]),
    "L": dict(kind="sup", a=57.0, b=43.0, n=4.0, harm=[(0.03, 3, 2.0), (0.02, 6, 0.9), (0.015, 9, 1.4)],
              sockets=[(-40.0, 24.0), (36.0, 24.0)]),
}


def fp_radius(name, th):
    f = FP[name]
    a, b = f["a"], f["b"]
    if f["kind"] == "ell":
        r = a * b / np.sqrt((b * np.cos(th)) ** 2 + (a * np.sin(th)) ** 2)
    else:
        n = f["n"]
        r = ((np.abs(np.cos(th)) / a) ** n + (np.abs(np.sin(th)) / b) ** n) ** (-1 / n)
    return r * (1 + sum(k * np.sin(m * th + ph) for k, m, ph in f["harm"]))


def fp_sdf(name, X, Y, cx=0.0, cy=0.0):
    """Approximate 2D SDF of a footprint (positive inside)."""
    dx, dy = X - cx, Y - cy
    return (fp_radius(name, np.arctan2(dy, dx)) - np.hypot(dx, dy)) * 0.95


def fp_outline(name, cx=0.0, cy=0.0, n=720):
    th = np.linspace(0, 2 * math.pi, n, endpoint=False)
    r = fp_radius(name, th)
    return np.c_[cx + r * np.cos(th), cy + r * np.sin(th)]


def fp_cross(name, cx=0.0, cy=0.0, grow=0.0):
    cs = mf.CrossSection([fp_outline(name, cx, cy).tolist()])
    return cs.offset(grow, mf.JoinType.Round) if grow else cs


def s_sdf(X, Y, cx=0.0, cy=0.0):
    return fp_sdf("S", X, Y, cx, cy)


# ---------- noise ----------
class Noise:
    def __init__(self, seed, lam, lo, hi, dims=3):
        rng = np.random.default_rng(seed)
        self.lam, self.lo = lam, np.asarray(lo[:dims], float)
        self.lat = rng.uniform(-1, 1, [int((h - l) / lam) + 6 for l, h in zip(lo[:dims], hi[:dims])]).astype(np.float32)

    def __call__(self, *A):
        return map_coordinates(self.lat, [(a - l) / self.lam + 2 for a, l in zip(A, self.lo)], order=3, mode="nearest")


# ---------- primitives (positive = inside) ----------
def rrect(X, Y, ax, ay, r):
    qx, qy = np.abs(X) - (ax - r), np.abs(Y) - (ay - r)
    return -(np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - r)


def supell(X, Y, cx, cy, a, b, n=3.0):
    """Normalised superellipse radius (1 on the outline)."""
    return ((np.abs(X - cx) / a) ** n + (np.abs(Y - cy) / b) ** n) ** (1 / n)


def seg_dist(X, Y, p0, p1):
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    d = p1 - p0
    t = np.clip(((X - p0[0]) * d[0] + (Y - p0[1]) * d[1]) / (d @ d), 0, 1)
    return np.hypot(X - (p0[0] + t * d[0]), Y - (p0[1] + t * d[1]))


def egg(u, Z, R, hs, zb):
    """Egg arch cross-section: vertical walls to zb+hs, circular roof, then
    straight at slope SL to a short flat crown (CROWN each side)."""
    un = np.minimum(u / R, 1.0)
    roof_c = np.sqrt(np.maximum(1 - un * un, 0))
    uc = np.minimum(CROWN / R, U0)
    roof_l = ZC + (U0 - np.maximum(un, uc)) * SL
    roof = R * np.where(un >= U0, roof_c, roof_l)
    d_roof = (zb + hs + roof - Z) * 0.7
    return np.minimum(R - u, d_roof)


def round_egg(u, Z, R, hs, zb, m):
    """Blend from the egg roof (m=0, no supports) to a round roof (m=1)."""
    un = np.minimum(u / R, 1.0)
    circ = np.sqrt(np.maximum(1 - un * un, 0))
    uc = np.minimum(CROWN / R, U0)
    roof_e = np.where(un >= U0, circ, ZC + (U0 - np.maximum(un, uc)) * SL)
    roof = R * (roof_e * (1 - m) + circ * 0.92 * m)
    return np.minimum(R - u, (zb + hs + roof - Z) * 0.7)


def cone(X, Y, Z, c, r0, r1, h, z0=0.0):
    r = np.hypot(X - c[0], Y - c[1])
    R = r0 + (r1 - r0) * np.clip((Z - z0) / h, 0, 1)
    return np.minimum((R - r) * math.cos(math.atan((r0 - r1) / h)), z0 + h - Z)


def smax(a, b, k):
    h = np.clip(0.5 - 0.5 * (b - a) / k, 0, 1)
    return a * h + b * (1 - h) + k * h * (1 - h)


def smin(a, b, k):
    return -smax(-a, -b, k)


def ellipsoid(X, Y, Z, c, r, n=2.6):
    """Approximate superellipsoid SDF (positive inside); n=2 is an ellipsoid,
    larger n gives a squarer, river-boulder shape."""
    q = (np.abs((X - c[0]) / r[0]) ** n + np.abs((Y - c[1]) / r[1]) ** n + np.abs((Z - c[2]) / r[2]) ** n) ** (1 / n)
    return (1 - q) * min(r)


def boulder(X, Y, Z, c, r, steps=None):
    """Ellipsoid made printable: union of copies shifted down by t and shrunk
    by t, so no underside is steeper than about 45 deg from vertical."""
    d = ellipsoid(X, Y, Z, c, r)
    n = steps or max(4, int(r[2] / 2.5))
    for t in np.linspace(0, r[2] * 1.1, n)[1:]:
        d = np.maximum(d, ellipsoid(X, Y, Z + t, c, r) - t)
    return d


# ---------- evaluation context ----------
class Ctx:
    """Per-module context. Noise lattices span the whole module box (so chunks
    agree); values are computed for the current chunk on demand."""
    def __init__(self, seed, lo, hi, var=0, style="strata"):
        self.seed, self.lo, self.hi = seed, lo, hi
        self.var, self.style = var, style
        self._lat, self._val = {}, {}
        self.flare = 0.0
        self.round_mouth = False
        self.caves = {}         # cave seed -> (pts, w, hs, zf), recorded on every call
        self.faces = None       # cave seed -> [(end, face_T)] once probed (None: plain tunnels)

    def set(self, X, Y, Z):
        self.X, self.Y, self.Z = X, Y, Z
        self._val = {}
        self.flare = 0.0

    def noise(self, off, lam, dims=3):
        key = (off, lam, dims)
        if key not in self._lat:
            self._lat[key] = Noise(self.seed + off, lam, self.lo, self.hi, dims)
        if key not in self._val:
            n = self._lat[key]
            self._val[key] = n(self.X, self.Y, self.Z) if dims == 3 else n(self.X, self.Y)
        return self._val[key]

    nw = property(lambda s: s.noise(10, 14.0, 2))
    nh = property(lambda s: s.noise(11, 17.0, 2))
    nm = property(lambda s: s.noise(12, 7.0, 3))

    def tunnel(self, pts, w, hs, zf=None, round_m=None, fl=1.0):
        X, Y, Z = self.X, self.Y, self.Z
        u = np.full(X.shape, 1e9, np.float32)
        for a, b in zip(pts[:-1], pts[1:]):
            u = np.minimum(u, seg_dist(X, Y, a, b))
        R = w / 2 * (1 + 0.14 * self.nw) + 2.5 * fl * self.flare
        H = hs * (1 + 0.25 * self.nh) + 2.0 * fl * self.flare
        zb = 0.0 if zf is None else zf
        if round_m is not None:
            d = round_egg(u, Z, R, H, zb, round_m)
        elif self.round_mouth:
            m = np.asarray(self.flare) ** 1.5
            H = H + 2.5 * m * self.nm
            d = round_egg(u, Z, R, H, zb, m)
        else:
            d = egg(u, Z, R, H, zb)
        return d if zf is None else np.minimum(d, Z - zf)

    def cave(self, pts, w, hs, zf=None, seed=0, fl=1.0):
        """Tunnel whose open end(s) get an A1-style mouth: an irregular blob
        opening within 10 mm of the face, and a round (supported) roof for the
        first MOUTH_ROUND mm. The face of each open end is found by probing
        the piece (probe_faces), so this works on any shape."""
        self.caves[seed] = (pts, w, hs, zf)
        ends = (self.faces or {}).get(seed)
        if not ends:
            return self.tunnel(pts, w, hs, zf, fl=fl)
        X, Y, Z = self.X, self.Y, self.Z
        dep = np.full(X.shape, 1e3, np.float32)
        geo = []
        for e, fT in ends:
            p0, p1 = (pts[0], pts[1]) if e == 0 else (pts[-1], pts[-2])
            L = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            dx, dy = (p1[0] - p0[0]) / L, (p1[1] - p0[1]) / L
            S = (X - p0[0]) * dy - (Y - p0[1]) * dx
            T = (X - p0[0]) * dx + (Y - p0[1]) * dy
            here = (np.abs(S) < w * 1.2) & (T < L)
            dep = np.where(here, np.minimum(dep, T - fT), dep)
            geo.append((S, T, L, here))
        round_w = np.clip(1.6 - dep / MOUTH_ROUND * 1.6, 0, 1)
        d = self.tunnel(pts, w, hs, zf, round_m=round_w, fl=fl)
        z0 = 0.0 if zf is None else zf
        for (e, fT), (S, T, L, here) in zip(ends, geo):
            a, b, tilt, harm, zc = cave_mouth_params(w, hs, z0, seed * 2 + e, self.var)
            d_b = blob2d(S, Z, a, b, tilt, harm, zc) + 1.2 * self.nm
            if zf is not None:
                d_b = np.minimum(d_b, Z - zf)
            mw = np.where(here, np.clip(1 - (T - fT) / 10.0, 0, 1) ** 1.2, 0.0) * np.clip((L - T) / 4.0, 0, 1)
            d = d * (1 - mw) + d_b * mw
        return d

    def mouth_enforcers(self):
        """Support-enforcer prisms over every probed mouth: roof half of the
        blob, from 7 mm outside the face to MOUTH_ROUND + 4 mm in."""
        out = []
        for seed, ends in (self.faces or {}).items():
            pts, w, hs, zf = self.caves[seed]
            for e, fT in ends:
                p0, p1 = (pts[0], pts[1]) if e == 0 else (pts[-1], pts[-2])
                L = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
                dx, dy = (p1[0] - p0[0]) / L, (p1[1] - p0[1]) / L
                a, b, tilt, harm, zc = cave_mouth_params(w, hs, 0.0 if zf is None else zf, seed * 2 + e, self.var)
                ext = a * 1.1 + 1
                t0, t1 = fT - 7, min(fT + MOUTH_ROUND + 4, L)
                poly = [(p0[0] + dx * t + dy * s, p0[1] + dy * t - dx * s) for t, s in ((t0, -ext), (t1, -ext), (t1, ext), (t0, ext))]
                out.append(dict(poly=poly, z0=zc - 1, z1=zc + b * 1.25 + 3))
        return out

    def dome(self, c, R, hs, zf=None):
        X, Y, Z = self.X, self.Y, self.Z
        u = np.hypot(X - c[0], Y - c[1])
        d = egg(u, Z, R * (1 + 0.1 * self.nw), hs * (1 + 0.2 * self.nh), 0.0 if zf is None else zf)
        return d if zf is None else np.minimum(d, Z - zf)


# ---------- texture ----------
def texture(c, style="strata", flip=None):
    """Returns (outer, inner, fine): outer-surface texture, tunnel texture, and
    the grit used on flat treads (where a module asks for less texture)."""
    X, Y, Z = c.X, c.Y, c.Z
    n1, n2 = c.noise(0, 5.0), c.noise(1, 2.2)
    wob, lump = c.noise(2, 16.0), c.noise(5, 8.0)
    inner = 0.6 * lump + 0.30 * n1 + 0.20 * n2
    fine = 0.22 * n2 + 0.10 * n1
    if style == "smooth":
        big = c.noise(6, 10.0)
        outer = 2.4 * wob + 1.0 * big + 0.30 * n1 + 0.22 * n2
    else:
        ph, ph2 = c.noise(3, 22.0, 2), c.noise(4, 9.0)
        P, A = 3.2, 0.8
        zz = Z + 4.0 * ph + 1.3 * ph2 + 0.06 * X
        if flip is not None:            # parts printed upside down: ledges flat on their print-side top
            zz = np.where(flip, -zz, zz)
        strata = A * ((zz / P) % 1.0) - A / 2
        outer = strata + 0.5 * n1 + 0.25 * n2 + 2.2 * wob
    return outer.astype(np.float32), inner.astype(np.float32), fine.astype(np.float32)


# ---------- module record ----------
@dataclass
class Mod:
    id: str
    name: str
    kind: str                     # "base" (stands on the substrate) or "stack" (sits on a pad)
    fn: object
    lo: tuple
    hi: tuple
    seed: int
    seat: str = None              # footprint of the module's own bottom (stack modules)
    pads: list = field(default_factory=list)   # [(fp, cx, cy, z, "recess"|"flat")]
    style: str = "strata"
    split: float = None           # two-part module: rim height H (walls below, lid above)
    enforcers: object = None      # fn(var) -> [(x0,x1,y0,y1,z0,z1)] support-enforcer boxes
    desc: str = ""
    h: float = 0.35               # default grid step


# ---------- T1 / C1 (v3) ----------
T1_PAD = (-10.0, 0.0, 40.0)


def base_T1(c, var=0):
    X, Y, Z = c.X, c.Y, c.Z
    t = math.tan(math.radians(12))
    px, py, pz = T1_PAD
    in_pad = s_sdf(X, Y, px, py) > 0
    top = np.where(in_pad, pz + 9 - Z, pz + RECESS + 2.8 - Z)
    fp = fp_sdf("L", X, Y)
    blk = np.minimum(fp - np.maximum(Z - RECESS, 0) * t, top)
    crag = cone(X, Y, Z, (38, 4), 20, 6, 58)
    outer = smax(blk, crag, 4)
    c.flare = np.clip(1 - outer / 8, 0, 1)
    tun = np.maximum.reduce([
        c.cave([(-66, -6), (-30, -3), (-10, 0)], 20, 7, seed=1),
        c.dome((-10, 0), 16, 7),
        c.cave([(-10, 0), (14, -6), (30, -52)], 22, 7, seed=2),
        c.cave([(-10, 0), (-20, 54)], 18, 6, seed=3),
        c.cave([(66, 4), (36, 4)], 17, 5, zf=18, seed=4),
        np.minimum(10 - np.hypot(X + 10, Y), np.minimum(Z - 6, 60 - Z)),
    ])
    return dict(outer=outer, tun=tun, seat=(fp, np.clip((Z - RECESS) / 3, 0, 1)))


def cap_C1(c, var=0):
    X, Y, Z = c.X, c.Y, c.Z
    t = math.tan(math.radians(14))
    fp = s_sdf(X, Y)
    zr = np.maximum(Z - RECESS, 0)
    body = np.minimum(fp - zr * t, 32 - Z)
    spire = cone(X, Y, Z, (13, -8), 11, 4, 46)
    outer = smax(body, spire, 4)
    c.flare = np.clip(1 - outer / 8, 0, 1)
    tun = np.maximum.reduce([
        c.cave([(0, -40), (0, 40)], 19, 7, seed=1),
        c.cave([(40, 0), (0, 0)], 16, 4, zf=13, seed=2),
    ])
    return dict(outer=outer, tun=tun, seat=(fp, np.clip((Z - RECESS) / 3, 0, 1)))


# ---------- C2 split-boulder cap (seat S) ----------
def cap_C2(c, var=0):
    """Two rounded humps on the S footprint with an open cleft between them
    across the top (a walkway; its walls lean out, so no overhang; floor 6 mm
    above the tunnel roof) and a diagonal crawl-through underneath. Looks
    unlike C1 (one block, straight tunnel, spire)."""
    X, Y, Z = c.X, c.Y, c.Z
    fp = s_sdf(X, Y)
    zr = np.maximum(Z - RECESS, 0)
    rng = np.random.default_rng(700 + var)
    j = rng.uniform(-3, 3, 6) if var else np.zeros(6)
    base = np.minimum(fp - zr * math.tan(math.radians(20)), 16 - Z)
    h1 = boulder(X, Y, Z, (-2 + j[0], -12 + j[1], 22 + j[2]), (30, 15, 15))
    h2 = boulder(X, Y, Z, (3 + j[3], 12 + j[4], 24 + j[5]), (29, 15, 16))
    outer = np.minimum(smax(smax(base, h1, 6), h2, 6), fp - zr * 0.08)
    c.flare = np.clip(1 - outer / 8, 0, 1)
    yc = 1.5 + 3.0 * c.noise(41 + var, 14.0, 2)
    cleft = np.minimum(5.5 + 0.30 * np.maximum(Z - 23, 0) + 0.8 * c.nw - np.abs(Y - yc), Z - 23)
    tun = np.maximum(cleft, c.cave([(-15, -42), (15, 42)], 19, 4, seed=1))
    return dict(outer=outer, tun=tun, seat=(fp, np.clip((Z - RECESS) / 3, 0, 1)))


# ---------- finish caps (seat S/M/L, no pads) ----------
FINISH_H = {"S": 15.0, "M": 20.0, "L": 22.0}


def finish_fn(name):
    """Low closing cap for a pad left empty. Its shape follows the texture
    style it is built with (the app passes the style of the piece below):
    strata = tilted flat-topped ledge, smooth = rounded dome. M and L get a
    small hide from the front."""
    def fn(c, var=0):
        X, Y, Z = c.X, c.Y, c.Z
        f = FP[name]
        fp = fp_sdf(name, X, Y)
        zr = np.maximum(Z - RECESS, 0)
        h = FINISH_H[name]
        n2 = c.noise(40 + var, 18.0, 2)
        if c.style == "smooth":
            rho = supell(X, Y, 0, 0, f["a"] * 1.05, f["b"] * 1.05, 2.4)
            top = RECESS + 4 + (h + 2 - RECESS - 4) * np.sqrt(np.clip(1 - rho ** 2, 0, 1)) + 2 * n2
            outer = np.minimum(fp - zr * 0.25, (top - Z) * 0.85)
        else:
            top = h + 2.5 * n2 + 0.07 * X - 0.05 * Y
            outer = np.minimum(fp - zr * math.tan(math.radians(22)), top - Z)
        c.flare = np.clip(1 - outer / 8, 0, 1)
        tun = np.full(X.shape, -1e3, np.float32)
        if name != "S":
            tun = c.cave([(0, -f["b"] - 10), (0, -f["b"] * 0.25)], 15, 1.0, seed=1)
        return dict(outer=outer, tun=tun, seat=(fp, np.clip((Z - RECESS) / 3, 0, 1)))
    return fn


# ---------- A1 cave base ----------
A1_PZ = 56.0
A1_PADS = [("L", -42.0, 2.0), ("S", 64.0, 4.0)]
A1_BATTER = 8.0
FRONT, BACK = -80.0, 80.0
A1_CAVES = [
    ("L1", [(-94, FRONT), (-92, -34)], 20, 5, 0.0, 1),
    ("L2", [(-55, FRONT), (-54, -20), (-52, 2)], 22, 5, 3.0, 2),
    ("L3", [(-15, FRONT), (-13, -36)], 18, 4, 1.5, 3),
    ("L4", [(22, FRONT), (24, -30)], 22, 5, 4.5, 4),
    ("L5", [(66, FRONT), (65, -24), (64, 4)], 22, 5, 6.0, 5),
    ("U1", [(-76, FRONT), (-74, -30)], 20, 5, 26.0, 6),
    ("U2", [(-34, FRONT), (-36, -28)], 22, 5, 29.0, 7),
    ("U3", [(4, FRONT), (6, -32)], 18, 4, 27.5, 8),
    ("U4", [(44, FRONT), (42, -20)], 22, 5, 30.5, 9),     # deeper: its face sits in the recess
    ("U5", [(88, FRONT), (86, -32)], 18, 4, 25.0, 10),
    ("B1", [(94, BACK), (90, 30)], 18, 5, 2.5, 11),
    # v7: side tunnels - in at floor level on each short end, up straight through the middle of the chimney
    # (A1_RAMPS), out on the back at the upper level - and two small back caves.
    ("E1", [(-135, 9), (-96, 9)], 20, 5, 1.8, 12),
    ("E2", [(135, 2), (96, 2)], 20, 5, 3.6, 13),
    ("X1", [(-36, BACK), (-34, 28)], 18, 4, 28.0, 14),
    ("X2", [(44, BACK), (46, 30)], 18, 4, 29.5, 15),
    ("BS1", [(-86, BACK), (-84, 36)], 16, 4, 5.0, 16),
    ("BS2", [(6, BACK), (8, 32)], 16, 4, 12.0, 17),
]
# Climbing middle of the side tunnels: (x, y, floor z) points, width, wall height. Each passes through its
# chimney's centre on a straight line, then turns to the back exit.
A1_RAMPS = [
    ([(-96, 9, 1.8), (-74, 6, 9.5), (-52, 2, 19.0), (-40, 0, 24.0), (-34, 14, 27.0), (-34, 28, 28.0)], 19, 4.5),
    ([(96, 2, 3.6), (78, 3, 11.0), (64, 4, 19.0), (52, 5, 24.0), (46, 18, 28.0), (46, 30, 29.5)], 19, 4.5),
]
A1_LINKS = [
    ([(-13, -36), (-50, -26)], 15, 4, 1.5),
    ([(24, -30), (62, -22)], 15, 4, 4.5),
]
MOUTH_ROUND = 18.0      # mm behind the face with a round (supported) roof


def cave_mouth_params(w, hs, zf, seed, var=0):
    rng = np.random.default_rng(1000 + seed + 7919 * var)
    top = hs + (w / 2) * (ZC + U0 * SL)
    a = w / 2 * rng.uniform(1.05, 1.4)
    b = top / 2 * rng.uniform(0.95, 1.2)
    tilt = math.radians(rng.uniform(-14, 14))
    harm = [(rng.uniform(0.04, 0.10), k, rng.uniform(0, 2 * math.pi)) for k in (2, 3, 4, 5)]
    return a, b, tilt, harm, zf + b * rng.uniform(0.75, 0.95)


def blob2d(S, Zr, a, b, tilt, harm, zc):
    """Rough superellipse blob in the (lateral, z) plane, positive inside."""
    ct, st = math.cos(tilt), math.sin(tilt)
    p, q = S * ct + (Zr - zc) * st, -S * st + (Zr - zc) * ct
    ph = np.arctan2(q, p)
    n = 2.4
    r0 = ((np.abs(np.cos(ph)) / a) ** n + (np.abs(np.sin(ph)) / b) ** n) ** (-1 / n)
    r = r0 * (1 + sum(k * np.sin(m * ph + f) for k, m, f in harm))
    return (r - np.hypot(p, q)) * 0.8


def a1_cave(c, pts, w, hs, zf, seed, mouth_w, round_w, var):
    X, Y, Z = c.X, c.Y, c.Z
    zfa = None if zf == 0 else zf
    d_in = c.tunnel(pts, w, hs, zfa, round_m=round_w)
    (x0, y0), (x1, y1) = pts[0], pts[1]
    L = math.hypot(x1 - x0, y1 - y0)
    dx, dy = (x1 - x0) / L, (y1 - y0) / L
    S = (X - x0) * dy - (Y - y0) * dx
    T = (X - x0) * dx + (Y - y0) * dy
    a, b, tilt, harm, zc = cave_mouth_params(w, hs, zf, seed, var)
    d_b = blob2d(S, Z, a, b, tilt, harm, zc) + 1.2 * c.nm
    d_b = np.minimum(d_b, L - T)
    if zfa is not None:
        d_b = np.minimum(d_b, Z - zf)
    return d_in * (1 - mouth_w) + d_b * mouth_w


def ramp_tunnel(c, pts, w, hs):
    """Tunnel with a climbing floor: pts are (x, y, floor z); each segment's floor rises linearly."""
    X, Y, Z = c.X, c.Y, c.Z
    R = w / 2 * (1 + 0.14 * c.nw)
    H = hs * (1 + 0.25 * c.nh)
    d = np.full(X.shape, -1e9, np.float32)
    for a, b in zip(pts[:-1], pts[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = np.clip(((X - a[0]) * dx + (Y - a[1]) * dy) / (dx * dx + dy * dy), 0, 1)
        u = np.hypot(X - (a[0] + t * dx), Y - (a[1] + t * dy))
        zb = a[2] + t * (b[2] - a[2])
        d = np.maximum(d, np.minimum(egg(u, Z, R, H, zb), Z - zb))
    return d


def a1_enforcers(var=0):
    """Support-enforcer boxes over each cave mouth: roof half, from outside the
    face to MOUTH_ROUND + 4 mm in."""
    out = []
    t = math.tan(math.radians(A1_BATTER))
    for name, pts, w, hs, zf, seed in A1_CAVES:
        a, b, tilt, harm, zc = cave_mouth_params(w, hs, zf, seed, var)
        ext = a * 1.1 + 1
        if abs(pts[0][0]) > 112:                     # short end: tunnel runs along x
            y = pts[0][1]
            face = 112.5 - zc * t
            x0, x1 = (-face - 7, -face + MOUTH_ROUND + 4) if pts[0][0] < 0 else (face - MOUTH_ROUND - 4, face + 7)
            out.append((x0, x1, y - ext, y + ext, zc - 1, zc + b * 1.25 + 3))
            continue
        x = pts[0][0]
        face = 57.5 - zc * t
        if pts[0][1] < 0:
            face -= float(a1_recess(np.float32(x), np.float32(zc)))
            y0, y1 = -face - 7, -face + MOUTH_ROUND + 4
        else:
            y0, y1 = face - MOUTH_ROUND - 4, face + 7
        out.append((x - ext, x + ext, y0, y1, zc - 1, zc + b * 1.25 + 3))
    return out


# Front recess (v6, 2026-12-20): the face curves in between U3 and U4, deepest
# round U4, and back out by U5; the top lip stays put, so the recess overhangs
# gently up to it. Below, it carries on down past L4/L5 a little shallower and
# drifting left, like an outwash running down the face at an angle.
A1_REC = dict(dmax=14.0, dbot=7.0, z_full=32.0, z_lip=60.0, ramp=16.0)


def _sstep(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


def a1_recess(x, z, xn=0.0):
    """How far (mm) the front face is set back at (x, z). xn: lateral wobble."""
    r = A1_REC
    s = np.clip(z / 56.0, 0.0, 1.0)
    xc = 36.0 + 16.0 * s            # channel centre: x 36 at the floor, 52 under the lip
    hw = 34.0 - 1.0 * s
    lat = _sstep((hw - np.abs(x + xn - xc)) / r["ramp"])
    lo = r["dbot"] + (r["dmax"] - r["dbot"]) * _sstep(z / r["z_full"])
    hi = r["dmax"] * (1 - _sstep((z - r["z_full"]) / (r["z_lip"] - r["z_full"])))
    return lat * np.where(z < r["z_full"], lo, hi)


def base_A1(c, var=0):
    X, Y, Z = c.X, c.Y, c.Z
    t = math.tan(math.radians(A1_BATTER))
    pz = A1_PZ
    in_pad = np.zeros(X.shape, bool)
    for n, cx, cy in A1_PADS:
        in_pad |= fp_sdf(n, X, Y, cx, cy) > 0
    top = np.where(in_pad, pz + 9 - Z, pz + RECESS + 2.8 - Z)
    outer = np.minimum(rrect(X, Y, 112.5 - Z * t, 57.5 - Z * t, 22), top)
    rec = a1_recess(X, Z, 5.0 * c.noise(21, 18.0)) * (1 + 0.12 * c.noise(22, 9.0))
    front = (Y + 57.5 - Z * t - rec) / (1 + 0.35 * np.clip(rec / A1_REC["dmax"], 0, 1))
    outer = np.minimum(outer, front)
    c.flare = np.clip(1 - outer / 8, 0, 1)
    mouth_w = np.clip(1 - outer / 10, 0, 1) ** 1.2
    round_w = np.clip(1.6 - outer / MOUTH_ROUND * 1.6, 0, 1)
    parts = [a1_cave(c, pts, w, hs, zf, seed, mouth_w, round_w, var) for _, pts, w, hs, zf, seed in A1_CAVES]
    parts += [c.tunnel(pts, w, hs, zf if zf else None) for pts, w, hs, zf in A1_LINKS]
    parts += [ramp_tunnel(c, pts, w, hs) for pts, w, hs in A1_RAMPS]
    parts += [np.minimum(10 - np.hypot(X + 52, Y - 2), np.minimum(Z - 8, 80 - Z)),
              np.minimum(9 - np.hypot(X - 64, Y - 4), np.minimum(Z - 9, 80 - Z))]
    return dict(outer=outer, tun=np.maximum.reduce(parts))


# ---------- terraces helper ----------
def slabs(c, sl):
    """Union of flat-topped slabs [(xy_sdf, z_top)], with proper side
    distances (no stepped-height aliasing). Returns (sdf, tex_w): tex_w fades
    the texture to grit within 3 mm of each slab's tread, full on risers."""
    Z = c.Z
    best, tw = None, None
    for xy, zt in sl:
        d = np.minimum(xy, zt - Z)
        w = np.clip((zt - Z) / 3.0, 0, 1)
        if best is None:
            best, tw = d, w
        else:
            m = d > best
            best = np.where(m, d, best)
            tw = np.where(m, w, tw)
    return best, tw


# ---------- P1 plains (terraces, S pad) ----------
P1 = dict(ax=90.0, ay=62.0, levels=(10.0, 28.0, 46.0), pad=("S", 34.0, 24.0))


def plains_P1(c, var=0):
    X, Y, Z = c.X, c.Y, c.Z
    t = math.tan(math.radians(8))
    z1, z2, z3 = P1["levels"]
    n, px, py = P1["pad"]
    pz = z3 - RECESS - 2.8
    F = Y + 10 * c.noise(20 + var, 34.0, 2) + 0.10 * X
    foot = rrect(X, Y, P1["ax"] - Z * t, P1["ay"] - Z * t, 24)
    fpp = fp_sdf(n, X, Y, px, py)
    back = np.maximum(F + 4, fpp + 8) - Z * 0.12
    sl = [(foot, z1), (np.minimum(foot, F + 34 - Z * 0.12), z2), (np.minimum(foot, back), z3),
          (np.minimum(foot, fpp), pz + 9)]
    outer, tex_w = slabs(c, sl)
    c.flare = np.clip(1 - outer / 8, 0, 1)
    tun = np.maximum.reduce([
        c.cave([(-95, 16), (-40, 18), (-8, 20)], 20, 5, seed=1),
        c.dome((-8, 20), 15, 8),
        c.cave([(-8, 20), (40, 6), (95, 8)], 20, 5, seed=2),
        np.minimum(c.cave([(-40, -80), (-38, -18)], 17, 2.5, zf=z1, fl=0.3, seed=3), F + 34 + 4),   # hides in the middle riser
        np.minimum(c.cave([(48, -80), (50, -22)], 17, 2.5, zf=z1, fl=0.3, seed=4), F + 34 + 4),     # (carve starts 4 mm in front of it)
        np.minimum(c.cave([(-64, -80), (-62, 14)], 17, 2.5, zf=z2, fl=0.3, seed=5), F + 4 + 4),     # hides in the back riser
        np.minimum(c.cave([(4, -80), (2, 8)], 17, 2.5, zf=z2, fl=0.3, seed=6), F + 4 + 4),
        np.minimum(9.5 - np.hypot(X + 22, Y - 30), np.minimum(Z - 7, 80 - Z)),   # chimney to the top
    ])
    return dict(outer=outer, tun=tun, tex_w=tex_w)


# ---------- P2 terraced mesa (seat L, S pad) ----------
def mesa_P2(c, var=0):
    X, Y, Z = c.X, c.Y, c.Z
    t = math.tan(math.radians(10))
    fp = fp_sdf("L", X, Y)
    pz = 42.0
    px, py = -6.0, 10.0
    l1 = fp - np.maximum(Z - RECESS, 0) * t
    l2 = fp_sdf("L", X, Y, 6, 9) - 13 + 3 * c.noise(20 + var, 20.0, 2) - Z * 0.12
    fps = fp_sdf("S", X, Y, px, py)
    sl = [(l1, 18.0), (np.minimum(l1, l2), 32.0), (np.minimum(l1, fps + 5 - Z * 0.08), pz + RECESS + 2.8),
          (np.minimum(l1, fps), pz + 9)]
    outer, tex_w = slabs(c, sl)
    c.flare = np.clip(1 - outer / 8, 0, 1)
    tun = np.maximum.reduce([
        c.cave([(-70, -6), (-24, -2), (6, 0)], 18, 2, seed=1),
        c.dome((6, 0), 14, 5),
        c.cave([(6, 0), (26, -60)], 18, 2, seed=2),
        c.cave([(70, 4), (6, 0)], 17, 2, seed=3),
        np.minimum(8.5 - np.hypot(X - 30, Y + 4), np.minimum(Z - 6, 80 - Z)),   # chimney to the 2nd terrace
    ])
    return dict(outer=outer, tun=tun, seat=(fp, np.clip((Z - RECESS) / 3, 0, 1)), tex_w=tex_w)


# ---------- R1 smooth boulder pile (M pad) ----------
R1_PAD = ("M", -6.0, 8.0, 44.0)
R1_BOULDERS = [  # centre, radii
    ((-62, -14, 12), (34, 32, 26)), ((-58, 26, 16), (30, 28, 30)), ((40, -22, 12), (36, 30, 26)),
    ((60, 20, 16), (32, 32, 30)), ((2, -38, 8), (30, 20, 20)), ((76, -28, 6), (20, 20, 16)),
    ((-6, 8, 22), (54, 42, 30)),
]


def boulders_R1(c, var=0):
    X, Y, Z = c.X, c.Y, c.Z
    rng = np.random.default_rng(500 + var)
    n, px, py, pz = R1_PAD
    d = None
    for (cx, cy, cz), r in R1_BOULDERS:
        j = rng.uniform(-3, 3, 3) if var else np.zeros(3)
        b = boulder(X, Y, Z, (cx + j[0], cy + j[1], cz + j[2]), r)
        d = b if d is None else smax(d, b, 10.0)
    fpp = fp_sdf(n, X, Y, px, py)
    plinth = np.minimum(fpp + 7 - np.maximum(pz - Z, 0) * 0.5,
                        np.where(fpp > 0, pz + 9, pz + RECESS + 2.8) - Z)
    outer = smax(d, plinth, 6.0)
    c.flare = np.clip(1 - outer / 8, 0, 1)
    tun = np.maximum.reduce([
        c.cave([(-100, -10), (-50, -4), (-6, 4)], 22, 6, seed=1),
        c.dome((-6, 4), 16, 8),
        c.cave([(-6, 4), (30, -6), (100, -4)], 20, 6, seed=2),
        c.cave([(4, -70), (0, -10)], 19, 5, seed=3),
        c.cave([(100, 30), (66, 22)], 18, 5, zf=14.0, seed=4),
    ])
    return dict(outer=outer, tun=tun)


# ---------- R2 smooth cap (seat M) ----------
def cap_R2(c, var=0):
    X, Y, Z = c.X, c.Y, c.Z
    fp = fp_sdf("M", X, Y)
    base = np.minimum(fp - np.maximum(Z - RECESS, 0) * 1.0, 12 - Z)
    rng = np.random.default_rng(600 + var)
    bl = [((-18, 0, 14), (30, 28, 24)), ((20, -4, 12), (26, 26, 22)), ((2, 8, 30), (24, 20, 18))]
    d = base
    for (cx, cy, cz), r in bl:
        j = rng.uniform(-3, 3, 3) if var else np.zeros(3)
        d = smax(d, boulder(X, Y, Z, (cx + j[0], cy + j[1], cz + j[2]), r), 6.0)
    outer = np.minimum(d, fp - np.maximum(Z - RECESS, 0) * 0.05)
    c.flare = np.clip(1 - outer / 8, 0, 1)
    tun = np.maximum.reduce([
        c.cave([(-2, -50), (0, 50)], 19, 6, seed=1),
        c.cave([(60, 4), (0, 2)], 16, 4, zf=13.0, seed=2),
    ])
    return dict(outer=outer, tun=tun, seat=(fp, np.clip((Z - RECESS) / 3, 0, 1)))


# ---------- grottos (walls + lid, stalactites, stalagmites) ----------
@dataclass
class Grotto:
    H: float                    # rim height (walls/lid seam)
    top: float                  # lid top (flat, printed on the bed)
    shell: tuple                # ("rrect", ax, ay, r) or ("fp", name)
    cav: tuple                  # cx, cy, a, b (superellipse at H)
    zf: float                   # cave floor
    dome: float                 # ceiling rise above H at the centre
    mouths: list                # [(x, a, b, tilt_deg, seed)]  blob mouths through the front wall
    tunnels: list               # [(pts, w, hs, zf)]
    n_tites: int
    n_mites: int
    columns: list               # [(x, y, r)]
    lid_pad: tuple              # (fp, cx, cy)  flat pad (sockets only) on the lid top
    mite_at: list = field(default_factory=list)   # forced stalagmites (x, y, r, height)
    tite_at: list = field(default_factory=list)   # forced stalactites (x, y, r, length)
    batter: float = 6.0


K1 = Grotto(H=50.0, top=70.0, shell=("rrect", 98.0, 62.0, 26.0), cav=(-4.0, 4.0, 72.0, 40.0), zf=4.0, dome=13.0,
            mouths=[(-28.0, 26.0, 16.5, 4.0, 21)],
            tunnels=[([(50, -80), (52, -20)], 22, 6, 4.0), ([(110, 8), (60, 8)], 20, 6, 4.0),
                     ([(-62, 80), (-58, 30)], 18, 5, 4.0)],
            n_tites=8, n_mites=6, columns=[(34.0, 16.0, 8.0)], lid_pad=("L", -4.0, 4.0))
K2 = Grotto(H=36.0, top=52.0, shell=("fp", "L"), cav=(0.0, 2.0, 40.0, 25.0), zf=5.0, dome=8.0,
            mouths=[(-12.0, 17.0, 12.0, -5.0, 31)],
            tunnels=[([(80, 0), (30, 2)], 18, 5, 5.0)],
            n_tites=4, n_mites=3, columns=[], lid_pad=("S", -4.0, 2.0),
            tite_at=[(-24.0, 2.0, 9.0, 8.0), (16.0, 2.0, 9.0, 8.0)])


def grotto_layout(g, var):
    """Random stalactite/stalagmite layout, rejection-sampled so tips are
    never stacked over each other (no 3-12 mm leg-trap gaps) and the mouth
    corridor stays clear."""
    rng = np.random.default_rng(4000 + var * 31 + int(g.H))
    cx, cy, a, b = g.cav
    sc = min(1.0, min(a, b) / 40.0)          # smaller formations in a small cave
    tites = list(g.tite_at)
    mites = list(g.mite_at)

    def ok(x, y, rad, kind):
        if supell(x, y, cx, cy, a, b) + (rad + 5) / min(a, b) > 1.0 or supell(x, y, cx, cy, a, b) > 0.72:
            return False
        if kind == "mite" and any(abs(x - m[0]) < m[1] * 0.85 and y < cy for m in g.mouths):
            return False
        for (px, py, *_) in g.columns:
            if math.hypot(x - px, y - py) < 20:
                return False
        for (px, py, pr, *_) in tites:
            if math.hypot(x - px, y - py) < rad + pr + (8 if kind == "tite" else 4):
                return False
        for (px, py, pr, *_) in mites:
            if math.hypot(x - px, y - py) < rad + pr + (8 if kind == "mite" else 4):
                return False
        return True

    tries = 0
    while len(tites) < g.n_tites + len(g.tite_at) and tries < 4000:
        tries += 1
        x, y = cx + rng.uniform(-a, a), cy + rng.uniform(-b, b)
        r = rng.uniform(4.5, 7.5) * sc
        if ok(x, y, r, "tite"):
            tites.append((x, y, r, rng.uniform(8, 20)))
    tries = 0
    while len(mites) < g.n_mites + len(g.mite_at) and tries < 4000:
        tries += 1
        x, y = cx + rng.uniform(-a, a), cy + rng.uniform(-b, b)
        r = rng.uniform(6, 10) * sc
        if ok(x, y, r, "mite"):
            mites.append((x, y, r, rng.uniform(8, min(20, g.H - g.zf - 14))))
    return tites, mites


def grotto_mouth_geom(g, var):
    """Per mouth: blob params, and the notch [s_lo, s_hi] above z_eq (the
    blob's widest level). Below z_eq the walls part has the blob opening;
    above it the walls part has a straight notch and the lid carries the
    lintel (notch minus blob), so neither part needs supports."""
    out = []
    for (x, a, b, tilt, seed) in g.mouths:
        rng = np.random.default_rng(seed + 7919 * var)
        harm = [(rng.uniform(0.03, 0.07), k, rng.uniform(0, 2 * math.pi)) for k in (2, 3, 4, 5)]
        zc = g.zf + b * 0.9
        S, Zz = np.meshgrid(np.linspace(-2 * a, 2 * a, 401), np.linspace(g.zf - 5, g.H, 300), indexing="xy")
        ins = blob2d(S, Zz, a, b, math.radians(tilt), harm, zc) > 0
        idx = np.arange(401)
        width = np.where(ins.any(axis=1), np.where(ins, idx, -1).max(1) - np.where(ins, idx, 9999).min(1), 0)
        k = int(np.argmax(width))
        z_eq = float(Zz[k, 0])
        cols = np.nonzero(ins[k:].any(axis=0))[0]
        s_lo, s_hi = float(S[0, cols[0]]) - 2.0, float(S[0, cols[-1]]) + 2.0   # covers the blob noise
        out.append(dict(x=x, a=a, b=b, tilt=math.radians(tilt), harm=harm, zc=zc, z_eq=z_eq, s_lo=s_lo, s_hi=s_hi))
    return out


def grotto_fn(g):
    def fn(c, var=0):
        X, Y, Z = c.X, c.Y, c.Z
        t = math.tan(math.radians(g.batter))
        cx, cy, a, b = g.cav
        if g.shell[0] == "rrect":
            _, ax, ay, r = g.shell
            outer = rrect(X, Y, ax - Z * t, ay - Z * t, r) + 5 * c.noise(32, 38.0, 2)
            seat = None
        else:
            fp = fp_sdf(g.shell[1], X, Y)
            outer = fp - np.maximum(Z - RECESS, 0) * t
            seat = (fp, np.clip((Z - RECESS) / 3, 0, 1))
        cham = (outer + (g.top - Z)) / math.sqrt(2) - 6.0     # 45 deg chamfer round the lid top
        outer = np.minimum(np.minimum(outer, cham), g.top + 3 - Z)  # cut flat at g.top after texturing
        c.flare = np.clip(1 - outer / 8, 0, 1)
        # cavity: superellipse, widening up to H, dome above H
        wob = 1 + 0.06 * c.noise(30, 18.0, 2)
        grow = 1 - 0.10 * np.clip((g.H - Z) / g.H, 0, 1)
        rho = supell(X, Y, cx, cy, a * grow * wob, b * grow * wob)
        ceil = g.H + g.dome * np.clip(1 - rho ** 2, 0, 1)
        cav = np.minimum((1 - rho) * min(a, b), np.minimum(Z - g.zf, (ceil - Z) * 0.8))
        tun = [cav]
        for k, (pts, w, hs, zf) in enumerate(g.tunnels):
            tun.append(c.cave(pts, w, hs, zf, seed=k + 1))
        lint = []
        front_in = cy - b * 0.55            # the mouth cut reaches this far into the cavity
        for m in grotto_mouth_geom(g, var):
            S = X - m["x"]
            blob = blob2d(S, Z, m["a"], m["b"], m["tilt"], m["harm"], m["zc"]) + 0.9 * c.nm
            blob = np.minimum(np.minimum(blob, Z - g.zf), front_in - Y)
            tun.append(blob)
            lean = 0.36 * np.maximum(Z - m["z_eq"], 0) + 1.2 * c.noise(33, 9.0, 2) * np.clip((Z - m["z_eq"]) / 4, 0, 1)
            notch = np.minimum.reduce([S - m["s_lo"] + lean, m["s_hi"] - S + lean, Z - m["z_eq"], front_in - Y, g.H + 1 - Z])
            lint.append(np.minimum(notch, -blob))           # lid part: lintel = notch minus blob
        tun = np.maximum.reduce(tun)
        # stalactites / stalagmites / columns (solids added after carving)
        tites, mites = grotto_layout(g, var)
        add = np.full(X.shape, -1e3, np.float32)
        tite_reg = np.full(X.shape, -1e3, np.float32)
        nn = c.noise(31, 4.0)
        for (x, y, r, L) in tites:
            rr = np.hypot(X - x, Y - y)
            zt = g.H + g.dome * max(0.0, 1 - float(supell(x, y, cx, cy, a, b)) ** 2) - L
            R = 1.1 + (r - 1.1) * np.clip((Z - zt) / L, 0, 1) ** 0.8
            add = np.maximum(add, np.minimum(R * (1 + 0.12 * nn) - rr, Z - zt))
            tite_reg = np.maximum(tite_reg, np.minimum(r + 3 - rr, Z - zt + 2))
        for (x, y, r, hgt) in mites:
            rr = np.hypot(X - x, Y - y)
            R = 1.4 + (r - 1.4) * np.clip((g.zf + hgt - Z) / hgt, 0, 1) ** 0.8
            add = np.maximum(add, np.minimum(R * (1 + 0.12 * nn) - rr, g.zf + hgt - Z))
        for (x, y, r) in g.columns:
            rr = np.hypot(X - x, Y - y)
            R = r * (0.55 + 0.45 * np.clip(np.abs(Z - g.H) / (g.H - g.zf), 0, 1)) * (1 + 0.1 * nn)
            add = np.maximum(add, R - rr)
        tite_reg = np.minimum(tite_reg, (1 - rho) * min(a, b) - 1.0)      # never take any of the cave wall
        lid = np.maximum.reduce([Z - g.H] + lint + [tite_reg])
        return dict(outer=outer, tun=tun, seat=seat, add=add, lid=lid, cap=g.top)
    return fn


# ---------- registry ----------
MODULES = {
    "T1": Mod("T1", "T1 tunnel base", "base", base_T1, (-63, -49, -1), (64, 49, 62), 11,
              seat="L", pads=[("S",) + T1_PAD + ("recess",)],
              desc="Low base on the L footprint: ground tunnels to a domed chamber, chimney, side hide. Carries an S piece. Can also sit on an L pad."),
    "C1": Mod("C1", "C1 tunnel cap", "stack", cap_C1, (-34, -31, -1), (34, 31, 50), 23, seat="S",
              desc="S-footprint cap with a crawl-through tunnel, side window and spire."),
    "C2": Mod("C2", "C2 split-boulder cap", "stack", cap_C2, (-37, -31, -1), (37, 31, 42), 29, seat="S",
              desc="S-footprint split boulder: two humps with an open cleft walkway across the top and a diagonal crawl-through underneath. Mouths need supports."),
    "A1": Mod("A1", "A1 cave base", "base", base_A1, (-120, -66, -1), (120, 66, 66), 37,
              pads=[(n, cx, cy, A1_PZ, "recess") for n, cx, cy in A1_PADS], enforcers=a1_enforcers, h=0.4,
              desc="Long two-level base with 10 front cave homes (all floors at different heights) and a back home. Carries an L and an S piece. Mouths need supports."),
    "P1": Mod("P1", "P1 plains terraces", "base", plains_P1, (-96, -68, -1), (96, 68, 54), 41,
              pads=[("S", P1["pad"][1], P1["pad"][2], P1["levels"][2] - RECESS - 2.8, "recess")],
              desc="Three flat terraces (10/28/46 mm) with hides in the risers, ground tunnels and a chimney. Carries an S piece."),
    "P2": Mod("P2", "P2 terraced mesa", "stack", mesa_P2, (-62, -48, -1), (62, 48, 52), 43, seat="L",
              pads=[("S", -6.0, 10.0, 42.0, "recess")],
              desc="L-footprint stepped mesa: wide front ledge, second terrace with hides, carries an S piece."),
    "R1": Mod("R1", "R1 boulder pile", "base", boulders_R1, (-104, -70, -1), (104, 70, 54), 47, style="smooth",
              pads=[(R1_PAD[0], R1_PAD[1], R1_PAD[2], R1_PAD[3], "recess")],
              desc="Smooth rounded boulders, ground tunnels to a chamber, side hide. Carries an M piece."),
    "R2": Mod("R2", "R2 boulder cap", "stack", cap_R2, (-50, -37, -1), (50, 37, 50), 53, seat="M", style="smooth",
              desc="M-footprint cap of three smooth boulders with a crawl-through and a window."),
    "K1": Mod("K1", "K1 big grotto", "base", grotto_fn(K1), (-112, -76, -1), (112, 76, 72), 61, split=K1.H,
              pads=[(K1.lid_pad[0], K1.lid_pad[1], K1.lid_pad[2], K1.top, "flat")], h=0.4,
              desc="Big cave: wide mouth, stalactites, stalagmites and a column, three side tunnels. Walls + lid (the lid prints upside down, no supports). The lid top carries an L piece."),
    "K2": Mod("K2", "K2 small grotto", "stack", grotto_fn(K2), (-60, -46, -1), (60, 46, 54), 67, seat="L", split=K2.H,
              pads=[(K2.lid_pad[0], K2.lid_pad[1], K2.lid_pad[2], K2.top, "flat")],
              desc="L-footprint cave with stalactites and stalagmites, a mouth and a side tunnel. Walls + lid. The lid top carries an S piece."),
    **{f"F_{n}": Mod(f"F_{n}", f"Finish cap {n}", "finish", finish_fn(n),
                     (-(FP[n]["a"] * 1.12 + 3), -(FP[n]["b"] * 1.12 + 3), -1), (FP[n]["a"] * 1.12 + 3, FP[n]["b"] * 1.12 + 3, FINISH_H[n] + 8),
                     71 + i, seat=n,
                     desc=f"Low cap that closes an empty {n} pad. Built in the texture of the piece below it (ledge top for strata, dome for smooth)."
                          + (" Small front hide." if n != "S" else ""))
       for i, n in enumerate("SML")},
}


# ---------- drawn tunnels (the page's tunnel painter) ----------
# A drawn tunnel: {"w": width mm, "pts": [[x, y, floor z], ...] in the piece's own frame, "ends": [style, style]}.
# An end drawn outside the rock is an opening in its style; an end inside the rock is a dead end ("shaft" works
# anywhere: a vertical shaft from that end up through the top). Crossing another tunnel joins it.
END_STYLES = ("cave", "arch", "shaft")      # cave: A1 rounded mouth (supported); arch: plain arch; shaft: straight up
DRAWN_SEED = 500


def tunnel_hs(w):
    return 0.2 * w + 1.0


MAX_SLOPE = math.tan(math.radians(35))


def _rdp(P, eps):
    """Ramer-Douglas-Peucker on an (n,3) array; keeps the first and last points."""
    if len(P) < 3:
        return P
    a, b = P[0], P[-1]
    ab = b - a
    L = np.linalg.norm(ab)
    d = np.linalg.norm(np.cross(P - a, ab), axis=1) / L if L > 1e-9 else np.linalg.norm(P - a, axis=1)
    k = int(np.argmax(d))
    if d[k] <= eps:
        return np.array([a, b])
    return np.vstack([_rdp(P[:k + 1], eps)[:-1], _rdp(P[k:], eps)])


def grade_tunnel(pts):
    """Spread level changes so no part of a drawn floor climbs steeper than 35 degrees.

    Drawing at one level and carrying on at another leaves a near-vertical step where the strokes
    meet. The floor height is box-filtered along the path (horizontal distance), with a window just
    wide enough to bring the steepest drawn rise under 35 degrees, so the ramp starts before the
    step and finishes after it; x/y are unchanged and the two ends keep their drawn height.
    Paths that are already gentle come back untouched."""
    P = np.array(pts, float)
    dh = np.hypot(np.diff(P[:, 0]), np.diff(P[:, 1]))
    dz = np.abs(np.diff(P[:, 2]))
    if not len(dz) or np.all(dz <= MAX_SLOPE * dh + 0.05):
        return pts
    s = np.concatenate([[0.0], np.cumsum(np.maximum(dh, 1e-3))])   # a step in place gets 0.001 mm of run
    if s[-1] < 2.0:
        return pts
    n = int(math.ceil(s[-1])) + 1                                   # resample every ~1 mm of path
    ss = np.linspace(0, s[-1], n)
    X, Y, Z = (np.interp(ss, s, P[:, k]) for k in range(3))
    W = float(np.max(dz)) / (MAX_SLOPE * 0.9)                       # window for the steepest rise
    h = max(1, int(round(W / (ss[1] - ss[0]) / 2)))
    Zp = np.concatenate([np.full(h, Z[0]), Z, np.full(h, Z[-1])])
    c = np.concatenate([[0.0], np.cumsum(Zp)])
    Zs = (c[2 * h + 1:] - c[:-2 * h - 1]) / (2 * h + 1)
    Zs[0], Zs[-1] = Z[0], Z[-1]
    Q = _rdp(np.stack([X, Y, Zs], 1), 0.25)
    return [(round(float(x), 2), round(float(y), 2), round(float(z), 2)) for x, y, z in Q]


def clean_tunnels(mod, tunnels):
    """Validate and normalise drawn tunnels (limits, floor rule: 0 = open to the bed, else >= 1.5 mm)."""
    out = []
    for t in (tunnels or [])[:12]:
        w = min(32.0, max(12.0, float(t.get("w") or 20)))
        pts = []
        for q in (t.get("pts") or [])[:600]:
            x = min(max(float(q[0]), mod.lo[0] + 1), mod.hi[0] - 1)
            y = min(max(float(q[1]), mod.lo[1] + 1), mod.hi[1] - 1)
            z = float(q[2])
            z = 0.0 if z < 0.75 else min(max(z, 1.5), mod.hi[2] - 8)
            if pts and math.hypot(x - pts[-1][0], y - pts[-1][1]) < 0.5 and abs(z - pts[-1][2]) < 0.5:
                continue
            pts.append((round(x, 2), round(y, 2), round(z, 2)))
        if len(pts) < 2:
            continue
        pts = [(x, y, 0.0 if z < 0.75 else max(z, 1.5)) for x, y, z in grade_tunnel(pts)]
        ends = [e if e in END_STYLES else "cave" for e in (list(t.get("ends") or []) + ["cave", "cave"])[:2]]
        out.append(dict(w=w, pts=pts, ends=ends))
    return out


def classify_ends(mod, c, var, tunnels):
    """Mark each end open (drawn outside the rock) or closed, from the untextured outer surface."""
    if not tunnels:
        return tunnels
    P = np.array([t["pts"][e] for t in tunnels for e in (0, -1)], np.float32)
    zz = P[:, 2] + np.array([tunnel_hs(t["w"]) for t in tunnels for _ in (0, 1)], np.float32) * 0.5
    c.set(P[:, 0], P[:, 1], zz)
    o = mod.fn(c, var)["outer"]
    for i, t in enumerate(tunnels):
        t["open"] = [bool(o[2 * i] <= 0), bool(o[2 * i + 1] <= 0)]
    return tunnels


def _point_along(pts, L):
    acc = 0.0
    for a, b in zip(pts[:-1], pts[1:]):
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        if acc + d >= L and d > 0:
            f = (L - acc) / d
            return (a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]))
        acc += d
    return (pts[-1][0], pts[-1][1])


def drawn_tunnels(c, tunnels):
    X, Y, Z = c.X, c.Y, c.Z
    parts = []
    for i, t in enumerate(tunnels):
        w, pts = t["w"], t["pts"]
        hs = tunnel_hs(w)
        parts.append(ramp_tunnel(c, pts, w, hs))
        for e in (0, 1):
            st = t["ends"][e]
            P = pts[0] if e == 0 else pts[-1]
            if st == "shaft":
                r = w / 2 * 0.9 * (1 + 0.08 * c.nw)
                parts.append(np.minimum(r - np.hypot(X - P[0], Y - P[1]), Z - P[2]))
            elif st == "cave" and t.get("open", [True, True])[e]:
                Q = _point_along(pts if e == 0 else pts[::-1], 22.0)
                if math.hypot(Q[0] - P[0], Q[1] - P[1]) > 2:
                    parts.append(c.cave([(P[0], P[1]), Q], w, hs, P[2] if P[2] > 0 else None,
                                        seed=DRAWN_SEED + 2 * i + e))
    return np.maximum.reduce(parts)


def with_tunnels(mod, tunnels):
    """The module with drawn tunnels added to its tunnel field."""
    if not tunnels:
        return mod
    import dataclasses
    base = mod.fn

    def fn(c, var=0):
        r = dict(base(c, var))
        r["tun"] = np.maximum(r["tun"], drawn_tunnels(c, tunnels))
        return r
    return dataclasses.replace(mod, fn=fn)


def tunnel_warnings(mod, tunnels):
    """Plain-language warnings: a drawn tunnel near a peg socket, into a pad floor, out of the seat, or steep."""
    out = []
    socks = []
    for fp, cx, cy, z, kind in mod.pads:
        for sx, sy in FP[fp]["sockets"]:
            socks.append((cx + sx, cy + sy, z - SOCK_DEPTH, z, f"{fp} pad peg socket"))
    if mod.seat:
        for sx, sy in FP[mod.seat]["sockets"]:
            socks.append((sx, sy, 0.0, SOCK_DEPTH, "bottom peg socket"))
    for i, t in enumerate(tunnels):
        w, pts, n = t["w"], t["pts"], i + 1
        top_extra = tunnel_hs(w) + w / 2 * 1.15
        S = []
        for a, b in zip(pts[:-1], pts[1:]):
            L = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1])))
            for k in range(L + 1):
                f = k / L
                S.append((a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]), a[2] + f * (b[2] - a[2])))
            run = math.hypot(b[0] - a[0], b[1] - a[1])
            if run > 0 and abs(b[2] - a[2]) / run > math.tan(math.radians(40)):
                out.append(f"tunnel {n}: a section climbs steeper than 40 degrees")
        S = np.array(S)
        hit = set()
        for sx, sy, z0, z1, what in socks:
            d = np.hypot(S[:, 0] - sx, S[:, 1] - sy)
            near = (d < w / 2 + SOCK_D / 2 + 1.5) & (S[:, 2] < z1 + 1.5) & (S[:, 2] + top_extra > z0 - 1.5)
            if near.any() and what not in hit:
                hit.add(what)
                out.append(f"tunnel {n} runs into a {what} (at {sx:.0f}, {sy:.0f})")
        for fp, cx, cy, z, kind in mod.pads:
            inpad = fp_sdf(fp, S[:, 0], S[:, 1], cx, cy) > -w / 2
            if (inpad & (S[:, 2] + top_extra > z - 2.0)).any():
                out.append(f"tunnel {n} breaks into the {fp} pad floor")
            for e in (0, 1):
                P = pts[0] if e == 0 else pts[-1]
                if t["ends"][e] == "shaft" and fp_sdf(fp, np.array([P[0]]), np.array([P[1]]), cx, cy)[0] > -w / 2:
                    out.append(f"tunnel {n}: the shaft comes up inside the {fp} pad (the piece on it would cover it)")
        if mod.seat and (S[:, 2] < 0.75).any():
            out.append(f"tunnel {n} runs at floor level under a stacked piece: it opens through the bottom")
    return list(dict.fromkeys(out))


# ---------- build ----------
def _grid_axes(lo, hi, h):
    return [np.arange(l, u + h, h, dtype=np.float32) for l, u in zip(lo, hi)]


def probe_faces(mod, c, var):
    """Find where each cave() tunnel leaves the piece: march along its end
    segment at mouth height from the end point inward until the (untextured)
    outer surface is reached. An end point already inside the piece is not a
    mouth (it ends in a chamber)."""
    c.set(*[np.full((2, 2, 2), v, np.float32) for v in mod.lo])
    mod.fn(c, var)
    faces = {}
    for seed, (pts, w, hs, zf) in list(c.caves.items()):
        for e in (0, 1):
            p0, p1 = (pts[0], pts[1]) if e == 0 else (pts[-1], pts[-2])
            L = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            T = np.arange(0, L, 0.5, dtype=np.float32)
            x = p0[0] + (p1[0] - p0[0]) / L * T
            y = p0[1] + (p1[1] - p0[1]) / L * T
            z = np.full(T.shape, (0.0 if zf is None else zf) + hs + w * 0.3, np.float32)
            c.set(x, y, z)
            o = mod.fn(c, var)["outer"]
            if o[0] > 0 or not (o > 0).any():
                continue
            faces.setdefault(seed, []).append((e, float(T[int(np.argmax(o > 0))])))
    c.faces = faces


def _eval_chunk(mod, c, var, style, X, Y, Z):
    """SDF (and lid field) of one slab of grid points."""
    c.set(X, Y, Z)
    r = mod.fn(c, var)
    outer, tun = r["outer"], r["tun"]
    to, ti, fine = texture(c, style, (r["lid"] > 0) if r.get("lid") is not None else None)
    if r.get("tex_w") is not None:
        w = r["tex_w"]
        to = w * to + (1 - w) * fine
    if r.get("cap") is not None:    # lid top prints on the bed: no texture dents in its first 2.5 mm
        to = to * np.clip((r["cap"] - Z) / 2.5, 0, 1)
    if r.get("seat") is None:      # texture fades out in the first 1.2 mm: clean first layers, no specks
        solid_o = outer + to * np.clip(Z / 1.2, 0, 1)
    else:
        fp, w = r["seat"]
        solid_o = np.minimum(fp, outer + w * (to - 1.0))
    sdf = smin(solid_o, -(tun + ti), 1.5)
    if r.get("add") is not None:
        sdf = np.maximum(sdf, np.minimum(r["add"], solid_o))
    if r.get("cap") is not None:
        sdf = np.minimum(sdf, r["cap"] - Z)
    sdf = np.minimum(sdf, Z)
    return sdf, r.get("lid")


def _grid_worker(args):
    """Worker process: evaluate some slabs straight into the shared grid(s)."""
    from multiprocessing import shared_memory
    mod_id, h, var, style, faces, shape, gname, lname, starts, step, tunnels = args
    mod = with_tunnels(MODULES[mod_id], tunnels)
    xs, ys, zs = _grid_axes(mod.lo, mod.hi, h)
    c = Ctx(mod.seed + 1000 * var, mod.lo, mod.hi, var, style)
    c.faces = faces
    gs = shared_memory.SharedMemory(name=gname)
    g = np.ndarray(shape, np.float64, buffer=gs.buf)
    ls = shared_memory.SharedMemory(name=lname) if lname else None
    lidg = np.ndarray(shape, np.float32, buffer=ls.buf) if ls else None
    try:
        for i0 in starts:
            X, Y, Z = np.meshgrid(xs[i0:i0 + step], ys, zs, indexing="ij")
            sdf, lid = _eval_chunk(mod, c, var, style, X, Y, Z)
            g[i0:i0 + step] = sdf
            if lidg is not None:
                lidg[i0:i0 + step] = lid
    finally:
        del g, lidg
        gs.close()
        if ls:
            ls.close()
    return len(starts)


def grid_workers():
    """Worker processes for the grid: CRAB_WORKERS, else every core up to 8."""
    return max(1, int(os.environ.get("CRAB_WORKERS", min(8, os.cpu_count() or 1))))


def eval_grid(mod, h, var=0, style=None, tunnels=None):
    """Evaluate the module SDF slab by slab along x, the slabs spread over
    grid_workers() processes (spawned, so it is safe on macOS and Linux and
    gives the same numbers as one process). Returns the SDF grid (float64)
    and, for split modules, the lid-region grid."""
    style = style or mod.style
    xs, ys, zs = _grid_axes(mod.lo, mod.hi, h)
    c = Ctx(mod.seed + 1000 * var, mod.lo, mod.hi, var, style)      # var 0 = the tested design
    tunnels = classify_ends(mod, c, var, tunnels) if tunnels else None
    base_id = mod.id
    mod = with_tunnels(mod, tunnels)
    probe_faces(mod, c, var)
    shape = (len(xs), len(ys), len(zs))
    step = max(8, int(4e6 / (len(ys) * len(zs))))
    starts = list(range(0, len(xs), step))
    nw = min(grid_workers(), len(starts))
    if nw <= 1 or base_id not in MODULES:
        g = np.empty(shape, np.float64)
        lidg = np.empty(shape, np.float32) if mod.split is not None else None
        for i0 in starts:
            X, Y, Z = np.meshgrid(xs[i0:i0 + step], ys, zs, indexing="ij")
            sdf, lid = _eval_chunk(mod, c, var, style, X, Y, Z)
            g[i0:i0 + step] = sdf
            if lidg is not None:
                lidg[i0:i0 + step] = lid
    else:
        import multiprocessing as mp
        from multiprocessing import shared_memory
        gs = shared_memory.SharedMemory(create=True, size=int(np.prod(shape)) * 8)
        ls = shared_memory.SharedMemory(create=True, size=int(np.prod(shape)) * 4) if mod.split is not None else None
        try:
            jobs = [(mod.id, h, var, style, c.faces, shape, gs.name, ls.name if ls else None, starts[k::nw], step,
                     tunnels) for k in range(nw)]
            with mp.get_context("spawn").Pool(nw) as pool:
                pool.map(_grid_worker, jobs)
            g = np.ndarray(shape, np.float64, buffer=gs.buf).copy()
            lidg = np.ndarray(shape, np.float32, buffer=ls.buf).copy() if ls else None
        finally:
            gs.close(); gs.unlink()
            if ls:
                ls.close(); ls.unlink()
    eval_grid.enforcers = c.mouth_enforcers()
    return g, lidg


def _level_set(g, lo, h):
    sol = g > 0
    holes = binary_fill_holes(sol) & ~sol          # sealed bubbles inside the solid: fill them
    if holes.any():
        g = g.copy(); g[holes] = 0.05
    del sol, holes
    nx, ny, nz = g.shape
    x0, y0, z0 = lo
    inv = 1.0 / h
    hi = [lo[i] + (g.shape[i] - 1) * h for i in range(3)]

    def f(x, y, z):
        fx, fy, fz = (x - x0) * inv, (y - y0) * inv, (z - z0) * inv
        i, j, k = int(fx), int(fy), int(fz)
        if i < 0 or j < 0 or k < 0 or i >= nx - 1 or j >= ny - 1 or k >= nz - 1:
            return -1.0
        a, b, cc = fx - i, fy - j, fz - k
        c00 = g[i, j, k] * (1 - a) + g[i + 1, j, k] * a
        c10 = g[i, j + 1, k] * (1 - a) + g[i + 1, j + 1, k] * a
        c01 = g[i, j, k + 1] * (1 - a) + g[i + 1, j, k + 1] * a
        c11 = g[i, j + 1, k + 1] * (1 - a) + g[i + 1, j + 1, k + 1] * a
        return (c00 * (1 - b) + c10 * b) * (1 - cc) + (c01 * (1 - b) + c11 * b) * cc

    if hasattr(mf.Manifold, "level_set_grid"):       # browser build: the sampling runs in JavaScript, not through Python
        m = mf.Manifold.level_set_grid(g, lo, h, h * 1.25)
    else:
        m = mf.Manifold.level_set(f, [*lo, *hi], h * 1.25)
    m = m ^ mf.Manifold.cube([600, 600, 600]).translate([-300, -300, 0])
    return sorted(m.decompose(), key=lambda p: -p.volume())[0]


def _cyl(d=SOCK_D, depth=SOCK_DEPTH):
    return mf.Manifold.cylinder(depth + 0.01, d / 2, d / 2, 64)


def socket_down(m, x, y, z):
    """Socket drilled down from a face at height z (chamfered entry)."""
    m = m - _cyl().translate([x, y, z - SOCK_DEPTH])
    return m - mf.Manifold.cylinder(0.6, SOCK_D / 2, SOCK_D / 2 + 0.6, 64).translate([x, y, z - 0.6])


def socket_up(m, x, y, z):
    """Socket drilled up from a bottom face at height z."""
    return m - _cyl().translate([x, y, z - 0.01])


def rim_sockets(g, lidg, mod, h, n=2):
    """Pick n rim-socket spots on the walls/lid seam: the points deepest
    inside the seam ring (solid SOCK_DEPTH+1.5 above and below), far apart."""
    H = mod.split
    xs, ys, zs = _grid_axes(mod.lo, mod.hi, h)
    solid = np.ones(g.shape[:2], bool)
    for k, z in enumerate(zs):
        if H - SOCK_DEPTH - 1.5 <= z <= H + SOCK_DEPTH + 1.5:
            sl = g[:, :, k] > 0
            if z < H:
                sl &= lidg[:, :, k] <= (z - H) + 0.01      # walls part only, not lintel/stalactite
            solid &= sl
    d = distance_transform_edt(solid) * h
    pts = []
    X2, Y2 = np.meshgrid(xs, ys, indexing="ij")
    for _ in range(n):
        dd = d
        if pts:
            far = np.min([np.hypot(X2 - px, Y2 - py) for px, py, _ in pts], axis=0)
            dd = np.where(far > 0.45 * (mod.hi[0] - mod.lo[0]), d, 0)
        i, j = np.unravel_index(np.argmax(dd), dd.shape)
        pts.append((float(xs[i]), float(ys[j]), float(dd[i, j])))
    return pts


def build(mod, h=None, var=0, style=None, log=print, tunnels=None):
    """Returns dict(parts={name: (manifold_world, print_transform 4x4)}, meta). tunnels: drawn tunnels (page)."""
    h = h or mod.h
    t0 = time.time()
    tunnels = clean_tunnels(mod, tunnels)
    g, lidg = eval_grid(mod, h, var, style, tunnels)
    log(f"  {mod.id}: grid {g.shape} in {time.time() - t0:.1f}s")
    meta = dict(id=mod.id, name=mod.name, kind=mod.kind, seat=mod.seat, style=style or mod.style, var=var,
                version=VERSION, h=h, pads=[list(p) for p in mod.pads], desc=mod.desc)
    if tunnels:
        meta["tunnels"] = [dict(w=t["w"], pts=[list(q) for q in t["pts"]], ends=t["ends"], open=t.get("open"))
                           for t in tunnels]
        meta["tunnel_warnings"] = tunnel_warnings(mod, tunnels)
    enf = [dict(poly=[(x0, y0), (x1, y0), (x1, y1), (x0, y1)], z0=z0, z1=z1)
           for x0, x1, y0, y1, z0, z1 in (mod.enforcers(var) if mod.enforcers else [])]
    meta["enforcers"] = [dict(poly=[[round(float(x), 2), round(float(y), 2)] for x, y in e["poly"]],
                              z0=round(float(e["z0"]), 2), z1=round(float(e["z1"]), 2)) for e in enf + eval_grid.enforcers]
    parts = {}
    t0 = time.time()
    if mod.split is None:
        parts["main"] = _level_set(g, mod.lo, h)
    else:
        H = mod.split
        rims = rim_sockets(g, lidg, mod, h)
        meta["rim_sockets"] = [[round(x, 1), round(y, 1), round(d, 1)] for x, y, d in rims]
        gw = np.minimum(g, -lidg)
        gl = np.minimum(g, lidg - LID_GAP)
        del g
        mw = _level_set(gw, mod.lo, h)
        del gw
        ml = _level_set(gl, mod.lo, h)
        del gl
        for x, y, _ in rims:
            mw = socket_down(mw, x, y, H)
            ml = socket_up(ml, x, y, H + LID_GAP)
        parts["walls"], parts["lid"] = mw, ml
    log(f"  level_set {sum(p.num_tri() for p in parts.values())} tris in {time.time() - t0:.1f}s")
    key = "lid" if mod.split is not None else "main"
    m = parts[key]
    for (n, cx, cy, zp, kind) in mod.pads:
        if kind == "recess":
            m = m - mf.Manifold.extrude(fp_cross(n, cx, cy, CLEAR), 100).translate([0, 0, zp])
        for sx, sy in FP[n]["sockets"]:
            m = socket_down(m, cx + sx, cy + sy, zp)
    parts[key] = m
    if mod.seat:
        key = "walls" if mod.split is not None else "main"
        for sx, sy in FP[mod.seat]["sockets"]:
            parts[key] = socket_up(parts[key], sx, sy, 0.0)
    out = {}
    for k, m in parts.items():
        m = sorted(m.simplify(SIMPLIFY).decompose(), key=lambda p: -p.volume())[0]   # main body only: drops specks
        bb = m.bounding_box()
        if k == "lid":   # print upside down: rotate 180 deg about X (a rotation, det +1)
            T = np.array([[1, 0, 0, 0], [0, -1, 0, 0], [0, 0, -1, bb[5]], [0, 0, 0, 1]], float)
        else:
            T = np.eye(4)
        out[k] = (m, T)
        meta.setdefault("parts", {})[k] = dict(volume_cm3=round(m.volume() / 1000, 1), genus=int(m.genus()),
                                               bbox=[round(v, 1) for v in bb])
    return dict(parts=out, meta=meta)


def to_trimesh(m, T=None):
    mg = m.to_mesh()
    t = trimesh.Trimesh(np.asarray(mg.vert_properties)[:, :3], np.asarray(mg.tri_verts), process=True)
    if T is not None:
        t.apply_transform(T)
    return t


def enforcer_mesh(enf, T):
    if not enf:
        return None
    m = mf.Manifold()
    for e in enf:
        poly = [tuple(map(float, q)) for q in e["poly"]]
        if sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1])) < 0:
            poly = poly[::-1]            # clockwise outlines fill to nothing in manifold3d
        m += mf.Manifold.extrude(mf.CrossSection([poly]), e["z1"] - e["z0"]).translate([0, 0, e["z0"]])
    return to_trimesh(m, T)


def export(mod, outdir, h=None, var=0, style=None, log=print, tag="", tunnels=None):
    """Write print-oriented STLs (+ enforcer STLs) and a meta JSON. Returns meta."""
    os.makedirs(outdir, exist_ok=True)
    r = build(mod, h, var, style, log, tunnels=tunnels)
    meta = r["meta"]
    base = f"{mod.id}{tag}"
    files = {}
    for k, (m, T) in r["parts"].items():
        fn = f"{base}.stl" if k == "main" else f"{base} {k}.stl"
        to_trimesh(m, T).export(os.path.join(outdir, fn))
        files[k] = dict(stl=fn, T=T.tolist())
        if k in ("main", "walls"):
            e = enforcer_mesh(meta.get("enforcers"), T)
            if e is not None:
                efn = f"{base} enforcer.stl"
                e.export(os.path.join(outdir, efn))
                files[k]["enforcer"] = efn
    meta["files"] = files
    with open(os.path.join(outdir, f"{base}.json"), "w") as f:
        json.dump(meta, f, indent=1)
    return meta


if __name__ == "__main__":
    a = sys.argv[1:]
    out = a.pop(0)
    opt = lambda k, d=None, t=str: t(a[a.index(k) + 1]) if k in a else d
    h = opt("--h", None, float)
    var = opt("--seed", 0, int)
    style = opt("--style")
    ids = [x for x in a if x in MODULES] or list(MODULES)
    for i in ids:
        t0 = time.time()
        meta = export(MODULES[i], out, h, var, style, tag=opt("--tag", ""))
        print(i, json.dumps(meta["parts"]), meta.get("rim_sockets", ""), f"{time.time() - t0:.0f}s", flush=True)
