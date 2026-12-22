"""Тексты сайта «DM | Daily Manager» из полей «Моего дня»: строки сводки → заголовок погоды, лента, «Ещё сегодня».

Только форматирование: данные собирает daily_site.py. На сайте вместо « · » — запятые, значков-эмодзи нет."""
import re

from util import cap_sentence, local_today

from . import leisure as leisure_ui
from . import myday as myday_ui
from .builder import MessageBuilder

FIRST_HOUR, LAST_HOUR = 7, 22  # часы ленты дня
_TIME = re.compile(r"(\d{1,2}):(\d\d)(?:\s*[–-]\s*(\d{1,2}):(\d\d))?")


def _plain(text) -> str:
    return ", ".join(part.strip() for part in " ".join(str(text or "").split()).split(" · ") if part.strip())


def weather(line) -> dict:
    """«дождь днём, до +6° · ветер до 7 м/с · золотой час с 15:50 по 16:40» → заголовок «Дождь днём, до +6°» и строка
    под ним «Ветер до 7 м/с.»; золотой час — на ленте."""
    lead, *rest = [part.strip() for part in str(line or "").split(" · ") if part.strip()] or [""]
    if lead.endswith(".") or len(lead) > 60:  # «Погода сейчас недоступна — остальная сводка всё равно готова.»
        lead, rest = "", [lead, *rest]
    note = " ".join(cap_sentence(part).rstrip(".") + "." for part in rest if not part.startswith("золотой час"))
    return {"lead": cap_sentence(lead).replace("до +", "до\u00a0+").replace("до -", "до\u00a0−"), "note": note}


def _span(kind, text, label, hours=0):
    """Отрезок ленты по времени в тексте («08:00–13:00»); только начало — длиной hours."""
    found = _TIME.search(str(text or ""))
    if not found:
        return None
    start = int(found[1]) + int(found[2]) / 60
    end = int(found[3]) + int(found[4]) / 60 if found[3] else start + hours
    return {"kind": kind, "from": round(start, 2), "to": round(end, 2), "label": label} if end > start else None


def spans(fields) -> list:
    """Под лентой: окно для велосипеда, золотой час и событие с временем."""
    found = []
    bike = str(fields.get("bike") or "")
    if bike:
        found.append(_span("bike", bike, cap_sentence(re.split(r"\s\d", bike, maxsplit=1)[0]) + " для велосипеда"))
    golden = re.search(r"золотой час с (\d\d:\d\d) по (\d\d:\d\d)", str(fields.get("weather_line") or ""))
    if golden:
        time = f"{golden[1]}–{golden[2]}"
        found.append(_span("golden", time, f"Золотой час {time}"))
    events = [line for line in fields.get("holidays") or [] if isinstance(line, dict)] + [fields.get("event") or {}]
    for event in events:
        if event.get("time") and event.get("name"):
            found.append(_span("event", event["time"], f"{_plain(event['name'])}, {event['time']}", hours=1))
    return [span for span in found if span and span["to"] > FIRST_HOUR and span["from"] <= LAST_HOUR]


def _row(label, text, name="", url="") -> dict:
    """Строка «Ещё сегодня»; name — начало текста, на нём ссылка."""
    row = {"label": label, "text": cap_sentence(_plain(text))}
    return {**row, "name": _plain(name), "url": url} if name and str(url or "").startswith("https://") else row


def rows(fields) -> list:
    """«Ещё сегодня»: то, что в сводке строками, — подпись и текст; порядок сводки."""
    found, trip = [], fields.get("vacation") or {}
    for works in fields.get("rail_works") or []:
        found.append(_row("Поезда", " · ".join(part for part in (
            myday_ui._works_section(works.get("title")).replace(" - ", " – "),
            myday_ui._works_period(works.get("start"), works.get("end"), local_today()),
            myday_ui._works_level(works.get("level"))) if part)))
    if fields.get("air"):
        _emoji, label, text = fields["air"]
        found.append(_row(label, text))
    for line in fields.get("holidays") or []:
        if isinstance(line, dict):
            when = myday_ui._when_where("", line)
            about = cap_sentence(str(line.get("about") or "").strip())
            found.append(_row("Сегодня в городе", " · ".join(part for part in (line.get("name"), when) if part)
                              + (f". {about}" if about else ""), line.get("name"), line.get("url")))
        else:
            label, sep, text = str(line).partition(": ")
            found.append(_row(label, text) if sep and len(label.split()) <= 2 else _row("Праздник", line))
    found += [_row("О стране", line.split(" ", 1)[-1]) for line in trip.get("country") or []]
    if trip.get("country_fact"):
        found.append(_row("Факт дня", trip["country_fact"]))
    event = fields.get("event") or {}
    if event.get("name"):
        _emoji, label, meta = leisure_ui._event_meta(event)
        found.append(_row(label, " · ".join(str(part) for part in (event["name"], *meta) if str(part or "").strip()),
                          event["name"], event.get("url")))
    found += [_row("Небо", text) for _emoji, text in fields.get("sky") or []]
    if fields.get("premiere"):
        b = MessageBuilder()
        myday_ui._premiere_line(b, fields["premiere"])
        spec = b.build_stripped()  # «🎬 Премьера в кино · Уличный боец · боевик»
        label, _sep, text = spec.text.partition(" · ")
        if text:
            url = next((entity.url for entity in spec.entities or [] if getattr(entity, "url", None)), "")
            found.append(_row(label.split(" ", 1)[-1], text, re.split(r" · | — ", text)[0], url))
    if fields.get("city_fact"):
        found.append(_row("Город в цифрах", fields["city_fact"]))
    return [row for row in found if row["text"]]


def phrase(fields) -> dict:
    """Фраза дня и перевод; нет фразы — {}."""
    text, translation = myday_ui._split_word_translation(fields.get("word_line"))
    return {"text": text, "translation": translation, "lang": fields.get("word_lang") or ""} if text else {}


def dish(data) -> dict:
    """Блюдо дня: название, оригинал или описание, время, калории, продукты, приготовление."""
    if not (data or {}).get("name"):
        return {}
    found = {"name": data["name"], "note": data.get("original") or data.get("note") or "",
             "minutes": data.get("minutes"), "kcal": data.get("kcal"),
             "ingredients": list(data.get("ingredients") or []), "how": data.get("how") or ""}
    return {key: value for key, value in found.items() if value}


def film(pick) -> dict:
    """Карточка «Посмотреть»: «2007, драма, 2 ч 40 мин»."""
    meta = [str(part) for part in (*(pick.get("meta") or ()), pick.get("runtime")) if str(part or "").strip()]
    return {"kind": pick.get("kind"), "name": pick["name"], "meta": ", ".join(meta), "about": pick.get("about") or "",
            "url": pick.get("url") or ""}


def screen():
    """Экран «Сайт» при первом открытии: что это, что уходит на сайт и сколько работает ссылка."""
    b = MessageBuilder()
    b.title("🖥 Сайт")
    b.line("Твой день на одном экране: погода по часам, образ, блюдо, фраза и кино.")
    b.spacer()
    b.line("На сайт уходит только сегодняшний день, без имени и данных Telegram.")
    b.spacer()
    b.italic("Ссылка работает 10 минут, вход сохранится в браузере на 90 дней. Не пересылай её: по ней откроется твой день.")
    b.newline()
    return b.build_stripped()
