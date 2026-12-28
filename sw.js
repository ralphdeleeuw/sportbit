const CACHE = 'sportbit-v28';
const ASSETS = [
  '/sportbit/',
  '/sportbit/index.html',
  '/sportbit/style.css',
  '/sportbit/js/core.js',
  '/sportbit/js/ui.js',
  '/sportbit/js/push.js',
  '/sportbit/js/state.js',
  '/sportbit/js/safety.js',
  '/sportbit/js/wod.js',
  '/sportbit/js/activities.js',
  '/sportbit/js/data.js',
  '/sportbit/js/tabs.js',
  '/sportbit/js/workflows.js',
  '/sportbit/js/health.js',
  '/sportbit/js/personal.js',
  '/sportbit/js/running.js',
  '/sportbit/js/fysio.js',
  '/sportbit/js/injuries.js',
  '/sportbit/js/homeworkout.js',
  '/sportbit/js/insights.js',
  '/sportbit/js/main.js',
  '/sportbit/manifest.json',
  '/sportbit/icon.svg',
  '/sportbit/icon-maskable.svg',
];

// Externe bibliotheken: nodig om offline te kunnen starten (zelfde URL's als index.html).
const LIBS = [
  'https://cdn.jsdelivr.net/npm/marked@18.1.3/lib/marked.umd.js',
  'https://cdn.jsdelivr.net/npm/dompurify@3.4.17/dist/purify.min.js',
  'https://cdn.jsdelivr.net/npm/chart.js@4.6.1/dist/chart.umd.min.js',
];

self.addEventListener('install', e => {
  e.waitUntil(
    caches.open(CACHE).then(async c => {
      await c.addAll(ASSETS);
      await Promise.allSettled(LIBS.map(u => c.add(u))); // mag mislukken
    })
  );
  self.skipWaiting();
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys().then(keys =>
      Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener('push', e => {
  const data = e.data?.json() ?? {};
  e.waitUntil(
    self.registration.showNotification(data.title ?? 'RalphFit', {
      body: data.body ?? '',
      icon: '/sportbit/icon.svg',
      badge: '/sportbit/icon-maskable.svg',
      data: { url: data.url ?? '/sportbit/' },
    })
  );
});

self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(clients.openWindow(e.notification.data.url));
});

self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);

  // GitHub API-verzoeken altijd passthrough (geen cache)
  if (url.hostname === 'api.github.com') return;

  // no-store = bewuste verbindingstest of verse data: nooit uit of in de cache
  if (e.request.method !== 'GET' || e.request.cache === 'no-store') return;

  // Network-first voor alles: altijd verse code en data, cache als fallback
  e.respondWith(
    fetch(e.request)
      .then(res => {
        if (res.ok) {
          const clone = res.clone();
          caches.open(CACHE).then(c => c.put(e.request, clone));
        }
        return res;
      })
      .catch(async () => {
        // ignoreSearch: de voorraad bevat de bestanden zonder ?v=…
        const cached = await caches.match(e.request) || await caches.match(e.request, { ignoreSearch: true })
          || (e.request.mode === 'navigate' && await caches.match('/sportbit/index.html'));
        if (!cached) return Response.error();
        // Markeren als "uit de cache", zodat de app weet dat er geen verbinding is.
        if (cached.type === 'opaque') return cached;
        const headers = new Headers(cached.headers);
        headers.set('x-sw-cache', '1');
        return new Response(cached.body, { status: cached.status, statusText: cached.statusText, headers });
      })
  );
});
