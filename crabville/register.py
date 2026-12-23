"""Put an imported mesh back into a piece's own frame.

A slicer moves objects (centres them on the bed, drops them to z = 0, turns them), so a model that comes back from
PrusaSlicer is rarely where it started. Two ways to find the right frame:

  align_to_reference(mesh, reference)   the piece it came from is known (an export made by this app, or a piece in the
                                        library): rigid ICP against it, robust to added or removed geometry (tunnels cut,
                                        bumps added) because only the best-matching 80 % of points steer it.
  auto_seat(mesh, seat)                 nothing to compare with: line the bottom 3 mm up with the S/M/L footprint (the
                                        slice of the mesh at z = 1 against the footprint outline, over x, y and turn).

Both return (4x4 matrix, info). The caller applies the matrix and then runs verify.verify_piece, which is the real judge.
"""
import numpy as np
import trimesh
import manifold3d as mf
from scipy.spatial import cKDTree
from scipy.optimize import minimize
import crabrock as cr


def _rigid(R, t):
    M = np.eye(4)
    M[:3, :3] = R
    M[:3, 3] = t
    return M


def _rotz(deg):
    a = np.radians(deg)
    return np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])


def _apply(M, P):
    return P @ M[:3, :3].T + M[:3, 3]


def sample(mesh, n=60000, seed=1):
    """n points on the surface and the face normal at each."""
    pts, fi = trimesh.sample.sample_surface(mesh, n, seed=np.random.default_rng(seed))
    return np.asarray(pts, float), np.asarray(mesh.face_normals[fi], float)


def _rodrigues(w):
    th = np.linalg.norm(w)
    if th < 1e-12:
        return np.eye(3)
    k = w / th
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(th) * K + (1 - np.cos(th)) * K @ K


def icp(src, dst_tree, dst_pts, dst_nrm, init, iters=40, trim=0.8):
    """Point-to-plane ICP (converges in a handful of steps where point-to-point crawls). Only the best-matching
    `trim` share of points steers it, so added or removed geometry does not drag the fit."""
    M = init.copy()
    for _ in range(iters):
        p = _apply(M, src)
        d, idx = dst_tree.query(p)
        k = d <= np.quantile(d, trim)
        P, Q, N = p[k], dst_pts[idx[k]], dst_nrm[idx[k]]
        A = np.hstack([np.cross(P, N), N])
        b = -np.einsum("ij,ij->i", P - Q, N)
        x, *_ = np.linalg.lstsq(A, b, rcond=None)
        dM = _rigid(_rodrigues(x[:3]), x[3:])
        M = dM @ M
        if np.linalg.norm(x[3:]) < 1e-5 and np.linalg.norm(x[:3]) < 1e-7:
            break
    d, _ = dst_tree.query(_apply(M, src))
    return M, float(np.median(d)), float(np.quantile(d, 0.9))


def align_to_reference(mesh, reference, n=40000):
    """Rigid transform taking `mesh` onto `reference` (both Trimesh, millimetres). Returns (M, info)."""
    src, _ = sample(mesh, n)
    dst, nrm = sample(reference, n * 2, seed=2)
    tree = cKDTree(dst)
    coarse = src[::4]                     # a quarter of the points find the right pose; all of them polish it
    c_src, c_dst = (mesh.bounds.sum(0) / 2), (reference.bounds.sum(0) / 2)
    flip = np.diag([1.0, -1.0, -1.0])
    best = None
    for fl in (np.eye(3), flip):
        for deg in (0, 90, 180, 270):
            R = _rotz(deg) @ fl
            init = _rigid(R, c_dst - R @ c_src)
            M, med, p90 = icp(coarse, tree, dst, nrm, init, iters=40, trim=0.6)
            if best is None or med < best[1]:
                best = (M, med, p90)
    M, med, p90 = icp(src, tree, dst, nrm, best[0], iters=40, trim=0.7)
    # slicers move things by whole numbers of millimetres more often than by 0.003: snap a near-identity result
    if np.linalg.norm(M[:3, 3]) < 0.02 and np.allclose(M[:3, :3], np.eye(3), atol=2e-5):
        M = np.eye(4)
    turn = float(np.degrees(np.arctan2(M[1, 0], M[0, 0])))
    flipped = bool(M[2, 2] < 0)
    return M, dict(median=round(med, 4), p90=round(p90, 3), move=[round(float(v), 2) for v in M[:3, 3]],
                   turn_deg=round(turn, 2), flipped=flipped, ok=med < 0.4)       # two random samples are ~0.2 mm apart even when the surfaces coincide


def _section(mesh, z):
    from .verify import _manifold
    return _manifold(mesh).slice(z)


def auto_seat(mesh, seat):
    """Move/turn `mesh` so its bottom plug matches the seat footprint. z: lowest point to 0. Returns (M, info)."""
    z0 = float(mesh.bounds[0][2])
    mesh = mesh.copy()
    mesh.apply_translation([0, 0, -z0])
    cs = _section(mesh, 1.0)
    if cs.is_empty():
        return None, dict(ok=False, why="nothing to line up at 1 mm height")
    fp = mf.CrossSection([np.asarray(cr.fp_outline(seat, n=180)).tolist()])
    fp_area = fp.area()
    def centre(c):
        b = c.bounds()
        return np.array([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2])

    c_fp = centre(fp)

    def cost(p):
        dx, dy, ang = p
        moved = cs.rotate(ang).translate([dx, dy])
        return -(moved ^ fp).area() / (min(moved.area(), fp_area) + 1e-9)

    best = None
    for a0 in (0, 90, 180, 270):
        d0 = c_fp - centre(cs.rotate(a0))
        simplex = np.array([[*d0, a0], [*(d0 + [3, 0]), a0], [*(d0 + [0, 3]), a0], [*d0, a0 + 4]])
        r = minimize(cost, simplex[0], method="Nelder-Mead",
                     options=dict(xatol=0.02, fatol=1e-5, maxiter=300, initial_simplex=simplex))
        if best is None or r.fun < best.fun:
            best = r
    dx, dy, ang = best.x
    T1 = np.eye(4)
    T1[2, 3] = -z0
    R = np.eye(4)
    R[:3, :3] = _rotz(ang)
    T2 = np.eye(4)
    T2[:2, 3] = [dx, dy]
    M = T2 @ R @ T1                     # drop to z = 0, turn about the origin, then shift: the order the section was moved in
    overlap = -best.fun
    return M, dict(ok=bool(overlap > 0.9), overlap=round(float(overlap), 3),
                   move=[round(float(dx), 2), round(float(dy), 2), round(float(-z0), 2)], turn_deg=round(float(ang % 360), 1))
