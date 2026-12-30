// Boots Pyodide with numpy/scipy/Pillow, the manifold WASM kernel, trimesh and the app's Python sources.
// Used by the browser worker (worker.js) and by the Node smoke test (tests/node_smoke.mjs): the caller supplies
// how to load things, so the same sequence runs in both.
//
//   loadPyodide      Pyodide's loader
//   indexURL         where Pyodide's own files come from
//   ManifoldModule   the default export of manifold.js (the WASM kernel's factory)
//   wheelName/Bytes  the trimesh wheel (pure Python), installed with micropip
//   pySource         ArrayBuffer/Uint8Array of py.zip (the app's Python sources, built by web/build.py)
//   catalogJson      text of the built-in piece index
//   persist          mount IndexedDB at /data (browser only)
export async function bootPython({ loadPyodide, indexURL, ManifoldModule, wheelName, wheelBytes, pySource, catalogJson, persist, onStatus = () => {} }) {
  onStatus('Starting Python');
  const py = await loadPyodide({ indexURL });
  onStatus('Loading numpy and scipy');
  await py.loadPackage(['numpy', 'scipy', 'pillow', 'micropip']);

  onStatus('Starting the geometry kernel');
  const wasm = await ManifoldModule();
  wasm.setup();
  globalThis.manifold = wasm;
  // Marching surface of a regular grid with trilinear sampling, straight from Pyodide's memory (no copy, no Python in the loop).
  globalThis.cvLevelSet = (gproxy, shape, lo, h, edge) => {
    const buf = gproxy.getBuffer('f64');
    try {
      const G = buf.data, nx = shape[0], ny = shape[1], nz = shape[2], inv = 1 / h;
      const x0 = lo[0], y0 = lo[1], z0 = lo[2], sy = nz, sx = ny * nz;
      const hi = [x0 + (nx - 1) * h, y0 + (ny - 1) * h, z0 + (nz - 1) * h];
      const f = (p) => {
        const fx = (p[0] - x0) * inv, fy = (p[1] - y0) * inv, fz = (p[2] - z0) * inv;
        const i = Math.trunc(fx), j = Math.trunc(fy), k = Math.trunc(fz);
        if (fx < 0 || fy < 0 || fz < 0 || i >= nx - 1 || j >= ny - 1 || k >= nz - 1) return -1;
        const a = fx - i, b = fy - j, c = fz - k, o = i * sx + j * sy + k;
        const c00 = G[o] * (1 - a) + G[o + sx] * a, c10 = G[o + sy] * (1 - a) + G[o + sx + sy] * a;
        const c01 = G[o + 1] * (1 - a) + G[o + sx + 1] * a, c11 = G[o + sy + 1] * (1 - a) + G[o + sx + sy + 1] * a;
        return (c00 * (1 - b) + c10 * b) * (1 - c) + (c01 * (1 - b) + c11 * b) * c;
      };
      return wasm.Manifold.levelSet(f, { min: [x0, y0, z0], max: hi }, edge);
    } finally { buf.release(); }
  };

  onStatus('Installing trimesh');
  py.FS.writeFile('/tmp/' + wheelName, new Uint8Array(wheelBytes));
  await py.runPythonAsync(`import micropip\nawait micropip.install('emfs:/tmp/${wheelName}', deps=False)`);

  onStatus('Loading Crabville');
  py.FS.mkdir('/py');
  py.unpackArchive(new Uint8Array(pySource), 'zip', { extractDir: '/py' });
  py.runPython(`import sys; sys.path.insert(0, '/py')`);

  py.FS.mkdir('/data');
  py.FS.mkdir('/tmp/cv');
  if (persist) {
    py.FS.mount(py.FS.filesystems.IDBFS, {}, '/data');
    await new Promise((res, rej) => py.FS.syncfs(true, (e) => (e ? rej(e) : res())));
  }
  py.globals.set('_catalog_json', catalogJson);
  py.runPython(`import webbackend; webbackend.boot(_catalog_json); del _catalog_json`);
  onStatus('Ready');
  return py;
}

export const flush = (py) => new Promise((res) => py.FS.syncfs(false, () => res()));
