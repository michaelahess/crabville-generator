// Crab Village tunnel painter: draw tunnels into one placed piece on a cut-away view.
// A height slider cuts the piece open at a level; drawing on that cut lays the tunnel floor at that level.
// Changing the level and drawing on continues the same tunnel, ramping between levels. Each tunnel has a width
// and a style for each end; an end drawn outside the rock is an opening, an end inside the rock is a dead end.
// Tunnels are stored on the piece as [{w, pts: [[x, y, z], ...], ends: [style, style], marks: [stroke starts]}]
// in the piece's own frame (the generator's coordinates).
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

const END_STYLES = [['cave', 'cave mouth (rounded, supports)'], ['arch', 'plain arch (no supports)'], ['shaft', 'shaft straight up out the top']];
const COLS = [0x4fc3f7, 0xffb74d, 0xba68c8, 0x81c784, 0xf06292, 0xfff176, 0x4db6ac, 0xff8a65];
const CUT_ABOVE = 6;          // the view is cut this far above the drawing level (so the drawn floor shows)
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

function rdp(pts, eps) {        // Ramer-Douglas-Peucker in plan (x, y)
  if (pts.length < 3) return pts;
  const [a, b] = [pts[0], pts[pts.length - 1]];
  const dx = b[0] - a[0], dy = b[1] - a[1], L = Math.hypot(dx, dy) || 1e-9;
  let imax = 0, dmax = 0;
  for (let i = 1; i < pts.length - 1; i++) {
    const d = Math.abs(dy * pts[i][0] - dx * pts[i][1] + b[0] * a[1] - b[1] * a[0]) / L;
    if (d > dmax) { dmax = d; imax = i; }
  }
  if (dmax <= eps) return [a, b];
  return rdp(pts.slice(0, imax + 1), eps).slice(0, -1).concat(rdp(pts.slice(imax), eps));
}

