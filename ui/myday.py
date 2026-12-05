import re
from datetime import date
from telegram import MessageEntity

from .text import finish_dot
from .builder import MessageBuilder, MessageSpec
from .leisure import trailer_link, youtube_music_link
from util import cap_sentence


def _compact_line(b, emoji, label, content):
    b.text_line(f"{emoji} ")
    b.labeled_line(label, content)
    b.spacer()


_MONTHS_GENITIVE = ("", "января", "февраля", "марта", "апреля", "мая", "июня",
                    "июля", "августа", "сентября", "октября", "ноября", "декабря")


def _works_period(start, end, today=None):
    """«с 5 по 12 октября»; «с 30 сентября по 2 октября»; один день — «10 октября»; работы уже идут — только конец:
    «до 30 ноября»."""
    if not start or not end:
        return ""
    if today is not None and start <= today < end:
        return f"до {end.day} {_MONTHS_GENITIVE[end.month]}"
    if start == end:
        return f"{start.day} {_MONTHS_GENITIVE[start.month]}"
    if start.month == end.month and start.year == end.year:
        return f"с {start.day} по {end.day} {_MONTHS_GENITIVE[end.month]}"
    return f"с {start.day} {_MONTHS_GENITIVE[start.month]} по {end.day} {_MONTHS_GENITIVE[end.month]}"


def _works_section(title):
    """«Alkmaar – Uitgeest – Hoorn» → «Alkmaar - Hoorn» (крайние станции); без двух станций — как есть."""
    parts = [part.strip() for part in re.split(r"\s[-–—]\s", str(title or "")) if part.strip()]
    return f"{parts[0]} - {parts[-1]}" if len(parts) >= 2 else str(title or "").strip()


def _works_level(level) -> str:
    """«Меньше поездов.» → «меньше поездов»: продолжение строки после «·», без точки."""
    level = str(level or "").strip().rstrip(".")
    return f"{level[:1].lower()}{level[1:]}" if level else ""


def _works_group(b, works_list) -> None:
    """Несколько работ — одним блоком: «🚧 **Работы на ЖД:**», пункты «• Amsterdam – Enkhuizen · до 30 ноября»,
    ниже общее «Меньше поездов на обоих направлениях.»; что с поездами разное — у каждого пункта своё."""
    from util import local_today
    today = local_today()
    levels = {_works_level(works.get("level")) for works in works_list}
    same = len(levels) == 1 and "" not in levels
    b.text_line("🚧 ")
    b.bold("Работы на ЖД:")
    b.newline()
    for works in works_list:
        section = _works_section(works.get("title")).replace(" - ", " – ")
        period = _works_period(works.get("start"), works.get("end"), today)
        level = "" if same else _works_level(works.get("level"))
        b.line("• " + " · ".join(part for part in (section, period, level) if part))
    if same:
        level = next(iter(levels))
        where = "на обоих направлениях" if len(works_list) == 2 else "на всех направлениях"
        b.line(f"{level[:1].upper()}{level[1:]} {where}.")


def _works_text(works, today=None) -> str:
    """«Haarlem - Alkmaar до 30 ноября · меньше поездов»: участок и даты слитно, дальше — что с поездами."""
    period = _works_period(works.get("start"), works.get("end"), today)
    joiner = " " if period.startswith(("с ", "до ")) else " · "  # «… до 30 ноября», но «Station Alkmaar · 10 октября»
    head = joiner.join(part for part in (_works_section(works.get("title")), period) if part)
    return " · ".join(part for part in (head, _works_level(works.get("level"))) if part)


def _split_word_translation(value):
    """Разделяет иностранную фразу и перевод для отдельного spoiler-entity."""
    value = str(value or "")
    if "→" not in value:
        return cap_sentence(value.strip()), ""
    term, translation = value.split("→", 1)
    return cap_sentence(term.strip()), cap_sentence(translation.strip())


