// node --test web/worker.test.mjs — без зависимостей и сети
import assert from "node:assert/strict";
import { test } from "node:test";
import worker, { sign } from "./worker.js";

const SECRET = "test-secret";
const USER = "abcdefghijklmnopqrstuv", OTHER = "ABCDEFGHIJKLMNOPQRSTUV";
const seconds = () => Math.floor(Date.now() / 1000);

function site(secret = SECRET) {
  const kv = new Map(), ttl = new Map();
  const env = { SITE_SECRET: secret, DAYS: { get: async (k) => kv.get(k) ?? null, put: async (k, v, o) => { kv.set(k, v); ttl.set(k, o.expirationTtl); } } };
  const call = (method, path, { headers = {}, text } = {}) => worker.fetch(new Request(`https://dm.test${path}`, {
    method, body: text, headers: { ...(text === undefined ? {} : { "Content-Length": String(new TextEncoder().encode(text).length) }), ...headers },
  }), env);
  return { kv, ttl, call };
}
async function push(call, { kind = "day", user = USER, time = seconds(), text = '{"lang":"ru"}', secret = SECRET, signature, headers } = {}) {
  return call("PUT", `/api/${kind}`, { text, headers: {
    "X-DM-User": user, "X-DM-Time": String(time), "X-DM-Sign": signature ?? await sign(secret, kind, `${user}.${time}\n${text}`), ...headers,
  } });
}
async function token(purpose, user = USER, until = seconds() + 60, secret = SECRET) {
  return `${user}.${until}.${await sign(secret, purpose, `${user}.${until}`)}`;
}
const login = (call, key) => call("POST", "/api/login", { text: JSON.stringify({ key }), headers: { "Content-Type": "application/json" } });
const today = (call, session) => call("GET", "/api/today", { headers: session ? { Cookie: `a=b; __Host-dm=${session}` } : {} });

test("подпись та же, что в Python (tests/test_daily_site.py)", async () => {
  assert.equal(await sign("общий ключ", "login", "abcdefghijklmnopqrstuv.1800000000"), "lxnG_i6oMHKwx0440Btia77QRcDhgMN9ehxJcySX67s");
});

test("бот кладёт день, владелец входит по ссылке и видит свой день", async () => {
  const { call, ttl } = site();
  assert.equal((await push(call)).status, 204);
  assert.equal(ttl.get(`day:${USER}`), 2 * 24 * 3600);
  const entered = await login(call, await token("login"));
  assert.equal(entered.status, 204);
  const set = entered.headers.get("Set-Cookie");
  for (const flag of ["HttpOnly", "Secure", "SameSite=Strict", "Path=/"]) assert.ok(set.includes(flag), flag);
  const answer = await today(call, set.match(/__Host-dm=([^;]+)/)[1]);
  assert.equal(answer.status, 200);
  assert.equal(answer.headers.get("Cache-Control"), "no-store");
  assert.deepEqual(await answer.json(), { lang: "ru" });
});

test("без входа, с чужой, просроченной или подделанной сессией дня нет", async () => {
  const { call } = site();
  await push(call);
  assert.equal((await today(call)).status, 401);
  assert.equal((await today(call, await token("session", USER, seconds() - 1))).status, 401);
  assert.equal((await today(call, await token("session", USER, seconds() + 60, "другой"))).status, 401);
  const mine = (await token("session", OTHER)).split(".");
  assert.equal((await today(call, [USER, ...mine.slice(1)].join("."))).status, 401);
  assert.equal((await today(call, await token("session", OTHER))).status, 404); // вошёл другой — чужой день не виден
});

test("ключ входа не подходит как сессия, а сессия — как ключ входа", async () => {
  const { call } = site();
  await push(call);
  assert.equal((await today(call, await token("login"))).status, 401);
  assert.equal((await login(call, await token("session"))).status, 403);
});

test("просроченная, битая и пустая ссылка входа", async () => {
  const { call } = site();
  assert.equal((await login(call, await token("login", USER, seconds() - 1))).status, 403);
  for (const key of ["", "a.b.c", `${USER}.${seconds() + 60}.!!!`, `${await token("login")}.x`, null, 5]) assert.equal((await login(call, key)).status, 403, String(key));
  assert.equal((await call("POST", "/api/login", { text: "{", headers: { "Content-Type": "application/json" } })).status, 400);
  assert.equal((await call("POST", "/api/login", { text: "key=1", headers: { "Content-Type": "text/plain" } })).status, 415);
});

test("день принимается только с верной свежей подписью", async () => {
  const { call, kv } = site();
  assert.equal((await push(call, { secret: "другой" })).status, 403);
  assert.equal((await push(call, { signature: "" })).status, 403);
  assert.equal((await push(call, { time: seconds() - 301 })).status, 403);
  assert.equal((await push(call, { user: "../../etc" })).status, 403);
  const time = seconds(), signature = await sign(SECRET, "day", `${USER}.${time}\n{"a":1}`);
  assert.equal((await push(call, { time, signature, text: '{"a":2}' })).status, 403);
  assert.equal((await push(call, { time, signature, text: '{"a":1}', user: OTHER })).status, 403);
  assert.equal(kv.size, 0);
});

test("слишком большой день не принимается", async () => {
  const { call, kv } = site();
  assert.equal((await push(call, { text: "x".repeat(512 * 1024 + 1) })).status, 413);
  assert.equal(kv.size, 0);
});

test("разделы лежат отдельно от дня: своя подпись, видны только после входа", async () => {
  const { call, kv, ttl } = site();
  const text = '{"kitchen":{}}', time = seconds();
  const pages = (session) => call("GET", "/api/pages", { headers: session ? { Cookie: `__Host-dm=${session}` } : {} });
  assert.equal((await push(call, { kind: "pages", text, time, signature: await sign(SECRET, "day", `${USER}.${time}\n${text}`) })).status, 403);
  assert.equal((await push(call, { kind: "pages", text })).status, 204);
  assert.deepEqual([...kv.keys()], [`pages:${USER}`]);
  assert.equal(ttl.get(`pages:${USER}`), 2 * 24 * 3600);
  assert.equal((await pages()).status, 401);
  assert.equal((await pages(await token("session", OTHER))).status, 404);
  const session = await token("session");
  assert.equal(await (await pages(session)).text(), text);
  assert.equal((await today(call, session)).status, 404); // дня ещё нет — разделы его не заменяют
});

test("ключ ещё не добавлен — только демо", async () => {
  const { call } = site("");
  assert.equal((await today(call, await token("session"))).status, 401);
  assert.equal((await push(call)).status, 503);
  assert.equal((await login(call, await token("login"))).status, 503);
});

test("выход стирает сессию, чужие адреса — 404", async () => {
  const { call } = site();
  assert.match((await call("POST", "/api/logout")).headers.get("Set-Cookie"), /__Host-dm=; .*Max-Age=0/);
  assert.equal((await call("GET", "/api/day")).status, 404);
  assert.equal((await call("GET", "/nothing")).status, 404);
});
