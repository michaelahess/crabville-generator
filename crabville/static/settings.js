let SET = null, LIB = [];
const $ = (s) => document.querySelector(s);

async function load() {
  SET = await (await fetch('/api/settings')).json();
  LIB = await (await fetch('/api/library')).json();
  drawPrinters(); drawProfiles(); drawPieces(); drawTank(); drawSlicer(); drawAbout();
}

// ---------- printers ----------
function drawPrinters() {
  const prof = Object.fromEntries(SET.profiles.map((p) => [p.id, p]));
  $('#printerList').innerHTML = SET.printers.map((p) => `<div class="listRow"><span class="name">${esc(p.name)}</span>
    <span>${esc(SET.types[p.type])} · ${esc(p.host)}${p.type === 'prusalink' ? ' · ' + esc(p.storage) : ''}</span>
    <span class="hint">profile: ${esc((prof[p.profile] || {}).name || p.profile)}</span>
    <span class="${p.has_key ? 'ok' : 'warnc'}">${p.has_key ? 'key set' : 'no key'}</span><span class="grow"></span>
    <button data-test="${p.id}">Test</button><button data-edit="${p.id}">Edit</button><button data-del="${p.id}">Delete</button><span class="hint" data-msg="${p.id}"></span></div>`).join('')
    || '<p class="hint">No printers yet. You can still build and download the files.</p>';
  for (const b of document.querySelectorAll('[data-test]')) b.onclick = async () => {
    const m = document.querySelector(`[data-msg="${b.dataset.test}"]`); m.textContent = 'testing…';
    const r = await api('/api/printers/test', { id: b.dataset.test }); m.className = 'hint ' + (r.ok ? 'ok' : 'bad'); m.textContent = r.message || r.error;
  };
  for (const b of document.querySelectorAll('[data-edit]')) b.onclick = () => printerForm(SET.printers.find((p) => p.id === b.dataset.edit));
  for (const b of document.querySelectorAll('[data-del]')) b.onclick = async () => {
    if (!confirm('Remove this printer and its stored key?')) return;
    await api('/api/printers/delete', { id: b.dataset.del }); load();
  };
}
$('#addPrinter').onclick = () => printerForm(null);
function printerForm(p) {
  const f = $('#printerForm'); f.classList.remove('hidden');
  const t = p || { type: 'prusalink', storage: 'usb', profile: SET.profiles[0].id };
  f.innerHTML = `<b>${p ? 'Edit ' + esc(p.name) : 'Add a printer'}</b><div class="form">
    <label><span>name</span><input type="text" id="fName" value="${esc(t.name || '')}" placeholder="e.g. Workshop MK4S"></label>
    <label><span>type</span><select id="fType">${Object.entries(SET.types).map(([k, v]) => `<option value="${k}" ${t.type === k ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></label>
    <label><span>address</span><input type="text" id="fHost" value="${esc(t.host || '')}" placeholder="192.168.1.50 or http://printer.local:7125"></label>
    <label id="fStoreRow"><span>storage</span><input type="text" id="fStore" value="${esc(t.storage || 'usb')}"></label>
    <label><span>print profile</span><select id="fProf">${SET.profiles.map((x) => `<option value="${x.id}" ${t.profile === x.id ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select></label>
    <label><span>API key</span><input type="password" id="fKey" autocomplete="new-password" placeholder="${p && p.has_key ? '(unchanged: type to replace)' : 'paste the key'}"></label>
    <p class="hint" id="fHelp"></p>
    <div class="row"><button id="fSave" class="primary">Save</button> <button id="fTest">Test connection</button> <button id="fCancel">Cancel</button> <span id="fMsg" class="hint"></span></div></div>`;
  const help = () => {
    const ty = $('#fType').value;
    $('#fStoreRow').style.display = ty === 'prusalink' ? '' : 'none';
    $('#fHelp').textContent = { prusalink: 'PrusaLink: the key is in the printer menu under Settings > Network > PrusaLink (API key). Storage is usb or local. Files are uploaded, never started.',
      octoprint: 'OctoPrint: create an API key under Settings > API (or an Application Key). Needs a profile that writes plain .gcode.',
      moonraker: 'Moonraker: leave the key empty unless you set up authorisation. Needs a profile that writes plain .gcode.' }[ty];
  };
  $('#fType').onchange = help; help();
  const rec = () => ({ id: p ? p.id : undefined, name: $('#fName').value, type: $('#fType').value, host: $('#fHost').value, storage: $('#fStore').value, profile: $('#fProf').value, key: $('#fKey').value || undefined });
  $('#fCancel').onclick = () => f.classList.add('hidden');
  $('#fTest').onclick = async () => {
    $('#fMsg').textContent = 'testing…';
    if (p && !$('#fKey').value) { const r = await api('/api/printers/test', { id: p.id }); $('#fMsg').className = 'hint ' + (r.ok ? 'ok' : 'bad'); $('#fMsg').textContent = r.message || r.error; return; }
    const r = await api('/api/printers', rec()); if (r.error) { $('#fMsg').className = 'hint bad'; $('#fMsg').textContent = r.error; return; }
    const t2 = await api('/api/printers/test', { id: r.id }); $('#fMsg').className = 'hint ' + (t2.ok ? 'ok' : 'bad'); $('#fMsg').textContent = t2.message || t2.error; p = { id: r.id, name: $('#fName').value }; load();
  };
  $('#fSave').onclick = async () => { const r = await api('/api/printers', rec()); if (r.error) { $('#fMsg').className = 'hint bad'; $('#fMsg').textContent = r.error; return; } f.classList.add('hidden'); load(); };
}

// ---------- profiles ----------
function drawProfiles() {
  $('#profileList').innerHTML = SET.profiles.map((p) => `<div class="listRow"><span class="name">${esc(p.name)}</span>
    <span class="hint">bed ${p.bed_w} x ${p.bed_d} mm · ${p.binary ? 'binary G-code (.bgcode)' : 'plain G-code (.gcode)'}</span>
    <label><input type="checkbox" data-lean="${p.id}" ${p.lean ? 'checked' : ''}> lean settings</label><span class="grow"></span>
    ${p.builtin ? '<span class="hint">built in</span>' : `<button data-pdel="${p.id}">Delete</button>`}</div>`).join('');
  for (const c of document.querySelectorAll('[data-lean]')) c.onchange = () => api('/api/profiles/update', { id: c.dataset.lean, lean: c.checked });
  for (const b of document.querySelectorAll('[data-pdel]')) b.onclick = async () => { if (!confirm('Delete this profile?')) return; const r = await api('/api/profiles/delete', { id: b.dataset.pdel }); if (r.error) return alert(r.error); load(); };
}
$('#pAdd').onclick = async () => {
  const f = $('#pFile').files[0], m = $('#pMsg'); m.className = 'hint';
  if (!f) { m.textContent = 'choose the exported .ini file'; return; }
  const r = await api('/api/profiles', { name: $('#pName').value, ini: await f.text(), lean: $('#pLean').checked });
  if (r.error) { m.className = 'hint bad'; m.textContent = r.error; return; }
  m.className = 'hint ok'; m.textContent = `added (bed ${r.bed.map(Math.round).join(' x ')} mm, ${r.binary ? 'binary' : 'plain'} G-code)`; $('#pFile').value = ''; $('#pName').value = ''; load();
};

// ---------- pieces ----------
function drawPieces() {
  $('#pieceList').innerHTML = LIB.map((p) => {
    const used = p.used_in.length ? `<span class="warnc">used in ${p.used_in.map(esc).join(', ')}</span>` : '';
    const v = p.origin === 'user' ? `<span class="${p.verify === 'pass' ? 'ok' : p.verify === 'fail' ? 'bad' : 'warnc'}">${esc(p.summary || p.verify || '')}</span>` : '';
    const lin = p.lineage ? `<span class="hint">${p.lineage.type === 'variation' ? 'variation of ' + esc(p.lineage.base) + (p.lineage.var ? ' #' + p.lineage.var : '') + (p.lineage.tunnels ? ' with tunnels' : '') : 'imported' + (p.lineage.file ? ' from ' + esc(p.lineage.file) : '')}</span>` : '';
    return `<div class="listRow">${p.thumb ? `<img src="${p.thumb}">` : ''}<span class="name">${esc(p.name)}</span><span class="hint">${esc(p.id)} · ${p.origin === 'user' ? 'yours' : 'built in'}</span>${lin}${v}${used}<span class="grow"></span>
      ${p.origin === 'user' ? `${(p.files || []).map((f) => `<a href="/lib/${p.id}/${f}" class="hint">${f.replace('.stl', '')} STL</a>`).join(' ')}<button data-ren="${p.id}">Rename</button><button data-rm="${p.id}">Delete</button>`
        : p.system ? '<span class="hint">always on</span>' : `<button data-hide="${p.id}" data-h="${p.hidden ? 0 : 1}">${p.hidden ? 'Show' : 'Hide'}</button>`}</div>`;
  }).join('');
  for (const b of document.querySelectorAll('[data-rm]')) b.onclick = async () => {
    const p = LIB.find((x) => x.id === b.dataset.rm);
    if (!confirm(`Delete "${p.name}"?` + (p.used_in.length ? `\n\nSaved layouts that use it (${p.used_in.join(', ')}) will lose it. Export a model first if you want a copy.` : '') + '\n\nThis cannot be undone.')) return;
    const r = await api('/api/library/delete', { id: p.id }); if (r.error) return alert(r.error); load();
  };
  for (const b of document.querySelectorAll('[data-ren]')) b.onclick = async () => {
    const p = LIB.find((x) => x.id === b.dataset.ren), n = prompt('New name', p.name); if (!n) return;
    const r = await api('/api/library/update', { id: p.id, name: n }); if (r.error) return alert(r.error); load();
  };
  for (const b of document.querySelectorAll('[data-hide]')) b.onclick = async () => { await api('/api/library/hide', { id: b.dataset.hide, hidden: b.dataset.h === '1' }); load(); };
}

// ---------- tank / slicer / about ----------
function drawTank() {
  const t = SET.tank; $('#tName').value = t.name; $('#tW').value = t.w; $('#tD').value = t.d; $('#tIW').value = t.inW; $('#tID').value = t.inD; $('#tCol').value = SET.colour;
}
$('#tSave').onclick = async () => {
  const r = await api('/api/settings', { tank: { name: $('#tName').value, w: $('#tW').value, d: $('#tD').value, inW: $('#tIW').value, inD: $('#tID').value }, colour: $('#tCol').value });
  $('#tMsg').className = 'hint ' + (r.error ? 'bad' : 'ok'); $('#tMsg').textContent = r.error || 'saved (new layouts use it)';
};
function drawSlicer() {
  $('#slicerState').innerHTML = SET.slicer.found ? `<p class="ok">Found: <code>${esc(SET.slicer.using)}</code></p>` : '<p class="bad">PrusaSlicer was not found. Plates will be written as 3MF files only.</p>';
  $('#slCmd').value = SET.slicer.cmd;
}
$('#slSave').onclick = async () => { const r = await api('/api/settings', { slicer: { cmd: $('#slCmd').value } }); $('#slMsg').textContent = r.error || 'saved'; load(); };
function drawAbout() {
  if (SET.web) {
    $('#aboutBox').innerHTML = `<p>Crabville Generator ${esc(SET.version)}, browser version. Everything runs in this browser: nothing is uploaded, and your pieces, layouts and settings are stored in this browser only.
      Clearing the site's data deletes them, so keep a backup.</p>
      <div class="row"><button id="bkDown">Download a backup</button> <label>restore from a backup <input type="file" id="bkFile" accept=".zip"></label> <span id="bkMsg" class="hint"></span></div>
      <p class="hint">The self-hosted version adds slicing and sending plates to your printers: see <a href="/about/">the project page</a>.</p>`;
    $('#bkDown').onclick = () => { location.href = '/api/backup'; };
    $('#bkFile').onchange = async (e) => {
      const f = e.target.files[0]; if (!f) return;
      if (!confirm('Restore this backup? It replaces your pieces, layouts and settings in this browser.')) { e.target.value = ''; return; }
      const r = await (await fetch('/api/restore', { method: 'POST', body: f })).json();
      $('#bkMsg').className = 'hint ' + (r.ok ? 'ok' : 'bad'); $('#bkMsg').textContent = r.ok ? `restored (${r.files} files)` : (r.error || 'failed'); if (r.ok) load();
    };
    return;
  }
  $('#aboutBox').innerHTML = `<p>Crabville Generator ${esc(SET.version)}. Data folder: <code>${esc(SET.data)}</code>.
    ${SET.protected ? 'Password protection is on.' : 'No password is set: keep it on this computer, or set CRABVILLE_PASSWORD before listening on a network.'}</p>`;
}
load();
