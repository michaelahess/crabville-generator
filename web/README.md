# Browser version

The same planner, generator, verifier and importer as the self-hosted version, running entirely in the page. No server: any static host works.

## How it works

```
page (crabville/static, unchanged)           service worker (sw.js)            engine (web/js/engine.js)         worker (web/js/worker.js)
 fetch('/api/...', '/lib/...', '/files/...') -> intercepts own-origin API paths -> job table, status polls     -> Pyodide + the crabville/ package
```

* **Python** runs in Pyodide (WebAssembly) in a Web Worker: the *same* `crabville/` package as the self-hosted server. `web/py/webbackend.py`
  calls the server's own request handler in-process (`server.H.do_GET/do_POST`), so every route behaves the same.
* **Geometry**: the `manifold3d` Python package has no WebAssembly build, so `web/py/manifold3d.py` is a small stand-in that forwards to the
  `manifold-3d` JavaScript/WASM kernel (`web/vendor/manifold.js`). Marching the SDF grid into a mesh (`level_set_grid`) runs in JavaScript.
* **trimesh** (pure Python wheel, `web/vendor/`) is installed with micropip; numpy, scipy and Pillow come from Pyodide's own packages (jsDelivr).
* **Jobs** (export, layout export) block the Python worker, so progress is posted as messages and the page answers status polls itself.
* **Storage**: user data (`settings.json`, `library/`, `layouts/`, `exports/`) lives on IndexedDB (Emscripten IDBFS mounted at `/data`).
  Rebuildable things (previews, cache, imports, job output) stay in memory (`CRABVILLE_TMP`). Settings has backup and restore.
* **One tab**: a Web Lock keeps a second tab from starting a second engine on the same storage.
* Not in the browser version: packing plates, slicing, sending to printers, print profiles (those need a local PrusaSlicer and your LAN). The
  routes answer with a clear message; the UI hides them (`.selfhosted` / `.webonly` classes, `class="web"` on `<html>`).

The shared Python has three small browser-mode switches: `CRABVILLE_WEB=1` (server.py: no subprocesses/queue, no printers),
`CRABVILLE_TMP` (settings.py: non-persistent folders), and `level_set_grid` (crabrock.py: used when the kernel offers it).

## Build and run

```sh
python web/build.py                    # -> web/dist (needs the self-hosted venv once, to build the built-in piece previews)
cd web && npm install                  # only for the dev server and tests
npx wrangler pages dev dist            # http://localhost:8788, same headers and clean URLs as Cloudflare Pages
node tests/node_smoke.mjs full         # the Python stack under Node: export, tunnel preview, import round trip, library
```

`web/dist` is a plain static site. Deploy it anywhere; on Cloudflare Pages: `npx wrangler pages deploy web/dist --project-name <name>`.
The service worker must be served from the site root (build.py puts `sw.js` there). `build.py` serves the scripts, styles and Python zip from
versioned folders (`/static-<id>/`, `/web-<id>/`) because a Cloudflare zone's *Browser Cache TTL* keeps `.css/.js/.zip` for hours whatever
the headers say; the HTML pages are never cached, so they always point at a matching set. `_headers` makes everything else revalidate.

## Limits

* One thread: generation is about 1.3x slower than native single-thread (a small piece 15 s, the tunnel base about 70 s).
* The largest piece (A1, a 34M-cell grid, 2.2M triangles) took about 10 minutes in Chrome on a Mac (5.5 minutes under Node, 3.7 natively) and passed all checks; it needs a few GB of memory, so small machines or phones may refuse. A failure comes back as a failed job, not a hang.
* First visit downloads Pyodide, numpy and scipy from jsDelivr (about 40 MB), cached afterwards.

## Deploying (the maintainer's site)

Live at <https://crabville.hessfamily.info>: Cloudflare Pages project `crabville-generator` (direct upload, no Git integration), custom domain on
the personal `hessfamily.info` zone. Merging to `main` does **not** deploy; deploy by hand:

```sh
python web/build.py
cd web && CLOUDFLARE_ACCOUNT_ID=... CLOUDFLARE_API_TOKEN=... npx wrangler pages deploy dist --project-name crabville-generator --branch main
```

Then open the site in a fresh browser profile once (cold start about 40 s) and run one export. Keep in place: the `printables:app` meta tag in the page head
(added by build.py) and the Printables link at the bottom of the README. Printables re-checks them. Printables listing: <https://www.printables.com/app/m78e6R6>.

Known sharp edges: the zone's Browser Cache TTL (hence the versioned folders), one engine per browser (Web Lock), and a rare "engine stopped"
message on the first load right after an update (a reload clears it; cause not found).
