"""The verifier must pass the generator's own pieces and fail every way of breaking the interface."""
import numpy as np, trimesh, manifold3d as mf
import pytest
from crabville import verify
import crabrock as cr


def _bool(mesh, op, other):
    a = verify._manifold(mesh)
    r = a + other if op == "+" else a - other
    mg = r.to_mesh()
    return trimesh.Trimesh(np.asarray(mg.vert_properties)[:, :3], np.asarray(mg.tri_verts), process=True)


def check(mesh, info):
    return verify.verify_piece({"main": mesh}, dict(seat=info.seat, pads=info.pads), bed=(250, 210))


def titles(rep, level="fail"):
    return [c["title"] for c in rep["checks"] if c["level"] == level]


def test_pristine_piece_passes(c1):
    m, info = c1
    rep = check(m, info)
    assert rep["level"] == "pass" and rep["stackable"], titles(rep)


def test_blocked_socket_fails(c1):
    m, info = c1
    sx, sy = cr.FP["S"]["sockets"][0]
    rep = check(_bool(m, "+", mf.Manifold.cylinder(6, 4.4, 4.4, 32).translate([sx, sy, 0.5])), info)
    assert not rep["stackable"] and any("socket 1" in t for t in titles(rep))


def test_wide_plug_fails(c1):
    m, info = c1
    rep = check(_bool(m, "+", mf.Manifold.cube([30, 10, 3]).translate([20, 20, 0])), info)
    assert not rep["stackable"] and any("wider than the footprint" in t for t in titles(rep))


def test_bored_out_bottom_fails(c1):
    m, info = c1
    rep = check(_bool(m, "-", mf.Manifold.cylinder(20, 14, 14, 48).translate([0, 0, -1])), info)
    assert not rep["stackable"]


def test_lifted_fails(c1):
    m, info = c1
    a = m.copy(); a.apply_translation([0, 0, 2])
    assert any("z = 0" in t for t in titles(check(a, info)))


def test_wrong_units_fails(c1):
    m, info = c1
    a = m.copy(); a.apply_scale(1 / 25.4)
    assert any("units" in t for t in titles(check(a, info)))


def test_holes_fail(c1):
    m, info = c1
    b = m.copy(); b.update_faces(np.arange(len(b.faces)) % 200 != 0)
    assert "Not a closed solid" in titles(check(b, info))


def test_inside_out_fails(c1):
    m, info = c1
    a = m.copy(); a.invert()
    assert "Inside-out mesh" in titles(check(a, info))


def test_too_big_for_bed_fails(c1):
    m, info = c1
    rep = verify.verify_piece({"main": m}, dict(seat=info.seat, pads=info.pads), bed=(60, 60))
    assert "Too big for the print bed" in titles(rep)