def week_holidays(city, period, holidays, events) -> MessageSpec:
    """Недельная рассылка: «🎉 Праздники и мероприятия · Alkmaar · 3–9 ноября», «Праздники:» — «• 11 ноября —
    Sint-Maarten: дети с фонариками…», «В городе:» — «• 3–8 ноября — Filmfestival Alkmaar — кинофестиваль»."""
    from util import _MONTHS

    def day_label(value):
        from datetime import date
        day = date.fromisoformat(value)
        return f"{day.day} {_MONTHS[day.month - 1]}"

    def span(start, end):
        if start == end:
            return day_label(start)
        if start[:7] == end[:7]:
            return f"{int(start[8:])}–{day_label(end)}"
        return f"{day_label(start)} – {day_label(end)}"

    b = MessageBuilder()
    b.title(" · ".join(part for part in ("🎉 Праздники и мероприятия", city, period) if part))
    if holidays:
        b.bold("Праздники:")
        b.newline()
        for holiday in holidays:
            b.line(f"• {day_label(holiday['date'])} — {holiday['name']}"
                   + (f": {holiday['about']}." if holiday.get("about") else ""))
    if events:
        if holidays:
            b.spacer()
        b.bold("В городе:")
        b.newline()
        for event in events:
            b.text_line(f"• {span(event['start'], event['end'])} — ")
            url = str(event.get("url") or "")
            b.bold_link(event["name"], url) if url.startswith("http") else b.text_line(event["name"])
            if event.get("about"):
                b.text_line(f" — {event['about']}")
            b.newline()
    return b.build_stripped()


_AGENDA_SECTIONS = (("season", "Зима и праздники сезона:"), ("culture", "Концерты и культура:"),
                    ("other", "Другие события:"))
_AGENDA_PER_SECTION = 5


def holidays_agenda(city, period, holidays, events) -> MessageSpec:
    """«🎉 Праздники» в Досуге — городская афиша на месяц: «Праздники:», затем события по разделам (зима и праздники
    сезона, концерты и культура, другое), в каждом до 5 ближайших по дате: «• 28 ноября — **Winterfair** — зимняя
    ярмарка · Rekerdijk · бесплатно»."""
    from util import _MONTHS

    def day_label(value):
        from datetime import date
        day = date.fromisoformat(value)
        return f"{day.day} {_MONTHS[day.month - 1]}"

    def span(start, end):
        if start == end:
            return day_label(start)
        if start[:7] == end[:7]:
            return f"{int(start[8:])}–{day_label(end)}"
        return f"{day_label(start)} – {day_label(end)}"

    b = MessageBuilder()
    b.title(" · ".join(part for part in ("🎉 Праздники и мероприятия", city, period) if part))
    first, shown = True, []
    if holidays:
        b.bold("Праздники:")
        b.newline()
        for holiday in holidays:
            b.line(f"• {day_label(holiday['date'])} — {holiday['name']}"
                   + (f": {holiday['about']}." if holiday.get("about") else ""))
        first = False
    for key, heading in _AGENDA_SECTIONS:
        group = sorted((event for event in events or [] if (event.get("section") or "other") == key),
                       key=lambda event: event["start"])[:_AGENDA_PER_SECTION]
        if not group:
            continue
        if not first:
            b.spacer()
        first = False
        b.bold(heading)
        b.newline()
        shown += group
        for event in group:
            b.text_line(f"• {span(event['start'], event['end'])} — ")
            url = str(event.get("url") or "")
            b.bold_link(event["name"], url) if url.startswith("http") else b.text_line(event["name"])
            if event.get("about"):
                b.text_line(f" — {event['about']}")
            meta = [str(event.get("place") or "").strip(), "бесплатно" if event.get("free") else ""]
            if any(meta):
                b.text_line(" · " + " · ".join(value for value in meta if value))
            b.newline()
    free = sum(1 for event in shown if event.get("free"))
    if free:
        b.spacer()
        b.italic(f"Бесплатных событий · {free}")
        b.newline()
    return b.build_stripped()


