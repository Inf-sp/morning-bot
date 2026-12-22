// Сайт «DM | Daily Manager»: вход, данные (/api/today и /api/pages, без входа — demo.json), меню и переходы между разделами.
import { kitchenPage, leisurePage, learningPage, wardrobePage } from "./pages.js";
import { todayPage } from "./today.js";
import { WORDS, el, icon, link, upper } from "./ui.js";

const PAGES = { today: todayPage, wardrobe: wardrobePage, kitchen: kitchenPage, learning: learningPage, leisure: leisurePage };
const NOTES = {
  stale: "Ссылка устарела. Открой сайт из бота ещё раз.",
  waitTitle: "День ещё собирается", waitText: "Обнови страницу через пару минут.",
  downTitle: "Сайт сейчас не отвечает", downText: "Обнови страницу через минуту. В боте всё на месте.",
};
const $ = (id) => document.getElementById(id);
const path = (name) => (name === "today" ? "/" : `/${name}`);
const current = () => Object.keys(PAGES).find((name) => path(name) === location.pathname) ?? "today";
let state; // { day, pages, missing, demo, lang, down }

const message = (title, text) => [el("section", { cls: "wait" }, el("h1", { text: title, tabIndex: -1 }), el("p", { text }))];

function draw() {
  const { day, pages, missing, lang, demo, down } = state, w = WORDS[lang], name = current();
  document.documentElement.lang = lang;
  document.title = name === "today" ? "DM | Daily Manager" : `${w[name]} | DM`;
  const today = day?.date ?? new Date().toISOString().slice(0, 10);
  const spell = new Intl.DateTimeFormat(lang === "en" ? "en-GB" : lang, { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });
  $("when").replaceChildren(upper(spell.format(new Date(`${today}T12:00:00Z`))), el("br"), el("span", { text: day?.place ?? "" }));
  $("menu").setAttribute("aria-label", w.menu);
  $("menu").replaceChildren(...Object.keys(PAGES).map((key) =>
    el("a", { href: path(key), attrs: key === name ? { "aria-current": "page" } : {} }, icon(key), el("span", { text: w[key] }))));

  const nodes = down ? message(NOTES.downTitle, NOTES.downText)
    : name === "today" && !day ? message(NOTES.waitTitle, NOTES.waitText)
      : PAGES[name]({ day, data: pages?.[name], missing, today, lang, w });
  $("page").replaceChildren(...nodes.filter(Boolean));

  const foot = demo ? [el("span", { text: w.demo }), el("span", { text: w.own })] : [
    day?.updated && el("span", { text: w.updated(new Intl.DateTimeFormat("ru", { hour: "2-digit", minute: "2-digit", timeZone: day.tz }).format(new Date(day.updated * 1000))) }),
    link(day?.reads, w.reads), !down && el("button", { type: "button", text: w.leave, onclick: leave }),
  ];
  $("foot").replaceChildren(...foot.filter(Boolean));
}

/** Переход внутри сайта: без перезагрузки, фокус — на заголовок нового раздела. */
function go(event) {
  const to = event.target.closest?.('a[href^="/"]');
  if (!to || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  if (to.pathname !== location.pathname) history.pushState(null, "", to.pathname);
  const turn = () => { draw(); scrollTo(0, 0); $("page").querySelector("h1")?.focus({ preventScroll: true }); };
  if (document.startViewTransition && !matchMedia("(prefers-reduced-motion: reduce)").matches) document.startViewTransition(turn);
  else turn();
}

async function leave() {
  await fetch("/api/logout", { method: "POST" }).catch(() => null);
  location.replace("/");
}

/** Ключ из ссылки бота лежит после «#» — на сервер с адресом он не уходит; из адресной строки убираем сразу. */
async function enter() {
  const key = location.hash.match(/^#k=([\w.-]+)$/)?.[1];
  if (!key) return true;
  history.replaceState(null, "", location.pathname);
  const answer = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key }) }).catch(() => null);
  return Boolean(answer?.ok);
}

async function load() {
  const entered = await enter();
  const [today, pages] = await Promise.all(["/api/today", "/api/pages"].map((url) => fetch(url).catch(() => null)));
  if (!today || today.status >= 500) return { lang: "ru", down: true };
  if (today.status !== 401) { // вход ещё действует — старая ссылка не мешает
    // разделов на сайте нет — бот ещё не получил согласие; нет одного — он не собрался
    return { lang: "ru", day: today.ok ? await today.json() : null, pages: pages?.ok ? await pages.json() : null, missing: pages?.status === 404 ? "consent" : "broken" };
  }
  if (!entered) {
    $("notice").textContent = NOTES.stale;
    $("notice").hidden = false;
  }
  const demo = await (await fetch("/demo.json")).json();
  return { ...demo, demo: true };
}

state = await load();
draw();
document.addEventListener("click", go);
addEventListener("popstate", draw);
