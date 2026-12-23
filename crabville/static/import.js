// Import wizard: upload an STL/3MF, see how it was put back into the piece's frame, read the verification report,
// set how it stacks, and save it as a piece. Everything is re-checkable: change an option, press Check again.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

const ICON = { pass: '<span class="ok">✓</span>', info: '<span class="i">•</span>', warn: '<span class="w">⚠</span>', fail: '<span class="f">✗</span>' };

export function openImport(ctx) {
  const root = document.getElementById('importModal');
  let tok = null, R = null, view = null;
  const pieces = ctx.pieces();
  const mine = pieces.filter((m) => m.origin === 'user');
  root.classList.remove('hidden');
  root.innerHTML = `<div class="box"><h2>Import a model <button id="iClose">Close</button></h2>
    <div class="col" id="iLeft">
      <p class="hint">Bring back a model you changed in a slicer or CAD tool, or one you made yourself. STL or 3MF, in millimetres.
        A model that came from <i>Download model</i> is recognised and put back in place automatically. Anything else is lined up using the seat size you choose.</p>
      <input type="file" id="iFile" accept=".stl,.3mf"> <span id="iBusy" class="hint"></span>
      <div id="iForm" class="hidden"></div>
    </div>
    <div class="col"><div id="impView"></div><div id="iReport"></div></div></div>`;
  const $ = (s) => root.querySelector(s);
  const close = () => { root.classList.add('hidden'); root.innerHTML = ''; };
  $('#iClose').onclick = close;

  $('#iFile').onchange = async (e) => {
    const f = e.target.files[0]; if (!f) return;
    $('#iBusy').textContent = 'uploading and checking…';
    const r = await fetch('/api/import/upload', { method: 'POST', headers: { 'X-Filename': encodeURIComponent(f.name) }, body: f });
    const j = await r.json().catch(() => ({ error: 'HTTP ' + r.status }));
    $('#iBusy').textContent = '';
    if (j.error && !j.objects) return alert(j.error);
    tok = j.token; R = j; form(f.name); showResult(j);
  };

  function opts() {
    const o = { roles: {}, nudge: {} };
    for (const sel of root.querySelectorAll('select[data-role]')) o.roles[sel.dataset.role] = sel.value;
    o.reference = $('#iRef').value;
    o.floor = $('#iFloor').checked; o.seat = $('#iSeat').value || null;
    o.pads = [...root.querySelectorAll('.pad-row')].map((r) => { const v = r.querySelectorAll('select,input'); return [v[0].value, +v[1].value, +v[2].value, +v[3].value, v[4].value]; });
    for (const k of ['dx', 'dy', 'dz', 'rz']) o.nudge[k] = +($('#n_' + k).value || 0);
    o.name = $('#iName').value; o.desc = $('#iDesc').value; o.style = $('#iStyle').value; o.supports = $('#iSup').value;
    o.replace = $('#iReplace').value || null; o.standalone = $('#iStand') ? $('#iStand').checked : false;
    return o;
  }
  function padRow(p) {
    return `<div class="pad-row row"><select>${['S', 'M', 'L'].map((x) => `<option ${p[0] === x ? 'selected' : ''}>${x}</option>`).join('')}</select>
      x <input type="number" step="0.1" value="${p[1]}"> y <input type="number" step="0.1" value="${p[2]}"> z <input type="number" step="0.1" value="${p[3]}">
      <select><option ${p[4] === 'recess' ? 'selected' : ''}>recess</option><option ${p[4] === 'flat' ? 'selected' : ''}>flat</option></select> <button class="padDel">✕</button></div>`;
  }
  function form(fname) {
    const d = R.decl || {};
    const objs = R.objects;
    $('#iForm').classList.remove('hidden');
    $('#iForm').innerHTML = `
      <h3>Objects in the file</h3>
      <table><tr><th>name</th><th>size mm</th><th>use as</th></tr>${objs.map((o) => `<tr><td>${esc(o.name)}</td><td>${o.size.join(' × ')}</td><td>
        <select data-role="${o.i}">${(o.kind === 'part' ? ['main', 'walls', 'lid', 'ignore'] : o.kind === 'enforcer' ? ['enforcer', 'ignore'] : ['ignore']).map((r) => `<option ${o.role === r ? 'selected' : ''}>${r}</option>`).join('')}</select></td></tr>`).join('')}</table>
      <div class="hint">main = a one-part piece. walls + lid = a two-part piece (grotto). enforcer = support enforcers painted in the slicer: kept for printing.</div>
      <h3>How it fits together</h3>
      <div class="row"><label>compare with <select id="iRef"><option value="auto">auto (my exports)</option><option value="none">nothing</option>
        ${pieces.map((m) => `<option value="${m.id}">${esc(m.name)}</option>`).join('')}</select></label></div>
      <div class="row"><label><input type="checkbox" id="iFloor" ${d.kind !== 'stack' ? 'checked' : ''}> stands on the tank floor</label>
        <label>seat (bottom fits a pad of size) <select id="iSeat"><option value="">none</option>${['S', 'M', 'L'].map((x) => `<option ${d.seat === x ? 'selected' : ''}>${x}</option>`).join('')}</select></label></div>
      <div class="hint">A seat means the bottom 3 mm fit an S, M or L footprint with two pin holes, so it can stack on that pad size. See docs/making-pieces.md.</div>
      <div class="row"><b>Pads</b> (places other pieces stack on this one) <button id="padAdd">add</button></div>
      <div id="iPads">${(d.pads || []).map(padRow).join('')}</div>
      <details><summary class="hint">fine-tune position (mm / degrees)</summary>
        <label>x <input type="number" id="n_dx" step="0.1" value="0"></label><label>y <input type="number" id="n_dy" step="0.1" value="0"></label>
        <label>z <input type="number" id="n_dz" step="0.1" value="0"></label><label>turn <input type="number" id="n_rz" step="0.5" value="0"></label></details>
      <h3>Save as</h3>
      <div class="row"><input type="text" id="iName" placeholder="name" value="${esc(fname.replace(/\.[^.]+$/, '').replace(/\s*\[cv:[^\]]*\]/, ''))}"></div>
      <div class="row"><textarea id="iDesc" rows="2" placeholder="description (optional)"></textarea></div>
      <div class="row"><label>supports <select id="iSup"><option value="none">none (print as is; slicer enforcers are kept)</option><option value="auto">automatic (slicer decides)</option></select></label>
        <label>finish caps look <select id="iStyle"><option>strata</option><option>smooth</option></select></label></div>
      <div class="row"><label>save as <select id="iReplace"><option value="">a new piece</option>${mine.map((m) => `<option value="${m.id}">replace ${esc(m.name)} (${m.id}); the old version is kept</option>`).join('')}</select></label></div>
      <div class="row"><button id="iCheck">Check again</button> <button id="iSave" class="primary">Import piece</button></div>
      <div id="iStandRow"></div>`;
    $('#padAdd').onclick = () => { $('#iPads').insertAdjacentHTML('beforeend', padRow(['S', 0, 0, 20, 'recess'])); wirePads(); };
    wirePads();
    $('#iCheck').onclick = () => run('check');
    $('#iSave').onclick = () => run('commit');
  }
  function wirePads() { for (const b of root.querySelectorAll('.padDel')) b.onclick = () => b.closest('.pad-row').remove(); }

  async function run(action) {
    $('#iBusy').textContent = action === 'commit' ? 'saving…' : 'checking…';
    const j = await api('/api/import/' + action, { token: tok, options: opts() });
    $('#iBusy').textContent = '';
    if (action === 'commit' && j.ok) { close(); ctx.onImported(j.piece); alert(`Imported "${j.piece.name}" (${j.piece.id}).` + (j.standalone ? '\nSaved as a stand-alone piece: it does not stack.' : '')); return; }
    if (j.error && !j.objects && !j.report) return alert(j.error);
    R = Object.assign(R, j); showResult(j, action === 'commit' ? j.error : null);
  }

  function showResult(j, commitError) {
    const rep = j.report, box = $('#iReport');
    let h = '';
    if (j.reference) h += `<div class="hint">Compared with: <b>${esc(j.reference.label)}</b></div>`;
    for (const [k, v] of Object.entries(j.registration || {})) h += `<div class="hint">${k}: ${esc(v.method || '')}${v.median != null ? `, typical distance ${v.median} mm` : ''}${v.move ? `, moved ${v.move.join(', ')} mm` : ''}${v.turn_deg ? `, turned ${v.turn_deg}°` : ''}${v.flipped ? ', flipped' : ''}</div>`;
    for (const n of j.notes || []) h += `<div class="banner warn">${esc(n)}</div>`;
    if (j.error && !rep) h += `<div class="banner fail">${esc(j.error)}</div>`;
    if (commitError) h += `<div class="banner fail">${esc(commitError)}</div>`;
    if (rep) {
      const iface = rep.checks.some((c) => c.level === 'fail' && c.iface);
      h += `<div class="banner ${rep.level}"><b>${rep.level === 'pass' ? 'All checks passed' : rep.level === 'warn' ? 'Passed with warnings' : 'Problems found'}</b> (${esc(j.summary)}).
        ${rep.stackable ? 'This piece keeps the stacking interface.' : iface ? 'The stacking interface is broken: it can only be imported as a stand-alone piece until fixed.' : ''}</div>`;
      h += rep.checks.map((c) => `<div class="chk">${ICON[c.level]} ${esc(c.title)}${c.detail ? `<span class="d">${esc(c.detail)}</span>` : ''}</div>`).join('');
      $('#iStandRow').innerHTML = iface && rep.sound ? `<label class="untested"><input type="checkbox" id="iStand"> import without stacking (stand-alone decoration)</label>` : '';
    }
    box.innerHTML = h;
    if (j.preview) preview(`/imports/${tok}/preview.glb?t=${Date.now()}`);
  }

  function preview(url) {
    const el = $('#impView');
    if (!view) {
      const renderer = new THREE.WebGLRenderer({ antialias: true }); el.appendChild(renderer.domElement);
      const scene = new THREE.Scene(); scene.background = new THREE.Color(0x151617);
      const cam = new THREE.PerspectiveCamera(40, 1, 1, 4000); cam.up.set(0, 0, 1);
      const ctl = new OrbitControls(cam, renderer.domElement);
      scene.add(new THREE.HemisphereLight(0xfff4e6, 0x30281f, 1.6)); const sun = new THREE.DirectionalLight(0xffffff, 2.2); sun.position.set(-300, -500, 700); scene.add(sun);
      const grid = new THREE.GridHelper(300, 30, 0x6f8ea3, 0x2b3a44); grid.rotation.x = Math.PI / 2; scene.add(grid);
      const g = new THREE.Group(); scene.add(g);
      view = { renderer, scene, cam, ctl, g, fit: true };
      const sz = () => { const w = el.clientWidth, h = el.clientHeight; renderer.setSize(w, h); cam.aspect = w / h; cam.updateProjectionMatrix(); };
      sz(); (function loop() { if (!root.classList.contains('hidden')) { requestAnimationFrame(loop); renderer.render(scene, cam); } })();
    }
    new GLTFLoader().load(url, (gl) => {
      view.g.clear();
      gl.scene.traverse((o) => { if (o.isMesh) { o.geometry.computeVertexNormals(); view.g.add(new THREE.Mesh(o.geometry, new THREE.MeshStandardMaterial({ color: o.name.includes('lid') ? 0xb48c69 : 0xcda06e, roughness: 0.9 }))); } });
      const b = new THREE.Box3().setFromObject(view.g), c = b.getCenter(new THREE.Vector3()), r = b.getSize(new THREE.Vector3()).length();
      if (view.fit) { view.ctl.target.copy(c); view.cam.position.set(c.x, c.y - r * 1.1, c.z + r * 0.7); view.ctl.update(); view.fit = false; }
    });
  }
}
