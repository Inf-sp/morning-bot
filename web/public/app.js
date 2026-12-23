// Сайт «DM | Daily Manager»: меню, переходы между разделами, загрузка и обновление. Сами данные — data.js.
import { ask, forget, load, todayCopy } from "./data.js";
import { kitchenPage, leisurePage, learningPage, wardrobePage } from "./pages.js";
import { todayPage } from "./today.js";
import { WORDS, el, icon, link, upper } from "./ui.js";

const PAGES = { today: todayPage, wardrobe: wardrobePage, kitchen: kitchenPage, learning: learningPage, leisure: leisurePage };
const NOTES = {
  stale: "Ссылка устарела. Открой сайт из бота ещё раз.",
  waitTitle: "День ещё собирается", waitText: "Появится здесь сам через пару минут.",
  downTitle: "Сайт сейчас не отвечает", downText: "Попробуй через минуту. В боте всё на месте.",
  offline: "Нет связи.", silent: "Сайт сейчас не отвечает.", copy: (time) => `Это копия от ${time}.`,
  again: "Обновить", stay: "Не получилось выйти. Попробуй ещё раз",
};
const SLOW = 400, FRESH = 5 * 60e3, RETRY = 30e3; // мс: показать копию или заглушки; обновить день; спросить снова, пока дня или связи нет
const $ = (id) => document.getElementById(id);
const path = (name) => (name === "today" ? "/" : `/${name}`);
const current = () => Object.keys(PAGES).find((name) => path(name) === location.pathname) ?? "today";
let state = {}, asked = 0, shown = "", drawn = ""; // данные; когда спросили; какой раздел на экране и с какими данными

const message = (title, text) => [el("section", { cls: "wait" }, el("h1", { text: title, tabIndex: -1 }), el("p", { text }),
  el("button", { type: "button", cls: "next", text: NOTES.again, onclick: () => renew() }))];

const clock = (day, how) => new Intl.DateTimeFormat("ru", { ...how, timeZone: day.tz }).format(new Date(day.updated * 1000));
const TIME = { hour: "2-digit", minute: "2-digit" };

/** Данные идут дольше обычного: сегодняшний день уже есть в браузере — показать его, нет — пустые блоки на местах будущих. */
function waiting() {
  const copy = todayCopy();
  if (copy) { state = copy; return draw(); }
  const empty = (...names) => names.map((name) => el("div", { cls: `block ${name}` }));
  const parts = el("div", { cls: "parts" }, ...["", "", "", ""].map(() => el("div", { cls: "part" })));
  parts.style.setProperty("--n", 4);
  drawn = "";
  $("page").setAttribute("aria-busy", "true");
  $("page").replaceChildren(...(current() === "today" ? [
    el("div", { cls: "sky full" }, el("div", { cls: "now" }, el("p", { cls: "degrees", text: "\u00a0" })), parts),
    el("div", { cls: "blocks" }, ...empty("wear", "cook", "watch", "say", "more")),
  ] : [
    el("div", { cls: "head" }, el("p", { cls: "title", text: "\u00a0" })),
    el("div", { cls: "lead" }, ...empty("main"), el("div", { cls: "side" }, ...empty("", ""))),
  ]));
}

function draw() {
  const { day, pages, missing, lang, demo, down, stale, copy } = state, w = WORDS[lang], name = current();
  const now = JSON.stringify([name, new Date().getHours(), state]);
  if (now === drawn) return; // нового нет — страница не дёргается
  drawn = now;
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
  const recipe = name === shown && $("page").querySelector("details")?.open; // открытый рецепт переживает обновление дня
  $("page").removeAttribute("aria-busy");
  $("page").replaceChildren(...nodes.filter(Boolean));
  if (recipe) $("page").querySelector("details")?.setAttribute("open", "");
  shown = name;
  $("notice").textContent = stale ? NOTES.stale
    : copy ? `${navigator.onLine ? NOTES.silent : NOTES.offline} ${NOTES.copy(`${clock(day, { day: "numeric", month: "long" })}, ${clock(day, TIME)}`)}` : "";
  $("notice").hidden = !(stale || copy);

  const foot = demo ? [el("span", { text: w.demo }), el("span", { text: w.own })] : [
    day?.updated && el("span", { text: w.updated(clock(day, TIME)) }),
    link(day?.reads, w.reads), !down && el("button", { type: "button", text: w.leave, onclick: leave }),
  ];
  $("foot").replaceChildren(...foot.filter(Boolean));
}

/** Переход внутри сайта: без перезагрузки, фокус — на заголовок нового раздела. */
function go(event) {
  const to = event.target.closest?.('a[href^="/"]');
  if (!to || !state.lang || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  if (to.pathname !== location.pathname) history.pushState(null, "", to.pathname);
  const turn = () => { draw(); scrollTo(0, 0); $("page").querySelector("h1")?.focus({ preventScroll: true }); };
  if (document.startViewTransition && !matchMedia("(prefers-reduced-motion: reduce)").matches) document.startViewTransition(turn);
  else turn();
}

async function leave(event) {
  const answer = await ask("/api/logout", { method: "POST" }).catch(() => null);
  if (answer?.ok) { forget(); location.replace("/"); }
  else event.target.textContent = NOTES.stay;
}

/** Спросить данные и показать. Сеть пропала — на экране остаётся прежний день с пометкой. quiet — спросил не человек: без заглушек. */
async function renew(quiet) {
  const mine = asked = Date.now(), slow = quiet || state.day ? 0 : setTimeout(waiting, SLOW);
  const next = await load();
  clearTimeout(slow);
  if (mine !== asked) return; // пока ждали, спросили ещё раз — покажет тот ответ
  state = !next.down || !state.day ? next : state.demo ? state : { ...state, copy: true };
  draw();
}

/** Вернулся на вкладку, она давно открыта или вернулась связь — день обновляется сам. Демо не меняется; пока печатают в поиске,
    страницу не трогаем. */
function refresh(event) {
  const old = !state.day || state.copy, due = state.demo ? Infinity : !old ? FRESH : event?.type === "online" ? 0 : RETRY;
  if (!document.hidden && Date.now() - asked >= due && !document.activeElement?.matches("input")) renew(true);
}

/** Окно внутри Telegram: на всю высоту, шапка белая, прокрутка не сворачивает его. Без библиотеки Telegram: чужих скриптов на
    странице нет. В браузере TelegramWebviewProxy нет. */
function inTelegram() {
  const tell = (event, data = {}) => window.TelegramWebviewProxy?.postEvent(event, JSON.stringify(data));
  tell("web_app_ready");
  tell("web_app_expand");
  tell("web_app_setup_swipe_behavior", { allow_vertical_swipe: false });
  for (const part of ["header", "background", "bottom_bar"]) tell(`web_app_set_${part}_color`, { color: "#ffffff" });
}

inTelegram();
document.addEventListener("click", go);
addEventListener("popstate", () => state.lang && draw());
addEventListener("hashchange", () => { if (location.hash) renew(); }); // ссылка из бота открылась в уже открытой вкладке
document.addEventListener("visibilitychange", refresh);
addEventListener("pageshow", refresh);
addEventListener("online", refresh);
setInterval(refresh, RETRY);
await renew();
navigator.serviceWorker?.register("/sw.js").catch(() => {}); // страница открывается и без сети
