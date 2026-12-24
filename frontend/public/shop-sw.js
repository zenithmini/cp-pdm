/* PDM 現場看圖（P74）：只快取 /shop 頁面外殼與靜態資源，讓離線時也能開啟。
   不攔截 /api：圖面離線快取由頁面自己管理（lib/shopCache.ts），避免舊資料冒充最新。 */
const SHELL = "pdm-shop-shell-v2";

self.addEventListener("install", (event) => {
  self.skipWaiting();
  event.waitUntil(caches.open(SHELL).then((c) => c.addAll(["/shop", "/manifest.webmanifest", "/shop-icon-192.png"])).catch(() => undefined));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith("pdm-shop-shell-") && k !== SHELL).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;

  // 頁面：先走網路，失敗才用快取的外殼（看圖、機台都在 /shop 同一頁，用網址參數切換）
  if (req.mode === "navigate" && url.pathname === "/shop") {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(SHELL).then((c) => c.put("/shop", copy));
          }
          return res;
        })
        .catch(() => caches.match("/shop").then((r) => r || Response.error())),
    );
    return;
  }

  // Next 靜態資源檔名含雜湊，可以先用快取
  if (url.pathname.startsWith("/_next/static/") || url.pathname.startsWith("/shop-icon") || url.pathname === "/manifest.webmanifest") {
    event.respondWith(
      caches.match(req).then(
        (hit) =>
          hit ||
          fetch(req).then((res) => {
            if (res.ok) {
              const copy = res.clone();
              caches.open(SHELL).then((c) => c.put(req, copy));
            }
            return res;
          }),
      ),
    );
  }
});