def no_holidays(city, period) -> MessageSpec:
    """«Праздники» в Досуге, когда на месяц вперёд ничего нет."""
    b = MessageBuilder()
    b.title(" · ".join(part for part in ("🎉 Праздники и мероприятия", city, period) if part))
    b.line("Праздников и событий в городе на ближайший месяц пока нет.")
    return b.build_stripped()


_USUAL_COUNTRIES = {"US", "USA", "GB", "UK"}
_PREMIERE_GENRES = 2  # жанров в строке премьеры: больше — шум


_PREMIERE_LABEL = {"movie": ("🎬", "Премьера в кино"), "series": ("📺", "Премьера сериала"),
                   "music": ("🎧", "Новый альбом")}


def _premiere_line(b: MessageBuilder, item) -> None:
    """«🎬 Премьера в кино: Уличный боец · боевик · триллер · USA»: название — ссылка на трейлер (у альбома —
    на YouTube Music), дальше жанры и страна кратко; у сериала — ещё сезон."""
    kind = item.get("kind")
    emoji, label = _PREMIERE_LABEL.get(kind, _PREMIERE_LABEL["movie"])
    if kind == "movie" and (item.get("platform") or item.get("streaming")):
        label = f"Премьера на {item['platform']}" if item.get("platform") else "Премьера на стриминге"
    country = str(item.get("country_label") or "").strip().partition(" ")[2]  # «🇺🇸 USA» → «USA»
    country = "" if country.upper() in _USUAL_COUNTRIES else country  # страна — только неожиданная, как в Досуге
    if kind == "music":
        name, url = item.get("artist"), youtube_music_link(item.get("artist"), item.get("title"))
        meta = [f"«{item['title']}»" if item.get("title") else "", item.get("genre_label"), country]
    else:
        name, url = item.get("title") if kind == "movie" else item.get("name"), trailer_link(item)
        season = int(item.get("season_number") or 0)
        genres = " · ".join([genre.strip() for genre in str(item.get("genres") or "").split(",")
                             if genre.strip()][:_PREMIERE_GENRES])
        meta = [f"{season}-й сезон" if kind == "series" and season > 1 else "", genres, country]
    name = " ".join(str(name or "").split())
    if not name:
        return
    b.text_line(f"{emoji} ")
    b.label(label)
    b.text_line(" ")
    b.link(name, url) if url else b.text_line(name)
    joiner = " — " if kind == "music" else " · "  # «Alvvays — «Blue Rev» · Инди · CA»
    values = [" ".join(str(value).split()) for value in meta if str(value or "").strip()]
    if values:
        b.text_line(joiner + values[0] + "".join(f" · {value}" for value in values[1:]))
    b.newline()
    b.spacer()


_FACT_MAX = 110
_NOTE_MAX = 60


def _short_note(text) -> str:
    """Что это за блюдо — очень коротко, одной частью: первое предложение до «, » / « — » / «; » (до _NOTE_MAX);
    со строчной буквы, без точки; не вышло коротко — ""."""
    text = " ".join(str(text or "").split())
    text = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0].rstrip(".!?")
    for separator in (" — ", "; ", ", ", ": "):
        if len(text) <= _NOTE_MAX:
            break
        text = text.split(separator, 1)[0]
    if not text or len(text) > _NOTE_MAX:
        return ""
    return text[:1].lower() + text[1:]


def _short_fact(text) -> str:
    """Факт дня в сводке — коротко: длинный режется по «, » / « — » / «; » не дальше _FACT_MAX, иначе по слову."""
    text = " ".join(str(text or "").split()).rstrip(".")
    if len(text) <= _FACT_MAX:
        return text
    head = text[:_FACT_MAX]
    cut = max(head.rfind(", "), head.rfind(" — "), head.rfind("; "))
    if cut >= 40:
        return head[:cut]
    return head.rsplit(" ", 1)[0].rstrip(",;:—- ") + "…"


