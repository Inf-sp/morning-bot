"""Журнал недели: статья «Мода недели», блоки «Местная кухня» и «Праздники и фестивали с едой», сообщения в чате."""
from datetime import date
from urllib.parse import quote_plus

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from .builder import MessageBuilder, MessageSpec
from .leisure import _format_date_label, week_period
from .menu import _with_dot, place_nodes
from .navigation import nav_row

_INTRO = "Что носят сейчас, куда зайти в городе и как беречь вещи."


def _p(*children):
    return {"tag": "p", "children": list(children)}


def _em(text):
    return {"tag": "em", "children": [text]}


def _strong(text):
    return {"tag": "strong", "children": [text]}


def _link(url, *children):
    return {"tag": "a", "attrs": {"href": url}, "children": list(children)} if str(url or "").startswith("http") else children[0]


def _section(title) -> list:
    """«• • •» по центру и заголовок раздела — как в «Премьерах» и «Куда сходить»."""
    return [{"tag": "aside", "children": ["• • •"]}, {"tag": "h3", "children": [title]}]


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


def _event_item(event, today) -> dict:
    """«28 ноября · 19:00 · Rekerdijk · **Winterfair** — зимняя ярмарка · бесплатно»."""
    head = " · ".join(part for part in (event_when(event, today), event.get("time"), event.get("place")) if part)
    tail = (f" — {event['about']}" if event.get("about") else "") + (" · бесплатно" if event.get("free") else "")
    return {"tag": "li", "children": [f"{head} · ", _link(event.get("url"), _strong(event["name"])), tail]}


def food_extras(dishes, events, today) -> list:
    """Конец статьи «Куда сходить»: «Местная кухня» — что попробовать сейчас, и праздники и фестивали с едой."""
    nodes = []
    if dishes:
        nodes += [*_section("Местная кухня"), {"tag": "ul", "children": [
            {"tag": "li", "children": [_strong(dish["name"]), f" — {dish['about']}" if dish.get("about") else ""]}
            for dish in dishes]}]
    if events:
        nodes += [*_section("Праздники и фестивали с едой"),
                  {"tag": "ul", "children": [_event_item(event, today) for event in events]}]
    return nodes


def style_title(monday) -> str:
    return f"Мода недели · {week_period(monday)}"


def style_nodes(trends, look, shops_title, city, shops, events, care, map_url, today) -> list:
    """Статья: тренды (фото, что это, как носить, источник), «Образ недели», магазины города, «Если хочется…», события
    о моде, «Служит дольше». Пустой раздел пропускается."""
    nodes = [_p(_em(_INTRO))]
    if trends:
        nodes += _section("Тренды")
        for index, trend in enumerate(trends):
            if index:
                nodes.append({"tag": "hr"})
            if str(trend.get("image") or "").startswith("https://"):
                nodes.append({"tag": "figure", "children": [{"tag": "img", "attrs": {"src": trend["image"]}}]})
            nodes += [{"tag": "h4", "children": [trend["name"]]}, _p(_with_dot(trend["about"]))]
            if trend.get("how"):
                nodes.append(_p(_strong("Как носить: "), _with_dot(trend["how"])))
            nodes.append(_p(_link(trend["url"], f"Читать в {trend['source']}")))
    if look:
        nodes += [*_section("Образ недели"), _p(_with_dot(look))]
    if shops:
        nodes += _section(f"{shops_title} · {city}")
        for index, shop in enumerate(shops):
            if index:
                nodes.append({"tag": "hr"})
            nodes += place_nodes(shop, "Сайт")
        wants = [(shop["want"], shop["name"]) for shop in shops if shop.get("want")]
        if len(wants) >= 2:
            nodes += [*_section("Если хочется…"), {"tag": "ul", "children": [
                {"tag": "li", "children": [f"{want[:1].upper()}{want[1:]} — {name}"]} for want, name in wants]}]
    if map_url:
        nodes.append(_p(_link(map_url, f"{shops_title} на Google Картах")))
    if events:
        nodes += [*_section("Куда сходить"), {"tag": "ul", "children": [_event_item(event, today) for event in events]}]
    nodes += [*_section("Служит дольше"), *(_p(_strong(f"{title}. "), text) for title, text in care)]
    if shops:
        osm = any("OpenStreetMap" in (shop.get("sources") or ()) for shop in shops)
        maps = any(not shop.get("sources") for shop in shops)
        source = " и ".join(name for name, used in (("Google Maps", maps), ("OpenStreetMap", osm)) if used)
        nodes.append(_p(_em(f"Магазины — по данным {source}. Проверь часы работы перед выходом.")))
    return nodes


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
    nodes = []
    if str(tip.get("image") or "").startswith("https://"):
        nodes.append({"tag": "figure", "children": [{"tag": "img", "attrs": {"src": tip["image"]}}]})
    nodes += [{"tag": "h4", "children": [tip["name"]]}, _p(_with_dot(tip["about"]))]
    if tip.get("how"):
        nodes.append(_p(_strong("Попробуй: "), _with_dot(tip["how"])))
    if tip.get("url"):
        nodes.append(_p(_link(tip["url"], f"Читать в {tip['source']}")))
    return nodes


