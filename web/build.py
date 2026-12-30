#!/usr/bin/env python3
"""Assemble the static browser build.

    python web/build.py [--out web/dist] [--catalog DIR] [--pyzip-only]

  dist/
    index.html, settings.html        the app's own pages (crabville/static), started through /web/start.js
    static/                          crabville/static (the same planner, 3D view and editors the self-hosted version serves)
    web/                             engine: start.js, worker.js, sw.js ... and py.zip (the Python sources), vendor/ (manifold WASM, trimesh)
    catalog/                         previews of the built-in pieces (GLB + PNG + index.static.json)
    about/                           project page, docs, screenshots

The Python the browser runs is the same crabville/ package the self-hosted version runs, plus web/py (a `manifold3d` stand-in
and the request glue). Nothing here needs a server: any static host will do.
"""
import argparse, json, os, re, shutil, subprocess, sys, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def build_pyzip(path):
    keep_gen = {"crabrock.py", "catalog.py", "thumbs.py"}           # slicing and plate packing are self-hosted only
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for dp, dn, fn in os.walk(os.path.join(ROOT, "crabville")):
            dn[:] = [d for d in dn if d not in ("static", "__pycache__", "profiles")]
            for f in fn:
                full = os.path.join(dp, f)
                rel = os.path.relpath(full, ROOT)
                if not f.endswith(".py") or f in ("__main__.py", "kit.py"):
                    continue
                if os.path.basename(dp) == "gen" and f not in keep_gen:
                    continue
                z.write(full, rel)
        for f in os.listdir(os.path.join(HERE, "py")):
            if f.endswith(".py"):
                z.write(os.path.join(HERE, "py", f), f)


def catalog_dir(arg):
    src = open(os.path.join(ROOT, "crabville", "gen", "crabrock.py")).read()
    version = eval(re.search(r"^VERSION\s*=\s*(.+)$", src, re.M).group(1))
    for d in filter(None, [arg, os.path.join(HERE, ".cache", "catalog"), os.path.expanduser("~/.crabville/catalog")]):
        ip = os.path.join(d, "index.json")
        if os.path.exists(ip) and json.load(open(ip)).get("version") == version:
            return d
    out = os.path.join(HERE, ".cache", "catalog")
    print("building the built-in piece previews (about a minute) ...")
    py = os.path.join(ROOT, ".venv", "bin", "python")
    subprocess.check_call([py if os.path.exists(py) else sys.executable, os.path.join(ROOT, "crabville", "gen", "catalog.py"), out])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "dist"))
    ap.add_argument("--catalog")
    ap.add_argument("--pyzip-only", action="store_true")
    a = ap.parse_args()
    if a.pyzip_only:
        build_pyzip(os.path.join(HERE, "py.zip"))
        return
    out = a.out
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(os.path.join(out, "web", "vendor"))
    shutil.copytree(os.path.join(ROOT, "crabville", "static"), os.path.join(out, "static"))
    for f in os.listdir(os.path.join(HERE, "js")):
        shutil.copy(os.path.join(HERE, "js", f), os.path.join(out, "web", f))
    for f in os.listdir(os.path.join(HERE, "vendor")):
        shutil.copy(os.path.join(HERE, "vendor", f), os.path.join(out, "web", "vendor", f))
    build_pyzip(os.path.join(out, "web", "py.zip"))
    # service worker must sit at the site root to control every page
    shutil.move(os.path.join(out, "web", "sw.js"), os.path.join(out, "sw.js"))
    cat = catalog_dir(a.catalog)
    shutil.copytree(cat, os.path.join(out, "catalog"), ignore=shutil.ignore_patterns("stats.json"))
    os.replace(os.path.join(out, "catalog", "index.json"), os.path.join(out, "catalog", "index.static.json"))
    # Versioned asset paths. The zone's Browser Cache TTL keeps .css/.js/.zip for hours whatever the headers say, so every
    # build serves them from new URLs (/static-<id>/, /web-<id>/): pages (never cached) always point at a matching set.
    import hashlib
    h = hashlib.sha1()
    for d in ("static", "web"):
        for dp, _, fs in sorted(os.walk(os.path.join(out, d))):
            for f in sorted(fs):
                h.update(open(os.path.join(dp, f), "rb").read())
    bid = h.hexdigest()[:8]
    for dp, _, fs in os.walk(os.path.join(out, "static")):
        if os.sep + "vendor" in dp:
            continue
        for f in fs:
            if f.endswith((".js", ".css", ".html")):
                fp = os.path.join(dp, f)
                t = open(fp).read()
                open(fp, "w").write(t.replace("/static/", f"/static-{bid}/"))
    os.rename(os.path.join(out, "static"), os.path.join(out, f"static-{bid}"))
    os.rename(os.path.join(out, "web"), os.path.join(out, f"web-{bid}"))
    print("build id", bid)
    # pages: same HTML as the self-hosted version, the app script started through the engine
    for src, dst in (("index.html", "index.html"), ("settings.html", "settings.html")):
        h = open(os.path.join(ROOT, "crabville", "static", src)).read()
        h = re.sub(r'<script (?:type="module" )?src="/static/(app|settings)\.js"></script>',
                   r'<script type="module" src="/web/start.js" data-app="/static/\1.js"></script>', h)
        assert "/web/start.js" in h, src
        h = h.replace("/web/", f"/web-{bid}/").replace("/static/", f"/static-{bid}/")
        h = h.replace("<title>", '<meta name="printables:app" content="https://www.printables.com/app/m78e6R6">\n<title>', 1)
        open(os.path.join(out, dst), "w").write(h)
    # project page, docs and the headers file
    about = os.path.join(out, "about")
    os.makedirs(about)
    shutil.copy(os.path.join(ROOT, "site", "index.html"), os.path.join(about, "index.html"))
    shutil.copytree(os.path.join(ROOT, "docs"), os.path.join(about, "docs"), ignore=shutil.ignore_patterns("*.yml"))
    shutil.copy(os.path.join(HERE, "_headers"), os.path.join(out, "_headers"))
    n = sum(len(fs) for _, _, fs in os.walk(out))
    print(f"built {out}: {n} files")


if __name__ == "__main__":
    main()
