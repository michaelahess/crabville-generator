// Crabville Generator: the planner page. Plan view (SVG, tank coordinates in mm, y = back) + 3D view
// (three.js, z up) + build panel. Piece frames come from the catalog (index.json): a stacked piece sits on its
// parent's pad at (cx, cy, z) in the parent's frame, with the parent's rotation.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { openTunnelEditor } from './tunnels.js';
import { openImport } from './import.js';

const $ = (s) => document.querySelector(s);
const NS = 'http://www.w3.org/2000/svg';
let CAT = null, MODS = {}, SET = { printers: [], profiles: [] };
let S = { name: '', tank: { w: 762, d: 305, inW: 750, inD: 293 }, pieces: [], pins: { on: true, d: 7.9 }, colour: '#ff8000', finish: true, v: 2 };
let sel = null, seq = 1, currentJob = null, pollT = null;

// ---------- geometry helpers ----------
const rad = (deg) => deg * Math.PI / 180;
function rotp([x, y], deg) { const c = Math.cos(rad(deg)), s = Math.sin(rad(deg)); return [x * c - y * s, x * s + y * c]; }
function byUid(u) { return S.pieces.find((p) => p.uid === u); }
function children(p) { return S.pieces.filter((q) => q.parent === p.uid); }
// "Finish": every pad left empty gets a finish cap (F_S/F_M/F_L) in the texture and variation of the piece below it.
function autoFinish() {
  if (!S.finish) return [];
  const out = [];
  for (const p of S.pieces) {
    const m = MODS[p.id]; if (!m) continue;
    m.pads.forEach((pad, i) => {
      const id = 'F_' + pad[0];
      if (MODS[id] && !S.pieces.some((q) => q.parent === p.uid && q.pad === i))
        out.push({ uid: 'f_' + p.uid + '_' + i, id, style: p.style, var: p.var || 0, parent: p.uid, pad: i, auto: true });
    });
  }
  return out;
}
function allPieces() { return S.pieces.concat(autoFinish()); }
function untested(p) { const m = MODS[p.id] || {}; return +p.var || (p.style !== m.style && m.kind !== 'finish') || !!(p.tunnels && p.tunnels.length); }
function xf(p) {   // world transform of a piece: {x, y, z, rot}
  if (!p.parent) return { x: p.x, y: p.y, z: 0, rot: p.rot || 0 };
  const par = byUid(p.parent), t = xf(par), pad = MODS[par.id].pads[p.pad];
  const [dx, dy] = rotp([pad[1], pad[2]], t.rot);
  return { x: t.x + dx, y: t.y + dy, z: t.z + pad[3], rot: t.rot };
}
function depth(p) { return p.parent ? 1 + depth(byUid(p.parent)) : 0; }
function localOutline(m) {   // footprint outline in the module's own frame
  if (m.seat) return CAT.footprints[m.seat].outline;
  let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
  for (const b of Object.values(m.parts)) { x0 = Math.min(x0, b[0]); y0 = Math.min(y0, b[1]); x1 = Math.max(x1, b[3]); y1 = Math.max(y1, b[4]); }
  const r = Math.min(18, (x1 - x0) / 5, (y1 - y0) / 5), pts = [];   // rounded rectangle
  const corners = [[x1 - r, y1 - r, 0], [x0 + r, y1 - r, 90], [x0 + r, y0 + r, 180], [x1 - r, y0 + r, 270]];
  for (const [cx, cy, a0] of corners) for (let a = 0; a <= 90; a += 15) pts.push([cx + r * Math.cos(rad(a0 + a)), cy + r * Math.sin(rad(a0 + a))]);
  return pts;
}
function worldPts(pts, t, off = [0, 0]) { return pts.map(([x, y]) => { const [a, b] = rotp([x + off[0], y + off[1]], t.rot); return [t.x + a, t.y + b]; }); }
function hull(pts) {
  const P = pts.slice().sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const cr = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lo = [], up = [];
  for (const p of P) { while (lo.length >= 2 && cr(lo[lo.length - 2], lo[lo.length - 1], p) <= 0) lo.pop(); lo.push(p); }
  for (const p of P.reverse()) { while (up.length >= 2 && cr(up[up.length - 2], up[up.length - 1], p) <= 0) up.pop(); up.push(p); }
  return lo.slice(0, -1).concat(up.slice(0, -1));
}
function overlap(A, B) {   // SAT on convex polygons
  for (const P of [A, B]) for (let i = 0; i < P.length; i++) {
    const [x1, y1] = P[i], [x2, y2] = P[(i + 1) % P.length], nx = y1 - y2, ny = x2 - x1;
    let a0 = 1e9, a1 = -1e9, b0 = 1e9, b1 = -1e9;
    for (const [x, y] of A) { const v = x * nx + y * ny; a0 = Math.min(a0, v); a1 = Math.max(a1, v); }
    for (const [x, y] of B) { const v = x * nx + y * ny; b0 = Math.min(b0, v); b1 = Math.max(b1, v); }
    if (a1 <= b0 || b1 <= a0) return false;
  }
  return true;
}

