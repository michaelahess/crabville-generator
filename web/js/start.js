// Entry point of every page in the browser build: register the service worker, make sure this tab owns the engine,
// start it (first visit downloads Python and the geometry kernel, a few tens of MB, then it is cached), then run the app.
import { startEngine } from './engine.js';

document.documentElement.classList.add('web');
const app = document.currentScript ? document.currentScript.dataset.app : document.querySelector('script[data-app]').dataset.app;

const box = document.createElement('div');
box.style.cssText = 'position:fixed;inset:0;z-index:99999;background:#1d1f22;color:#e6e2dc;display:flex;flex-direction:column;align-items:center;justify-content:center;font:16px -apple-system,Segoe UI,Roboto,sans-serif;text-align:center;padding:20px';
box.innerHTML = '<div style="font-size:26px;color:#f0b070;margin-bottom:10px">Crabville Generator</div><div id="cvMsg">Starting…</div><div id="cvSub" style="margin-top:10px;color:#9a9085;font-size:13px;max-width:520px"></div>';
document.body.appendChild(box);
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
  const eng = startEngine({ onStatus: (t) => msg(t + '…'), onFatal: (t) => fail(t) });
  await eng.ready;
  box.remove();
  await import(app);
})().catch((e) => fail('Could not start: ' + (e && e.message || e)));