export function openTunnelEditor(piece, mod, glbUrl, onDone) {
  const T = JSON.parse(JSON.stringify(piece.tunnels || []));
  for (const t of T) { t.marks = t.marks || [0]; t.ends = t.ends || ['cave', 'cave']; }
  let cur = T.length ? 0 : -1, level = 10, drawing = null, previewInfo = null;
  const bb = Object.values(mod.parts).reduce((a, b) => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.min(a[2], b[2]), Math.max(a[3], b[3]), Math.max(a[4], b[4]), Math.max(a[5], b[5])], [1e9, 1e9, 1e9, -1e9, -1e9, -1e9]);
  const top = bb[5];

  const ov = document.createElement('div'); ov.id = 'tEd';
  ov.innerHTML = `<div class="tMain"><div id="tView"></div>
      <div class="tLevel"><b>Drawing level</b> <input type="range" id="tZ" min="0" max="${Math.floor(top - 8)}" step="0.5" value="${level}">
        <input type="number" id="tZn" min="0" max="${Math.floor(top - 8)}" step="0.5" value="${level}"> mm (tunnel floor)
        <label><input type="checkbox" id="tDraw" checked> draw (off = orbit with the left button)</label>
        <label><input type="checkbox" id="tTube" checked> show tunnel tubes (off = centre lines only)</label></div></div>
    <div class="tSide">
      <h2>Tunnels: ${esc(mod.name)}</h2>
      <p class="hint">The piece is cut open a little above the drawing level. Drag on it to draw the selected tunnel's floor at that level
        (right-drag orbits, wheel zooms). Change the level and draw again to carry on: the tunnel ramps between levels.
        Start or finish a stroke outside the rock to make an opening there; an end inside the rock is a dead end.
        Crossing another tunnel joins it. Press Preview to see the real result.</p>
      <div class="row"><button id="tNew">New tunnel</button></div>
      <div id="tList"></div>
      <div class="row"><button id="tPrev" class="primary">Preview</button> <span id="tPrevState" class="hint"></span></div>
      <div id="tWarn"></div>
      <div class="row tBtns"><button id="tDone" class="primary">Done</button> <button id="tCancel">Cancel</button></div>
    </div>`;
  document.body.appendChild(ov);
  const $ = (s) => ov.querySelector(s);

  // ---- 3D ----
  const view = $('#tView');
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(devicePixelRatio); renderer.localClippingEnabled = true;
  view.appendChild(renderer.domElement);
  const scene = new THREE.Scene(); scene.background = new THREE.Color(0x151617);
  const camera = new THREE.PerspectiveCamera(40, 1, 2, 4000); camera.up.set(0, 0, 1);
  const controls = new OrbitControls(camera, renderer.domElement);
  const cx = (bb[0] + bb[3]) / 2, cy = (bb[1] + bb[4]) / 2, span = Math.max(bb[3] - bb[0], bb[4] - bb[1]);
  controls.target.set(cx, cy, top * 0.3); camera.position.set(cx, cy - span * 1.1, top + span * 0.9); controls.update();
  scene.add(new THREE.HemisphereLight(0xfff4e6, 0x30281f, 1.7));
  const sun = new THREE.DirectionalLight(0xffffff, 2.0); sun.position.set(-200, -400, 600); scene.add(sun);
  const clip = new THREE.Plane(new THREE.Vector3(0, 0, -1), level + CUT_ABOVE);
  const frontMat = new THREE.MeshStandardMaterial({ color: 0xc9a06e, roughness: 0.92, side: THREE.FrontSide, clippingPlanes: [clip] });
  const backMat = new THREE.MeshBasicMaterial({ color: 0x4a3626, side: THREE.BackSide, clippingPlanes: [clip] });   // cut faces read as solid rock
  const rock = new THREE.Group(); scene.add(rock);
  const loader = new GLTFLoader();
  function loadRock(url) {
    return new Promise((res, rej) => loader.load(url, (g) => {
      rock.clear();
      g.scene.traverse((o) => { if (o.isMesh) { o.geometry.computeVertexNormals(); rock.add(new THREE.Mesh(o.geometry, frontMat), new THREE.Mesh(o.geometry, backMat)); } });
      res();
    }, undefined, rej));
  }
  loadRock(glbUrl);
  const plane = new THREE.Mesh(new THREE.PlaneGeometry(bb[3] - bb[0] + 40, bb[4] - bb[1] + 40),
    new THREE.MeshBasicMaterial({ color: 0x6fb3ff, transparent: true, opacity: 0.10, depthWrite: false, side: THREE.DoubleSide }));
  plane.position.set(cx, cy, level); scene.add(plane);
  const grid = new THREE.GridHelper(Math.ceil((span + 40) / 10) * 10, Math.ceil((span + 40) / 10), 0x3c5a78, 0x2a3a4a);
  grid.rotation.x = Math.PI / 2; grid.position.set(cx, cy, level + 0.05); grid.material.transparent = true; grid.material.opacity = 0.35; scene.add(grid);
  const strokes = new THREE.Group(); scene.add(strokes);

  function setLevel(z) {
    level = Math.max(0, Math.min(top - 8, +z || 0));
    clip.constant = level + CUT_ABOVE; plane.position.z = level; grid.position.z = level + 0.05;
    $('#tZ').value = level; $('#tZn').value = level;
  }
  function drawStrokes() {
    strokes.clear();
    T.forEach((t, i) => {
      if (!t.pts.length) return;
      const col = COLS[i % COLS.length], on = i === cur;
      const P = t.pts.map((q) => new THREE.Vector3(q[0], q[1], q[2] + t.w * 0.45));
      if (P.length >= 2 && $('#tTube').checked) {
        const curve = new THREE.CatmullRomCurve3(P, false, 'catmullrom', 0.1);
        const tube = new THREE.Mesh(new THREE.TubeGeometry(curve, Math.max(8, P.length * 6), t.w / 2, 12, false),
          new THREE.MeshBasicMaterial({ color: col, transparent: true, opacity: on ? 0.55 : 0.3, depthTest: false }));
        tube.renderOrder = 2; strokes.add(tube);
      }
      if (P.length >= 2) {
        const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(t.pts.map((q) => new THREE.Vector3(q[0], q[1], q[2] + 0.3))),
          new THREE.LineBasicMaterial({ color: col, depthTest: false }));
        line.renderOrder = 3; strokes.add(line);
      }
      const info = previewInfo && previewInfo[i];
      [0, t.pts.length - 1].forEach((k, e) => {
        const q = t.pts[k], open = info ? info.open && info.open[e] : null;
        const s = new THREE.Mesh(new THREE.SphereGeometry(on ? 3.2 : 2.4, 16, 12),
          new THREE.MeshBasicMaterial({ color: open === null ? 0xffffff : open ? 0x66ff88 : 0xff6655, depthTest: false }));
        s.position.set(q[0], q[1], q[2] + 0.5); s.renderOrder = 4; strokes.add(s);
      });
    });
  }
  function resize() { const w = view.clientWidth, h = view.clientHeight; renderer.setSize(w, h); camera.aspect = w / h; camera.updateProjectionMatrix(); }
  addEventListener('resize', resize); resize();
  let alive = true;
  (function loop() { if (!alive) return; requestAnimationFrame(loop); renderer.render(scene, camera); })();

  // ---- drawing ----
  const ray = new THREE.Raycaster(), ndc = new THREE.Vector2(), hit = new THREE.Vector3();
  function planePoint(ev) {
    const r = renderer.domElement.getBoundingClientRect();
    ndc.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(ndc, camera);
    return ray.ray.intersectPlane(new THREE.Plane(new THREE.Vector3(0, 0, 1), -level), hit) ? [+hit.x.toFixed(1), +hit.y.toFixed(1), level] : null;
  }
  function setDrawMode(on) {
    controls.mouseButtons = on ? { LEFT: null, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.ROTATE } : { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN };
  }
  setDrawMode(true);
  renderer.domElement.addEventListener('pointerdown', (ev) => {
    if (ev.button !== 0 || !$('#tDraw').checked) return;
    const q = planePoint(ev); if (!q) return;
    if (cur < 0) newTunnel();
    const t = T[cur];
    drawing = { t, start: t.pts.length, raw: [q] };
    t.marks.push(t.pts.length); t.pts.push(q);
    renderer.domElement.setPointerCapture(ev.pointerId); drawStrokes();
  });
  renderer.domElement.addEventListener('pointermove', (ev) => {
    if (!drawing) return;
    const q = planePoint(ev); if (!q) return;
    const last = drawing.raw[drawing.raw.length - 1];
    if (Math.hypot(q[0] - last[0], q[1] - last[1]) < 2) return;
    drawing.raw.push(q); drawing.t.pts.push(q); drawStrokes();
  });
  const endStroke = () => {
    if (!drawing) return;
    const { t, start, raw } = drawing; drawing = null;
    const simple = rdp(raw, 1.0);
    t.pts.splice(start, t.pts.length - start, ...simple);
    previewInfo = null; drawStrokes(); drawList();
  };
  renderer.domElement.addEventListener('pointerup', endStroke);
  renderer.domElement.addEventListener('pointercancel', endStroke);

  // ---- side panel ----
  function newTunnel() {
    const w = cur >= 0 && T[cur] ? T[cur].w : 20;
    T.push({ w, pts: [], ends: ['cave', 'cave'], marks: [] }); cur = T.length - 1; drawList();
  }
  function drawList() {
    $('#tList').innerHTML = T.map((t, i) => `<div class="tRow ${i === cur ? 'cur' : ''}" data-i="${i}">
        <span class="sw" style="background:#${COLS[i % COLS.length].toString(16).padStart(6, '0')}"></span>
        <b>Tunnel ${i + 1}</b> <span class="hint">${t.pts.length < 2 ? 'not drawn yet' : `${t.pts.length} points, floor ${Math.min(...t.pts.map((q) => q[2]))}–${Math.max(...t.pts.map((q) => q[2]))} mm`}</span>
        <div><label>width <input type="number" class="tw" min="12" max="32" step="1" value="${t.w}"> mm</label></div>
        <div><label>start <select class="te0">${END_STYLES.map(([k, l]) => `<option value="${k}" ${t.ends[0] === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div>
        <div><label>end <select class="te1">${END_STYLES.map(([k, l]) => `<option value="${k}" ${t.ends[1] === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div>
        <div><button class="tUndo" ${t.marks.length ? '' : 'disabled'}>Undo last stroke</button> <button class="tDel">Delete</button></div>
      </div>`).join('') || '<p class="hint">No tunnels yet: press New tunnel, or just start drawing.</p>';
    ov.querySelectorAll('.tRow').forEach((row) => {
      const i = +row.dataset.i, t = T[i];
      row.onclick = (e) => { if (e.target.closest('input,select,button')) return; cur = i; drawList(); drawStrokes(); };
      row.querySelector('.tw').onchange = (e) => { t.w = Math.max(12, Math.min(32, +e.target.value || 20)); previewInfo = null; drawStrokes(); };
      row.querySelector('.te0').onchange = (e) => { t.ends[0] = e.target.value; };
      row.querySelector('.te1').onchange = (e) => { t.ends[1] = e.target.value; };
      row.querySelector('.tUndo').onclick = () => { const m = t.marks.pop(); t.pts.splice(m); cur = i; previewInfo = null; drawList(); drawStrokes(); };
      row.querySelector('.tDel').onclick = () => { if (!confirm(`Delete tunnel ${i + 1}?`)) return; T.splice(i, 1); cur = Math.min(cur, T.length - 1); previewInfo = null; drawList(); drawStrokes(); };
    });
  }
  const clean = () => T.filter((t) => t.pts.length >= 2).map((t) => ({ w: t.w, pts: t.pts, ends: t.ends, marks: t.marks }));
  $('#tNew').onclick = () => { newTunnel(); drawStrokes(); };
  $('#tZ').oninput = (e) => setLevel(e.target.value);
  $('#tZn').onchange = (e) => setLevel(e.target.value);
  $('#tDraw').onchange = (e) => setDrawMode(e.target.checked);
  $('#tTube').onchange = () => drawStrokes();
  $('#tPrev').onclick = async () => {
    const tun = clean(); $('#tPrev').disabled = true; $('#tWarn').innerHTML = '';
    $('#tPrevState').textContent = 'building a quick preview on the server (about 20-90 s)…';
    const t0 = Date.now();
    try {
      const r = await (await fetch('/api/preview', { method: 'POST', body: JSON.stringify({ id: piece.id, style: piece.style, var: piece.var, tunnels: tun.map(({ w, pts, ends }) => ({ w, pts, ends })) }) })).json();
      if (r.error) throw new Error(r.error);
      await loadRock(r.glb);
      // map the server's tunnel list (drawn tunnels with 2+ points) back onto T
      let k = 0; previewInfo = T.map((t) => (t.pts.length >= 2 ? r.tunnels[k++] : null));
      $('#tTube').checked = false; // show the carved result, not the drawn tubes
      drawStrokes();
      const ends = r.tunnels.map((t, i) => `tunnel ${i + 1}: ${t.open.map((o, e) => `${e ? 'end' : 'start'} ${o ? 'opening' : 'dead end'}`).join(', ')}`);
      $('#tPrevState').textContent = `preview ready (${Math.round((Date.now() - t0) / 1000)} s). Green end = opening, red = dead end.`;
      $('#tWarn').innerHTML = (r.warnings.length ? r.warnings.map((w) => `<div class="untested">${esc(w)}</div>`).join('') : '<div class="hint">No problems found (peg sockets, pad floors, slope).</div>') +
        `<div class="hint">${ends.map(esc).join('<br>')}</div>`;
    } catch (e) { $('#tPrevState').textContent = 'preview failed: ' + e.message; }
    $('#tPrev').disabled = false;
  };
  function close() { alive = false; removeEventListener('resize', resize); renderer.dispose(); ov.remove(); }
  $('#tCancel').onclick = () => { if (JSON.stringify(clean()) === JSON.stringify(piece.tunnels || []) || confirm('Discard the tunnel changes?')) close(); };
  $('#tDone').onclick = () => { const tun = clean(); close(); onDone(tun); };
  drawList(); drawStrokes(); setLevel(level);
}