_MAX_BLOCKS = 10  # строк-блоков в сводке вместе с цитатой; больше — цитата не показывается


def day_summary(
    header,
    city,
    flag="",
    country="",
    weather_icon="🌡️",
    weather_line="",
    air=None,
    word_line="",
    word_lang="nl",
    word_title="Фраза дня",
    movie_rebus=None,
    quote_text="",
    quote_author="",
    rail_works=None,
    holidays=None,
    vacation=None,
    premiere=None,
    event=None,
    city_fact="",
):
    """Сводка дня: заголовок, затем по одной строке на блок с пустой строкой между ними."""
    b = MessageBuilder()
    place = str(city or "").strip()
    country = str(country or "").strip()
    flag = str(flag or "").strip()
    if country:
        place += f", {country}"
    if flag:
        place += f" {flag}"
    vacation = vacation or {}
    # В отпуске — какой это день поездки: «Мой 8 день в отпуске · Пн, 26 октября · Кейптаун, ZA 🇿🇦»; с датой
    # возвращения — сколько всего: «Мой 3 день в отпуске из 7».
    trip_day, trip_days = int(vacation.get("day") or 0), int(vacation.get("days") or 0)
    title = ((f"Мой {trip_day} день в отпуске" + (f" из {trip_days}" if trip_days >= trip_day else ""))
             if trip_day > 0 else "Мой день в отпуске") if vacation else "Мой день"
    b.bold(f"{title} · {header} · {place}".rstrip(" ·"))
    b.newline()
    b.spacer()

    # Порядок: погода, что меняет планы (работы на ЖД), праздники, фраза, затем событие, кино,
    # статья, город в цифрах и последней — цитата. Цитата — только если сводка не длиннее _MAX_BLOCKS строк: в насыщенный день она лишняя.
    blocks = sum((
        bool(rail_works), bool(weather_line), bool(air), len(holidays or []), bool(vacation.get("country_lines")),
        bool(word_line or movie_rebus),
        bool(str((vacation.get("try_dish") or {}).get("name") or "").strip()),
        bool(str(vacation.get("country_fact") or "").strip()), bool(premiere), bool(event),
        bool(city_fact),
    ))

    if weather_line:
        _compact_line(b, weather_icon, "Погода", weather_line)
    if air:  # «😷 Воздух: плохой (индекс 65)» / «🌿 Пыльца: берёза — высокая» — только когда есть что сказать
        emoji, label, line = air
        _compact_line(b, emoji, label, line)

    # Плановые работы NS на станциях города — только в дни работ.
    works_list = [works for works in rail_works or [] if _works_text(works)]
    if len(works_list) == 1:
        # Одной строкой: «Haarlem - Alkmaar до 30 ноября · меньше поездов» (идут — без начала).
        from util import local_today
        b.text_line("🚧 ")
        b.labeled_line("Работы на ЖД", _works_text(works_list[0], local_today()), lowercase=False)
        b.spacer()
    elif works_list:
        _works_group(b, works_list)
        b.spacer()


    # Праздники страны и события города — в день праздника и накануне.
    for line in holidays or []:  # «🎉 Праздник: Sinterklaasavond · Вечер подарков…» — подпись жирной, как у остальных строк
        label, sep, rest = str(line).partition(": ")
        b.text_line("🎉 ")
        if sep and len(label.split()) <= 2:
            b.labeled_line(label, rest, lowercase=False)
        else:
            b.line(str(line))
        b.spacer()

    if vacation.get("country_lines"):
        b.bold("🌍 Страна:")
        b.newline()
        for label, value in vacation["country_lines"]:  # «Языки» — списком: два и больше — пунктами
            b.labeled_list(label, value if isinstance(value, list) else [value])
        b.spacer()

    if word_line:
        term, translation = _split_word_translation(word_line)
        b.text_line("🧠 ")  # как у «Обучения» в главном меню
        b.label(word_title or "Фраза дня")
        if term:
            b.text_line(f" {term}")
        if translation:
            b.text_line(" → ")
            b.add(translation, MessageEntity.SPOILER)
        b.newline()
        b.spacer()
    elif movie_rebus:
        emoji = str(movie_rebus.get("emoji") or "🎬 ❓").strip()
        answer = str(movie_rebus.get("answer") or "Ответ").strip()
        b.text_line("🎬 ")
        b.bold("Ребус дня:")
        b.text_line(f" {emoji} → ")
        b.add(answer, MessageEntity.SPOILER)
        b.newline()
        b.spacer()

    # В отпуске — блюдо, которое стоит попробовать сегодня (главное в меню Кухни).
    dish = vacation.get("try_dish") or {}
    if str(dish.get("name") or "").strip():  # «🍽 Попробовать: Банни чоу — хлеб с карри.»: название и очень коротко
        note = _short_note(dish.get("note"))
        b.text_line("🍽 ")
        b.labeled_line("Попробовать", finish_dot(str(dish["name"]).strip() + (f" — {note}" if note else "")),
                       lowercase=False)
        b.spacer()

    # В отпуске — интересный факт о стране, свой на каждый день поездки.
    country_fact = str(vacation.get("country_fact") or "").strip()
    if country_fact:
        b.text_line("💡 ")
        b.labeled_line("Факт дня", finish_dot(_short_fact(country_fact)), lowercase=False)
        b.spacer()

    # Ближайшее событие недели из «Событий» Досуга: «🎫 Концерт: Muse · 28 ноября 2026 · Ziggo Dome, Amsterdam».
    if event and str(event.get("name") or "").strip():
        from ui import leisure as leisure_ui
        emoji, label, meta = leisure_ui._event_meta(event)
        b.text_line(f"{emoji} ")
        b.label(label)
        b.text_line(" ")
        name, url = " ".join(str(event["name"]).split()), str(event.get("url") or "")
        b.link(name, url) if url.startswith("http") else b.text_line(name)
        values = [" ".join(str(value).split()) for value in meta if str(value or "").strip()]
        if values:
            b.text_line(" · " + " · ".join(values))
        b.newline()
        b.spacer()

    # Премьера дня из Досуга — только сегодняшняя, одна строка.
    if premiere:
        _premiere_line(b, premiere)


    # Город в цифрах (CBS): «📊 Город в цифрах: В Alkmaar живёт 110 000 человек — данные CBS за 2025 год.»
    if str(city_fact or "").strip():
        b.text_line("📊 ")
        b.labeled_line("Город в цифрах", finish_dot(str(city_fact).strip()), lowercase=False)
        b.spacer()

    quote_text = str(quote_text or "").strip().strip("«»\"")
    quote_author = str(quote_author or "").strip()
    if quote_text and blocks < _MAX_BLOCKS:
        b.text_line("💭 ")
        b.add(f"«{quote_text}»", MessageEntity.ITALIC)
        if quote_author:
            b.text_line(f" © {quote_author}")
        b.newline()

    return b.build_stripped()


