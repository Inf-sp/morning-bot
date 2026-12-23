// node --test web/data.test.mjs — что покажет страница при каждом ответе сервера; без браузера и сети
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { forget, load, todayCopy } from "./public/data.js";

const DOWN = { lang: "ru", down: true };
const DAY = { lang: "ru", place: "Alkmaar" }, PAGES = { kitchen: { tomorrow: "Японская" } };
const DEMO = { lang: "en", day: { place: "Amsterdam" }, pages: {} };
const json = (data, status = 200) => () => new Response(JSON.stringify(data), { status });
const code = (status) => () => new Response(null, { status });
const html = () => new Response("<!doctype html>", { status: 200 }); // так Cloudflare отвечает на пропавший файл
const hang = ({ signal }) => new Promise((_, fail) => signal?.addEventListener("abort", () => fail(signal.reason)));

/** Память браузера: Map вместо localStorage. */
const disk = new Map();
const storage = { getItem: (key) => disk.get(key) ?? null, setItem: (key, value) => disk.set(key, value), removeItem: (key) => disk.delete(key) };
const browser = (value) => Object.defineProperty(globalThis, "localStorage", { configurable: true, get: typeof value === "function" ? value : () => value });
const speaks = (...languages) => Object.defineProperty(globalThis, "navigator", { configurable: true, value: { languages } });
beforeEach(() => { disk.clear(); browser(storage); speaks("nl-NL", "ru-RU", "en"); });

/** Страница с адресом hash и сервером, который отвечает по answers; нет ответа — сеть пропала. */
function page(answers, hash = "") {
  const asked = [];
  globalThis.location = { hash, pathname: "/" };
  globalThis.history = { replaceState: () => { location.hash = ""; } };
  globalThis.fetch = async (url, options = {}) => {
    asked.push(url);
    if (!answers[url]) throw new TypeError("Failed to fetch");
    return answers[url](options);
  };
  return asked;
}

test("вошёл — свой день и разделы; разделов на сайте ещё нет — причина", async () => {
  page({ "/api/today": json(DAY), "/api/pages": json(PAGES) });
  assert.deepEqual(await load(), { lang: "ru", day: DAY, pages: PAGES, missing: "broken" });
  page({ "/api/today": json(DAY), "/api/pages": code(404) });
  assert.deepEqual(await load(), { lang: "ru", day: DAY, pages: null, missing: "consent" });
  page({ "/api/today": code(404), "/api/pages": code(404) }); // бот ещё не прислал день
  assert.equal((await load()).day, null);
});

test("разделы не ответили или пришли битыми — день всё равно на месте", async () => {
  for (const pages of [undefined, code(500), html]) {
    page({ "/api/today": json(DAY), "/api/pages": pages });
    assert.deepEqual(await load(), { lang: "ru", day: DAY, pages: null, missing: "broken" });
  }
});

test("без входа — демо", async () => {
  page({ "/api/today": code(401), "/api/pages": code(401), "/demo.json": json(DEMO) });
  assert.deepEqual(await load(), { ...DEMO, demo: true, stale: false });
});

test("любой сбой — экран «не отвечает», а не белая страница", async (t) => {
  const guest = { "/api/today": code(401), "/api/pages": code(401) };
  for (const answers of [{}, { "/api/today": code(500) }, { "/api/today": html }, guest, { ...guest, "/demo.json": html }]) {
    page(answers);
    assert.deepEqual(await load(), DOWN);
  }
  t.mock.method(AbortSignal, "timeout", () => { // восемь секунд прошли
    const stop = new AbortController();
    setTimeout(() => stop.abort(new DOMException("timeout", "TimeoutError")), 5);
    return stop.signal;
  });
  page({ "/api/today": hang, "/api/pages": hang });
  assert.deepEqual(await load(), DOWN);
});

test("сбой у гостя без русского — по-английски, как демо; пришёл по ссылке бота — по-русски", async () => {
  speaks("nl-NL", "en-GB");
  assert.deepEqual(await visit({}), { lang: "en", down: true });
  for (const answers of [{}, { "/api/login": code(500) }, { "/api/login": code(204) }]) assert.deepEqual(await visit(answers, "#k=a.1.b"), DOWN);
  await visit(ONLINE);
  assert.equal((await visit({})).lang, "ru"); // свой день на экране — русский
});

test("вход по ссылке: ключ уходит в теле запроса и пропадает из адреса", async () => {
  let sent;
  const asked = page({ "/api/login": (options) => { sent = options; return new Response(null, { status: 204 }); },
    "/api/today": json(DAY), "/api/pages": json(PAGES) }, "#k=user.1800000000.sign-_");
  assert.equal((await load()).day.place, "Alkmaar");
  assert.deepEqual([asked[0], sent.method, JSON.parse(sent.body), location.hash], ["/api/login", "POST", { key: "user.1800000000.sign-_" }, ""]);
});

