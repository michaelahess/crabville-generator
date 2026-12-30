"""Stand-in for the `manifold3d` Python package, for the browser build (Pyodide).

The real package is a native extension that has no WebAssembly build for Pyodide. The manifold geometry kernel itself
does (the `manifold-3d` npm package), so this module offers the small part of the Python API that Crabville uses and
forwards every call to that WASM build through `js.manifold` (set up by web/js/worker.js).

Only what the app calls is here. Anything else raises AttributeError, so a missing method is loud, not silent.
"""
import numpy as np
import js
from pyodide.ffi import to_js, create_proxy

_JS_OBJ = js.Object.fromEntries


def _arr(v):
    return to_js(v, dict_converter=_JS_OBJ)


class Error:
    NoError = "NoError"


class JoinType:
    Square = "Square"
    Round = "Round"
    Miter = "Miter"
    Bevel = "Bevel"


class Mesh:
    """Plain holder of numpy arrays, like manifold3d.Mesh: vert_properties (N, numProp) float32, tri_verts (M, 3) uint32."""

    def __init__(self, vert_properties=None, tri_verts=None, **_):
        self.vert_properties = vert_properties
        self.tri_verts = tri_verts


def _from_typed(a, dtype):
    return np.frombuffer(a.to_py(), dtype=dtype) if hasattr(a, "to_py") else np.asarray(a, dtype)


class _Wrapped:
    def __init__(self, o):
        self._o = o

    def __del__(self):
        o, self._o = getattr(self, "_o", None), None
        if o is not None:
            try:
                o.delete()
            except Exception:
                pass


class CrossSection(_Wrapped):
    def __init__(self, polygons=None, _o=None):
        if _o is None:
            _o = js.manifold.CrossSection.new(_arr([[[float(x), float(y)] for x, y in p] for p in polygons]))
        super().__init__(_o)

    @staticmethod
    def square(size, center=False):
        return CrossSection(_o=js.manifold.CrossSection.square(_arr([float(size[0]), float(size[1])]), bool(center)))

    @staticmethod
    def circle(radius, circular_segments=0):
        return CrossSection(_o=js.manifold.CrossSection.circle(float(radius), int(circular_segments) or 0))

    def offset(self, delta, join_type="Round", miter_limit=2.0, circular_segments=0):
        return CrossSection(_o=self._o.offset(float(delta), join_type, float(miter_limit), int(circular_segments) or 0))

    def translate(self, v):
        return CrossSection(_o=self._o.translate(_arr([float(v[0]), float(v[1])])))

    def rotate(self, degrees):
        return CrossSection(_o=self._o.rotate(float(degrees)))

    def area(self):
        return float(self._o.area())

    def is_empty(self):
        return bool(self._o.isEmpty())

    def bounds(self):
        r = self._o.bounds()
        return (float(r.min[0]), float(r.min[1]), float(r.max[0]), float(r.max[1]))

    def __sub__(self, o):
        return CrossSection(_o=self._o.subtract(o._o))

    def __add__(self, o):
        return CrossSection(_o=self._o.add(o._o))

    def __xor__(self, o):          # manifold3d: a ^ b is the intersection
        return CrossSection(_o=self._o.intersect(o._o))