_TOMORROW_PREMIERE = {"movie": ("🎬", "Премьера фильма"), "series": ("📺", "Новый сериал"),
                      "music": ("🎧", "Новый альбом")}


def tomorrow_plan(plan, reply_markup=None) -> MessageSpec:
    """«План на завтра · Чт, 26 ноября · Alkmaar, NL 🇳🇱», затем «❄️ **Погода:** облачно, от 0° до +2° · ветер до
    6 м/с · наледь утром и вечером», «🚲 **Велосипед:** сухо 16:00–22:00» (строк «Светло» и «Возьми» нет), ниже по строке
    «**Подпись:** значение» — KNMI, праздник, события, премьеры, работы на ЖД; пусто — курсивом «Завтра без событий»."""
    from ui import leisure as leisure_ui
    from util import _MONTHS
    day = plan["day"]
    weekdays = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
    b = MessageBuilder()
    # Заголовок — как у «Моего дня»: «План на завтра · Ср, 25 ноября · Alkmaar, NL 🇳🇱», жирным, без эмодзи.
    place = " ".join(part for part in (f"{plan.get('city') or ''}{', ' + plan['cc'] if plan.get('cc') else ''}",
                                       plan.get("flag") or "") if part).strip(" ,")
    b.bold(" · ".join(part for part in ("План на завтра", f"{weekdays[day.weekday()]}, {day.day} {_MONTHS[day.month - 1]}",
                                        place) if part))
    b.newline()
    weather_day = plan.get("weather") or {}
    lines = []  # погода одной строкой и велосипед — первым блоком; «Светло» и «Возьми» не показываем
    if weather_day.get("line"):
        lines.append((weather_day.get("icon") or "🌡️", "Погода", weather_day["line"]))
    if plan.get("bike"):  # «🚲 Велосипед: сухо 08:00–13:00, потом дождь»
        lines.append(("🚲", "Велосипед", plan["bike"]))
    for emoji, label, value in lines:  # каждый пункт — через пустую строку
        b.spacer()
        b.text_line(f"{emoji} ")
        b.labeled_line(label, value)
    extra = []
    if plan.get("waste"):  # «♻️ Вывоз мусора: бумага и органика (GFT)» — выставить с вечера
        kinds = plan["waste"]
        extra.append(("♻️", "Вывоз мусора", " и ".join(kinds) if len(kinds) <= 2
                      else ", ".join(kinds[:-1]) + " и " + kinds[-1]))
    for line in plan.get("official") or []:  # «Код жёлтый KNMI — ветер, завтра с 10:00 до 18:00»
        extra.append(("⚠️", "Предупреждение", finish_dot(line)))
    for item in plan.get("concerts_soon") or []:  # «🎫 Через 3 дня: Muse · Ziggo Dome, Amsterdam»
        days = (date.fromisoformat(item["date"]) - plan["day"]).days + 1
        place = ", ".join(part for part in (item.get("venue"), item.get("city")) if part)
        extra.append(("🎫", f"Через {days} {'дня' if days < 5 else 'дней'}",
                      " · ".join(part for part in (item.get("artist") or item.get("title"), place) if part)))
    for item in plan.get("releases") or []:  # «🎧 Новый альбом: Muse — «Unravelling»»
        kind = {"сингл": "Новый сингл", "EP": "Новый EP"}.get(item.get("genre_label"), "Новый альбом")
        extra.append(("🎧", kind, f"{item.get('artist')} — «{item.get('title')}»"))
    for works in plan.get("works") or []:
        extra.append(("🚧", "Работы на ЖД", _works_text(works, plan["day"])))  # «… до 30 ноября · меньше поездов»
    for works in plan.get("works_end") or []:  # «🚆 Поезда как обычно: Haarlem - Alkmaar — работы закончились»
        extra.append(("🚆", "Поезда как обычно", f"{_works_section(works.get('title'))} — работы закончились"))
    # Праздники, события и премьеры — в конце, с описанием: чего ждать завтра.
    def with_about(values, about, min_words=3):
        """Праздник, событие и премьера — одной строкой, описание без переноса: «Фьорд · драма · 🇷🇴 RO · Румынская семья переезжает…» (описание без переноса)."""
        about = str(about or "").strip()
        if len(about.split()) < min_words:  # запасное «Сериал.» у премьеры без сути — в строке лишнее
            return " · ".join(values)
        return " · ".join([*values, finish_dot(about[:1].upper() + about[1:])])

    for holiday in plan.get("holidays") or []:  # «🎉 Праздник: Sinterklaasavond · Вечер подарков…»
        extra.append(("🎉", "Праздник", with_about([holiday["name"]], holiday.get("about"), 1)))
    for card in plan.get("events") or []:  # «🏙️ Городское событие: Ice rink · Waagplein · до 3 января · Каток…»
        emoji, label, _meta = leisure_ui._event_meta(card)
        until = (f"до {date.fromisoformat(card['end']).day} {_MONTHS_GENITIVE[date.fromisoformat(card['end']).month]}"
                 if str(card.get("end") or "")[:10] > plan["day"].isoformat() else "")
        values = [card["name"], card.get("time") or "", card.get("place") or "", until,
                  "бесплатно" if card.get("free") else "", "твой артист" if card.get("mine") else ""]
        extra.append((emoji, label, with_about([value for value in values if value], card.get("about"), 1)))
    for kind, item in plan.get("week_premieres") or []:  # «🎬 Премьера фильма: Название · драма · описание»
        pick = leisure_ui.today_week_premiere(kind, item)
        meta = [value for value in pick["meta"][1:] if value and not value[:1].isdigit()]  # без «фильм» и даты
        extra.append((*_TOMORROW_PREMIERE[kind],
                      with_about([pick["name"], *meta], leisure_ui._one_sentence(pick.get("about")))))
    for card in plan.get("premieres") or []:
        emoji, _label, meta = leisure_ui._event_meta(card)
        values = [value for value in meta[:-1] if str(value or "").strip()]  # без даты — она завтра
        extra.append((emoji, "Премьера", with_about([card["name"], *values], card.get("about"))))
    if extra:
        # Каждый пункт — через пустую строку; описание события — сразу под ним: «что это и чем интересно».
        for entry in extra:
            emoji, label, value, about = (*entry, "")[:4]
            b.spacer()
            b.text_line(f"{emoji} ")
            b.labeled_line(label, value, lowercase=False)
            if about:
                b.line(finish_dot(about[:1].upper() + about[1:]))
    else:
        b.spacer()
        b.italic("Завтра без особых событий — день можно планировать свободно.")
        b.newline()
    return b.build_stripped(reply_markup=reply_markup)