test("окно Telegram: ключ находится, даже когда Telegram дописал в адрес своё, и всё лишнее из адреса уходит", async () => {
  for (const tail of ["&tgWebAppData=user%3D%7B%22id%22%3A1%7D&tgWebAppVersion=9.1", "?tgWebAppData=x&tgWebAppPlatform=android"]) {
    let sent;
    page({ ...ONLINE, "/api/login": (options) => { sent = JSON.parse(options.body); return new Response(null, { status: 204 }); } }, `#k=user.1800000000.sign-_${tail}`);
    assert.equal((await load()).day.place, "Alkmaar");
    assert.deepEqual([sent, location.hash], [{ key: "user.1800000000.sign-_" }, ""]);
  }
});

test("ссылка устарела: без входа — демо и подсказка, со входом — свой день", async () => {
  page({ "/api/login": code(403), "/api/today": code(401), "/api/pages": code(401), "/demo.json": json(DEMO) }, "#k=a.1.b");
  assert.deepEqual(await load(), { ...DEMO, demo: true, stale: true });
  page({ "/api/login": code(403), "/api/today": json(DAY), "/api/pages": json(PAGES) }, "#k=a.1.b");
  assert.equal((await load()).day.place, "Alkmaar");
});

test("сервер не ответил на вход: ключ остаётся в адресе, следующая попытка входит", async () => {
  page({ "/api/today": code(401), "/demo.json": json(DEMO) }, "#k=a.1.b");
  assert.deepEqual([await load(), location.hash], [DOWN, "#k=a.1.b"]); // не демо и не «ссылка устарела»
});

const ONLINE = { "/api/today": json(DAY), "/api/pages": json(PAGES) }, GUEST = { "/api/today": code(401), "/api/pages": code(401), "/demo.json": json(DEMO) };
const COPY = { lang: "ru", day: DAY, pages: PAGES, missing: "broken", copy: true };
const visit = (answers, hash) => { page(answers, hash); return load(); };

test("сеть пропала — последний день и разделы из браузера, с пометкой; вернулась — свежий день без пометки", async () => {
  await visit(ONLINE);
  for (const answers of [{}, { "/api/today": code(500) }, { "/api/today": html }]) assert.deepEqual(await visit(answers), COPY);
  assert.equal((await visit(ONLINE)).copy, undefined);
});

test("день пришёл, разделы нет — разделы из копии; сайт говорит, что их нет, — копию не показываем", async () => {
  await visit(ONLINE);
  const fresh = { ...DAY, place: "Utrecht" };
  assert.deepEqual(await visit({ "/api/today": json(fresh), "/api/pages": code(500) }), { lang: "ru", day: fresh, pages: PAGES, missing: "broken" });
  assert.deepEqual(await visit({ "/api/today": json(fresh), "/api/pages": code(404) }), { lang: "ru", day: fresh, pages: null, missing: "consent" });
});

test("копия стирается: вход закончился, дня на сервере нет, вошёл другой человек, вышел, прошло двое суток", async (t) => {
  const gone = async (...before) => { for (const step of before) await step(); assert.equal(disk.size, 0); assert.deepEqual(await visit({}), DOWN); };
  await gone(() => visit(ONLINE), () => visit(GUEST));
  await gone(() => visit(ONLINE), () => visit({ "/api/today": code(404), "/api/pages": code(404) }));
  await gone(() => visit(ONLINE), () => visit({ "/api/login": code(204) }, "#k=other.1.b"));
  await gone(() => visit(ONLINE), forget);
  await visit(ONLINE);
  t.mock.timers.enable({ apis: ["Date"], now: Date.now() + 2 * 24 * 3600e3 + 1 });
  assert.deepEqual(await visit({}), DOWN);
  assert.equal(disk.size, 0);
});

test("пока ответ идёт, показываем только сегодняшнюю копию и не при входе по ссылке", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: Date.parse("2026-12-22T22:30:00Z") });
  await visit({ ...ONLINE, "/api/today": json({ ...DAY, date: "2026-12-22", tz: "Europe/Amsterdam" }) });
  assert.equal(todayCopy().day.place, "Alkmaar");
  location.hash = "#k=a.1.b";
  assert.equal(todayCopy(), null);
  location.hash = "";
  t.mock.timers.setTime(Date.parse("2026-12-22T23:30:00Z")); // в Алкмаре уже 23 декабря
  assert.equal(todayCopy(), null);
});

test("память браузера закрыта, полна или испорчена — сайт работает как без неё", async () => {
  browser(() => { throw new DOMException("denied", "SecurityError"); });
  assert.equal((await visit(ONLINE)).day.place, "Alkmaar");
  assert.deepEqual([await visit({}), todayCopy()], [DOWN, null]);
  browser({ ...storage, setItem: () => { throw new DOMException("full", "QuotaExceededError"); } });
  assert.equal((await visit(ONLINE)).day.place, "Alkmaar");
  browser(storage);
  for (const broken of ["{", "null", "[]", '{"saved":1}']) { disk.set("dm-day", broken); assert.deepEqual(await visit({}), DOWN); }
});
