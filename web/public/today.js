// «Сегодня»: погода по частям дня и главное из каждого раздела.
import { block, dishMeta, el, films, link, outfit, say, upper } from "./ui.js";

const degrees = (t) => `${t > 0 ? "+" : t < 0 ? "−" : ""}${Math.abs(Math.round(t))}°`;
const hourIn = (tz) => Number(new Intl.DateTimeFormat("en-GB", { hour: "2-digit", hourCycle: "h23", timeZone: tz }).format(new Date()));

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
      el("h1", { text: weather.lead || day.place, tabIndex: -1 }),
      weather.note && el("p", { cls: "note", text: weather.note }),
      day.facts?.length && el("dl", { cls: "facts" }, ...day.facts.flatMap((fact) => [el("dt", { text: fact.time }), el("dd", { text: fact.label })]))),
    parts.length && skyParts(parts, hour));
}

function cook(dish, w) {
  const meta = dishMeta(dish, w);
  return block("cook", w.cook, "kitchen",
    el("p", { cls: "big", text: dish.name }),
    dish.note && el("p", { cls: "what", text: dish.note }),
    meta && el("p", { cls: "meta", text: meta }),
    dish.ingredients?.length && el("p", { cls: "what", text: `${upper(dish.ingredients.join(", "))}.` }),
    dish.how && el("details", { open: matchMedia("(min-width: 1000px)").matches }, el("summary", { text: w.how }), el("p", { text: dish.how })));
}

/** Ссылка — только на названии, остальное обычным текстом. */
function linked({ text, name, url }) {
  const title = name && text.startsWith(name) && link(url, name);
  return title ? [title, text.slice(name.length)] : [text];
}
const more = (rows, w) => block("more", w.more, "", el("dl", { cls: "rows" }, ...rows.map((row) => el("div", {},
  el("dt", { text: row.label }), el("dd", {}, ...linked(row))))));

export function todayPage({ day, w }) {
  const trio = [day.look?.items?.length && outfit(day.look, "wear main", w.wear, "wardrobe"), day.dish?.name && cook(day.dish, w),
    day.watch?.length && block("watch", w.watch, "leisure", films(day.watch, w))].filter(Boolean);
  const pair = [day.phrase?.text && say(day.phrase, w.say, w, "learning"), day.more?.length && more(day.more, w)].filter(Boolean);
  // Пустой блок не оставляет дыру: соседи по ряду делят его место.
  for (const row of [trio, pair]) if (row.length === 1) row[0].classList.add("wide");
  return [sky(day, w), el("div", { cls: trio.length === 2 ? "blocks two" : "blocks" }, ...trio, ...pair),
    day.quote?.text && el("figure", { cls: "quote" },
      el("blockquote", { text: day.quote.text }), day.quote.author && el("figcaption", { text: day.quote.author }))];
}
