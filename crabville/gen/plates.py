"""Crabville: parts -> plates -> 3MF -> slice -> thumbnails.

Used by the web app (through build_job.py) and from the command line:

  python plates.py OUTDIR PART.stl[:ENFORCER.stl] ... [--colour #FF8000] [--ini profile.ini] [--bed 250x210]

The print profile (slicer config .ini, bed size, binary G-code or not) comes from configure(); the default is the
bundled Prusa MK4S / PETG profile. Lean settings: these are decorative parts that need almost no strength, so
2 perimeters, 5% lightning infill, partial vertical shells (switch off per profile). Top skin 5 layers / 1.0 mm: a
3 layer / 0.5 mm top came out with holes and rough spots on the top and on the cave floors.
Supports only where a part has an enforcer (organic, inside the enforcers only).
If no slicer is installed the plates are still packed and written as 3MF files; they are just not sliced.
"""
import sys, os, re, json, struct, zlib, shlex, shutil, subprocess, tempfile, math
import numpy as np
import trimesh

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILE = os.path.join(HERE, "profiles", "prusa-mk4s-petg.ini")
TOOLS = HERE
BED_W, BED_D = 250.0, 210.0
BINARY = True        # the profile writes binary G-code (.bgcode); thumbnails are added to those
USE_LEAN = True
SLICER = None        # command list, or None when no slicer was found


def configure(ini=None, bed=None, binary=None, lean=None, slicer=None):
    """Set the print profile for this process (every build job is its own process)."""
    global PROFILE, BED_W, BED_D, BINARY, USE_LEAN, SLICER
    if ini:
        PROFILE = ini
    if bed:
        BED_W, BED_D = float(bed[0]), float(bed[1])
    if binary is not None:
        BINARY = bool(binary)
    if lean is not None:
        USE_LEAN = bool(lean)
    SLICER = slicer if slicer is not None else find_slicer()
GAP = 8.0            # between objects (build3mf --gap)
GAP_SUP = 24.0       # on a shared plate with supported parts: mouth enforcers reach 7 mm past a part and organic
                     # trees spread further (2026-12-20: R2 + finish cap at 8 mm -> "gcode path conflicts")
X_MARGIN = 9.0       # packed layout width is the bed minus 2 x this: leaves room for supports at the bed edges

LEAN = {
    "perimeters": "2", "fill_pattern": "lightning", "fill_density": "5%",
    "ensure_vertical_shell_thickness": "partial",
    "top_solid_layers": "5", "top_solid_min_thickness": "1",
    "bottom_solid_layers": "3", "bottom_solid_min_thickness": "0.5",
}
SUPPORTS = {
    "support_material": "1", "support_material_auto": "0", "support_material_style": "organic",
    "support_material_buildplate_only": "0", "support_material_interface_layers": "2",
    "support_material_bottom_interface_layers": "0",
}
NO_SUPPORTS = {"support_material": "0"}


def find_slicer(configured=""):
    """PrusaSlicer command as a list: the CRABVILLE_SLICER / PRUSASLICER variable, the settings value, then the usual
    install places. None when not found."""
    for c in (os.environ.get("CRABVILLE_SLICER"), os.environ.get("PRUSASLICER"), configured):
        if c:
            return shlex.split(c)
    cands = ["/Applications/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
             "/Applications/Original Prusa Drivers/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
             r"C:\Program Files\Prusa3D\PrusaSlicer\prusa-slicer-console.exe",
             "/usr/bin/prusa-slicer", "/usr/local/bin/prusa-slicer", "/opt/prusa-slicer/prusa-slicer"]
    for c in cands:
        if os.path.exists(c):
            return [c]
    for n in ("prusa-slicer", "PrusaSlicer", "prusa-slicer-console"):
        w = shutil.which(n)
        if w:
            return [w]
    if shutil.which("flatpak"):
        r = subprocess.run(["flatpak", "info", "com.prusa3d.PrusaSlicer"], capture_output=True)
        if r.returncode == 0:
            return ["flatpak", "run", "--command=prusa-slicer", "com.prusa3d.PrusaSlicer"]
    return None


def slicer_cmd():
    return SLICER


# ---------- packing ----------
def _shelf(items, W, D, gap=GAP):
    """Simulate build3mf.py's shelf packing (sorted by depth, rows left to right).
    items: [(w, d)]. Returns True if it fits in W x D."""
    its = sorted(items, key=lambda t: -t[1])
    x = y = gap
    rowh = 0
    maxx = 0
    for w, d in its:
        if x + w > W - gap:
            x = gap; y += rowh + gap; rowh = 0
        if x + w > W - gap:
            return False
        x += w + gap; rowh = max(rowh, d); maxx = max(maxx, x - gap)
    return y + rowh <= D - gap and maxx <= W


def plate_gap(items_have_sup, n):
    return GAP_SUP if (n > 1 and items_have_sup) else GAP


