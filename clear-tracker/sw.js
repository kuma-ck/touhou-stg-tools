/* 東方クリア表の Service Worker: オフラインでも開けるようにする。
   方針はネットワーク優先。つながるときは常に最新のファイルを取り、取れたものをキャッシュに残す。
   つながらないときだけキャッシュから返す。記録そのもの（localStorage）には触らない。
   対象はこのフォルダの中のファイルだけ。Google Fonts などほかのサイトへの通信はそのままブラウザに任せる。 */
const CACHE = "clear-tracker-v1";
const PRECACHE = [
  "./",
  "./manifest.webmanifest",
  "./icon.svg",
  "./icon-192.png",
  "./icon-512.png",
  "./icon-maskable-512.png",
  "./apple-touch-icon.png",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(PRECACHE)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith("clear-tracker-") && k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || !url.pathname.startsWith(new URL("./", self.location).pathname)) return;
  // index.html と ./ は同じページなので、キャッシュの鍵を ./ にそろえる（作品ページの #th06 などは URL に含まれない）
  const key = req.mode === "navigate" ? new URL("./", self.location).href : req;
  e.respondWith(
    fetch(req)
      .then((res) => {
        if (res.ok) {
          const copy = res.clone();
          e.waitUntil(caches.open(CACHE).then((c) => c.put(key, copy)));
        }
        return res;
      })
      .catch(() => caches.match(key).then((hit) => hit || Response.error()))
  );
});
