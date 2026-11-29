const CACHE = 'timetracker-v1'

// Skip waiting so a newly deployed SW activates immediately
self.addEventListener('install', () => self.skipWaiting())

// On activate, wipe all old caches so stale bundles never block new deploys
self.addEventListener('activate', e =>
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  )
)

// Network-first for navigation: serve fresh HTML, fall back to cache offline
self.addEventListener('fetch', e => {
  if (e.request.mode === 'navigate') {
    e.respondWith(
      fetch(e.request)
        .then(res => {
          const clone = res.clone()
          caches.open(CACHE).then(c => c.put('/index.html', clone))
          return res
        })
        .catch(() => caches.match('/index.html'))
    )
  }
})