def pack(parts):
    """parts: [dict(name, mesh, enforcer=None)]. First-fit decreasing over plates; each part may be turned 90 deg.
    Returns [[(part, rot)]]. Raises ValueError if a part can't fit the bed at all."""
    order = sorted(parts, key=lambda p: -(p["mesh"].extents[0] * p["mesh"].extents[1]))
    plates = []
    for p in order:
        w, d = p["mesh"].extents[:2]
        placed = False
        for pl in plates:
            gap = plate_gap(any(q.get("enforcer") is not None for q, _ in pl) or p.get("enforcer") is not None, len(pl) + 1)
            for rot in (0, 1):
                ww, dd = (d, w) if rot else (w, d)
                trial = [((q["_w"], q["_d"]) if not r else (q["_d"], q["_w"])) for q, r in pl] + [(ww, dd)]
                if _shelf(trial, BED_W, BED_D, gap) and (gap > GAP or _shelf(trial, BED_W - 2 * X_MARGIN, BED_D)):
                    p["_w"], p["_d"] = w, d
                    pl.append((p, rot)); placed = True
                    break
            if placed:
                break
        if not placed:
            w0, d0 = p["mesh"].extents[:2]          # alone on a plate: the whole bed, centred exactly (recentre())
            for rot in (0, 1):
                ww, dd = (d0, w0) if rot else (w0, d0)
                if _shelf([(ww, dd)], BED_W - 2 * 2, BED_D):
                    p["_w"], p["_d"] = w, d
                    plates.append([(p, rot)]); placed = True
                    break
        if not placed:
            raise ValueError(f"{p['name']} ({w:.0f} x {d:.0f} mm) does not fit the bed")
    return plates


def _rot90(m):
    R = trimesh.transformations.rotation_matrix(math.pi / 2, [0, 0, 1])     # a rotation (det +1), never a mirror
    m = m.copy(); m.apply_transform(R)
    return m


# ---------- 3MF / slice / thumbnails ----------
def write_plate(plate, out3mf, extra=None, work=None):
    """Write each part (turned if needed) + its enforcer to a temp dir and run build3mf.py."""
    work = work or tempfile.mkdtemp(prefix="crabplate_")
    args = []
    has_sup = False
    for i, (p, rot) in enumerate(plate):
        m, e = p["mesh"], p.get("enforcer")
        if rot:
            m = _rot90(m)
            e = _rot90(e) if e is not None else None
        # build3mf moves each STL so its min corner is at 0: move the enforcer by the same offset
        off = -m.bounds[0]
        nm = f"{i + 1:02d} {p['name']}"
        f = os.path.join(work, nm + ".stl")
        m.export(f)
        if p.get("auto_support"):        # a piece you imported with "automatic supports": the slicer decides for this object
            args += ["--objset", f"{nm}:support_material_auto=1"]
            has_sup = True
        if e is not None:
            os.makedirs(os.path.join(work, "enf"), exist_ok=True)
            ef = os.path.join(work, "enf", nm + " enforcer.stl")
            e.export(ef)
            args += ["--enforcer-for", f"{nm}:{ef}"]
            has_sup = True
    sets = dict(LEAN) if USE_LEAN else {}
    sets.update(SUPPORTS if has_sup else NO_SUPPORTS)
    sets.update(extra or {})
    gap = plate_gap(has_sup, len(plate))
    cmd = [sys.executable, os.path.join(TOOLS, "build3mf.py"), out3mf, PROFILE, "--gap", str(gap),
           "--bed", f"{BED_W:g}x{BED_D:g}"]
    for k, v in sets.items():
        cmd += ["--set", f"{k}={v}"]
    cmd += args + [os.path.join(work, "*.stl")]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("build3mf failed: " + (r.stdout + r.stderr)[-800:])
    shutil.rmtree(work, ignore_errors=True)
    recentre(out3mf)
    return out3mf


