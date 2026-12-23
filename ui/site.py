"""Тексты сайта «DM | Daily Manager» из полей «Моего дня»: строки сводки → погода, части дня, «Ещё сегодня».

Только форматирование: данные собирает daily_site.py. На сайте вместо « · » — запятые, значков-эмодзи нет."""
import re

from util import cap_sentence, local_today

from . import leisure as leisure_ui
from . import myday as myday_ui
from .builder import MessageBuilder

PARTS = {"Утром": ("Утро", 8, 12), "Днём": ("День", 12, 18), "Вечером": ("Вечер", 18, 24), "Ночью": ("Ночь", 24, 32)}
_WET = {"❄️": "snow", "🌩️": "storm"}
_TIME = re.compile(r"(\d{1,2}):(\d\d)(?:\s*[–-]\s*(\d{1,2}):(\d\d))?")


def _plain(text) -> str:
    return ", ".join(part.strip() for part in " ".join(str(text or "").split()).split(" · ") if part.strip())


def weather(line) -> dict:
    """«дождь днём, до +6° · ветер до 7 м/с · золотой час с 15:50 по 16:40» → заголовок «Дождь днём, до +6°» и строка
    под ним «Ветер до 7 м/с.»; золотой час — строкой с временем (facts)."""
    lead, *rest = [part.strip() for part in str(line or "").split(" · ") if part.strip()] or [""]
    if lead.endswith(".") or len(lead) > 60:  # «Погода сейчас недоступна — остальная сводка всё равно готова.»
        lead, rest = "", [lead, *rest]
    note = " ".join(cap_sentence(part).rstrip(".") + "." for part in rest if not part.startswith("золотой час"))
    return {"lead": cap_sentence(lead).replace("до +", "до\u00a0+").replace("до -", "до\u00a0−"), "note": note}


def part(period, wet, sky) -> dict:
    """Часть дня из прогноза (weather.forecast_periods): значок сайта, температура и одно слово о погоде.
    wet — осадки реальны, sky — «sunny», «partly» или «cloudy»."""
    label, dark = period["label"], period["label"] in ("Вечером", "Ночью")
    if wet:
        icon = _WET.get(period["icon"], "rain")
        text = f"{'снег' if icon == 'snow' else 'дождь'} {period['rain']:.0f}%"
    elif period.get("fog"):
        icon, text = "fog", "туман"
    elif period["icon"] == "💨":
        icon, text = "wind", f"ветер до {max(period['winds']):.0f} м/с"
    else:
        icon, text = "cloud" if sky == "cloudy" else "moon" if dark else "sun" if sky == "sunny" else "partly", "сухо"
    name, _start, end = PARTS[label]
    return {"name": name, "to": end, "icon": icon, "t": round(float(period["tmax"])), "text": text}


def facts(fields) -> list:
    """Под погодой — строки с временем по порядку: окно для велосипеда, золотой час и событие."""
    found = []
    bike = str(fields.get("bike") or "")
    time = _TIME.search(bike)
    if time:
        found.append({"label": cap_sentence(re.split(r"\s\d", bike, maxsplit=1)[0]) + " для велосипеда", "time": time[0]})
    golden = re.search(r"золотой час с (\d\d:\d\d) по (\d\d:\d\d)", str(fields.get("weather_line") or ""))
    if golden:
        found.append({"label": "Золотой час", "time": f"{golden[1]}–{golden[2]}"})
    events = [line for line in fields.get("holidays") or [] if isinstance(line, dict)] + [fields.get("event") or {}]
    for event in events:
        if event.get("name") and _TIME.search(str(event.get("time") or "")):
            found.append({"label": _plain(event["name"]), "time": str(event["time"])})
    return sorted(found, key=lambda fact: int(fact["time"].partition(":")[0]))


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


def picture(url, size="w342") -> str:
    """Картинка для сайта — только TMDb и Deezer (их же разрешает web/public/_headers), размером под страницу; иначе ""."""
    url = str(url or "")
    if url.startswith("https://image.tmdb.org/t/p/"):
        return re.sub(r"/t/p/\w+/", f"/t/p/{size}/", url, count=1)
    return url.replace("/1000x1000-", "/500x500-") if re.match(r"https://[a-z0-9-]+\.dzcdn\.net/", url) else ""