def _phrase_nodes(row) -> list:
    """Выражение: само, смысл, «Дословно», «Пример»."""
    nodes = [{"tag": "h4", "children": [row["nl"]]}, _p(row["meaning"][:1].upper() + row["meaning"][1:])]
    if row["literal"] not in ("—", row["meaning"]):
        nodes.append(_p(_em(f"Дословно: {row['literal']}")))
    return nodes + [_p(_strong("Пример: "), f"{row['example']} → {row['translation']}")]


def _book_nodes(book) -> list:
    nodes = []
    if str(book.get("image") or "").startswith("https://"):
        nodes.append({"tag": "figure", "children": [{"tag": "img", "attrs": {"src": book["image"]}}]})
    query = quote_plus(f"{book['title'].rstrip('?')} {book['author']}")
    return nodes + [{"tag": "h4", "children": [book["title"]]},
                    _p(_em(f"{book['author']} · уровень {book['level']}")), _p(book["about"]),
                    _p(_strong("Как читать: "), book["tip"]),
                    _p(_link(f"https://www.google.com/search?tbm=bks&q={query}", "Google Книги"), " · ",
                       _link(f"https://www.google.com/search?q={query}+bibliotheek", "Найти в библиотеке"))]


def _divided(blocks) -> list:
    """Блоки раздела через линию."""
    nodes = []
    for index, block in enumerate(blocks):
        nodes += ([{"tag": "hr"}] if index else []) + block
    return nodes


def language_nodes(topic, tips, books, media, theme, news, events, today) -> list:
    """Учебная статья: советы темы недели, пять выражений (смысл, дословно, пример), факт, частая ошибка, слова из
    новостей, книги, что послушать и посмотреть, где поговорить, задание. Пустой раздел пропускается."""
    nodes = [_p(_em(topic["intro"])), *_section("Советы недели"), *_divided([_tip_nodes(tip) for tip in tips]),
             *_section(f"Пять выражений · {theme['title']}"), _p(_em(theme["intro"])),
             *_divided([_phrase_nodes(row) for row in theme["phrases"]]),
             *_section("Интересный факт"), _p(theme["fact"])]
    wrong, right, why = theme["trap"]
    nodes += [*_section("Частая ошибка"), _p({"tag": "s", "children": [wrong]}, " → ", _strong(right)), _p(why)]
    if news:
        nodes += _section("Слова из новостей недели")
        for row in news:
            nodes += [_p(_strong(row["word"]), f" → {row['translation']}"),
                      _p(_link(row["url"], row["headline"]), f" → {_with_dot(row['headline_ru'])}")]
        nodes.append(_p(_em(f"Заголовки — {', '.join(dict.fromkeys(row['source'] for row in news))}.")))
    nodes += [*_section("Что почитать"), *_divided([_book_nodes(book) for book in books]),
              *_section("Что послушать и посмотреть"), *_divided([
                  [{"tag": "h4", "children": [_link(item["url"], item["name"])]},
                   _p(_em(f"{item['kind']} · {item['level']}")), _p(f"{item['about']} {item['tip']}")] for item in media])]
    if events:
        nodes += [*_section("Где поговорить и послушать"),
                  {"tag": "ul", "children": [_event_item(event, today) for event in events]}]
    nodes += [*_section("Задание на неделю"), _p(theme["task"])]
    return nodes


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