def recentre(m3):
    """build3mf centres the layout including its left gap, so a wide part sits ~4 mm right of centre. Move all items
    so the parts' combined X/Y extent is centred on the bed (2026-12-20: A1's organic supports reached X 247.5)."""
    import zipfile
    z = zipfile.ZipFile(m3); files = {n: z.read(n) for n in z.namelist()}; z.close()
    model = files["3D/3dmodel.model"].decode()
    ext = {}
    for m in re.finditer(r'<object id="(\d+)"[^>]*>(.*?)</object>', model, re.S):
        v = np.array(re.findall(r'<vertex x="([-\d.e]+)" y="([-\d.e]+)"', m.group(2)), float)
        ext[m.group(1)] = (v.min(0), v.max(0))
    items = [(m.group(0), m.group(1), np.array(m.group(2).split(), float))
             for m in re.finditer(r'<item objectid="(\d+)" transform="([^"]+)"[^>]*/>', model)]
    lo = np.min([ext[o][0] + t[9:11] for _, o, t in items], axis=0)
    hi = np.max([ext[o][1] + t[9:11] for _, o, t in items], axis=0)
    shift = np.array([BED_W / 2, BED_D / 2]) - (lo + hi) / 2
    for full, o, t in items:
        t2 = t.copy(); t2[9:11] += shift
        model = model.replace(full, full.replace(" ".join(full.split('transform="')[1].split('"')[0].split()),
                                                 " ".join(f"{x:.4f}" if i >= 9 else f"{x:g}" for i, x in enumerate(t2))))
    files["3D/3dmodel.model"] = model.encode()
    with zipfile.ZipFile(m3, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in files.items():
            z.writestr(n, d)
    return shift


def bgcode_meta(path):
    """Read the slicer/print metadata blocks of a .bgcode (INI text, plain or deflate)."""
    b = open(path, "rb").read()
    assert b[:4] == b"GCDE"
    cks = struct.unpack_from("<H", b, 8)[0]
    i, out = 10, {}
    while i < len(b):
        typ, comp, usize = struct.unpack_from("<HHI", b, i)
        i += 8
        csize = usize
        if comp:
            csize = struct.unpack_from("<I", b, i)[0]; i += 4
        plen = 6 if typ == 5 else 2
        data = b[i + plen:i + plen + csize]
        if typ in (0, 2, 3, 4):
            txt = zlib.decompress(data) if comp == 1 else (data if comp == 0 else b"")
            for line in txt.decode(errors="replace").splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip()
        i += plen + csize + (4 if cks else 0)
    return out


def gcode_meta(path):
    """Time and filament from the comment lines PrusaSlicer writes at the end of a plain .gcode file."""
    out = {}
    with open(path, "rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 60000))
        for line in f.read().decode(errors="replace").splitlines():
            if line.startswith(";") and "=" in line:
                k, v = line[1:].split("=", 1)
                out[k.strip()] = v.strip()
    return out


def slice_plate(m3, out_file, colour="#FF8000"):
    """Slice one 3MF. Binary profiles get printer thumbnails added and end in .bgcode, others in .gcode."""
    raw = out_file + ".raw"
    r = subprocess.run(slicer_cmd() + ["--export-gcode", m3, "--output", raw], capture_output=True, text=True)
    if r.returncode or not os.path.exists(raw):
        raise RuntimeError("slice failed: " + (r.stdout + r.stderr)[-1200:])
    lines = [l.strip() for l in (r.stdout + r.stderr).splitlines()]
    warn = []
    for i, l in enumerate(lines):   # keep the lines after a warning header too (object name + reason)
        if re.search(r"warn|empty layer|collaps|stability", l, re.I):
            warn.append(" | ".join(x for x in lines[i:i + 3] if x))
    if BINARY:
        r2 = subprocess.run([sys.executable, os.path.join(TOOLS, "thumbs.py"), m3, raw, out_file, "--color", colour],
                            capture_output=True, text=True)
        if r2.returncode:
            raise RuntimeError("thumbnails failed: " + (r2.stdout + r2.stderr)[-600:])
        os.remove(raw)
        md = bgcode_meta(out_file)
    else:
        os.replace(raw, out_file)
        md = gcode_meta(out_file)
    return dict(file=os.path.basename(out_file), time=md.get("estimated printing time (normal mode)", "?"),
                grams=md.get("filament used [g]", "?"), warnings=warn[:10])


def plate_name(plate):
    ids = [p["name"] for p, _ in plate]
    return "Crab " + " + ".join(ids)


def build_plates(parts, outdir, colour="#FF8000", log=print, extra=None):
    """Pack, write 3MFs, slice (when a slicer is installed). Returns a list of plate dicts."""
    os.makedirs(outdir, exist_ok=True)
    if SLICER is None and not os.environ.get("CRABVILLE_NO_SLICER_NOTE"):
        log("no PrusaSlicer found: the plates are written as 3MF files and not sliced (Settings > Slicer)")
    res = []
    for n, plate in enumerate(pack(parts), 1):
        name = f"plate {n} - " + plate_name(plate)
        name = re.sub(r"[^\w +.-]", "", name)[:70]
        m3 = os.path.join(outdir, name + ".3mf")
        log(f"plate {n}: {', '.join(p['name'] for p, _ in plate)}")
        write_plate(plate, m3, extra)
        if SLICER is not None:
            st = slice_plate(m3, os.path.join(outdir, name + (".bgcode" if BINARY else ".gcode")), colour)
        else:
            st = dict(file=None, time="not sliced", grams="?", warnings=[])
        st.update(three_mf=os.path.basename(m3), parts=[p["name"] for p, _ in plate],
                  turned=[p["name"] for p, r in plate if r])
        log(f"  {st['time']}, {st['grams']} g" + (f", warnings: {st['warnings']}" if st["warnings"] else ""))
        res.append(st)
    return res


if __name__ == "__main__":
    a = sys.argv[1:]
    out = a.pop(0)
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    name_c = opt("--colour", "#FF8000")
    bed = opt("--bed")
    configure(ini=opt("--ini"), bed=[float(v) for v in bed.split("x")] if bed else None)
    parts = []
    for x in a:
        if x.startswith("--") or x in (name_c, opt("--ini"), bed):
            continue
        stl, _, enf = x.partition(":")
        if not stl.endswith(".stl"):
            continue
        parts.append(dict(name=os.path.basename(stl)[:-4], mesh=trimesh.load(stl), enforcer=trimesh.load(enf) if enf else None))
    print(json.dumps(build_plates(parts, out, name_c), indent=1))
