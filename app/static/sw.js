// Zaltrix Fiscal — service worker: permite instalar como app e mostra aviso sem internet.
const CACHE = "zf-v1";
const BASICO = ["/static/style.css", "/static/celular.js", "/static/assistente.js", "/static/icone-192.png", "/static/icone-512.png", "/offline"];
self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(BASICO)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", e => {
  const r = e.request;
  if (r.method !== "GET") return;
  const url = new URL(r.url);
  if (url.origin !== location.origin) return;
  if (url.pathname.startsWith("/static/")) {
    // arquivos visuais: rede primeiro, cache se cair
    e.respondWith(fetch(r).then(resp => { const c = resp.clone(); caches.open(CACHE).then(x => x.put(r, c)); return resp; }).catch(() => caches.match(r)));
    return;
  }
  if (r.mode === "navigate") {
    // páginas: sempre da rede (dados fiscais nunca ficam guardados no aparelho)
    e.respondWith(fetch(r).catch(() => caches.match("/offline")));
  }
});
