"""Журнал: статьи «Мода недели», «Язык недели» и «Что почитать», блоки «Местная кухня» и «Праздники и фестивали с едой», сообщения в чате."""
from datetime import date
from urllib.parse import quote_plus

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from .article import bullets, card, coming, divided, em, h4, link, opening, p, pull, quote, section, strong, turn
from .builder import MessageBuilder, MessageSpec
from .leisure import _event_date_label, _format_date_label, week_period
from .menu import _with_dot, place_nodes
from .navigation import nav_row

_INTRO = "Что носят сейчас, куда зайти в городе и как беречь вещи."


def event_when(event, today) -> str:
    """«28 ноября», «5–7 декабря»; уже идёт — «до 1 февраля»."""
    start, end = date.fromisoformat(event["start"]), date.fromisoformat(event["end"])
    if start == end:
        return _format_date_label(start)
    if start <= today:
        return f"до {_format_date_label(end)}"
    if start.month == end.month:
        return f"{start.day}–{_format_date_label(end)}"
    return f"{_format_date_label(start)} – {_format_date_label(end)}"


def _event_item(event, today) -> list:
    """«28 ноября · 19:00 · Rekerdijk · **Winterfair** — зимняя ярмарка · бесплатно»."""
    head = " · ".join(part for part in (event_when(event, today), event.get("time"), event.get("place")) if part)
    tail = (f" — {event['about']}" if event.get("about") else "") + (" · бесплатно" if event.get("free") else "")
    return [f"{head} · ", link(event.get("url"), strong(event["name"])), tail]


def food_extras(dishes, events, today) -> list:
    """Конец статьи «Куда сходить»: «Местная кухня» — что попробовать сейчас, и праздники и фестивали с едой."""
    nodes = []
    if dishes:
        nodes += [*section("food", "Местная кухня"), bullets(
            [strong(dish["name"]), f" — {dish['about']}" if dish.get("about") else ""] for dish in dishes)]
    if events:
        nodes += [*section("food", "Праздники и фестивали с едой"), bullets(_event_item(event, today) for event in events)]
    return nodes


def style_title(monday) -> str:
    return f"Мода недели · {week_period(monday)}"


def style_nodes(trends, look, theme, city, shops, events, care, map_url, today, next_title="") -> list:
    """Статья: обложка темы магазинов, тренды (фото со ссылкой на источник, что это, «Как носить» цитатой), «Образ
    недели» крупно, магазины города, «Если хочется…», события о моде, «Служит дольше», тема следующей недели. Пустой
    раздел пропускается."""
    nodes = []
    if trends:
        nodes += [*section("fashion", "Тренды"), *divided(
            card(trend.get("image"), trend["name"], "", link(trend["url"], f"Читать в {trend['source']}"),
                 _with_dot(trend["about"]),
                 *([quote(strong("Как носить: "), _with_dot(trend["how"]))] if trend.get("how") else [])) for trend in trends)]
    if look:
        nodes += [*section("fashion", "Образ недели"), pull(_with_dot(look))]
    if shops:
        nodes += [*section("fashion", f"{theme['title']} · {city}"), *divided(place_nodes(shop, "Сайт") for shop in shops)]
        wants = [(shop["want"], shop["name"]) for shop in shops if shop.get("want")]
        if len(wants) >= 2:
            nodes += [*section("fashion", "Если хочется…"), bullets(
                [f"{want[:1].upper()}{want[1:]} — ", strong(name)] for want, name in wants)]
    if map_url:
        nodes.append(p(link(map_url, f"{theme['title']} на Google Картах")))
    if events:
        nodes += [*section("fashion", "Куда сходить"), bullets(_event_item(event, today) for event in events)]
    nodes += [*section("fashion", "Служит дольше"), *divided([h4(title), p(text)] for title, text in care)]
    if shops:
        osm = any("OpenStreetMap" in (shop.get("sources") or ()) for shop in shops)
        maps = any(not shop.get("sources") for shop in shops)
        source = " и ".join(name for name, used in (("Google Maps", maps), ("OpenStreetMap", osm)) if used)
        nodes.append(p(em(f"Магазины — по данным {source}. Проверь часы работы перед выходом.")))
    return opening("fashion", theme["key"], _INTRO, nodes + coming(next_title))


