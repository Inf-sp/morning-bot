// node --test web/data.test.mjs — что покажет страница при каждом ответе сервера; без браузера и сети
import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./public/data.js";

const DOWN = { lang: "ru", down: true };
const DAY = { lang: "ru", place: "Alkmaar" }, PAGES = { kitchen: { tomorrow: "Японская" } };
const DEMO = { lang: "en", day: { place: "Amsterdam" }, pages: {} };
const json = (data, status = 200) => () => new Response(JSON.stringify(data), { status });
const code = (status) => () => new Response(null, { status });
const html = () => new Response("<!doctype html>", { status: 200 }); // так Cloudflare отвечает на пропавший файл
const hang = ({ signal }) => new Promise((_, fail) => signal?.addEventListener("abort", () => fail(signal.reason)));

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

test("вход по ссылке: ключ уходит в теле запроса и пропадает из адреса", async () => {
  let sent;
  const asked = page({ "/api/login": (options) => { sent = options; return new Response(null, { status: 204 }); },
    "/api/today": json(DAY), "/api/pages": json(PAGES) }, "#k=user.1800000000.sign-_");
  assert.equal((await load()).day.place, "Alkmaar");
  assert.deepEqual([asked[0], sent.method, JSON.parse(sent.body), location.hash], ["/api/login", "POST", { key: "user.1800000000.sign-_" }, ""]);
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
