"""Add printer-screen preview thumbnails to a CLI-sliced .bgcode (the PrusaSlicer CLI lists thumbnail sizes but
renders none, so the printer shows a generic icon). Renders the 3MF's objects as placed on the bed.

  python thumbs.py <model.3mf> <in.bgcode> <out.bgcode> [--color '#RRGGBB']   (venv python: numpy, pillow, qoi)

Sizes/formats come from the 3MF's `thumbnails` setting (MK4S: 16x16/QOI, 313x173/QOI, 480x240/QOI, 380x285/PNG).
Thumbnail blocks (type 5, uncompressed, CRC32 over header+params+data) go right after the printer-metadata block,
as PrusaSlicer writes them. The result is re-parsed and every block's CRC checked before it is written.
"""
import sys, re, struct, zlib, zipfile, io
import numpy as np
from PIL import Image

def load_3mf(path):
    z = zipfile.ZipFile(path); model = z.read('3D/3dmodel.model').decode()
    cfg = z.read('Metadata/Slic3r_PE.config').decode()
    objs = {}
    for m in re.finditer(r'<object id="(\d+)"[^>]*>(.*?)</object>', model, re.S):
        body = m.group(2)
        v = np.array(re.findall(r'<vertex x="([-\d.e]+)" y="([-\d.e]+)" z="([-\d.e]+)"', body), float)
        f = np.array(re.findall(r'<triangle v1="(\d+)" v2="(\d+)" v3="(\d+)"', body), int)
        objs[m.group(1)] = (v, f)
    # Drop support enforcer/blocker and modifier volumes: only real parts are drawn (2026-12-20: enforcer boxes
    # showed up as solid blocks on the printer thumbnail of the crab mouth test).
    if 'Metadata/Slic3r_PE_model.config' in z.namelist():
        mc = z.read('Metadata/Slic3r_PE_model.config').decode()
        for om in re.finditer(r'<object id="(\d+)"[^>]*>(.*?)</object>', mc, re.S):
            keep = []
            for vm in re.finditer(r'<volume firstid="(\d+)" lastid="(\d+)">(.*?)</volume>', om.group(2), re.S):
                vt = re.search(r'key="volume_type" value="([^"]+)"', vm.group(3))
                if not vt or vt.group(1) == 'ModelPart':
                    keep.append((int(vm.group(1)), int(vm.group(2))))
            if keep and om.group(1) in objs:
                v, f = objs[om.group(1)]
                sel = np.zeros(len(f), bool)
                for a, b in keep: sel[a:b + 1] = True
                objs[om.group(1)] = (v, f[sel])
    items = []
    for m in re.finditer(r'<item objectid="(\d+)" transform="([^"]+)"', model):
        t = np.array(m.group(2).split(), float).reshape(4, 3)      # 3MF: 3x3 rotation rows + translation row
        v, f = objs[m.group(1)]
        items.append((v @ t[:3] + t[3], f))
    spec = re.search(r'^; thumbnails = (.*)$', cfg, re.M).group(1)
    col = re.search(r'^; filament_colour = (#[0-9A-Fa-f]{6})', cfg, re.M)
    return items, spec, (col.group(1) if col else '#FF8000')