def film(pick, poster="") -> dict:
    """Карточка «Посмотреть»: «2007, драма, 2 ч 40 мин»."""
    meta = [str(part) for part in (*(pick.get("meta") or ()), pick.get("runtime")) if str(part or "").strip()]
    card = {"kind": pick.get("kind"), "name": pick["name"], "meta": ", ".join(meta), "about": pick.get("about") or "",
            "url": pick.get("url") or ""}
    return card | ({"poster": poster} if (poster := picture(poster, "w500")) else {})


def topic(card, lesson) -> dict:
    """Тема дня: карточка темы (lesson), пока её нет — полный разбор."""
    found = {"name": card["topic"], "meaning": (lesson or card).get("meaning"), "text": (lesson or card).get("explain"),
             "examples": (lesson or {}).get("examples") or [{"text": card["more"], "translation": card["more_translation"]}]}
    return {key: value for key, value in found.items() if value}


def premiere(line, item, poster="") -> dict:
    """Премьера: строка «Досуга на сегодня» (ui.leisure.today_week_premiere) — вид, название, «драма, Netflix, 26 ноября»."""
    first = (line.get("meta") or [""])[0]
    meta = [part.rsplit(" ", 1)[-1] if part == item.get("country_label") else part  # «🇩🇪 DE» → «DE»
            for part in line.get("meta") or () if part != first or line["kind"] == "music"]
    found = {"kind": line["kind"], "name": _plain(line["name"]), "meta": ", ".join(meta),
             "about": line.get("about") or "", "url": line.get("url") or "", "poster": picture(poster)}
    return {key: value for key, value in found.items() if value}


def title(name, kind, year, poster="") -> dict:
    """Фильм или сериал «Моей фильмотеки»."""
    found = {"name": name, "kind": {"сериал": "series", "фильм": "movie"}.get(kind), "year": year, "poster": picture(poster)}
    return {key: value for key, value in found.items() if value}


def concert(item, photo="") -> dict:
    """Концерт артиста из «Моей музыки»: дата — отдельно, её пишет страница."""
    found = {"name": item.get("artist") or item.get("title"), "date": item.get("date"), "time": item.get("time"),
             "place": ", ".join(part for part in (item.get("venue"), item.get("city")) if part),
             "price": item.get("price"), "url": item.get("url"), "photo": picture(photo)}
    return {key: value for key, value in found.items() if value}


def screen(first=True):
    """Экран «Сайт»: при первом открытии — что это и что уходит на сайт, дальше — только сколько работают кнопки входа."""
    b = MessageBuilder()
    b.title("🖥 Сайт")
    if not first:
        b.italic("Кнопки «Открыть…» работают 10 минут. Не пересылай это сообщение: по кнопкам откроются твои данные. "
                 "«Отключить сайт» сотрёт их с сайта и закончит вход на всех устройствах.")
        b.newline()
        return b.build_stripped()
    b.line("Твой день на одном экране и разделы: Гардероб, Кухня, Обучение, Досуг.")
    b.spacer()
    b.line("На сайт уходят сегодняшний день, шкаф, продукты, словарь, фильмотека и концерты твоих артистов — без имени и "
           "данных Telegram. Видно их только тебе, после входа.")
    b.spacer()
    b.line("Передумаешь — «Отключить сайт»: с сайта всё сотрётся, вход закончится на всех устройствах. В боте ничего не пропадёт.")
    b.spacer()
    b.italic("Кнопки «Открыть…» работают 10 минут, вход сохранится на 90 дней. Не пересылай это сообщение: по кнопкам "
             "откроются твои данные.")
    b.newline()
    return b.build_stripped()


def switched_off(done):
    """Ответ на «Отключить сайт»; done=False — сайт не ответил, стереть данные сейчас не вышло."""
    b = MessageBuilder()
    if done:
        b.title("✅ Сайт отключён")
        b.line("Данные с него стёрты, в боте всё на месте. Вход на всех устройствах закончится в течение минуты.")
        b.spacer()
        b.italic("Включить снова — «Меню» слева от поля ввода, «Открыть сайт».")
        b.newline()
        return b.build_stripped()
    b.title("🖥 Сайт")
    b.line("Не получилось стереть данные с сайта. Попробуй ещё раз.")
    b.spacer()
    b.italic("Новое туда уже не уходит, а прежнее сотрётся само за двое суток.")
    b.newline()
    return b.build_stripped()
