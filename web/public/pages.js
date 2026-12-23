// Гардероб, Кухня, Обучение, Досуг: главный блок — то же, что в «Сегодня», но целиком; ниже — свои данные раздела.
import { HINTS, block, dishMeta, el, films, link, outfit, picture, say } from "./ui.js";

const head = (title, note) => el("header", { cls: "head" }, el("h1", { cls: "title", text: title, tabIndex: -1 }), note && el("p", { text: note }));
const article = (url, title, w) => link(url, w.read) && block("paper", title, "", link(url, w.read));
const hint = (text) => el("p", { cls: "block hint", text });
const part = (title, note, ...kids) => el("section", { cls: "part-of" },
  el("div", { cls: "part-head" }, el("h2", { text: title }), note && el("p", { text: note })), ...kids);
/** Главный блок и столбец рядом; главного нет — столбец встаёт строкой. */
function lead(main, ...side) {
  side = side.filter(Boolean);
  if (!main && !side.length) return null;
  return el("div", { cls: main && side.length ? "lead" : "lead alone" }, main, side.length && el("div", { cls: "side" }, ...side));
}
/** Полки: у каждой категории свой блок, высота — по содержимому. */
const shelves = (list, row) => el("div", { cls: "shelves" }, ...list.map((shelf) => block("shelf", shelf.name, "", el("ul", {}, ...shelf.items.map(row)))));

/** «2026-12-19» → «3 дня назад». */
function ago(iso, today, lang) {
  const days = Math.round((Date.parse(today) - Date.parse(iso)) / 864e5);
  return new Intl.RelativeTimeFormat(lang, { numeric: "auto" }).format(-Math.max(0, days), "day");
}

export function wardrobePage({ day, data, missing, today, lang, w }) {
  const closet = data?.closet ?? [], total = closet.reduce((sum, shelf) => sum + shelf.items.length, 0);
  return [head(w.wardrobe, total && w.items(total)),
    lead(day?.look?.items?.length && outfit(day.look, "main outfit", w.look),
      data?.forgotten?.name && block("", w.forgotten, "", el("p", { cls: "big", text: data.forgotten.name }),
        el("p", { cls: "what", text: ago(new Date(Date.parse(today) - data.forgotten.days * 864e5).toISOString().slice(0, 10), today, lang) })),
      article(data?.article, w.style, w)),
    total ? shelves(closet, (item) => el("li", {}, el("span", { text: item.name }),
      el("span", { cls: "when-worn", text: item.last ? ago(item.last, today, lang) : w.never }))) : hint(HINTS[data ? "wardrobe" : missing])];
}

function recipe(dish, data, w) {
  const meta = [data?.cuisine && w.cuisine(data.cuisine), dishMeta(dish, w)].filter(Boolean).join(", ");
  const steps = (dish.how ?? "").split(/(?<=[.!?])\s+(?=\p{Lu})/u).filter(Boolean);
  return block("main recipe", w.dish, "",
    el("p", { cls: "big", text: dish.name }), dish.note && el("p", { cls: "what", text: dish.note }), meta && el("p", { cls: "meta", text: meta }),
    el("div", { cls: "cooking" },
      dish.ingredients?.length && el("ul", {}, ...dish.ingredients.map((text) => el("li", { text }))),
      steps.length && el("ol", {}, ...steps.map((text) => el("li", { text })))));
}

export function kitchenPage({ day, data, missing, w }) {
  return [head(w.kitchen),
    lead(day?.dish?.name && recipe(day.dish, data, w),
      data?.tomorrow && block("", w.tomorrow, "", el("p", { cls: "big", text: w.cuisine(data.tomorrow) })),
      data?.fact && block("", w.fact, "", el("p", { text: data.fact })), article(data?.article, w.out, w)),
    data?.products?.length ? part(w.products, "", shelves(data.products, (text) => el("li", { text }))) : hint(HINTS[data ? "kitchen" : missing])];
}

const lesson = (topic, lang, w) => block("main topic", w.topic, "",
  el("p", { cls: "big", text: topic.name, attrs: { lang } }), topic.meaning && el("p", { cls: "meta", text: topic.meaning }),
  topic.text && el("p", { cls: "what", text: topic.text }),
  topic.examples?.length && el("dl", { cls: "examples" }, ...topic.examples.map((example) => el("div", {},
    el("dt", { text: example.text, attrs: { lang } }), el("dd", { text: example.translation })))));

const PAGE = matchMedia("(min-width: 640px)").matches ? 60 : 24; // слов за раз: весь словарь на экран не нужен
const kept = { query: "", filter: "", shown: PAGE, library: false }; // что искал и раскрыл — остаётся, когда день обновился
const plain = (text) => text.toLowerCase().replaceAll("ё", "е");

