// Entry point of every page in the browser build: register the service worker, make sure this tab owns the engine,
// start it (first visit downloads Python and the geometry kernel, a few tens of MB, then it is cached), then run the app.
import { startEngine } from './engine.js';

document.documentElement.classList.add('web');
const app = document.currentScript ? document.currentScript.dataset.app : document.querySelector('script[data-app]').dataset.app;

const box = document.createElement('div');
box.style.cssText = 'position:fixed;inset:0;z-index:99999;background:#1d1f22;color:#e6e2dc;display:flex;flex-direction:column;align-items:center;justify-content:center;font:16px -apple-system,Segoe UI,Roboto,sans-serif;text-align:center;padding:20px';
box.innerHTML = `<div style="font-size:26px;color:#f0b070;margin-bottom:10px">Crabville Generator</div><div id="cvMsg">Starting…</div>
  <div style="width:min(420px,80vw);height:10px;margin-top:14px;background:#34302b;border-radius:5px;overflow:hidden"><div id="cvBar" style="height:100%;width:2%;background:#d27a2e;border-radius:5px;transition:width .4s"></div></div>
  <div id="cvTime" style="margin-top:6px;color:#9a9085;font-size:12px"></div>
  <div id="cvSub" style="margin-top:10px;color:#9a9085;font-size:13px;max-width:520px"></div>`;
document.body.appendChild(box);
// Progress: the engine reports stages; the big download inside a stage has no byte counts, so the bar also creeps toward the next stage.
const STAGES = [['Starting Python', 4], ['Loading numpy and scipy', 12], ['Starting the geometry kernel', 62], ['Installing trimesh', 70], ['Loading Crabville', 76], ['Ready', 100]];
let floor = 2, ceil = 12, shown = 2; const t0 = Date.now();
const setBar = (p) => { shown = Math.max(shown, Math.min(100, p)); const b = box.querySelector('#cvBar'); if (b) b.style.width = shown + '%'; };
const creep = setInterval(() => {
  if (!box.isConnected) return clearInterval(creep);
  setBar(shown + (ceil - 1 - shown) * 0.04);                      // slows down as it nears the next stage
  const t = box.querySelector('#cvTime'); if (t) t.textContent = Math.round((Date.now() - t0) / 1000) + ' s';
}, 500);
const stage = (text) => {
  const i = STAGES.findIndex((x) => x[0] === text);
  if (i < 0) return;
  floor = STAGES[i][1]; ceil = (STAGES[i + 1] || STAGES[i])[1]; setBar(floor);
};
const msg = (t, sub) => { box.querySelector('#cvMsg').textContent = t; if (sub !== undefined) box.querySelector('#cvSub').textContent = sub; };
const fail = (t) => { msg(t, ''); box.querySelector('#cvMsg').style.color = '#e88'; };

(async () => {
  if (!('serviceWorker' in navigator) || !window.Worker || !window.WebAssembly) return fail('This browser is missing a feature the app needs (service workers, web workers or WebAssembly). Use a current Chrome, Edge, Firefox or Safari, outside private mode.');
  if (navigator.locks) {
    const got = await new Promise((resolve) => navigator.locks.request('crabville-engine', { ifAvailable: true }, (lock) => (lock ? new Promise(() => resolve(true)) : (resolve(false), null))));
    if (!got) return fail('Crabville is already open in another tab of this browser. Use that tab, or close it and reload this one.');
  }
  await navigator.serviceWorker.register('/sw.js');
  await navigator.serviceWorker.ready;
  if (!navigator.serviceWorker.controller) await new Promise((r) => { navigator.serviceWorker.addEventListener('controllerchange', r, { once: true }); setTimeout(r, 3000); });
  msg('Starting the engine…', 'The first visit downloads Python and the geometry kernel (about 40 MB). After that it starts from the browser cache in a few seconds.');
  const eng = startEngine({ onStatus: (t) => { stage(t); msg(t + '…'); }, onFatal: (t) => fail(t) });
  await eng.ready;
  box.remove();
  await import(app);
})().catch((e) => fail('Could not start: ' + (e && e.message || e)));