def city_check_prompt() -> MessageSpec:
    """Перед «Проверить поездку»: что прислать."""
    b = MessageBuilder()
    b.line("Напиши город, куда едешь завтра, — покажу погоду, работы на ЖД, кто там выступает, праздники, выставки "
           "и новые рестораны.")
    b.spacer()
    b.labeled_line("Пример", "Amsterdam", lowercase=False)
    return b.build_stripped()


_MONTHS_SHORT = ("", "янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")


def _short_dates(event, day) -> str:
    """Дата пункта сводки поездки: «6 дек», идёт уже сейчас — «до 27 дек», «11–13 дек», «28 дек – 3 янв»."""
    start, end = date.fromisoformat(event["start"]), date.fromisoformat(event.get("end") or event["start"])

    def short(value):
        return f"{value.day} {_MONTHS_SHORT[value.month]}"

    if end == start:
        return short(start)
    if start < day:
        return f"до {short(end)}"
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day}–{short(end)}"
    return f"{short(start)} – {short(end)}"


def _lower_first(text) -> str:
    """После «—» пояснение со строчной: «Рождественская ярмарка» → «рождественская ярмарка»; «DJ-сет», «ЛГБТ» — как есть."""
    text = str(text or "").strip()
    return text if text[1:2].isupper() else text[:1].lower() + text[1:]


