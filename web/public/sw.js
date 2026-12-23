// Сайт без сети: файлы самого сайта лежат в браузере. Личного здесь нет: /api/* идёт мимо, копию дня хранит data.js.
// Сначала всегда сеть, сохранённое — запас: новая версия видна сразу. Новый файл страницы — в FILES, проверяет web/sw.test.mjs.
const NAME = "dm", WAIT = 4000; // мс: дольше не ждём, если есть сохранённое
const SKY = ["sun", "partly", "cloud", "rain", "snow", "storm", "fog", "wind", "moon"];
const FILES = ["/", "/app.css", "/app.js", "/data.js", "/pages.js", "/today.js", "/ui.js", "/manifest.webmanifest",
  "/fonts/geologica-cyrillic.woff2", "/fonts/geologica-latin.woff2", "/icons/favicon.svg",
  ...["today", "wardrobe", "kitchen", "learning", "leisure", ...SKY.map((name) => `sky-${name}`)].map((name) => `/icons/${name}.svg`)];

async function answer(event, name) {
  const store = await caches.open(NAME);
  const fresh = (async () => {
    const got = (await event.preloadResponse) ?? (await fetch(event.request));
    if (got.status >= 500) throw new Error(`${name}: ${got.status}`);
    if (got.ok) event.waitUntil(store.put(name, got.clone()));
    return got;
  })();
  event.waitUntil(fresh.catch(() => {})); // ответили сохранённым — свежее всё равно дождёмся
  const late = new Promise((_, fail) => setTimeout(() => fail(new Error("late")), WAIT));
  try {
    return await Promise.race([fresh, late]);
  } catch {
    return (await store.match(name)) ?? fresh;
  }
}

self.addEventListener("install", (event) => {
  self.skipWaiting();
  event.waitUntil(caches.open(NAME).then((store) => store.addAll(FILES)));
});
self.addEventListener("activate", (event) => event.waitUntil(Promise.all([self.clients.claim(), self.registration.navigationPreload?.enable()])));
self.addEventListener("fetch", (event) => {
  const { url, method, mode } = event.request, { origin, pathname } = new URL(url);
  if (method !== "GET" || origin !== location.origin || pathname.startsWith("/api/")) return;
  const name = mode === "navigate" && !pathname.includes(".") ? "/" : pathname; // у всех разделов одна страница
  if (FILES.includes(name)) event.respondWith(answer(event, name));
});
