// Слова интерфейса и общие детали экранов. Разметка собирается через textContent, без innerHTML.
export const WORDS = {
  en: {
    today: "Today", wardrobe: "Wardrobe", kitchen: "Kitchen", learning: "Learning", leisure: "Leisure", menu: "Sections",
    wear: "Wear", cook: "Cook", say: "Say", watch: "Watch", more: "Also today", now: "Now",
    min: (n) => `${n} min`, kcal: (n) => `${n} kcal`, how: "How to cook it", reveal: "Show translation", trailer: "Trailer",
    items: (n) => `${n} items, each with the day it was last worn.`, look: "Today's outfit", never: "not worn yet",
    forgotten: "Not worn for a while", style: "Fashion and shops", dish: "Dish of the day", cuisine: (name) => name,
    tomorrow: "Tomorrow", fact: "About the dish", out: "Where to eat", products: "In my kitchen",
    topic: "Topic of the day", phrase: "Phrase of the day", tips: "Books and tips", words: "My words", find: "Word or translation",
    all: "All", due: "Time to review", next: "Show more", count: (n) => `${n} ${n === 1 ? "word" : "words"}`,
    none: (query, filter) => (filter ? `Nothing found. The “${filter}” filter is on, try “All”.` : "Nothing found."),
    tonight: "For tonight", premieres: "Premieres", news: "Premieres of the week", further: "More premieres in the article",
    concerts: "My artists live", tickets: "Tickets", library: "My library", film: "film", series: "series", read: "Read the article",
    demo: "This is a demo with sample data.", own: "Your own day opens from the Telegram bot, by invitation only.",
    updated: (t) => `Updated at ${t}`, leave: "Log out", reads: "Articles of the day",
    offline: ["No connection", "This page will refresh by itself once you're back online."],
    silent: ["This site isn't responding", "The page will refresh by itself once it's back."], again: "Refresh",
  },
  ru: {
    today: "Сегодня", wardrobe: "Гардероб", kitchen: "Кухня", learning: "Обучение", leisure: "Досуг", menu: "Разделы",
    wear: "Надеть", cook: "Приготовить", say: "Сказать", watch: "Посмотреть", more: "Ещё сегодня", now: "Сейчас",
    min: (n) => `${n} мин`, kcal: (n) => `${n} ккал`, how: "Как готовить", reveal: "Показать перевод", trailer: "Трейлер",
    items: (n) => `${n} ${plural(n, "вещь", "вещи", "вещей")}. У каждой видно, когда она последний раз была в образе.`, look: "Образ дня", never: "ни разу",
    forgotten: "Давно не было в образах", style: "Мода и магазины", dish: "Блюдо дня", cuisine: (name) => `${name} кухня`,
    tomorrow: "Завтра", fact: "О блюде", out: "Куда сходить", products: "Мои продукты",
    topic: "Тема дня", phrase: "Фраза дня", tips: "Книги и советы", words: "Мой словарь", find: "Слово или перевод",
    all: "Все", due: "Пора повторить", next: "Показать ещё", count: (n) => `${n} ${plural(n, "слово", "слова", "слов")}`,
    none: (query, filter) => (filter ? `Ничего не нашлось. Включён фильтр «${filter}», попробуй «Все».`
      : `Такого слова в словаре нет. Чтобы добавить, напиши боту: «добавь в словарь ${query}».`),
    tonight: "На вечер", premieres: "Премьеры", news: "Премьеры недели", further: "Больше премьер в статье",
    concerts: "Концерты моих артистов", tickets: "Билеты", library: "Моя фильмотека", film: "фильм", series: "сериал", read: "Открыть статью",
    updated: (t) => `Обновлено в ${t}`, copy: (t) => `Это копия от ${t}.`, leave: "Выйти", stay: "Не получилось выйти. Попробуй ещё раз", reads: "Статьи дня",
    wait: ["День ещё собирается", "Появится здесь сам через пару минут."],
    offline: ["Нет связи", "Страница обновится сама, когда связь вернётся."],
    silent: ["Сайт сейчас не отвечает", "Страница обновится сама, когда он ответит. В боте всё на месте."], again: "Обновить",
  },
};
/** Чего не хватает и где это взять: кнопки названы так, как подписаны в боте (проверяет tests/test_site_pages.py). */
export const HINTS = {
  stale: "Ссылка устарела. Возьми новую в боте: «Меню» слева от поля ввода, «Открыть сайт».",
  consent: "Раздел появится, когда откроешь сайт из бота ещё раз: «Меню» слева от поля ввода, «Открыть сайт».",
  broken: "Раздел сейчас недоступен. Загляни через полчаса: бот соберёт его заново.",
  wardrobe: "Шкаф пустой. Наполни его в боте: Гардероб, «Добавить вещи».",
  kitchen: "Продукты не отмечены. Отметь свои в боте: Кухня, «Настроить продукты».",
  words: "Словарь пустой. Наполни его в боте: Обучение, «Добавить слова».",
  learning: "Обучение выключено. Включи его в боте: Обучение, «Выбрать язык».",
  leisure: "Фильмотека пустая. Добавь фильмы и сериалы в боте: Досуг, «Настроить досуг».",
};
export const plural = (n, one, few, many) => ({ one, few }[new Intl.PluralRules("ru").select(n)] ?? many);