def style_message(issue, owned=(), care=()) -> MessageSpec:
    """Сообщение со статьёй: тренды пунктами, что из них уже есть в шкафу, образ недели, один магазин; care — советы по
    уходу, когда содержание показывается прямо на экране."""
    b = MessageBuilder()
    b.title(issue["title"])
    b.labeled_list("Тренды", [trend["name"] for trend in issue.get("trends") or []])
    if owned:
        b.spacer()
        b.labeled_list("Уже есть в твоём шкафу", list(owned))
    if issue.get("look"):
        b.spacer()
        b.labeled_line("Образ недели", _with_dot(issue["look"]), lowercase=False)
    if issue.get("shops"):
        shop = issue["shops"][0]
        b.spacer()
        about = shop.get("about") or ""
        b.labeled_line("Куда зайти", _with_dot(f"{shop['name']} — {about[:1].lower()}{about[1:]}" if about else shop["name"]),
                       lowercase=False)
    for title, text in care:
        b.spacer()
        b.labeled_line(title, text, lowercase=False)
    rows = [[InlineKeyboardButton("📰 Открыть статью", url=issue["url"])]] if issue.get("url") else []
    return b.build_stripped(reply_markup=InlineKeyboardMarkup(rows))


def back_markup(back):
    """Под содержанием статьи на экране раздела: «Назад | Главная»."""
    return InlineKeyboardMarkup([nav_row(back)])


def with_link(markup, callback, url):
    """Та же клавиатура, где кнопка callback стала ссылкой на статью."""
    return InlineKeyboardMarkup([[InlineKeyboardButton(button.text, url=url) if button.callback_data == callback else button
                                  for button in row] for row in markup.inline_keyboard])


def language_title(theme) -> str:
    return f"Язык недели · {theme}"


def _tip_nodes(tip) -> list:
    source = link(tip["url"], f"Читать в {tip['source']}") if tip.get("url") else ""
    return card(tip.get("image"), tip["name"], "", source, _with_dot(tip["about"]),
                *([quote(strong("Попробуй: "), _with_dot(tip["how"]))] if tip.get("how") else []))


def _phrase_nodes(row) -> list:
    """Выражение: само, смысл и «Дословно» одной строкой, пример цитатой."""
    literal = [" ", strong("Дословно: "), _with_dot(row["literal"])] if row["literal"] not in ("—", row["meaning"]) else []
    return [h4(row["nl"]), p(_with_dot(row["meaning"][:1].upper() + row["meaning"][1:]), *literal),
            quote(strong("Пример: "), f"{row['example']} → {row['translation']}")]


def _book_nodes(book) -> list:
    query = quote_plus(f"{book['title'].rstrip('?')} {book['author']}")
    return card(book.get("image"), book["title"], "", f"{book['author']} · уровень {book['level']}", book["about"],
                quote(strong("Как читать: "), book["tip"]),
                p(link(f"https://www.google.com/search?tbm=bks&q={query}", "Google Книги"), " · ",
                  link(f"https://www.google.com/search?q={query}+bibliotheek", "Найти в библиотеке")))


def language_nodes(topic, tips, books, media, theme, news, events, today, next_title="") -> list:
    """Учебная статья: обложка темы, советы недели, пять выражений (смысл, дословно, пример), факт крупно, частая ошибка,
    слова из новостей, книги, что послушать и посмотреть, где поговорить, «Проверь себя», задание, тема следующей
    недели. Пустой раздел пропускается."""
    wrong, right, why = theme["trap"]
    nodes = [*section("language", "Советы недели"), *divided(_tip_nodes(tip) for tip in tips),
             *section("language", f"Пять выражений · {theme['title']}"), p(em(theme["intro"])),
             *divided(_phrase_nodes(row) for row in theme["phrases"]),
             *section("language", "Интересный факт"), pull(theme["fact"]),
             *section("language", "Частая ошибка"), p({"tag": "s", "children": [wrong]}, " → ", strong(right)), p(why)]
    if news:
        nodes += section("language", "Слова из новостей недели")
        for row in news:
            nodes += [p(strong(row["word"]), f" → {row['translation']}"),
                      quote(link(row["url"], row["headline"]), f" → {_with_dot(row['headline_ru'])}")]
        nodes.append(p(em(f"Заголовки — {', '.join(dict.fromkeys(row['source'] for row in news))}.")))
    nodes += [*section("language", "Что почитать"), *divided(_book_nodes(book) for book in books),
              *section("language", "Что послушать и посмотреть"), *divided(
                  card("", item["name"], item["url"], f"{item['kind']} · {item['level']}", f"{item['about']} {item['tip']}")
                  for item in media)]
    if events:
        nodes += [*section("language", "Где поговорить и послушать"), bullets(_event_item(event, today) for event in events)]
    nodes += [*section("language", "Проверь себя"), p("Скажи вслух по-нидерландски, не подглядывая в выражения:"),
              bullets((row["meaning"][:1].upper() + row["meaning"][1:] for row in theme["phrases"]), ordered=True),
              *section("language", "Задание на неделю"), quote(theme["task"])]
    return opening("language", topic["key"], topic["intro"], nodes + coming(next_title))