def _trip_weather(weather_day) -> list:
    """Всё о погоде одной строкой, значок — только погоды: «🌧️ Дождь утром, +3…+5° · ветер до 8 м/с · наледь утром»;
    без разбора по частям — строкой плана."""
    import weather
    if not weather_day.get("line"):
        return []
    icon = weather_day.get("icon") or "🌡️"
    if weather_day.get("lead") is None:
        return [f"{icon} {cap_sentence(weather_day['line'])}"]
    low, high = weather.degrees(weather_day["low"]), weather.degrees(weather_day["high"])
    temps = high if low == high else f"{low[:-1]}…{high}"
    wind = float(weather_day.get("wind") or 0)
    wind_text = f"{'сильный ветер' if wind >= weather.STRONG_WIND_MS else 'ветер'} до {wind:.0f} м/с"
    return [f"{icon} " + " · ".join(part for part in (f"{cap_sentence(weather_day['lead'])}, {temps}", wind_text,
                                                      weather_day.get("ice")) if part)]


def _daylight(light) -> str:
    """«Светло 08:34–16:29 · 7 ч 55 мин» — без значков."""
    if not isinstance(light, dict) or not light.get("rise"):
        return ""
    hours, minutes = divmod(int(light.get("minutes") or 0), 60)
    length = " ".join(part for part in (f"{hours} ч" if hours else "", f"{minutes} мин" if minutes else "") if part)
    return f"Светло {light['rise']}–{light['set']}" + (f" · {length}" if length else "")


