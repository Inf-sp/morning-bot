// Экран «Сегодня». Данные — /api/today (после входа) или demo.json; разметка собирается через textContent, без innerHTML.
const WORDS = {
  en: {
    wear: "Wear", cook: "Cook", say: "Say", watch: "Watch", more: "Also today",
    now: "Now", min: (n) => `${n} min`, kcal: (n) => `${n} kcal`, how: "How to cook it", reveal: "Show translation", trailer: "Trailer",
    demo: "This is a demo with sample data.", own: "Your own day opens from the Telegram bot.",
    updated: (t) => `Updated at ${t}`, out: "Log out", reads: "Articles of the day",
  },
  ru: {
    wear: "Надеть", cook: "Приготовить", say: "Сказать", watch: "Посмотреть", more: "Ещё сегодня",
    now: "Сейчас", min: (n) => `${n} мин`, kcal: (n) => `${n} ккал`, how: "Как готовить", reveal: "Показать перевод", trailer: "Трейлер",
    updated: (t) => `Обновлено в ${t}`, out: "Выйти", reads: "Статьи дня",
  },
};
const NOTES = {
  stale: "Ссылка устарела. Открой сайт из бота ещё раз.",
  waitTitle: "День ещё собирается", waitText: "Обнови страницу через пару минут.",
  downTitle: "Сайт сейчас не отвечает", downText: "Обнови страницу через минуту. В боте всё на месте.",
};
const $ = (id) => document.getElementById(id);

