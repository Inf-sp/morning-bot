// Данные сайта: вход по ссылке из бота, свой день и разделы, их копия в браузере, без входа — демо. Разметки здесь нет —
// проверяет web/data.test.mjs.
const WAIT = 8000; // дольше сервер не ждём
const COPY = "dm-day", KEEP = 2 * 24 * 3600e3; // копия живёт столько же, сколько день на сервере

export const ask = (url, options) => fetch(url, { ...options, signal: AbortSignal.timeout(WAIT) });

/** Копия последнего дня; старше двух суток — стирается. Память браузера закрыта или полна — сайт работает без копии. */
function kept() {
  try {
    const { saved, day, pages, missing } = JSON.parse(localStorage.getItem(COPY));
    if (day && Date.now() - saved < KEEP) return { lang: "ru", day, pages, missing };
  } catch {}
  forget();
  return null;
}
function keep({ day, pages, missing }) {
  try { localStorage.setItem(COPY, JSON.stringify({ saved: Date.now(), day, pages, missing })); } catch { forget(); }
}
export function forget() {
  try { localStorage.removeItem(COPY); } catch {}
}

/** Копия, если она сегодняшняя: её видно, пока идёт ответ. Входят по ссылке — нет: день может быть уже чужой. */
export function todayCopy() {
  const copy = location.hash ? null : kept();
  return copy?.day.date === new Date().toLocaleDateString("sv", { timeZone: copy?.day.tz }) ? copy : null; // sv — ГГГГ-ММ-ДД
}

/** Ключ из ссылки бота лежит после «#» — на сервер с адресом он не уходит. Сервер ответил — ключ пропадает из адреса; не
    ответил — остаётся, и следующая попытка войдёт. В своём окне Telegram дописывает за ключом данные о себе: сайту они не нужны. */
async function enter() {
  const key = location.hash.match(/^#k=([\w.-]+)(?:[&?]|$)/)?.[1];
  if (!key) return true;
  const answer = await ask("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key }) });
  if (answer.status >= 500) throw new Error("login");
  history.replaceState(null, "", location.pathname);
  if (answer.ok) forget(); // мог войти другой человек
  return answer.ok;
}

/** missing — почему раздела нет: на сайте нет ни одного — бот ещё не получил согласие; нет только этого — он не собрался. */
async function sections() {
  try {
    const answer = await ask("/api/pages");
    if (answer.ok) return { pages: await answer.json(), missing: "broken" };
    if (answer.status === 404) return { pages: null, missing: "consent" };
  } catch {}
  return { pages: null, missing: "broken" };
}

/** Что показать: { lang, day, pages, missing }, для гостя — demo (stale — ссылка входа устарела). Любой сбой — последний день
    из браузера (copy), а нет его — down: кто это, сервер не сказал, поэтому по-русски — только с ключом бота или русским браузером. */
export async function load() {
  const lang = location.hash || navigator.languages?.some((name) => name.startsWith("ru")) ? "ru" : "en";
  try {
    const entered = await enter();
    const [today, rest] = await Promise.all([ask("/api/today"), sections()]);
    if (today.status >= 500) throw new Error("today");
    if (today.ok) { // вход ещё действует — старая ссылка не мешает
      const next = { lang: "ru", day: await today.json(), ...rest };
      if (!next.pages && next.missing === "broken") next.pages = kept()?.pages ?? null;
      keep(next);
      return next;
    }
    forget(); // вход закончился или день на сервере уже стёрт
    if (today.status !== 401) return { lang: "ru", day: null, ...rest };
    return { ...(await (await ask("/demo.json")).json()), demo: true, stale: !entered };
  } catch {
    const copy = kept();
    return copy ? { ...copy, copy: true } : { lang, down: true };
  }
}
