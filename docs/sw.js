// AcaPera ひとり練習 (静的版) 用 Service Worker
// 音源はキャッシュ優先で、一度取得したら電波がなくても再生できるようにする。
// <audio> は Range リクエストを送るので、キャッシュした全体から該当範囲を切り出して 206 で返す。
const CACHE = 'acapera-v34';
const SHELL = ['./', 'index.html', 'files.json'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL).catch(() => {})).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});

async function cachedFull(url) {
  const cache = await caches.open(CACHE);
  let res = await cache.match(url);
  if (res) return res;
  res = await fetch(url, { cache: 'no-cache' }); // Range なしで全体を取得 (ブラウザの古いキャッシュは使わない)
  if (res.ok && res.status === 200) { try { await cache.put(url, res.clone()); } catch {} }
  return res;
}

function sliceRange(buf, rangeHeader, type) {
  const m = /bytes=(\d*)-(\d*)/.exec(rangeHeader || '');
  const size = buf.byteLength;
  let start = m && m[1] ? parseInt(m[1], 10) : 0;
  let end = m && m[2] ? parseInt(m[2], 10) : size - 1;
  if (!m) { return new Response(buf, { status: 200, headers: { 'Content-Type': type, 'Content-Length': size, 'Accept-Ranges': 'bytes' } }); }
  end = Math.min(end, size - 1);
  if (start > end) return new Response(null, { status: 416, headers: { 'Content-Range': `bytes */${size}` } });
  return new Response(buf.slice(start, end + 1), {
    status: 206,
    headers: { 'Content-Type': type, 'Content-Length': end - start + 1, 'Content-Range': `bytes ${start}-${end}/${size}`, 'Accept-Ranges': 'bytes' },
  });
}

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  if (url.pathname.includes('/audio/')) {
    e.respondWith((async () => {
      try {
        const full = await cachedFull(url.href);
        if (!full.ok) return full;
        const buf = await full.clone().arrayBuffer();
        return sliceRange(buf, req.headers.get('range'), full.headers.get('Content-Type') || 'audio/mpeg');
      } catch (err) { return fetch(req); }
    })());
    return;
  }
  // アプリ本体はネット優先、失敗したらキャッシュ
  e.respondWith((async () => {
    try {
      // 楽譜画像なども更新がすぐ届くように、ブラウザのキャッシュは確認付きで使う
      let res = await fetch(url.href, { cache: 'no-cache' });
      if (req.mode === 'navigate' && res.redirected) res = await fetch(req);
      if (res.ok) { const c = await caches.open(CACHE); c.put(req, res.clone()).catch(() => {}); }
      return res;
    } catch { return (await caches.match(req)) || (await caches.match('index.html')); }
  })());
});