def render(items, W, H, rgb, ss=3):
    """Z-buffer render, vectorised: every triangle is sampled on a barycentric grid fine enough that the samples
    are < 0.7 px apart, and the nearest sample wins each pixel (2026-12-20; the old per-triangle Python loop took
    10+ min for a 1.9M-triangle crab rock)."""
    W2, H2 = W * ss, H * ss
    d = np.array([-0.45, 0.85, -0.75]); d /= np.linalg.norm(d)            # look from front-right, above
    up = np.array([0, 0, 1.0]); r = np.cross(d, up); r /= np.linalg.norm(r); u = np.cross(r, d)
    allv = np.vstack([v for v, f in items]); P = np.c_[allv @ r, allv @ u]
    lo, hi = P.min(0), P.max(0); m = 0.06
    sc = min(W2 * (1 - 2 * m) / (hi[0] - lo[0]), H2 * (1 - 2 * m) / (hi[1] - lo[1]))
    off = np.array([W2 / 2, H2 / 2]) - sc * (lo + hi) / 2
    zb = np.full(H2 * W2, np.inf); sh = np.zeros(H2 * W2)
    L = np.array([0.35, -0.55, 0.75]); L /= np.linalg.norm(L)
    base = np.array(rgb) / 255.0
    for v, f in items:
        f = np.asarray(f)
        S = np.c_[v @ r * sc + off[0], H2 - (v @ u * sc + off[1]), v @ d]   # screen x, y, depth
        tri = v[f]; nrm = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        nl = np.linalg.norm(nrm, axis=1); nl[nl == 0] = 1; nrm /= nl[:, None]
        shade = 0.35 + 0.65 * np.abs(nrm @ L)
        T = S[f]                                                          # (n, 3 corners, xyz)
        edge = np.max([np.hypot(*(T[:, i, :2] - T[:, (i + 1) % 3, :2]).T) for i in range(3)], axis=0)
        k = np.clip(np.ceil(edge / 0.7), 1, 400).astype(int)
        for kk in np.unique(k):
            sel = np.nonzero(k == kk)[0]
            i, j = np.meshgrid(np.arange(kk + 1), np.arange(kk + 1))
            ok = i + j <= kk
            bw = np.c_[i[ok], j[ok], kk - i[ok] - j[ok]] / kk                # barycentric grid, (m, 3)
            for c0 in range(0, len(sel), max(1, 4_000_000 // len(bw))):
                t = sel[c0:c0 + max(1, 4_000_000 // len(bw))]
                p = np.einsum('mk,nkd->nmd', bw, T[t]).reshape(-1, 3)
                x = p[:, 0].astype(int); y = p[:, 1].astype(int)
                inb = (x >= 0) & (x < W2) & (y >= 0) & (y < H2)
                idx = (y * W2 + x)[inb]; z = p[inb, 2]; s_ = np.repeat(shade[t], len(bw))[inb]
                o = np.lexsort((z, idx)); idx, z, s_ = idx[o], z[o], s_[o]
                first = np.r_[True, idx[1:] != idx[:-1]]
                idx, z, s_ = idx[first], z[first], s_[first]
                win = z < zb[idx]
                zb[idx[win]] = z[win]; sh[idx[win]] = s_[win]
    hit = np.isfinite(zb)
    img = np.zeros((H2 * W2, 4)); img[hit, :3] = base * sh[hit, None]; img[hit, 3] = 1.0
    im = Image.fromarray((np.clip(img.reshape(H2, W2, 4), 0, 1) * 255).astype(np.uint8), 'RGBA')
    return im.resize((W, H), Image.LANCZOS)

def encode(im, fmt):
    if fmt == 'PNG':
        b = io.BytesIO(); im.save(b, 'PNG'); return 0, b.getvalue()
    if fmt == 'QOI':
        import qoi; return 2, qoi.encode(np.ascontiguousarray(np.asarray(im)))
    if fmt == 'JPG':
        b = io.BytesIO(); im.convert('RGB').save(b, 'JPEG', quality=90); return 1, b.getvalue()
    raise SystemExit(f'unknown thumbnail format {fmt}')

def blocks(buf):
    assert buf[:4] == b'GCDE'; ver, ck = struct.unpack('<IH', buf[4:10]); pos = 10; out = []
    while pos < len(buf):
        t, c, us = struct.unpack('<HHI', buf[pos:pos + 8]); h = 8; cs = us
        if c: cs = struct.unpack('<I', buf[pos + 8:pos + 12])[0]; h = 12
        pl = 6 if t == 5 else 2; end = pos + h + pl + cs
        crc_ok = True
        if ck == 1: crc_ok = struct.unpack('<I', buf[end:end + 4])[0] == zlib.crc32(buf[pos:end]); end += 4
        out.append((t, pos, end, crc_ok)); pos = end
    return ck, out

if __name__ == '__main__':
    a = sys.argv[1:]; color = None
    if '--color' in a: i = a.index('--color'); color = a[i + 1]; del a[i:i + 2]
    m3f, src, dst = a
    items, spec, col = load_3mf(m3f); col = color or col
    rgb = tuple(int(col[i:i + 2], 16) for i in (1, 3, 5))
    buf = open(src, 'rb').read(); ck, bl = blocks(buf)
    if any(t == 5 for t, *_ in bl): raise SystemExit('input already has thumbnails')
    new = b''
    for sz in [s.strip() for s in spec.split(',') if s.strip()]:
        wh, fmt = sz.split('/'); w, h = map(int, wh.split('x'))
        f, data = encode(render(items, w, h, rgb), fmt.upper())
        blk = struct.pack('<HHI', 5, 0, len(data)) + struct.pack('<HHH', f, w, h) + data
        new += blk + (struct.pack('<I', zlib.crc32(blk)) if ck == 1 else b'')
        print('thumbnail', w, h, fmt, len(data), 'bytes')
    pm = next(e for t, s, e, ok in bl if t == 3)       # after the printer metadata block
    out = buf[:pm] + new + buf[pm:]
    ck2, bl2 = blocks(out)
    assert all(ok for *_, ok in bl2), 'CRC check failed'
    assert [t for t, *_ in bl2 if t != 5] == [t for t, *_ in bl], 'block order changed'
    open(dst, 'wb').write(out); print('wrote', dst, len(bl2), 'blocks, all CRCs OK')
