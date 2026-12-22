// Экран «Сегодня». Данные — /api/today (после входа) или demo.json; разметка собирается через textContent, без innerHTML.
const WORDS = {
  en: {
    wear: "Wear", cook: "Cook", say: "Say", watch: "Watch", more: "Also today",
    now: "Now", hours: "Weather by the hour", rain: (p) => `rain ${p}%`, dry: "dry",
    min: (n) => `${n} min`, kcal: (n) => `${n} kcal`, how: "How to cook it", reveal: "Show translation", trailer: "Trailer",
    demo: "This is a demo with sample data.", own: "Your own day opens from the Telegram bot.",
    updated: (t) => `Updated at ${t}`, out: "Log out", reads: "Articles of the day",
  },
  ru: {
    wear: "Надеть", cook: "Приготовить", say: "Сказать", watch: "Посмотреть", more: "Ещё сегодня",
    now: "Сейчас", hours: "Погода по часам", rain: (p) => `дождь ${p}%`, dry: "сухо",
    min: (n) => `${n} мин`, kcal: (n) => `${n} ккал`, how: "Как готовить", reveal: "Показать перевод", trailer: "Трейлер",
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
const icon = (name) => el("img", { cls: "icon", src: `/icons/${name}.svg`, alt: "" });
const degrees = (t) => `${t > 0 ? "+" : t < 0 ? "−" : ""}${Math.abs(Math.round(t))}°`;
const upper = (text) => text.charAt(0).toUpperCase() + text.slice(1);
const clock = (h) => `${String(h).padStart(2, "0")}:00`;
const hourIn = (tz) => Number(new Intl.DateTimeFormat("en-GB", { hour: "2-digit", hourCycle: "h23", timeZone: tz }).format(new Date()));

// ---------- лента дня ----------
const WET = 50; // с такой вероятности час считается дождливым

function ribbon(day, w) {
  const hours = day.weather.hours;
  const now = day.now ?? hourIn(day.tz); // в демо время задано вместе с датой
  const temps = hours.map((x) => x.t);
  const low = Math.min(...temps), spread = Math.max(1, Math.max(...temps) - low);
  const read = el("p", { cls: "read", attrs: { "aria-live": "polite" } });
  const bars = el("div", { cls: "bars", attrs: { role: "radiogroup", "aria-label": w.hours } });
  bars.style.setProperty("--n", hours.length);
  const state = (x) => (x.rain >= WET ? w.rain(x.rain) : w.dry);

  const pick = (index, focus) => {
    [...bars.children].forEach((bar, k) => {
      bar.setAttribute("aria-checked", String(k === index));
      bar.tabIndex = k === index ? 0 : -1;
    });
    const x = hours[index];
    read.textContent = `${x.h === now ? `${w.now}, ` : ""}${clock(x.h)}: ${degrees(x.t)}, ${state(x)}`;
    if (focus) bars.children[index].focus();
  };
  hours.forEach((x, k) => {
    const bar = el("button", {
      type: "button", cls: ["bar", x.rain >= WET && "wet", x.h < now && "gone"].filter(Boolean).join(" "),
      attrs: { role: "radio", "aria-label": `${clock(x.h)}, ${degrees(x.t)}, ${state(x)}` },
      onclick: () => pick(k), onpointerenter: (event) => event.pointerType === "mouse" && pick(k),
    }, el("i"), el("b", { text: degrees(x.t) }));
    bar.style.setProperty("--high", `${54 + ((x.t - low) / spread) * 46}%`);
    bar.style.setProperty("--k", k);
    bars.append(bar);
  });
  const start = Math.max(0, hours.findIndex((x) => x.h === now));
  bars.addEventListener("pointerleave", () => pick(start));
  bars.addEventListener("keydown", (event) => {
    const step = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const at = [...bars.children].findIndex((bar) => bar.tabIndex === 0);
    pick((at + step + hours.length) % hours.length, true);
  });
  pick(start);

  const labels = el("div", { cls: "hours", attrs: { "aria-hidden": "true" } },
    ...hours.map((x, k) => el("span", { text: String(x.h), cls: k % 3 === 0 ? "key" : "" })));
  labels.style.setProperty("--n", hours.length);
  return { read, bars: [bars, labels, lanes(day.spans ?? [], hours)] };
}

/** Сухое окно, золотой час и событие — блоками под своими часами; подпись ставит place(). */
function lanes(spans, hours) {
  const first = hours[0].h, count = hours.length;
  const box = el("div", { cls: "lanes" });
  for (const span of spans) {
    const start = Math.max(0, span.from - first), end = Math.min(count, span.to - first);
    if (end <= start) continue;
    const from = Math.floor(start), to = Math.ceil(end); // колонка — целый час, минуты (15:50) — отступом внутри
    const bar = el("i"), label = el("span", { text: span.label });
    bar.style.gridColumn = `${from + 1} / ${to + 1}`;
    bar.style.marginLeft = `${((start - from) / (to - from)) * 100}%`;
    bar.style.marginRight = `${((to - end) / (to - from)) * 100}%`;
    const lane = el("div", { cls: `lane ${span.kind}` }, bar, label);
    lane.style.setProperty("--n", count);
    Object.assign(lane.dataset, { start, end, count });
    box.append(lane);
  }
  return box;
}

/** Подпись — с той стороны блока, где свободнее; не помещается ни там, ни там — строкой под блоком. */
function place() {
  for (const lane of document.querySelectorAll(".lane")) {
    const { start, end, count } = lane.dataset, label = lane.lastElementChild;
    const from = Math.floor(start), to = Math.ceil(end);
    // Блок начался или кончился посреди часа — подпись придвигается к нему на ту же долю колонки.
    const sides = [["", `${to + 1} / -1`, count - to, `0 0 0 ${((end - to) / (count - to)) * 100}%`],
      ["before", `1 / ${from + 1}`, from, `0 ${((from - start) / from) * 100}% 0 0`]].sort((a, b) => b[2] - a[2]);
    for (const [cls, column, , margin = "0"] of [sides[0], ["under", `${from + 1} / -1`], ["under", "1 / -1"]]) {
      label.className = cls;
      label.style.gridColumn = column;
      label.style.margin = margin;
      if (label.scrollWidth <= label.clientWidth) break;
    }
  }
}

// ---------- блоки ----------
const block = (cls, title, ...kids) => el("section", { cls: `block ${cls}` }, el("h2", { text: title }), ...kids);

function wear(look, w) {
  return block("wear", w.wear,
    el("ul", { cls: "list big" }, ...look.items.map((text) => el("li", { text }))),
    el("div", { cls: "foothold" }, el("p", { cls: "tip", text: look.tip ?? "" }), icon("wear")));
}

function cook(dish, w) {
  const meta = [dish.minutes && w.min(dish.minutes), dish.kcal && w.kcal(dish.kcal)].filter(Boolean).join(", ");
  return block("cook", w.cook,
    el("p", { cls: "big", text: dish.name }),
    dish.note && el("p", { cls: "what", text: dish.note }),
    meta && el("p", { cls: "meta", text: meta }),
    dish.ingredients?.length && el("p", { cls: "what", text: `${upper(dish.ingredients.join(", "))}.` }),
    dish.how && el("details", { open: matchMedia("(min-width: 1000px)").matches }, el("summary", { text: w.how }), el("p", { text: dish.how })),
    icon("cook"));
}

function say(phrase, w) {
  const meaning = el("p", { cls: "meaning", text: phrase.translation, hidden: true, tabIndex: -1 });
  const reveal = el("button", { cls: "reveal", type: "button", text: w.reveal });
  reveal.addEventListener("click", () => { reveal.hidden = true; meaning.hidden = false; meaning.focus(); });
  return block("say", w.say,
    el("p", { cls: "big", text: phrase.text, attrs: phrase.lang ? { lang: phrase.lang } : {} }),
    phrase.translation && reveal, phrase.translation && meaning, icon("say"));
}

function watch(items, w) {
  return block("watch", w.watch,
    el("div", { cls: "films" }, ...items.map((item) => el("article", {},
      el("h3", { text: item.name }),
      item.meta && el("p", { text: item.meta }),
      item.about && el("p", { cls: "about", text: item.about }),
      link(item.url, w.trailer)))),
    icon("watch"));
}

/** Ссылка — только на названии, остальное обычным текстом. */
function linked({ text, name, url }) {
  const title = name && text.startsWith(name) && link(url, name);
  return title ? [title, text.slice(name.length)] : [text];
}

function more(rows, w) {
  return block("more", w.more, el("dl", {}, ...rows.map((row) => el("div", {},
    el("dt", { text: row.label }), el("dd", {}, ...linked(row))))));
}

// ---------- экран ----------
function show(day, demo) {
  const w = WORDS[day.lang] ?? WORDS.en;
  document.documentElement.lang = day.lang;
  const date = day.date ? new Date(`${day.date}T12:00:00Z`) : new Date();
  const spell = new Intl.DateTimeFormat(day.lang === "en" ? "en-GB" : day.lang, { weekday: "long", day: "numeric", month: "long", timeZone: day.date ? "UTC" : day.tz });
  $("when").replaceChildren(upper(spell.format(date)), el("br"), el("span", { text: day.place ?? "" }));

  const weather = day.weather ?? {};
  const strip = weather.hours?.length ? ribbon(day, w) : { bars: [] };
  const hero = el("section", { cls: "hero" },
    el("div", { cls: "lead" },
      el("h1", { text: weather.lead || day.place }),
      el("div", {}, weather.note && el("p", { cls: "note", text: weather.note }), strip.read)),
    ...strip.bars);
  const blocks = [
    day.look?.items?.length && wear(day.look, w), day.dish?.name && cook(day.dish, w),
    day.phrase?.text && say(day.phrase, w), day.watch?.length && watch(day.watch, w),
    day.more?.length && more(day.more, w),
  ];
  // Пустой блок не оставляет дыру: сосед по ряду занимает всю ширину.
  for (const [a, b] of [[0, 1], [2, 3]]) if (!blocks[a] !== !blocks[b]) (blocks[a] || blocks[b]).classList.add("wide");
  const quote = day.quote?.text && el("figure", { cls: "quote" },
    el("blockquote", { text: day.quote.text }), day.quote.author && el("figcaption", { text: day.quote.author }));
  $("day").replaceChildren(...[hero, el("div", { cls: "blocks" }, ...blocks), quote].filter(Boolean));

  const foot = demo ? [el("span", { text: w.demo }), el("span", { text: w.own })] : [
    day.updated && el("span", { text: w.updated(new Intl.DateTimeFormat("ru", { hour: "2-digit", minute: "2-digit", timeZone: day.tz }).format(new Date(day.updated * 1000))) }),
    link(day.reads, w.reads), el("button", { type: "button", text: w.out, onclick: leave }),
  ];
  $("foot").replaceChildren(...foot.filter(Boolean));
  place();
  document.fonts?.ready.then(place); // свой шрифт шире запасного
  addEventListener("resize", place);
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
