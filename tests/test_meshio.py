import io, numpy as np, trimesh
from crabville import meshio


def _box(x=0):
    m = trimesh.creation.box([20, 10, 5]); m.apply_translation([x, 0, 2.5]); return m


def test_3mf_roundtrip_keeps_names_and_geometry(tmp_path):
    p = tmp_path / "a.3mf"
    meshio.write_3mf(str(p), [dict(name="one [cv:abcdef12:main]", mesh=_box()), dict(name="two", mesh=_box(40))])
    objs = meshio.load(str(p), "a.3mf")
    assert [o["name"] for o in objs] == ["one [cv:abcdef12:main]", "two"]
    assert abs(objs[0]["mesh"].volume - 1000) < 1e-3 and objs[0]["mesh"].is_watertight


def test_stl_loads_and_merges_vertices(tmp_path):
    p = tmp_path / "b.stl"; _box().export(str(p))
    o = meshio.load(str(p), "b.stl")[0]["mesh"]
    assert o.is_watertight and len(o.vertices) == 8


def test_3mf_units_and_transform(tmp_path):
    import zipfile
    mdl = ('<?xml version="1.0"?><model unit="centimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
           '<object id="1" type="model"><mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/><vertex x="0" y="0" z="1"/></vertices>'
           '<triangles><triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="1" v3="3"/><triangle v1="1" v2="2" v3="3"/><triangle v1="0" v2="3" v3="2"/></triangles></mesh></object></resources>'
           '<build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 5 0 0"/></build></model>')
    p = tmp_path / "c.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("3D/3dmodel.model", mdl)
    m = meshio.load(str(p), "c.3mf")[0]["mesh"]
    assert np.allclose(m.bounds, [[50, 0, 0], [60, 10, 10]])     # cm -> mm, then moved 5 (cm) in x


def test_rejects_other_files(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        meshio.load(b"x", "a.obj")