class Manifold(_Wrapped):
    """_o None = the empty manifold (a + empty is a)."""

    def __init__(self, mesh=None, _o=None):
        if mesh is not None:
            vp = np.ascontiguousarray(mesh.vert_properties, np.float32)
            tv = np.ascontiguousarray(mesh.tri_verts, np.uint32)
            jm = js.manifold.Mesh.new(_arr({"numProp": int(vp.shape[1]) if vp.ndim == 2 else 3,
                                            "vertProperties": to_js(vp.ravel()), "triVerts": to_js(tv.ravel())}))
            _o = js.manifold.Manifold.new(jm)
        super().__init__(_o)

    # ----- constructors -----
    @staticmethod
    def cube(size, center=False):
        return Manifold(_o=js.manifold.Manifold.cube(_arr([float(s) for s in size]), bool(center)))

    @staticmethod
    def cylinder(height, radius_low, radius_high=-1.0, circular_segments=0, center=False):
        rh = float(radius_low) if radius_high is None or radius_high < 0 else float(radius_high)
        return Manifold(_o=js.manifold.Manifold.cylinder(float(height), float(radius_low), rh, int(circular_segments) or 0, bool(center)))

    @staticmethod
    def extrude(cross_section, height, n_divisions=0, twist_degrees=0.0, scale_top=(1.0, 1.0)):
        return Manifold(_o=js.manifold.Manifold.extrude(cross_section._o, float(height), int(n_divisions), float(twist_degrees)))

    @staticmethod
    def level_set(f, bounds, edge_length, level=0.0):
        """Slow path: f(x, y, z) is a Python function called for every sample. crabrock uses level_set_grid instead."""
        proxy = create_proxy(lambda p: float(f(p[0], p[1], p[2])))
        try:
            b = _arr({"min": [float(v) for v in bounds[:3]], "max": [float(v) for v in bounds[3:]]})
            return Manifold(_o=js.manifold.Manifold.levelSet(proxy, b, float(edge_length), float(level)))
        finally:
            proxy.destroy()

    @staticmethod
    def level_set_grid(g, lo, h, edge_length=None):
        """Marching surface of a regular float64 grid g (nx, ny, nz) with origin `lo` and spacing h, trilinear between
        nodes, -1 outside the grid. The sampling runs in JavaScript, with no per-sample call into Python."""
        g = np.ascontiguousarray(g, np.float64)
        proxy = create_proxy(g.reshape(-1).data)
        try:
            o = js.cvLevelSet(proxy, _arr(list(g.shape)), _arr([float(v) for v in lo]), float(h), float(edge_length or h * 1.25))
        finally:
            proxy.destroy()
        return Manifold(_o=o)

    # ----- ops -----
    def _need(self):
        if self._o is None:
            raise ValueError("operation on an empty Manifold")
        return self._o

    def translate(self, v):
        return Manifold(_o=self._need().translate(_arr([float(x) for x in v])))

    def __add__(self, o):
        if self._o is None:
            return o
        if o._o is None:
            return self
        return Manifold(_o=self._o.add(o._o))

    def __sub__(self, o):
        if self._o is None or o._o is None:
            return self
        return Manifold(_o=self._o.subtract(o._o))

    def __xor__(self, o):          # manifold3d: a ^ b is the intersection
        if self._o is None or o._o is None:
            return Manifold()
        return Manifold(_o=self._o.intersect(o._o))

    def simplify(self, tolerance=0.0):
        return Manifold(_o=self._need().simplify(float(tolerance)))

    def decompose(self):
        if self._o is None:
            return []
        return [Manifold(_o=p) for p in self._o.decompose()]

    def slice(self, height):
        return CrossSection(_o=self._need().slice(float(height)))

    # ----- queries -----
    def is_empty(self):
        return self._o is None or bool(self._o.isEmpty())

    def status(self):
        return "NoError" if self._o is None else str(self._o.status())

    def volume(self):
        return 0.0 if self._o is None else float(self._o.volume())

    def genus(self):
        return int(self._need().genus())

    def num_tri(self):
        return 0 if self._o is None else int(self._o.numTri())

    def bounding_box(self):
        b = self._need().boundingBox()
        return (float(b.min[0]), float(b.min[1]), float(b.min[2]), float(b.max[0]), float(b.max[1]), float(b.max[2]))

    def to_mesh(self):
        jm = self._need().getMesh()
        n = int(jm.numProp)
        vp = _from_typed(jm.vertProperties, np.float32).reshape(-1, n).copy()
        tv = _from_typed(jm.triVerts, np.uint32).reshape(-1, 3).copy()
        try:
            jm.delete()
        except Exception:
            pass
        return Mesh(vp, tv)