// ---------- catalog ----------
async function loadCatalog() {
  const r = await fetch('/catalog/index.json');
  if (!r.ok) { $('#catalog').innerHTML = '<p class="state-failed">No catalog yet. <button id="rebuildCat">Build the catalog</button> (about 1 min)</p>'; $('#rebuildCat').onclick = rebuildCatalog; return false; }
  CAT = await r.json();
  MODS = Object.fromEntries(CAT.modules.concat(CAT.hidden || []).map((m) => [m.id, m]));
  S.tank.w = CAT.tank.w; S.tank.d = CAT.tank.d;
  if (!localStorage.getItem('crabLayout') && CAT.tank.inW) { S.tank.inW = CAT.tank.inW; S.tank.inD = CAT.tank.inD; }
  $('#tankNote').textContent = `${CAT.tank.name}: outside ${CAT.tank.w} x ${CAT.tank.d} mm; measure the inside`;
  const box = $('#catalog'); box.innerHTML = '';
  for (const m of CAT.modules) {
    const d = document.createElement('div'); d.className = 'card';
    const sz = Object.values(m.parts).reduce((a, b) => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[3]), Math.max(a[3], b[4]), Math.max(a[4], b[5])], [1e9, 1e9, -1e9, -1e9, 0]);
    const pads = m.pads.map((p) => `${p[0]}${p[4] === 'flat' ? ' (flat)' : ''}`).join(', ');
    const est = m.est ? ` · about ${m.est.grams} g, ${m.est.time}` : '';
    const vbadge = m.origin === 'user' ? `<span class="badge user">yours</span>${m.verify === 'warn' ? '<span class="badge warn">check warnings</span>' : m.verify === 'fail' ? '<span class="badge fail">not stackable</span>' : ''}` : '';
    d.innerHTML = `${m.thumb_url ? `<img class="thumb" src="${m.thumb_url}" alt="${esc(m.name)}" loading="lazy">` : ''}<b>${esc(m.name)}</b>${vbadge}${m.split ? '<span class="badge two">two parts</span>' : ''}${m.origin === 'user' ? '' : `<span class="badge">${m.style}</span>`}
      <div class="meta">${m.kind === 'base' ? 'base (floor)' : 'stacks on an ' + m.seat + ' pad'}${m.seat && m.kind === 'base' ? ' · ' + m.seat + ' bottom' : ''} · ${Math.round(sz[2] - sz[0])} x ${Math.round(sz[3] - sz[1])} x ${Math.round(sz[4])} mm${pads ? ' · pads: ' + pads : ''}${est}</div>
      <details class="desc"><summary>Description</summary>${esc(m.desc)}</details>`;
    if (m.kind === 'base') { const b = document.createElement('button'); b.textContent = 'Add to tank'; b.onclick = () => addBase(m.id); d.appendChild(b); }
    box.appendChild(d);
  }
  return true;
}
async function rebuildCatalog() {
  const r = await (await fetch('/api/catalog/rebuild', { method: 'POST', body: '{}' })).json();
  watchJob(r.job);
}

// ---------- editing ----------
function addBase(id) {
  const m = MODS[id], o = localOutline(m);
  const w = Math.max(...o.map((p) => p[0])) - Math.min(...o.map((p) => p[0]));
  // first free spot along the tank, left to right
  let x = w / 2 + 5;
  for (let tries = 0; tries < 40; tries++) {
    const t = { x, y: S.tank.inD / 2, rot: 0 }, poly = hull(worldPts(o, t));
    if (!S.pieces.filter((p) => !p.parent).some((q) => overlap(poly, hull(worldPts(localOutline(MODS[q.id]), xf(q)))))) break;
    x += 20;
  }
  const p = { uid: 'p' + seq++, id, style: m.style, var: 0, x: Math.round(x), y: Math.round(S.tank.inD / 2), rot: 0, parent: null, pad: null };
  S.pieces.push(p); sel = p.uid; changed();
}
function addChild(parent, padIdx, id) {
  const m = MODS[id];
  const p = { uid: 'p' + seq++, id, style: m.style, var: 0, parent: parent.uid, pad: padIdx };
  S.pieces.push(p); sel = p.uid; changed();
}
function removePiece(p) {
  for (const c of children(p)) removePiece(c);
  S.pieces = S.pieces.filter((q) => q.uid !== p.uid);
  if (sel === p.uid) sel = null;
}
function changed() { localStorage.setItem('crabLayout', JSON.stringify(S)); drawPlan(); draw3d(); drawSel(); drawSummary(); }