/** Элемент с классом, текстом и вложенными элементами; пустые дети пропускаются. */
export function el(tag, props = {}, ...kids) {
  const { cls, text, attrs, ...rest } = props;
  const node = Object.assign(document.createElement(tag), rest);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  for (const [key, value] of Object.entries(attrs ?? {})) node.setAttribute(key, value);
  node.append(...kids.filter(Boolean));
  return node;
}
export const link = (href, text) => (/^https:\/\//.test(href ?? "") ? el("a", { href, text, target: "_blank", rel: "noopener" }) : null);
export const upper = (text) => text.charAt(0).toUpperCase() + text.slice(1);
export function icon(name) {
  const node = el("span", { cls: "icon", attrs: { "aria-hidden": "true" } });
  node.style.setProperty("--icon", `url(/icons/${name}.svg)`);
  return node;
}
/** Постер или фото; не загрузилось — на его месте instead, без него картинка просто исчезает. */
export function picture(url, instead) {
  if (!/^https:\/\//.test(url ?? "")) return instead;
  const image = el("img", { cls: "pic", loading: "lazy", decoding: "async", alt: "" });
  image.addEventListener("error", () => image.replaceWith(...[instead].filter(Boolean)), { once: true });
  image.src = url;
  return image;
}
/** Блок с заголовком; page — раздел, куда ведёт заголовок. */
export function block(cls, title, page, ...kids) {
  return el("section", { cls: `block ${cls}` },
    page ? el("h2", {}, el("a", { href: `/${page}`, text: title })) : el("h2", { text: title }), page && icon(page), ...kids);
}
export const outfit = (look, cls, title, page) => block(cls, title, page,
  el("ul", { cls: "list big" }, ...look.items.map((text) => el("li", { text }))), look.tip && el("p", { cls: "tip", text: look.tip }));

/** Фраза дня: перевод — по нажатию, чтобы сначала вспомнить. */
export function say(phrase, title, w, page) {
  const meaning = el("p", { cls: "meaning", text: phrase.translation, hidden: true, tabIndex: -1 });
  const reveal = el("button", { cls: "reveal", type: "button", text: w.reveal });
  reveal.addEventListener("click", () => { reveal.hidden = true; meaning.hidden = false; meaning.focus(); });
  return block("say", title, page,
    el("p", { cls: "big", text: phrase.text, attrs: phrase.lang ? { lang: phrase.lang } : {} }),
    phrase.translation && reveal, phrase.translation && meaning);
}
export const films = (items, w) => el("div", { cls: "films" }, ...items.map((item) => el("article", {}, picture(item.poster), el("div", {},
  el("h3", { text: item.name }),
  item.meta && el("p", { text: item.meta }),
  item.about && el("p", { cls: "about", text: item.about }),
  link(item.url, w.trailer)))));
export const dishMeta = (dish, w) => [dish.minutes && w.min(dish.minutes), dish.kcal && w.kcal(dish.kcal)].filter(Boolean).join(", ");