/** Элемент с классом, текстом и вложенными элементами; пустые дети пропускаются. */
function el(tag, props = {}, ...kids) {
  const { cls, text, attrs, ...rest } = props;
  const node = Object.assign(document.createElement(tag), rest);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  for (const [key, value] of Object.entries(attrs ?? {})) node.setAttribute(key, value);
  node.append(...kids.filter(Boolean));
  return node;
}
const link = (href, text) => (/^https:\/\//.test(href ?? "") ? el("a", { href, text, target: "_blank", rel: "noopener" }) : null);
const degrees = (t) => `${t > 0 ? "+" : t < 0 ? "−" : ""}${Math.abs(Math.round(t))}°`;
const upper = (text) => text.charAt(0).toUpperCase() + text.slice(1);
const hourIn = (tz) => Number(new Intl.DateTimeFormat("en-GB", { hour: "2-digit", hourCycle: "h23", timeZone: tz }).format(new Date()));

// ---------- погода ----------
/** Утро, день, вечер, ночь: значок, градусы и одно слово; прошедшее — бледное. */
function skyParts(parts, now) {
  const list = el("ol", { cls: "parts" }, ...parts.map((part) => el("li", { cls: part.to <= now ? "part gone" : "part" },
    el("h2", { text: part.name }), el("img", { src: `/icons/sky-${part.icon}.svg`, alt: "", width: 128, height: 128 }),
    el("b", { text: degrees(part.t) }), el("p", { text: part.text }))));
  list.style.setProperty("--n", parts.length);
  return list;
}

function sky(day, w) {
  const weather = day.weather ?? {}, parts = weather.parts ?? [];
  const today = day.now !== undefined || day.date === new Intl.DateTimeFormat("en-CA", { timeZone: day.tz }).format(new Date());
  const hour = !today ? 24 : day.now ?? hourIn(day.tz); // в демо время задано вместе с датой; вчерашний день — весь прошёл
  const now = today && weather.hours?.find((x) => x.h === hour);
  return el("section", { cls: parts.length ? "sky full" : "sky" },
    el("div", { cls: "now" },
      now && el("p", { cls: "degrees" }, el("span", { cls: "hush", text: `${w.now} ` }), degrees(now.t)),
      el("h1", { text: weather.lead || day.place }),
      weather.note && el("p", { cls: "note", text: weather.note }),
      day.facts?.length && el("dl", { cls: "facts" }, ...day.facts.flatMap((fact) => [el("dt", { text: fact.time }), el("dd", { text: fact.label })]))),
    parts.length && skyParts(parts, hour));
}

// ---------- блоки ----------
function block(cls, title, name, ...kids) {
  const icon = name && el("span", { cls: "icon", attrs: { "aria-hidden": "true" } });
  if (icon) icon.style.setProperty("--icon", `url(/icons/${name}.svg)`);
  return el("section", { cls: `block ${cls}` }, el("h2", { text: title }), icon, ...kids);
}

function wear(look, w) {
  return block("wear main", w.wear, "wardrobe",
    el("ul", { cls: "list big" }, ...look.items.map((text) => el("li", { text }))),
    look.tip && el("p", { cls: "tip", text: look.tip }));
}

function cook(dish, w) {
  const meta = [dish.minutes && w.min(dish.minutes), dish.kcal && w.kcal(dish.kcal)].filter(Boolean).join(", ");
  return block("cook", w.cook, "kitchen",
    el("p", { cls: "big", text: dish.name }),
    dish.note && el("p", { cls: "what", text: dish.note }),
    meta && el("p", { cls: "meta", text: meta }),
    dish.ingredients?.length && el("p", { cls: "what", text: `${upper(dish.ingredients.join(", "))}.` }),
    dish.how && el("details", { open: matchMedia("(min-width: 1000px)").matches }, el("summary", { text: w.how }), el("p", { text: dish.how })));
}

function say(phrase, w) {
  const meaning = el("p", { cls: "meaning", text: phrase.translation, hidden: true, tabIndex: -1 });
  const reveal = el("button", { cls: "reveal", type: "button", text: w.reveal });
  reveal.addEventListener("click", () => { reveal.hidden = true; meaning.hidden = false; meaning.focus(); });
  return block("say dark", w.say, "learning",
    el("p", { cls: "big", text: phrase.text, attrs: phrase.lang ? { lang: phrase.lang } : {} }),
    phrase.translation && reveal, phrase.translation && meaning);
}

function watch(items, w) {
  return block("watch", w.watch, "leisure",
    el("div", { cls: "films" }, ...items.map((item) => el("article", {},
      el("h3", { text: item.name }),
      item.meta && el("p", { text: item.meta }),
      item.about && el("p", { cls: "about", text: item.about }),
      link(item.url, w.trailer)))));
}

/** Ссылка — только на названии, остальное обычным текстом. */
function linked({ text, name, url }) {
  const title = name && text.startsWith(name) && link(url, name);
  return title ? [title, text.slice(name.length)] : [text];
}

function more(rows, w) {
  return block("more", w.more, "", el("dl", { cls: "rows" }, ...rows.map((row) => el("div", {},
    el("dt", { text: row.label }), el("dd", {}, ...linked(row))))));
}

// ---------- экран ----------
function show(day, demo) {
  const w = WORDS[day.lang] ?? WORDS.en;
  document.documentElement.lang = day.lang;
  const date = day.date ? new Date(`${day.date}T12:00:00Z`) : new Date();
  const spell = new Intl.DateTimeFormat(day.lang === "en" ? "en-GB" : day.lang, { weekday: "long", day: "numeric", month: "long", timeZone: day.date ? "UTC" : day.tz });
  $("when").replaceChildren(upper(spell.format(date)), el("br"), el("span", { text: day.place ?? "" }));

  const trio = [day.look?.items?.length && wear(day.look, w), day.dish?.name && cook(day.dish, w), day.watch?.length && watch(day.watch, w)].filter(Boolean);
  const pair = [day.phrase?.text && say(day.phrase, w), day.more?.length && more(day.more, w)].filter(Boolean);
  // Пустой блок не оставляет дыру: соседи по ряду делят его место.
  for (const row of [trio, pair]) if (row.length === 1) row[0].classList.add("wide");
  const quote = day.quote?.text && el("figure", { cls: "quote" },
    el("blockquote", { text: day.quote.text }), day.quote.author && el("figcaption", { text: day.quote.author }));
  $("day").replaceChildren(...[sky(day, w), el("div", { cls: trio.length === 2 ? "blocks two" : "blocks" }, ...trio, ...pair), quote].filter(Boolean));

  const foot = demo ? [el("span", { text: w.demo }), el("span", { text: w.own })] : [
    day.updated && el("span", { text: w.updated(new Intl.DateTimeFormat("ru", { hour: "2-digit", minute: "2-digit", timeZone: day.tz }).format(new Date(day.updated * 1000))) }),
    link(day.reads, w.reads), el("button", { type: "button", text: w.out, onclick: leave }),
  ];
  $("foot").replaceChildren(...foot.filter(Boolean));
}

function message(title, text) {
  document.documentElement.lang = "ru";
  $("day").replaceChildren(el("section", { cls: "wait" }, el("h1", { text: title }), el("p", { text })));
}

async function leave() {
  await fetch("/api/logout", { method: "POST" }).catch(() => null);
  location.replace("/");
}

/** Ключ из ссылки бота лежит после «#» — на сервер с адресом он не уходит; из адресной строки убираем сразу. */
async function enter() {
  const key = location.hash.match(/^#k=([\w.-]+)$/)?.[1];
  if (!key) return true;
  history.replaceState(null, "", "/");
  const answer = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key }) }).catch(() => null);
  return Boolean(answer?.ok);
}

async function start() {
  const entered = await enter();
  const answer = await fetch("/api/today").catch(() => null);
  if (answer?.status === 200) return show(await answer.json(), false); // вход ещё действует — старая ссылка не мешает
  if (!entered) {
    $("notice").textContent = NOTES.stale;
    $("notice").hidden = false;
  }
  if (answer?.status === 404) return message(NOTES.waitTitle, NOTES.waitText);
  if (!answer || answer.status >= 500) return message(NOTES.downTitle, NOTES.downText);
  return show(await (await fetch("/demo.json")).json(), true);
}

start();
