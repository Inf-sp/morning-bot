// API сайта: бот кладёт готовый день и разделы (PUT /api/day, /api/pages) и стирает их (POST /api/off), вход по ссылке из бота
// (POST /api/login), выдача после входа (GET /api/today, /api/pages).
// Всё подписано одним ключом SITE_SECRET (daily_site.py). Telegram id сюда не приходит — только код пользователя.
const DAY_TTL = 2 * 24 * 3600; // день без обновлений стирается сам: закрыли доступ к боту — исчез и сайт
const SESSION_TTL = 90 * 24 * 3600;
const LINK_TTL = 600; // столько же ссылку входа держит бот: daily_site.LINK_SECONDS
const CLOCK_SKEW = 300;
const MAX_BODY = 512 * 1024; // в разделах — весь словарь
const COOKIE = "__Host-dm";
const USER = /^[\w-]{22}$/;

const now = () => Math.floor(Date.now() / 1000);
const reply = (status, body = null, headers = {}) =>
  new Response(body, { status, headers: { "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", ...headers } });
const cookie = (value, age) => `${COOKIE}=${value}; Path=/; Max-Age=${age}; Secure; HttpOnly; SameSite=Strict`;

const key = (secret, use) =>
  crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, [use]);

/** Подпись с назначением: ключ входа не подойдёт как сессия, а сессия — как отправка дня. */
export async function sign(secret, purpose, data) {
  const bytes = await crypto.subtle.sign("HMAC", await key(secret, "sign"), new TextEncoder().encode(`${purpose}\n${data}`));
  return btoa(String.fromCharCode(...new Uint8Array(bytes))).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
}

async function valid(secret, purpose, data, signature) {
  let bytes;
  try {
    bytes = Uint8Array.from(atob(String(signature).replaceAll("-", "+").replaceAll("_", "/")), (c) => c.charCodeAt(0));
  } catch {
    return false;
  }
  return crypto.subtle.verify("HMAC", await key(secret, "verify"), bytes, new TextEncoder().encode(`${purpose}\n${data}`));
}

/** «код.срок.подпись» → код пользователя, если подпись верна, срок не вышел и после выдачи сайт не отключали. */
async function userOf(env, purpose, ttl, token) {
  const [user, until, signature, ...rest] = String(token ?? "").split(".");
  if (rest.length || !USER.test(user) || !/^\d{10}$/.test(until) || Number(until) < now()) return "";
  if (!(await valid(env.SITE_SECRET, purpose, `${user}.${until}`, signature))) return "";
  return Number(until) - ttl > Number(await env.DAYS.get(`off:${user}`)) ? user : "";
}

/** Запрос от бота → код пользователя, если подпись верна и время свежее. */
async function fromBot(env, purpose, request, text = "") {
  const user = request.headers.get("X-DM-User") ?? "", time = request.headers.get("X-DM-Time") ?? "";
  if (!USER.test(user) || !/^\d{10}$/.test(time) || Math.abs(now() - Number(time)) > CLOCK_SKEW) return "";
  return (await valid(env.SITE_SECRET, purpose, `${user}.${time}\n${text}`, request.headers.get("X-DM-Sign"))) ? user : "";
}

/** Тело запроса не больше MAX_BODY; без длины или длиннее — null. */
async function body(request) {
  const size = Number(request.headers.get("Content-Length") || NaN);
  if (!(size > 0 && size <= MAX_BODY)) return null;
  const text = await request.text();
  return text.length <= MAX_BODY ? text : null;
}

/** kind — «day» или «pages»: у каждого своя подпись и своя запись в KV. */
async function put(kind, request, env) {
  const text = await body(request);
  if (text === null) return reply(413);
  const user = await fromBot(env, kind, request, text);
  if (!user) return reply(403);
  await env.DAYS.put(`${kind}:${user}`, text, { expirationTtl: DAY_TTL });
  return reply(204);
}

/** «Отключить сайт» в боте: данные стираются, входы и ссылки, выданные раньше, больше не действуют. */
async function off(request, env) {
  const user = await fromBot(env, "off", request);
  if (!user) return reply(403);
  await env.DAYS.put(`off:${user}`, String(now()), { expirationTtl: SESSION_TTL });
  await Promise.all([env.DAYS.delete(`day:${user}`), env.DAYS.delete(`pages:${user}`)]);
  return reply(204);
}

async function login(request, env) {
  if (!request.headers.get("Content-Type")?.startsWith("application/json")) return reply(415);
  let token = "";
  try {
    token = JSON.parse((await body(request)) ?? "{}").key;
  } catch {
    return reply(400);
  }
  const user = await userOf(env, "login", LINK_TTL, token);
  if (!user) return reply(403);
  const session = `${user}.${now() + SESSION_TTL}`;
  return reply(204, null, { "Set-Cookie": cookie(`${session}.${await sign(env.SITE_SECRET, "session", session)}`, SESSION_TTL) });
}

async function get(kind, request, env) {
  const token = (request.headers.get("Cookie") ?? "").split(/;\s*/).find((part) => part.startsWith(`${COOKIE}=`))?.slice(COOKIE.length + 1);
  const user = token && (await userOf(env, "session", SESSION_TTL, token));
  if (!user) return reply(401);
  const data = await env.DAYS.get(`${kind}:${user}`);
  return data ? reply(200, data, { "Content-Type": "application/json; charset=utf-8" }) : reply(404);
}

export default {
  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    if (!pathname.startsWith("/api/")) return reply(404, "Not found");
    const route = `${request.method} ${pathname}`;
    if (route === "POST /api/logout") return reply(204, null, { "Set-Cookie": cookie("", 0) });
    if (!env.SITE_SECRET) return reply(request.method === "GET" ? 401 : 503); // ключ ещё не добавлен — только демо
    if (route === "GET /api/today") return get("day", request, env);
    if (route === "GET /api/pages") return get("pages", request, env);
    if (route === "POST /api/login") return login(request, env);
    if (route === "PUT /api/day") return put("day", request, env);
    if (route === "PUT /api/pages") return put("pages", request, env);
    if (route === "POST /api/off") return off(request, env);
    return reply(404);
  },
};