def reads_title(today) -> str:
    return f"Что почитать · {_format_date_label(today)}"


_READS_FULL = 6  # историй с картинкой и пересказом; остальные — списком


def _read_meta(item) -> str:
    """«Quanta · 21 ноября · ENG · 8 мин»."""
    minutes = int(item.get("minutes") or 0)
    return " · ".join(part for part in (str(item.get("source") or "").strip(), _event_date_label(item.get("published")),
                                        str(item.get("lang") or "").strip(), f"{minutes} мин" if minutes else "") if part)


def reads_nodes(items, week_articles, today) -> list:
    """Дайджест дня: главная история, дальше — по одной сильной истории каждой темы (картинка, пересказ, ссылка на
    оригинал), «Ещё почитать» списком и «Журнал недели» — готовые статьи других разделов."""
    def story(item):
        return card(item.get("image"), item["title"], item["link"], _read_meta(item), _with_dot(item.get("about") or ""))

    head, *rest = items
    first, seen = [], {head.get("theme")}
    for item in rest:  # разные темы — вперёд: шесть историй об одном скучны
        if item.get("theme") not in seen:
            seen.add(item.get("theme"))
            first.append(item)
    ordered = [*first, *(item for item in rest if item not in first)]
    full, more = ordered[:_READS_FULL - 1], ordered[_READS_FULL - 1:]
    nodes = [*section("reads", "Главная история"), *story(head)]
    if full:
        nodes += [*section("reads", "Стоит времени"), *divided(story(item) for item in full)]
    if more:
        nodes += [*section("reads", "Ещё почитать"), bullets(
            [link(item["link"], strong(item["title"])), f" — {_read_meta(item)}"] for item in more)]
    if week_articles:
        nodes += [*section("reads", "Журнал недели"), bullets([link(url, title)] for title, url in week_articles)]
    return opening("reads", turn(today.toordinal()),
                   "Пересказ по-русски, оригинал — по ссылке в заголовке. Начни с того, что зацепило.", nodes)


def reads_message(issue) -> MessageSpec:
    """Содержание дайджеста прямо в чате, когда страницы нет: заголовки ссылками на оригиналы."""
    b = MessageBuilder()
    b.title(issue["title"])
    if not issue["items"]:
        b.line("Статьи на сегодня ещё собираются — открой через несколько минут.")
    for item in issue["items"][:_READS_FULL]:
        b.text_line("• ")
        b.bold_link(" ".join(str(item["title"]).split()), str(item["link"]))
        b.line(f" — {_read_meta(item)}")
    rows = [[InlineKeyboardButton("📰 Открыть статью", url=issue["url"])]] if issue.get("url") else []
    return b.build_stripped(reply_markup=InlineKeyboardMarkup(rows))


def language_message(issue, known=(), full=False) -> MessageSpec:
    """Сообщение со статьёй: советы, книги, одно выражение, слова из своего словаря в ней; full — содержание прямо на
    экране раздела: советы с пояснением, все выражения, факт и частая ошибка."""
    b = MessageBuilder()
    b.title(issue["title"])
    b.labeled_list("Советы", [f"{tip['name']} — {tip['how']}" if full and tip.get("how") else tip["name"]
                              for tip in issue["tips"]])
    b.spacer()
    b.labeled_list("Что почитать", [f"{book['title']} — {book['author']}, {book['level']}" for book in issue["books"]])
    b.spacer()
    theme = issue["theme"]
    phrases = [f"{row['nl']} → {row['meaning']}" for row in theme["phrases"]]
    if full:
        b.labeled_list("Выражения", phrases)
        b.spacer()
        b.labeled_line("Интересный факт", theme["fact"], lowercase=False)
        b.spacer()
        b.labeled_line("Частая ошибка", f"{theme['trap'][0]} → {theme['trap'][1]}", lowercase=False)
    else:
        b.labeled_line("Выражение недели", phrases[0], lowercase=False)
    if known:
        b.spacer()
        b.labeled_list("Уже есть в твоём словаре", list(known))
    rows = [[InlineKeyboardButton("📰 Открыть статью", url=issue["url"])]] if issue.get("url") else []
    return b.build_stripped(reply_markup=InlineKeyboardMarkup(rows))
