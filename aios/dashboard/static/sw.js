/* AIOS minimal PWA service worker.
   - network-first for everything
   - cache fallback only for app shell + static assets (manifest, icons, sw.js)
   - never caches authenticated dashboard HTML or any request carrying cookies/auth */

const CACHE_NAME = "aios-pwa-v2";

const PRECACHE_URLS = [
  "/static/manifest.webmanifest",
  "/static/pwa-192.png",
  "/static/pwa-512.png",
  "/static/pwa-192-maskable.png",
  "/static/pwa-512-maskable.png",
  "/static/offline.html",
  "/sw.js",
];

const CACHEABLE_PATHS = [
  "/sw.js",
  "/static/",
  "/manifest.webmanifest",
];

function isCacheableRequest(request) {
  if (request.method !== "GET") return false;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return false;
  // Don't cache anything that carries credentials/cookies for an authenticated request.
  if (request.headers.has("authorization")) return false;
  if (request.headers.get("cookie")) return false;
  return CACHEABLE_PATHS.some((prefix) => url.pathname === prefix || url.pathname.startsWith(prefix));
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) =>
      // Don't fail install if an optional asset 404s.
      cache.addAll(PRECACHE_URLS).catch(() => {})
    )
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const { request } = event;

  // Pass through anything we don't want to cache or intercept.
  if (request.method !== "GET") return;

  event.respondWith(
    fetch(request)
      .then((response) => {
        if (response && response.ok && isCacheableRequest(request)) {
          const copy = response.clone();
          caches.open(CACHE_NAME).then((cache) => {
            cache.put(request, copy).catch(() => {});
          });
        }
        return response;
      })
      .catch(() => {
        // Offline navigation: serve the precached offline page instead of
        // a bare 503. Authenticated HTML itself is still never cached.
        if (request.mode === "navigate") {
          return caches.match("/static/offline.html").then((cached) => {
            if (cached) return cached;
            return new Response("Offline", {
              status: 503,
              headers: { "Content-Type": "text/plain; charset=utf-8" },
            });
          });
        }
        return caches.match(request).then((cached) => {
          if (cached) return cached;
          // No offline fallback for authenticated HTML; just fail.
          return new Response("Offline", {
            status: 503,
            headers: { "Content-Type": "text/plain; charset=utf-8" },
          });
        });
      })
  );
});
