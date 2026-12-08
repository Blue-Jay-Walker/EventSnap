const CACHE_NAME = 'eventsnap-pwa-v1';
const PRECACHE_URLS = [
  '/manifest.json',
  '/icon-192.png',
  '/icon-512.png',
  '/icon.svg'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(PRECACHE_URLS)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') {
    return;
  }

  const url = new URL(req.url);

  // Never intercept Streamlit internal endpoints, WebSockets, or OAuth redirects
  if (
    url.pathname.startsWith('/_stcore') ||
    url.pathname.startsWith('/component') ||
    url.pathname.startsWith('/media') ||
    url.searchParams.has('code') ||
    url.searchParams.has('state')
  ) {
    return;
  }

  // Network-first for navigation and dynamic assets, fallback to cache for PWA icons/manifest
  event.respondWith(
    fetch(req).catch(() => caches.match(req))
  );
});