// ---------- plan (SVG) ----------
const svg = $('#plan');
function svgPt(ev) { const pt = svg.createSVGPoint(); pt.x = ev.clientX; pt.y = ev.clientY; const q = pt.matrixTransform(svg.getScreenCTM().inverse()); return [q.x, S.tank.d - q.y]; }
function el(tag, attrs, parent) { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (parent) parent.appendChild(e); return e; }
function ptsAttr(pts) { return pts.map(([x, y]) => `${x.toFixed(1)},${(S.tank.d - y).toFixed(1)}`).join(' '); }   // flip y: front at the bottom
let drag = null;
function drawPlan() {
  const T = S.tank, mx = 30;
  svg.setAttribute('viewBox', `${-mx} ${-mx} ${T.w + 2 * mx} ${T.d + 2 * mx}`);
  svg.innerHTML = '';
  // inside rectangle is centred in the outside one; plan coordinates are inside-tank mm from the inside front-left corner
  const ox = (T.w - T.inW) / 2, oy = (T.d - T.inD) / 2;
  el('rect', { x: -ox, y: oy, width: T.w, height: T.d, class: 'tankOut' }, svg);
  el('rect', { x: 0, y: T.d - T.inD, width: T.inW, height: T.inD, class: 'tank' }, svg);
  const tx = el('text', { x: T.inW / 2, y: T.d + 20, class: 'lbl small', 'text-anchor': 'middle' }, svg); tx.textContent = 'front glass';
  const bad = problems().badSet;
  const order = S.pieces.slice().sort((a, b) => depth(a) - depth(b));
  for (const p of order) {
    const m = MODS[p.id]; if (!m) continue;
    const t = xf(p);
    const g = el('g', { class: 'piece' + (p.parent ? ' child' : '') + (sel === p.uid ? ' sel' : '') + (bad.has(p.uid) ? ' bad' : '') }, svg);
    const shade = p.style === 'smooth' ? [168, 159, 148] : [201, 160, 110], k = 1 - 0.13 * depth(p);
    el('polygon', { points: ptsAttr(worldPts(localOutline(m), t)), fill: `rgb(${shade.map((v) => Math.round(v * k * 0.75)).join(',')})` }, g);
    for (const [i, pad] of m.pads.entries()) {
      const used = S.pieces.some((q) => q.parent === p.uid && q.pad === i), fin = !used && S.finish && MODS['F_' + pad[0]];
      const pp = el('polygon', { points: ptsAttr(worldPts(CAT.footprints[pad[0]].outline, t, [pad[1], pad[2]])), class: 'pad' + (used ? ' used' : '') + (fin ? ' fin' : '') }, g);
      pp.addEventListener('click', (ev) => { ev.stopPropagation(); padMenu(ev, p, i); });
      const tt = el('title', {}, pp); tt.textContent = `${pad[0]} pad at ${pad[3]} mm: ${fin ? 'gets a finish cap; ' : ''}click to stack a piece`;
    }
    const lb = el('text', { x: t.x, y: S.tank.d - t.y + (p.parent ? 14 : 0), class: 'lbl', 'text-anchor': 'middle' }, svg);
    lb.textContent = p.id + (p.style !== m.style ? '·' + p.style[0] : '') + (+p.var ? ' s' + p.var : '');
    g.addEventListener('pointerdown', (ev) => {
      if (ev.target.classList.contains('pad')) { ev.stopPropagation(); return; }   // let the pad's click through (no redraw)
      ev.stopPropagation(); sel = p.uid; hidePad();
      let root = p; while (root.parent) root = byUid(root.parent);
      if (!p.parent) { const [x, y] = svgPt(ev); drag = { p: root, dx: root.x - x, dy: root.y - y }; svg.setPointerCapture(ev.pointerId); }
      drawPlan(); drawSel(); draw3d();
    });
  }
  const w = problems();
  $('#warnings').innerHTML = w.msgs.map((m) => `<div class="bad">⚠ ${m}</div>`).join('');
}
svg.addEventListener('pointermove', (ev) => { if (!drag) return; const [x, y] = svgPt(ev); drag.p.x = Math.round(x + drag.dx); drag.p.y = Math.round(y + drag.dy); drawPlan(); draw3d(); });
svg.addEventListener('pointerup', () => { if (drag) { drag = null; changed(); } });
svg.addEventListener('pointerdown', () => { sel = null; hidePad(); drawPlan(); drawSel(); draw3d(); });
function problems() {
  const msgs = [], badSet = new Set();
  const bases = S.pieces.filter((p) => !p.parent);
  const polys = bases.map((p) => hull(worldPts(localOutline(MODS[p.id]), xf(p))));
  for (let i = 0; i < bases.length; i++) {
    if (polys[i].some(([x, y]) => x < 0 || y < 0 || x > S.tank.inW || y > S.tank.inD)) { msgs.push(`${bases[i].id} sticks out of the tank`); badSet.add(bases[i].uid); }
    for (let j = i + 1; j < bases.length; j++) if (overlap(polys[i], polys[j])) { msgs.push(`${bases[i].id} and ${bases[j].id} overlap`); badSet.add(bases[i].uid); badSet.add(bases[j].uid); }
  }
  return { msgs, badSet };
}
function padMenu(ev, parent, i) {
  const pad = MODS[parent.id].pads[i], fits = CAT.modules.filter((m) => m.seat === pad[0] && m.id !== parent.id);
  const box = $('#padMenu');
  box.innerHTML = `<div class="hint">${pad[0]} pad on ${parent.id} (${pad[4]}, ${pad[3]} mm up)</div>` + (fits.length ? '' : '<div class="hint">No piece fits this pad yet.</div>');
  for (const m of fits) { const b = document.createElement('button'); b.textContent = `${m.name}${m.split ? ' (two parts)' : ''}`; b.onclick = () => { hidePad(); addChild(parent, i, m.id); }; box.appendChild(b); }
  const c = document.createElement('button'); c.textContent = 'Cancel'; c.onclick = hidePad; box.appendChild(c);
  box.style.left = Math.min(ev.clientX, innerWidth - 260) + 'px'; box.style.top = Math.min(ev.clientY, innerHeight - 220) + 'px';
  box.classList.remove('hidden');
}
function hidePad() { $('#padMenu').classList.add('hidden'); }
document.addEventListener('keydown', (ev) => {
  if (!sel || document.getElementById('tEd') || /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) return;
  const p = byUid(sel); if (!p) return;
  let root = p; while (root.parent) root = byUid(root.parent);
  const k = ev.key;
  if (k === '[' || k === ']') root.rot = ((root.rot || 0) + (k === ']' ? -15 : 15) + 360) % 360;
  else if (k.startsWith('Arrow')) { const d = 5; root.x += k === 'ArrowRight' ? d : k === 'ArrowLeft' ? -d : 0; root.y += k === 'ArrowUp' ? d : k === 'ArrowDown' ? -d : 0; }
  else if (k === 'Delete' || k === 'Backspace') removePiece(p);
  else return;
  ev.preventDefault(); changed();
});

