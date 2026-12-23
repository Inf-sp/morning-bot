// node --test web/sw.test.mjs — что отдаёт сайт без сети; без браузера
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { beforeEach, test } from "node:test";

const HOME = "https://dm.test", on = {}, disk = new Map(), calls = [];
const at = (path) => new URL(path, import.meta.url);
let network; // что отвечает сеть: путь → Response; throw — сети нет
globalThis.self = globalThis;
globalThis.location = { origin: HOME };
globalThis.addEventListener = (name, listener) => { on[name] = listener; };
globalThis.skipWaiting = async () => calls.push("skipWaiting");
globalThis.clients = { claim: async () => calls.push("claim") };
globalThis.registration = { navigationPreload: { enable: async () => calls.push("preload") } };
globalThis.caches = { open: async () => ({
  addAll: async (files) => { for (const file of files) disk.set(file, new Response(`сохранено ${file}`)); },
  put: async (name, answer) => { disk.set(name, answer); },
  match: async (name) => disk.get(name)?.clone(),
}) };
globalThis.fetch = async (request) => network(new URL(request.url).pathname);
await import("./public/sw.js");

const text = (value, status = 200) => () => new Response(value, { status });
const lost = () => { throw new TypeError("Failed to fetch"); };

/** Запрос страницы: ответ service worker или null — запрос он не трогает. */
async function get(path, { mode = "cors", method = "GET", preload } = {}) {
  let answer = null;
  const jobs = [], url = new URL(path, HOME).href;
  on.fetch({ request: { url, mode, method }, preloadResponse: Promise.resolve(preload), waitUntil: (job) => jobs.push(job), respondWith: (job) => { answer = job; } });
  const body = answer && await (await answer).text();
  await Promise.all(jobs);
  return body;
}
const start = async (name) => { let job; on[name]({ waitUntil: (work) => { job = work; } }); await job; };
beforeEach(async () => { disk.clear(); network = lost; await start("install"); });

test("сохранены все файлы страницы, и все они есть на диске", async () => {
  const saved = [...disk.keys()].filter((name) => name !== "/"), folder = (name) => readdirSync(at(`public/${name}`));
  for (const name of saved) readFileSync(at(`public${name}`));
  const page = readFileSync(at("public/index.html"), "utf8"), linked = [...page.matchAll(/(?:href|src)="(\/[^"]+)"/g)].map((found) => found[1]);
  const needed = [...folder("").filter((name) => /\.(js|css)$/.test(name) && name !== "sw.js").map((name) => `/${name}`),
    ...folder("icons").filter((name) => /^(sky-|today|wardrobe|kitchen|learning|leisure).*\.svg$/.test(name)).map((name) => `/icons/${name}`),
    ...folder("fonts").filter((name) => name.endsWith(".woff2")).map((name) => `/fonts/${name}`), ...linked.filter((name) => !/app-180/.test(name))];
  assert.deepEqual(needed.filter((name) => !saved.includes(name)), []);
});

test("у приложения и ярлыков разделов есть свои значки", () => {
  const { icons, shortcuts } = JSON.parse(readFileSync(at("public/manifest.webmanifest"), "utf8"));
  assert.deepEqual(shortcuts.map(({ url }) => url), ["/wardrobe", "/kitchen", "/learning", "/leisure"]);
  for (const { src } of [...icons, ...shortcuts.flatMap((go) => go.icons)]) readFileSync(at(`public${src}`));
});

test("есть сеть — файл из сети, и он же остаётся запасом", async () => {
  network = text("новое");
  assert.equal(await get("/app.js"), "новое");
  network = lost;
  assert.equal(await get("/app.js"), "новое");
});

test("нет сети, сервер сломался или молчит — сохранённое; любой раздел открывается той же страницей", async (t) => {
  assert.equal(await get("/app.css"), "сохранено /app.css");
  network = text("ошибка", 503);
  assert.equal(await get("/app.css"), "сохранено /app.css");
  network = lost;
  assert.equal(await get("/kitchen?a=1", { mode: "navigate" }), "сохранено /");
  t.mock.timers.enable({ apis: ["setTimeout"] });
  network = () => new Promise(() => {});
  let answer;
  on.fetch({ request: { url: `${HOME}/app.css`, mode: "cors", method: "GET" }, preloadResponse: Promise.resolve(), waitUntil: () => {}, respondWith: (job) => { answer = job; } });
  await new Promise(setImmediate);
  t.mock.timers.tick(4000);
  assert.equal(await (await answer).text(), "сохранено /app.css");
});

test("ответ пришёл позже сохранённого — он останется запасом на следующий раз", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let arrive, answer;
  const jobs = [];
  network = () => new Promise((done) => { arrive = done; });
  on.fetch({ request: { url: `${HOME}/app.css`, mode: "cors", method: "GET" }, preloadResponse: Promise.resolve(), respondWith: (job) => { answer = job; },
    waitUntil: (job) => jobs.push(job) });
  await new Promise(setImmediate);
  t.mock.timers.tick(4000);
  assert.equal(await (await answer).text(), "сохранено /app.css");
  assert.equal(jobs.length, 1); // иначе браузер остановит работу, не дождавшись свежего
  arrive(new Response("новое"));
  await new Promise(setImmediate);
  assert.equal(await disk.get("/app.css").text(), "новое");
});

test("страница, которую браузер запросил заранее, второй раз не скачивается", async () => {
  assert.equal(await get("/", { mode: "navigate", preload: new Response("заранее") }), "заранее");
  assert.equal(await get("/leisure", { mode: "navigate" }), "заранее");
});

test("данные, вход, чужие картинки и незнакомые файлы идут мимо и не сохраняются", async () => {
  const before = disk.size;
  network = text("личное");
  for (const path of ["/api/today", "/api/pages", "https://image.tmdb.org/t/p/w342/a.jpg", "/demo.json", "/icons/tmdb.svg"]) assert.equal(await get(path), null);
  assert.equal(await get("/icons/LICENSE.txt", { mode: "navigate" }), null); // файл, открытый вкладкой, не станет страницей
  assert.equal(await get("/api/today", { mode: "navigate" }), null);
  assert.equal(await get("/", { method: "POST", mode: "navigate" }), null);
  assert.equal(disk.size, before);
});

test("новая версия начинает работать сразу", async () => {
  await start("activate");
  assert.deepEqual([...new Set(calls)].sort(), ["claim", "preload", "skipWaiting"]);
});