def city_check(summary) -> MessageSpec:
    """Сводка «Проверить поездку» — свой компактный вид по просьбе владельца (исключение из «**Подпись:** значение»):
    «**🇳🇱 Амстердам · Вс, 6 декабря**», ниже одним блоком короткие строки со значком (погода, ветер, свет, KNMI, ЖД,
    время и валюта за границей, праздник), затем блоки «**🎤 Концерты**», «**🎄 Праздники**», «**🖼️ Выставки**»,
    «**🍽️ Новые места**» пунктами «• дата · …»; у праздников, выставок и мест — пояснение второй строкой с отступом."""
    from util import _MONTHS
    from ui import vacation as vacation_ui
    day = summary["day"]
    weekdays = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
    head = " ".join(part for part in (summary.get("flag") or "", summary.get("city") or "") if part)
    b = MessageBuilder()
    b.bold(f"{head} · {weekdays[day.weekday()]}, {day.day} {_MONTHS[day.month - 1]}")
    b.newline()
    lines = _trip_weather(summary.get("weather") or {})
    lines.append(_daylight(summary.get("light")))
    lines += [f"⚠️ {line}" for line in summary.get("warnings") or []]
    lines += [f"🚧 {_works_text(works, day)}" for works in summary.get("works") or []]
    hours = vacation_ui._hours_phrase(summary.get("hours")) if summary.get("hours") is not None else ""
    lines.append(f"Время {hours}" if hours else "")
    money = summary.get("money") or {}
    if money.get("rate"):
        lines.append(f"Курс 1 € = {money['rate']:.2f}".replace(".", ",") + f" {money['symbol']}")
    for holiday in summary.get("holidays") or []:
        name, about = str(holiday.get("name") or "").strip(), str(holiday.get("about") or "").strip().rstrip(".")
        if name:
            lines.append(f"🎉 {name}" + (f" — {_lower_first(about)}" if about else ""))
    lines = [line for line in lines if line]
    if lines:
        b.spacer()
        for line in lines:
            b.line(line)

    found = False
    concerts = summary.get("concerts") or []
    if concerts:
        found = True
        b.spacer()
        b.bold("🎤 Концерты")
        b.newline()
        for event in concerts:
            b.bullet(" · ".join(part for part in (_short_dates(event, day), event.get("time") or "", event["name"],
                                                   _lower_first(event.get("about"))) if part))
    for title, key in (("🎄 Праздники", "festive"), ("🖼️ Выставки", "exhibitions"), ("🍽️ Новые места", "openings")):
        events = summary.get(key) or []
        if not events:
            continue
        found = True
        b.spacer()
        b.bold(title)
        b.newline()
        for event in events:
            b.bullet(f"{_short_dates(event, day)} · {event['name']}")
            if str(event.get("about") or "").strip():
                b.line(f"   {_lower_first(event['about']).rstrip('.')}")
    if not found:
        b.spacer()
        b.italic("Концертов, выставок, праздников и новых мест с подтверждённой датой не нашёл.")
        b.newline()
    return b.build_stripped()

