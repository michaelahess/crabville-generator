"""Interface kit: STL files to model your own pieces against.

    python -m crabville.kit OUTDIR

For each footprint size (S, M, L):
  seat_<n>.stl          the bottom of a stacking piece: the footprint outline, 3 mm tall, with the two pin sockets.
                        Put it at z = 0 under your design (union it in CAD) and keep the first 3 mm inside the outline.
  pad_cutter_<n>.stl    the recess of a pad plus its pin sockets, standing at z = 0. Move it to the pad height inside
                        your piece and SUBTRACT it (the recess is open upward, the sockets go 8 mm down).
Each piece must then be positioned so the footprint is centred on the origin (seat) and the bottom is at z = 0.
"""
import os, sys
import numpy as np
import trimesh
import manifold3d as mf
from . import __version__  # noqa: F401  (puts crabville/gen on sys.path)
import crabrock as cr


def _tri(m):
    mg = m.to_mesh()
    return trimesh.Trimesh(np.asarray(mg.vert_properties)[:, :3], np.asarray(mg.tri_verts), process=True)


def build(out):
    os.makedirs(out, exist_ok=True)
    for n in "SML":
        seat = mf.Manifold.extrude(cr.fp_cross(n), cr.RECESS)
        for sx, sy in cr.FP[n]["sockets"]:
            seat = cr.socket_up(seat, sx, sy, 0.0)
        _tri(seat).export(os.path.join(out, f"seat_{n}.stl"))
        cut = mf.Manifold.extrude(cr.fp_cross(n, grow=cr.CLEAR), 60).translate([0, 0, 0])
        for sx, sy in cr.FP[n]["sockets"]:
            cut += mf.Manifold.cylinder(cr.SOCK_DEPTH + 0.01, cr.SOCK_D / 2, cr.SOCK_D / 2, 64).translate([sx, sy, -cr.SOCK_DEPTH])
        _tri(cut).export(os.path.join(out, f"pad_cutter_{n}.stl"))
    return sorted(os.listdir(out))


if __name__ == "__main__":
    print("\n".join(build(sys.argv[1] if len(sys.argv) > 1 else "crabville-kit")))
