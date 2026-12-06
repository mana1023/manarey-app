// Guarda la app de stock en el celular para que abra al instante, aunque el
// servidor esté dormido o no haya señal. El stock NO se guarda acá: lo trae
// la app (y lo guarda ella misma); esto es solo "el programa".
//
// VERSION la cambia publicar_web.ps1 en cada publicación: al ver un número
// nuevo, el celular baja la versión nueva por atrás y la usa la vez siguiente.
const VERSION = '20261206194524';
const CACHE = 'manarey-stock-' + VERSION;
const BASICOS = [
  './',
  'flutter_bootstrap.js',
  'main.dart.js',
  'manifest.json',
  'favicon.png',
  'icons/Icon-192.png',
  'assets/AssetManifest.bin.json',
  'assets/FontManifest.json',
];

self.addEventListener('install', (e) => {
  e.waitUntil(
    caches.open(CACHE)
      .then((c) => c.addAll(BASICOS.map((u) => new Request(u, { cache: 'reload' }))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((ks) => Promise.all(
        ks.filter((k) => k.startsWith('manarey-stock-') && k !== CACHE).map((k) => caches.delete(k))
      ))
      .then(() => self.clients.claim())
  );
});

const BASE = new URL('./', self.location).pathname; // ej. /s/

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  const propio = url.origin === self.location.origin && url.pathname.startsWith(BASE);
  // El motor de dibujo de Flutter viene de los servidores de Google.
  const motor = url.hostname === 'www.gstatic.com' && url.pathname.startsWith('/flutter-canvaskit/');
  if (!propio && !motor) return; // el stock y las fotos van directo

  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    // Abrir la app (cualquier dirección dentro de /s/) = la página principal.
    const clave = req.mode === 'navigate' ? './' : req;
    const guardada = await cache.match(clave, { ignoreSearch: true });
    if (guardada) return guardada;
    const resp = await fetch(req);
    if (resp.ok) cache.put(req, resp.clone());
    return resp;
  })());
});
