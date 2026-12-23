"""build3mf.py out.3mf config.ini [--gap MM] [--objset NAMESUBSTR:key=val] [--m600 Z] [--set key=val] [--exclude substr] [--enforcer stl] glob...
--enforcer: support-enforcer mesh in the SAME coordinates as the (single) object STL; added to object 1.
--blocker-for NAMESUBSTR:stl: support blocker, same rules.
--enforcer-for NAMESUBSTR:stl: support enforcer for every object whose name contains NAMESUBSTR (same coordinates as that
object's STL). Use with support_material_auto=0 so supports appear ONLY inside enforcers.
Shelf-packs STLs onto the bed (--bed WxD, default 250x210) and writes a PrusaSlicer 3MF with the given config."""
import sys, zipfile, glob, numpy as np, trimesh, os
args = sys.argv[1:]; out = args.pop(0); cfg = args.pop(0); bed = (250, 210); m600 = []; sets = {}; excl = []; enf = []; gap = 6.0; objset = []; enf_for = []; blk_for = []
while args and args[0].startswith('--'):
    k = args.pop(0)
    if k == '--m600': m600.append(float(args.pop(0)))
    elif k == '--bed': bed = tuple(float(v) for v in args.pop(0).split('x'))
    elif k == '--gap': gap = float(args.pop(0))   # spacing between objects (make it > 2x brim width)
    elif k == '--set': a, b = args.pop(0).split('=', 1); sets[a] = b
    elif k == '--exclude': excl.append(args.pop(0))
    elif k == '--enforcer': enf.append(args.pop(0))
    elif k == '--enforcer-for': a, b = args.pop(0).split(':', 1); enf_for.append((a, b))
    elif k == '--blocker-for': a, b = args.pop(0).split(':', 1); blk_for.append((a, b))   # SupportBlocker, same frame as the object STL
    elif k == '--objset': a, kv = args.pop(0).split(':', 1); objset.append((a,) + tuple(kv.split('=', 1)))   # per-object setting for objects whose name contains a
    else: sys.exit(f'build3mf: unknown option {k!r} (a quoted option list arrives as ONE argument: split it)')
files = sorted(f for g in args for f in glob.glob(g) if not any(e in os.path.basename(f) for e in excl))
BW, BH, GAP = bed[0], bed[1], gap
ms = []; enf_by = {}; blk_by = {}
for f in files:
    t = trimesh.load(f); off = -t.bounds[0]; t.apply_translation(off); ms.append((os.path.basename(f)[:-4], t))
    nm0 = os.path.basename(f)[:-4]
    for a_, e_ in enf_for:
        if a_ in nm0: enf_by.setdefault(nm0, []).append(trimesh.load(e_).apply_translation(off))
    for a_, e_ in blk_for:
        if a_ in nm0: blk_by.setdefault(nm0, []).append(trimesh.load(e_).apply_translation(off))
enf_m = [trimesh.load(e).apply_translation(off) for e in enf]
if enf and len(files) != 1: sys.exit('--enforcer needs exactly one object')
ms.sort(key=lambda nt: -nt[1].extents[1])
x = y = GAP; rowh = 0; place = []
for nm, t in ms:
    w, h = t.extents[:2]
    if x + w > BW - GAP: x = GAP; y += rowh + GAP; rowh = 0
    place.append((nm, t, x, y)); x += w + GAP; rowh = max(rowh, h)
if y + rowh > BH - GAP: sys.exit(f'does not fit: needs {y + rowh:.0f} mm depth')
maxx = max(px + t.extents[0] for nm, t, px, py in place); maxy = y + rowh
dx = (BW - maxx) / 2; dy = (BH - maxy) / 2
objs = []; items = []; mcfg = []
for i, (nm, t, px, py) in enumerate(place, 1):
    parts = [(nm, t, 'ModelPart')] + ([(f'support enforcer {j + 1}', e, 'SupportEnforcer') for j, e in enumerate(enf_m)] if i == 1 else [])
    parts += [(f'support enforcer {nm} {j + 1}', e, 'SupportEnforcer') for j, e in enumerate(enf_by.get(nm, []))]
    parts += [(f'support blocker {nm} {j + 1}', e, 'SupportBlocker') for j, e in enumerate(blk_by.get(nm, []))]
    V = []; Fc = []; vols = []; nv = 0; nf = 0
    for pn, pm, pt in parts:
        V.append(pm.vertices); Fc.append(pm.faces + nv)
        vols.append(f'<volume firstid="{nf}" lastid="{nf + len(pm.faces) - 1}"><metadata type="volume" key="name" value="{pn}"/>'
                    f'<metadata type="volume" key="volume_type" value="{pt}"/></volume>')
        nv += len(pm.vertices); nf += len(pm.faces)
    V = np.vstack(V); Fc = np.vstack(Fc)
    vs = ''.join(f'<vertex x="{a:.5f}" y="{b:.5f}" z="{c:.5f}"/>' for a, b, c in V)
    fs = ''.join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in Fc)
    objs.append(f'<object id="{i}" type="model"><mesh><vertices>{vs}</vertices><triangles>{fs}</triangles></mesh></object>')
    items.append(f'<item objectid="{i}" transform="1 0 0 0 1 0 0 0 1 {px + dx:.4f} {py + dy:.4f} 0" printable="1"/>')
    oset = ''.join(f'<metadata type="object" key="{k}" value="{v}"/>' for a, k, v in objset if a in nm)
    mcfg.append(f'<object id="{i}" instances_count="1"><metadata type="object" key="name" value="{nm}"/>' + oset + ''.join(vols) + '</object>')
model = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
         'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:slic3rpe="http://schemas.slic3r.org/3mf/2017/06">'
         '<metadata name="slic3rpe:Version3mf">1</metadata><resources>' + ''.join(objs) + '</resources><build>' + ''.join(items) + '</build></model>')
lines = []
for l in open(cfg).read().splitlines():
    if '=' in l and not l.startswith('#'):
        k = l.split('=', 1)[0].strip()
        if k in sets: l = f'{k} = {sets.pop(k)}'
        lines.append('; ' + l)
for k, v in sets.items(): print(f'build3mf: WARNING {k} is not in {cfg}; added anyway (typo?)', file=sys.stderr); lines.append(f'; {k} = {v}')
z = zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED)
z.writestr('[Content_Types].xml', '<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
z.writestr('_rels/.rels', '<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
z.writestr('3D/3dmodel.model', model)
z.writestr('Metadata/Slic3r_PE.config', '; generated by build3mf.py\n' + '\n'.join(lines) + '\n')
z.writestr('Metadata/Slic3r_PE_model.config', '<?xml version="1.0" encoding="utf-8"?>\n<config>' + ''.join(mcfg) + '</config>')
if m600:
    codes = ''.join(f'<code print_z="{zz}" type="0" extruder="1" color="#FFFFFF" extra="" gcode="M600"/>' for zz in m600)
    z.writestr('Metadata/Prusa_Slicer_custom_gcode_per_print_z.xml',
               f'<?xml version="1.0" encoding="utf-8"?>\n<custom_gcodes_per_print_z>{codes}<mode value="SingleExtruder"/></custom_gcodes_per_print_z>')
z.close(); print('wrote', os.path.basename(out), len(place), 'objects; layout', round(maxx), 'x', round(maxy), 'mm')
