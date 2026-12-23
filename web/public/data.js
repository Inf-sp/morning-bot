// Данные сайта: вход по ссылке из бота, свой день и разделы, без входа — демо. Разметки здесь нет — проверяет web/data.test.mjs.
const WAIT = 8000; // дольше сервер не ждём

export const ask = (url, options) => fetch(url, { ...options, signal: AbortSignal.timeout(WAIT) });

/** Ключ из ссылки бота лежит после «#» — на сервер с адресом он не уходит. Сервер ответил — ключ пропадает из адреса; не
    ответил — остаётся, и следующая попытка войдёт. */
async function enter() {
  const key = location.hash.match(/^#k=([\w.-]+)$/)?.[1];
  if (!key) return true;
  const answer = await ask("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key }) });
  if (answer.status >= 500) throw new Error("login");
  history.replaceState(null, "", location.pathname);
  return answer.ok;
}

/** missing — почему раздела нет: на сайте нет ни одного — бот ещё не получил согласие; нет только этого — он не собрался. */
async function sections() {
  try {
    const answer = await ask("/api/pages");
    if (answer.ok) return { pages: await answer.json(), missing: "broken" };
    return { pages: null, missing: answer.status === 404 ? "consent" : "broken" };
  } catch {
    return { pages: null, missing: "broken" };
  }
}

/** Что показать: { lang, day, pages, missing }, для гостя — demo (stale — ссылка входа устарела); любой сбой — down. */
export async function load() {
  try {
    const entered = await enter();
    const [today, rest] = await Promise.all([ask("/api/today"), sections()]);
    if (today.status >= 500) throw new Error("today");
    // вход ещё действует — старая ссылка не мешает
    if (today.status !== 401) return { lang: "ru", day: today.ok ? await today.json() : null, ...rest };
    return { ...(await (await ask("/demo.json")).json()), demo: true, stale: !entered };
  } catch {
    return { lang: "ru", down: true };
  }
}