// ---------- selection panel ----------
function drawSel() {
  const box = $('#selPanel'), p = sel && byUid(sel);
  if (!p) { box.innerHTML = '<h2>Selected piece</h2><p class="hint">Click a piece in the plan.</p>'; return; }
  const m = MODS[p.id], t = xf(p);
  box.innerHTML = `<h2>${esc(m.name)}</h2>
    <div class="row hint">${p.parent ? `on ${byUid(p.parent).id}'s ${MODS[byUid(p.parent).id].pads[p.pad][0]} pad, ${t.z} mm up` : `at ${Math.round(t.x)}, ${Math.round(t.y)} mm, turned ${t.rot}°`}</div>
    ${m.origin === 'user' ? `<div class="row hint">Your own piece${m.lineage && m.lineage.base ? ` (a variation of ${esc(m.lineage.base)})` : ''}. Verification: ${m.verify || 'n/a'}.${m.supports === 'auto' ? ' Supports: automatic.' : ''}</div>` : `
    <div class="row"><label>texture <select id="sStyle">${CAT.styles.map((s) => `<option ${s === p.style ? 'selected' : ''}>${s}</option>`).join('')}</select></label>${p.style !== m.style ? '<span class="untested">not the tested texture</span>' : ''}</div>
    <div class="row"><label>variation <input id="sVar" type="number" min="0" max="9999" value="${p.var}"></label><button id="sRand">random</button>
      <div class="${+p.var ? 'untested' : 'hint'}">${+p.var ? 'Untested variation: same design, different random details. Check the slice before printing.' : '0 = the tested design.'}</div></div>`}
    ${p.parent ? '' : '<div class="row"><button id="sRotL">⟲ 15°</button> <button id="sRotR">⟳ 15°</button></div>'}
    ${m.origin === 'user' || m.kind === 'finish' ? '' : `<div class="row"><button id="sTun">Draw tunnels${p.tunnels && p.tunnels.length ? ` (${p.tunnels.length})` : ''}</button>
      ${p.tunnels && p.tunnels.length ? '<div class="untested">Drawn tunnels: untested design. Use Preview in the editor and check the slice.</div>' : ''}</div>`}
    ${m.kind === 'finish' ? '' : `<div class="row"><button id="sExp" title="Full-resolution model as 3MF and STL, to change in a slicer or CAD and import back">Download model…</button>
      ${m.origin === 'user' ? '' : '<button id="sSave" title="Keep this variation as a piece of its own, with a new ID">Save as new piece…</button>'}</div>`}
    <div class="row"><button id="sDel">Remove${children(p).length ? ' (and what sits on it)' : ''}</button></div>
    <div class="row hint">${esc(m.desc)}</div>`;
  if ($('#sStyle')) { $('#sStyle').onchange = (e) => { p.style = e.target.value; changed(); };
    $('#sVar').onchange = (e) => { p.var = Math.max(0, parseInt(e.target.value) || 0); changed(); };
    $('#sRand').onclick = () => { p.var = 1 + Math.floor(Math.random() * 999); changed(); }; }
  if ($('#sExp')) $('#sExp').onclick = () => exportPiece(p, false);
  if ($('#sSave')) $('#sSave').onclick = () => exportPiece(p, true);
  if (!p.parent) { $('#sRotL').onclick = () => { p.rot = ((p.rot || 0) + 15) % 360; changed(); }; $('#sRotR').onclick = () => { p.rot = ((p.rot || 0) + 345) % 360; changed(); }; }
  $('#sDel').onclick = () => { removePiece(p); changed(); };
  if ($('#sTun')) $('#sTun').onclick = () => openTunnelEditor(p, MODS[p.id], MODS[p.id].preview_url, (tun) => {
    if (tun.length) p.tunnels = tun; else delete p.tunnels;
    changed();
  });
}

// ---------- 3D ----------
const view = $('#view3d');
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(devicePixelRatio);
view.appendChild(renderer.domElement);
const scene = new THREE.Scene(); scene.background = new THREE.Color(0x151617);
const camera = new THREE.PerspectiveCamera(40, 1, 5, 6000); camera.up.set(0, 0, 1);
const controls = new OrbitControls(camera, renderer.domElement);
scene.add(new THREE.HemisphereLight(0xfff4e6, 0x30281f, 1.6));
const sun = new THREE.DirectionalLight(0xffffff, 2.2); sun.position.set(-300, -500, 700); scene.add(sun);
const world = new THREE.Group(); scene.add(world);
const tankGroup = new THREE.Group(); scene.add(tankGroup);
const GEO = {}, loader = new GLTFLoader();
function loadGeo(id) {
  if (!GEO[id]) GEO[id] = new Promise((res, rej) => loader.load(MODS[id].preview_url, (g) => {
    const parts = [];
    g.scene.traverse((o) => { if (o.isMesh) { o.geometry.computeVertexNormals(); parts.push({ name: o.name, geo: o.geometry }); } });
    res(parts);
  }, undefined, rej));
  return GEO[id];
}
function resize() { const w = view.clientWidth, h = view.clientHeight; renderer.setSize(w, h); camera.aspect = w / h; camera.updateProjectionMatrix(); }
addEventListener('resize', resize);
let camSet = false;
function drawTank() {
  tankGroup.clear();
  const T = S.tank, H = 320;
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(T.inW, T.inD), new THREE.MeshStandardMaterial({ color: 0x5a4a38, transparent: true, opacity: 0.55 }));
  floor.position.set(T.inW / 2, T.inD / 2, -0.5); tankGroup.add(floor);
  const box = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(T.inW, T.inD, H)), new THREE.LineBasicMaterial({ color: 0x6f8ea3 }));
  box.position.set(T.inW / 2, T.inD / 2, H / 2); tankGroup.add(box);
  if (!camSet) { camSet = true; controls.target.set(T.inW / 2, T.inD / 2, 40); camera.position.set(T.inW / 2, -T.inD * 1.2, 420); controls.update(); }
}
let drawToken = 0;
async function draw3d() {
  const my = ++drawToken;
  drawTank();
  const groups = [];
  for (const p of allPieces()) {
    if (!MODS[p.id]) continue;
    const parts = await loadGeo(p.id); if (my !== drawToken) return;
    const t = xf(p), g = new THREE.Group();
    for (const pt of parts) {
      const base = p.style === 'smooth' ? 0xa89f94 : 0xc9a06e;
      const mat = new THREE.MeshStandardMaterial({ color: pt.name.includes('lid') ? new THREE.Color(base).multiplyScalar(0.88) : base, roughness: 0.92,
        emissive: sel === p.uid ? 0x553311 : 0x000000 });
      g.add(new THREE.Mesh(pt.geo, mat));
    }
    g.position.set(t.x, t.y, t.z); g.rotation.z = rad(t.rot);
    groups.push(g);
  }
  world.clear(); for (const g of groups) world.add(g);
}
(function loop() { requestAnimationFrame(loop); renderer.render(scene, camera); })();

// ---------- build ----------
function pinCount() { return allPieces().reduce((n, p) => n + (p.parent ? 2 : 0) + (MODS[p.id] && MODS[p.id].split ? 2 : 0), 0); }
function drawSummary() {
  const AP = allPieces(), nf = AP.length - S.pieces.length;
  const n = AP.length, parts = AP.reduce((a, p) => a + (MODS[p.id] ? Object.keys(MODS[p.id].parts).length : 0), 0);
  const est = AP.map((p) => MODS[p.id] && MODS[p.id].est).filter(Boolean);
  const g = est.reduce((a, e) => a + (parseFloat(e.grams) || 0), 0);
  $('#summary').innerHTML = `${n} piece${n === 1 ? '' : 's'}${nf ? ` (${nf} finish cap${nf === 1 ? '' : 's'})` : ''}, ${parts} printed part${parts === 1 ? '' : 's'}` + (S.pins.on ? `, ${pinCount()} pins` : '') +
    (est.length ? `<div class="hint">about ${Math.round(g)} g${est.length < n ? ' (not every piece has an estimate)' : ''}</div>` : '') +
    (AP.some(untested) ? '<div class="untested">Includes untested variations or textures: check each slice.</div>' : '');
  $('#finishOn').checked = !!S.finish; $('#pinsOn').checked = S.pins.on; $('#pinD').value = S.pins.d; $('#colour').value = S.colour;
  $('#tankW').value = S.tank.inW; $('#tankD').value = S.tank.inD;
}
$('#pinsOn').onchange = (e) => { S.pins.on = e.target.checked; changed(); };
$('#finishOn').onchange = (e) => { S.finish = e.target.checked; changed(); };
$('#pinD').onchange = (e) => { S.pins.d = parseFloat(e.target.value) || 7.9; changed(); };
$('#colour').onchange = (e) => { S.colour = e.target.value; changed(); };
$('#tankW').onchange = (e) => { S.tank.inW = Math.min(S.tank.w, Math.max(200, +e.target.value)); camSet = false; changed(); };
$('#tankD').onchange = (e) => { S.tank.inD = Math.min(S.tank.d, Math.max(100, +e.target.value)); camSet = false; changed(); };
$('#buildBtn').onclick = async () => {
  if (!S.pieces.length) return alert('Add some pieces first.');
  $('#buildBtn').disabled = true;
  const j = await api('/api/build', { layout: { ...S, pieces: allPieces(), name: $('#layoutName').value || S.name }, profile: $('#profileSel').value });
  $('#buildBtn').disabled = false;
  if (j.error) return alert(j.error);
  watchJob(j.job);
};
$('#exportLayoutBtn').onclick = async () => {
  if (!S.pieces.length) return alert('Add some pieces first.');
  const j = await api('/api/export-layout', { layout: { ...S, pieces: allPieces(), name: $('#layoutName').value || S.name } });
  if (j.error) return alert(j.error);
  watchJob(j.job);
};
async function exportPiece(p, thenSave) {
  const j = await api('/api/export', { piece: { id: p.id, style: p.style, var: p.var || 0, tunnels: p.tunnels } });
  if (j.error) return alert(j.error);
  exportCtx = { piece: p, save: thenSave };
  watchJob(j.job);
}
let exportCtx = null;
function drawProfiles() {
  const sel = $('#profileSel'), keep = sel.value;
  sel.innerHTML = SET.profiles.map((p) => `<option value="${p.id}">${esc(p.name)} (${p.bed_w}x${p.bed_d})</option>`).join('');
  const first = (SET.printers[0] || {}).profile;
  sel.value = SET.profiles.some((p) => p.id === keep) ? keep : (first || SET.profiles[0].id);
  const pr = SET.printers.filter((x) => x.profile === sel.value).map((x) => x.name);
  $('#profileNote').textContent = SET.printers.length
    ? `Printers on this profile: ${pr.join(', ') || 'none'}. The colour only sets the printer thumbnail.`
    : 'No printer is set up yet: you can still build and download the files. Add printers and print profiles under Settings.';
}
$('#profileSel').onchange = drawProfiles;
function watchJob(id) { currentJob = id; clearTimeout(pollT); poll(); }
function problemsHtml(list) {
  if (!list || !list.length) return '';
  return `<div class="problems">${list.map((c) => `<div class="${c.level === 'fail' ? 'f' : 'w'}">${c.level === 'fail' ? '✗' : '⚠'} ${esc(c.title)}${c.detail ? ` <span class="hint">${esc(c.detail)}</span>` : ''}</div>`).join('')}</div>`;
}
async function poll() {
  if (!currentJob) return;
  const j = await (await fetch('/api/job/' + currentJob)).json();
  const res = j.result || {};
  const label = { build: 'Build', catalog: 'Catalog', export: 'Export', layout3mf: 'Layout export', preview: 'Preview' }[j.kind] || 'Job';
  let h = `<div>${label} <b>${j.id}</b> ${j.name ? '(' + esc(j.name) + ')' : ''}: <span class="state-${j.state}">${j.state}</span>${j.queue_ahead ? ` · ${j.queue_ahead} ahead` : ''}</div>`;
  if (res.error) h += `<div class="state-failed">${esc(res.error)}</div>`;
  const targets = SET.printers.filter((x) => !res.profile || x.profile === res.profile);
  for (const c of res.checks || []) if (c.problems.length) h += `<div class="problems"><b>${esc(c.piece)}</b>${problemsHtml(c.problems)}</div>`;
  for (const pl of res.plates || []) {
    const ups = (j.uploads || {})[pl.file] || [];
    h += `<div class="plate"><b>${esc((pl.file || pl.three_mf).replace(/\.(bgcode|gcode|3mf)$/, ''))}</b><br>${pl.parts.map(esc).join(', ')}${pl.turned.length ? ' · turned 90°: ' + pl.turned.map(esc).join(', ') : ''}<br>
      ${esc(pl.time)} · ${esc(pl.grams)} g${pl.warnings.length ? `<div class="warn">⚠ ${pl.warnings.map(esc).join('<br>')}</div>` : ''}
      <div><a href="/files/${j.id}/${encodeURIComponent(pl.three_mf)}">3MF</a>${psBtn(j.id, pl.three_mf)}${pl.file ? `<a href="/files/${j.id}/${encodeURIComponent(pl.file)}">${res.ext.slice(1)}</a>` : ''}</div>
      ${ups.map((u) => `<div class="state-done">on ${esc(u.printer)} as ${esc(u.name)}</div>`).join('')}
      ${pl.file ? (targets.length ? `<div class="sendRow"><select data-p="${pl.file}">${targets.map((x) => `<option value="${x.id}">${esc(x.name)}</option>`).join('')}</select><button data-f="${pl.file}">Send</button></div>`
        : '<div class="hint">No printer uses this profile: add one under Settings to send plates.</div>') : '<div class="hint">Not sliced (no slicer found): open the 3MF in your slicer.</div>'}</div>`;
  }
  if ((j.kind === 'export' || j.kind === 'layout3mf') && j.state === 'done') {
    h += `<div class="plate">${(res.files || []).map((f) => `<div><a href="/files/${j.id}/${encodeURIComponent(f)}">${esc(f)}</a>${f.endsWith('.3mf') ? psBtn(j.id, f) : ''}</div>`).join('')}</div>`;
    if (j.kind === 'export') {
      h += problemsHtml(res.problems) + `<div class="hint">Assembled orientation, millimetres, bottom at z = 0. After changing it, use Import a model.</div>`;
      h += `<div class="row"><input id="newName" placeholder="name for a new piece" size="22"> <button id="saveNew">Save as new piece</button></div>`;
    }
  }
  if (j.kind === 'catalog' && j.state === 'done') { h += '<div class="state-done">Catalog rebuilt.</div>'; loadCatalog().then(() => changed()); }
  h += `<div class="log">${esc((j.log || []).slice(-40).join('\n'))}</div>`;
  $('#jobView').innerHTML = h;
  const lg = $('#jobView .log'); lg.scrollTop = lg.scrollHeight;
  for (const b of $('#jobView').querySelectorAll('button[data-ps]')) b.onclick = () => openInPrusaSlicer(b.dataset.ps, b);
  for (const b of $('#jobView').querySelectorAll('button[data-f]')) b.onclick = () => sendPlate(j.id, b.dataset.f, $('#jobView').querySelector(`select[data-p="${b.dataset.f}"]`).value, b);
  if ($('#saveNew')) {
    if (exportCtx && exportCtx.save && !exportCtx.prompted) { exportCtx.prompted = true; $('#newName').focus(); }
    $('#saveNew').onclick = () => saveAsNew(res.token, $('#newName').value);
  }
  if (j.state === 'queued' || j.state === 'running') pollT = setTimeout(poll, 2500); else loadJobs();
}
// "Open in PrusaSlicer": the browser uploads the 3MF to the Printables slicer import service (documented at
// slicer.printables.com/developers), which keeps it for 30 minutes and returns a prusaslicer:// link that opens it in the app.
const canOpenInPrusaSlicer = () => !/Android|iPhone|iPad|iPod/.test(navigator.userAgent) && !(navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
function psBtn(job, file) {
  return canOpenInPrusaSlicer() ? ` <button class="psBtn" data-ps="/files/${job}/${encodeURIComponent(file)}" title="Uploads this 3MF to slicer.printables.com for 30 minutes and opens it in PrusaSlicer">Open in PrusaSlicer</button>` : '';
}
async function openInPrusaSlicer(url, btn) {
  if (!localStorage.getItem('crabPrintablesOk')) {
    if (!confirm('Open in PrusaSlicer works through the Printables slicer service (slicer.printables.com).\n\nThis uploads the 3MF file to their server, where it is kept for 30 minutes so PrusaSlicer can download it. Nothing else is sent.\n\nContinue?')) return;
    localStorage.setItem('crabPrintablesOk', '1');
  }
  const label = btn.textContent; btn.disabled = true; btn.textContent = 'sending…';
  try {
    const name = decodeURIComponent(url.split('/').pop());
    const blob = await (await fetch(url)).blob();
    if (blob.size > 100 * 1024 * 1024) throw new Error('the file is over the 100 MB limit of the service: download the 3MF and open it by hand');
    const fd = new FormData(); fd.append('file', blob, name); fd.append('file_name', name); fd.append('file_source_name', 'Crabville Generator');
    const r = await fetch('https://slicer.printables.com/import', { method: 'POST', headers: { Accept: 'application/json' }, body: fd });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.prusaslicer_url) throw new Error(j.error || 'HTTP ' + r.status);
    const a = document.createElement('a'); a.href = j.prusaslicer_url; document.body.appendChild(a); a.click(); a.remove();
  } catch (e) { alert('Could not open in PrusaSlicer: ' + e.message + '\n\nDownload the 3MF and open it in PrusaSlicer instead.'); }
  btn.disabled = false; btn.textContent = label;
}
async function saveAsNew(token, name) {
  if (!name.trim()) return alert('Give the new piece a name.');
  const r = await api('/api/library/from-export', { export: token, options: { name } });
  if (!r.ok) return alert(r.error || 'could not save');
  await loadCatalog();
  const bad = (r.problems || []).length;
  const swap = exportCtx && exportCtx.piece && confirm(`Saved "${r.piece.name}" (${r.piece.id}).${bad ? '\n\nSome checks did not pass: ' + r.problems.map((x) => x.title).join('; ') + '\n' : ''}\nUse it in this layout in place of ${exportCtx.piece.id}?`);
  if (swap) { const p = exportCtx.piece; p.id = r.piece.id; p.style = r.piece.style; p.var = 0; delete p.tunnels; }
  else if (bad) alert('Saved, with notes: ' + r.problems.map((x) => x.title).join('; '));
  exportCtx = null; changed();
}
async function sendPlate(job, file, printer, btn) {
  const pr = SET.printers.find((x) => x.id === printer);
  if (!confirm(`Send ${file} to ${pr ? pr.name : 'the printer'}?\n\nIt is uploaded and NOT started. Check the plate and filament on the printer before you print it.`)) return;
  btn.disabled = true; btn.textContent = 'sending…';
  const r = await api('/api/upload', { job, file, printer });
  if (!r.ok) { alert('Upload failed: ' + (r.error || 'unknown error')); btn.disabled = false; btn.textContent = 'Send'; return; }
  poll();
}
async function loadJobs() {
  const js = await (await fetch('/api/jobs')).json();
  $('#jobs').innerHTML = js.map((j) => `<div data-j="${j.id}"><span class="state-${j.state}">●</span> ${j.id} ${j.kind === 'catalog' ? '(catalog)' : j.kind === 'export' ? '(export) ' + esc(j.name || '') : esc(j.name || '')}</div>`).join('') || '<div class="hint">none yet</div>';
  for (const d of $('#jobs').querySelectorAll('div[data-j]')) d.onclick = () => watchJob(d.dataset.j);
}
$('#importBtn').onclick = () => openImport({ MODS, pieces: () => CAT.modules, onImported: async (piece) => { await loadCatalog(); changed(); } });

// ---------- layouts ----------
async function loadLayouts() {
  const ls = await (await fetch('/api/layouts')).json();
  $('#savedLayouts').innerHTML = '<option value="">Saved layouts…</option>' + ls.map((l, i) => `<option value="${i}">${l.name}</option>`).join('');
  $('#savedLayouts')._data = ls;
}
$('#saveLayout').onclick = async () => {
  const name = $('#layoutName').value.trim(); if (!name) return alert('Give the layout a name.');
  S.name = name;
  const r = await (await fetch('/api/layouts', { method: 'POST', body: JSON.stringify(S) })).json();
  if (r.error) return alert(r.error); loadLayouts();
};
function useLayout(l) {
  S = Object.assign({ pins: { on: true, d: 7.9 }, colour: '#ff8000', finish: true }, JSON.parse(JSON.stringify(l)));
  const before = (S.pieces || []).length;
  S.pieces = (S.pieces || []).filter((p) => MODS[p.id]);
  let n;   // drop pieces whose parent is gone or whose pad no longer exists (a deleted or replaced piece)
  do { n = S.pieces.length; S.pieces = S.pieces.filter((p) => { if (!p.parent) return true; const par = S.pieces.find((q) => q.uid === p.parent); return par && MODS[par.id].pads[p.pad]; }); } while (n !== S.pieces.length);
  if (S.pieces.length < before) setTimeout(() => alert(`${before - S.pieces.length} piece(s) in this layout no longer exist or no longer fit (deleted, hidden or changed) and were left out.`), 0);
  if (!S.v) { if (S.pins && S.pins.d === 7.7) S.pins.d = 7.9; S.v = 2; }   // 7.7 was the old default (too loose)
  seq = 1 + Math.max(0, ...S.pieces.map((p) => parseInt(p.uid.slice(1)) || 0));
  $('#layoutName').value = S.name || ''; sel = null; camSet = false; changed();
}
$('#loadLayout').onclick = () => { const i = $('#savedLayouts').value; if (i !== '') useLayout($('#savedLayouts')._data[i]); };
$('#deleteLayout').onclick = async () => {
  const i = $('#savedLayouts').value; if (i === '') return;
  const l = $('#savedLayouts')._data[i]; if (!confirm(`Delete the saved layout "${l.name}"?`)) return;
  await fetch('/api/layouts/delete', { method: 'POST', body: JSON.stringify({ name: l.name }) }); loadLayouts();
};
$('#newLayout').onclick = () => { if (S.pieces.length && !confirm('Clear the tank?')) return; S.pieces = []; S.name = ''; $('#layoutName').value = ''; sel = null; changed(); };

// ---------- start ----------
(async () => {
  resize();
  try { SET = await (await fetch('/api/settings')).json(); } catch (e) { /* keep defaults */ }
  drawProfiles();
  const ok = await loadCatalog();
  const saved = localStorage.getItem('crabLayout');
  if (ok && saved) { try { useLayout(JSON.parse(saved)); } catch (e) { changed(); } } else if (ok) changed();
  loadLayouts(); loadJobs();
})();