/** Словарь: поиск по слову и переводу, фильтр — всё, «Пора повторить» или часть речи. */
function dictionary(words, lang, w) {
  const kinds = [...new Set(words.map((word) => word[2]))];
  const filters = [[w.all, () => true], [w.due, (word) => word[3]], ...kinds.map((kind) => [kind, (word) => word[2] === kind])]
    .map(([name, fits]) => ({ name, fits, count: words.filter(fits).length })).filter((filter) => filter.count);
  const field = el("input", { type: "search", id: "find", placeholder: w.find, autocomplete: "off", spellcheck: false, value: kept.query });
  const total = el("p", { cls: "hush", attrs: { "aria-live": "polite" } }), list = el("ul", { cls: "words" });
  const next = el("button", { type: "button", cls: "next", text: w.next });
  const chips = filters.map((item) => el("button", { type: "button", cls: "chip", text: `${item.name} ${item.count}` }));

  const draw = () => {
    const query = plain(field.value.trim()), filter = filters.find((item) => item.name === kept.filter) ?? filters[0];
    kept.query = field.value;
    const found = words.filter((word) => filter.fits(word) && (!query || plain(`${word[0]}\n${word[1]}`).includes(query)));
    chips.forEach((chip, k) => chip.setAttribute("aria-pressed", String(filters[k] === filter)));
    list.replaceChildren(...found.slice(0, kept.shown).map(([term, translation]) =>
      el("li", {}, el("b", { text: term, attrs: { lang } }), el("span", { text: translation }))));
    if (!found.length) list.append(el("li", { text: w.none(field.value.trim(), filter === filters[0] ? "" : filter.name) }));
    total.textContent = w.count(found.length);
    next.hidden = found.length <= kept.shown;
  };
  chips.forEach((chip, k) => chip.addEventListener("click", () => { kept.filter = filters[k].name; kept.shown = PAGE; draw(); }));
  field.addEventListener("input", () => { kept.shown = PAGE; draw(); });
  next.addEventListener("click", () => { kept.shown += PAGE * 2; draw(); });
  draw();
  return part(w.words, "", el("div", { cls: "block dictionary" },
    el("label", { cls: "hush", htmlFor: "find", text: w.find }), field, el("div", { cls: "chips" }, ...chips), total, list, next));
}

export function learningPage({ day, data, missing, w }) {
  const phrase = day?.phrase?.text && say(day.phrase, w.phrase, w);
  const empty = !data ? missing : data.lang ? "words" : "learning";
  return [head(w.learning),
    lead(data?.topic?.name && lesson(data.topic, data.lang, w), phrase, article(data?.article, w.tips, w)),
    data?.words?.length ? dictionary(data.words, data.lang, w) : hint(HINTS[empty])];
}

/** Дата концерта: «сб, 28 ноября, 19:30». */
const when = (item, lang) => [new Intl.DateTimeFormat(lang === "en" ? "en-GB" : lang, { weekday: "short", day: "numeric", month: "long", timeZone: "UTC" })
  .format(new Date(`${item.date}T12:00:00Z`)), item.time].filter(Boolean).join(", ");

const LIBRARY = 24;
function library(items, w) {
  const tile = (item) => el("li", {}, picture(item.poster, el("div", { cls: "tile" }, el("p", { text: item.name }))),
    item.poster && el("p", { cls: "name", text: item.name }),
    el("p", { text: [item.kind && w[item.kind === "series" ? "series" : "film"], item.year].filter(Boolean).join(", ") }));
  const list = el("ul", { cls: "tiles" }, ...items.slice(0, kept.library ? undefined : LIBRARY).map(tile));
  const next = !kept.library && items.length > LIBRARY && el("button", { type: "button", cls: "next", text: w.next });
  if (next) next.addEventListener("click", () => { kept.library = true; list.append(...items.slice(LIBRARY).map(tile)); list.children[LIBRARY].tabIndex = -1; list.children[LIBRARY].focus(); next.remove(); });
  return part(w.library, "", list, next);
}

/** Подпись, которую TMDb требует у своих постеров; текст и логотип — их, без изменений. */
const credit = () => el("div", { cls: "credit" },
  el("img", { src: "/icons/tmdb.svg", alt: "TMDB", width: 123, height: 16 }),
  el("p", { text: "This website uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.", attrs: { lang: "en" } }));

export function leisurePage({ day, data, missing, lang, w }) {
  return [head(w.leisure),
    lead(day?.watch?.length && block("main tonight", w.tonight, "", films(day.watch, w)),
      data?.premieres?.length ? block("paper", w.premieres, "", el("ul", { cls: "premieres" }, ...data.premieres.map((item) => el("li", {}, picture(item.poster),
        el("div", {}, el("h3", {}, link(item.url, item.name) ?? item.name), item.meta && el("p", { text: item.meta }))))),
        link(data.article, w.further)) : article(data?.article, w.news, w)),
    data?.concerts?.length && part(w.concerts, "", el("ul", { cls: "concerts" }, ...data.concerts.map((item) => el("li", { cls: "block" }, picture(item.photo),
      el("h3", { text: item.name }), item.date && el("p", { cls: "meta", text: when(item, lang) }), item.place && el("p", { text: item.place }),
      item.price && el("p", { text: item.price }), link(item.url, w.tickets))))),
    data?.library?.length ? library(data.library, w) : hint(HINTS[data ? "leisure" : missing]),
    JSON.stringify([day?.watch, data]).includes("//image.tmdb.org/") && credit()];
}
