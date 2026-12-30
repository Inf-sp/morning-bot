import re
from contextlib import nullcontext
from datetime import date
from telegram import MessageEntity

from .text import finish_dot
from .builder import MessageBuilder, MessageSpec
from .leisure import trailer_link, youtube_music_link
from util import cap_sentence


def _emoji_line(b, emoji, text):
    """Строка сводки без подписи: значок в начале говорит, о чём она («☁️ Облачно, до +6°»), ниже пустая строка."""
    b.line(f"{emoji} {text}")
    b.spacer()


def _tagged(label, value) -> str:
    """Строка плана без двоеточия: без подписи — само значение с заглавной («🚲 Сухо 07:00–13:00»); подпись, которая
    несёт смысл, — через «·» («🎫 Через 3 дня · Muse»)."""
    value = str(value or "").strip()
    return f"{label} · {value}" if label else cap_sentence(value)


def _dot(text) -> str:
    """Точка в конце строки мероприятия, без чистки начала (значок и « · » остаются): «… Katschhof» → «… Katschhof.»."""
    text = str(text or "").rstrip()
    return text if not text or text[-1] in ".!?…" else text + "."


def _holiday_block(b, line) -> None:
    """«Праздник: Sinterklaasavond · Вечер подарков…» → «🎉 Sinterklaasavond · Вечер подарков…» одной строкой; «Сегодня: Pride — …» →
    «🎉 Pride — …»; «Завтра: Koningsdag — …» → «🎉 Завтра · Koningsdag — …» (тут подпись — смысл)."""
    label, sep, rest = str(line).partition(": ")
    if not sep or len(label.split()) > 2:
        label, rest = "", str(line)
    name, _sep, about = rest.partition(" · ")
    head = f"Завтра · {name}" if label == "Завтра" else name
    b.line(_dot(" · ".join(part for part in (f"🎉 {head.strip()}", about.strip()) if part)))  # без переноса, точка
    b.spacer()


def _city_item(b, event) -> None:
    """Событие города: «11:00–21:00 · Katschhof · **Aachener Weihnachtsmarkt** (ссылкой) — более 120 торговцев.» —
    когда · где · что — описание; в конце точка."""
    when_where = _when_where("", event)
    b.text_line(f"{when_where} · " if when_where else "")
    name, url = " ".join(str(event.get("name") or "").split()), str(event.get("url") or "")
    b.bold_link(name, url) if url.startswith("http") else b.bold(name)
    about = " ".join(str(event.get("about") or "").split())
    if re.match(r"[А-ЯЁ][а-яё]", about):  # после «—» — со строчной: «— зимняя ярмарка», имена и аббревиатуры не трогаем
        about = about[0].lower() + about[1:]
    b.text_line(_dot(f" — {about}") if about else ".")  # строка мероприятия — всегда с точкой
    b.newline()


def _city_today_line(b, event) -> None:
    """«🎉 **Сегодня в городе:** 11:00–16:00 · Grote Kerk · **Knus** — тёплый рынок с 40 лавками мастеров.»"""
    b.text_line("🎉 ")
    b.bold("Сегодня в городе:")
    b.text_line(" ")
    _city_item(b, event)
    b.spacer()


_MONTHS_GENITIVE = ("", "января", "февраля", "марта", "апреля", "мая", "июня",
                    "июля", "августа", "сентября", "октября", "ноября", "декабря")


def _works_period(start, end, today=None, today_word="сегодня"):
    """«с 5 по 12 октября»; «с 30 сентября по 2 октября»; один день — «10 октября», а если это today — «сегодня»
    (в плане на завтра — «завтра»); работы уже идут — только конец: «до 30 ноября»."""
    if not start or not end:
        return ""
    if today is not None and start == end == today:
        return today_word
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
    b.bold("Работы на ЖД:")  # подпись к списку — жирным с двоеточием
    b.newline()
    with b.expandable() if len(works_list) > 3 else nullcontext():  # длинный список — свёрнут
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


def _when_where(when, event) -> str:
    """«11 декабря · 19:00 · Waagplein» — когда и где одной строкой; чего нет в данных, того нет и в строке."""
    return " · ".join(part for part in (when, str(event.get("time") or "").strip(),
                                        str(event.get("place") or "").strip()) if part)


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
            b.line(f"• {day_label(holiday['date'])} · {holiday['name']}"
                   + (f" — {holiday['about']}" if holiday.get("about") else ""))
    if events:
        if holidays:
            b.spacer()
        b.bold("В городе:")
        b.newline()
        for event in events:
            b.text_line(f"• {_when_where(span(event['start'], event['end']), event)} · ")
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
    сезона, концерты и культура, другое), в каждом до 5 в порядке афиши (события раньше фона сезона): «• 28 ноября ·
    **Winterfair** — зимняя ярмарка · Rekerdijk · бесплатно»."""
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
            b.line(f"• {day_label(holiday['date'])} · {holiday['name']}"
                   + (f" — {holiday['about']}" if holiday.get("about") else ""))
        first = False
    for key, heading in _AGENDA_SECTIONS:
        # Сначала то, что идёт день-два (порядок задаёт `local_events.agenda_order`), фон сезона — в конце.
        group = [event for event in events or [] if (event.get("section") or "other") == key][:_AGENDA_PER_SECTION]
        if not group:
            continue
        if not first:
            b.spacer()
        first = False
        b.bold(heading)
        b.newline()
        shown += group
        for event in group:  # «• 11 декабря · 19:00 · Waagplein · **Название** — описание · бесплатно»
            b.text_line(f"• {_when_where(span(event['start'], event['end']), event)} · ")
            url = str(event.get("url") or "")
            b.bold_link(event["name"], url) if url.startswith("http") else b.text_line(event["name"])
            if event.get("about"):
                b.text_line(f" — {event['about']}")
            if event.get("free"):
                b.text_line(" · бесплатно")
            b.newline()
    free = sum(1 for event in shown if event.get("free"))
    if free:
        b.spacer()
        b.italic(f"Бесплатных событий · {free}")
        b.newline()
    return b.build_stripped()


def still_building(title, what) -> MessageSpec:
    """Долгий экран не собрался за отведённое время: честно, без общей ошибки; сборка доделывается фоном."""
    b = MessageBuilder()
    b.title(title)
    b.line(f"{what} ещё собирается — открой через минуту, будет готово.")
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
                   "music": ("🎧", "Новая музыка")}


def _premiere_line(b: MessageBuilder, item) -> None:
    """«🎬 Премьера в кино · Уличный боец · боевик · триллер · USA»: название — ссылка на трейлер (у альбома —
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
    b.text_line(f"{emoji} {label} · ")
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
    forecast_lines=None,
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
    bike="",
    sky=None,
):
    """Сводка дня: заголовок, затем по одной строке на блок с пустой строкой между ними."""
    b = MessageBuilder()
    vacation = vacation or {}
    # В отпуске — какой это день поездки: «Мой 8 день в отпуске», с датой возвращения — «из 7».
    trip_day, trip_days = int(vacation.get("day") or 0), int(vacation.get("days") or 0)
    title = ((f"Мой {trip_day} день в отпуске" + (f" из {trip_days}" if trip_days >= trip_day else ""))
             if trip_day > 0 else "Мой день в отпуске") if vacation else "Мой день"
    # Шапка — одной строкой: «**Мой день · Сб, 5 декабря · Alkmaar, NL 🇳🇱**».
    place = " ".join(part for part in (", ".join(p for p in (str(city or "").strip(), str(country or "").strip()) if p),
                                       str(flag or "").strip()) if part)
    b.bold(" · ".join(part for part in (title, header, place) if part))
    b.newline()
    b.spacer()

    # Полный прогноз дня — под сводкой вместо отдельного экрана: восстановленное во «Восход/ощущения» +
    # строки по частям суток («🌧️ **Днём** +9° · ветер 4–5 м/с · дождь 100%», части суток без пустых строк между ними).
    if forecast_lines:
        for period in forecast_lines:
            if "line" in period:
                b.line(period["line"])
                b.spacer()          # пустая строка после «Восход/ощущения»
            else:
                b.text_line(f"{period['icon']} ")
                b.bold(period["label"])
                b.line(f" {period['value']}")
        b.spacer()

    # Порядок: погода, что меняет планы (работы на ЖД), праздники, фраза, затем событие, кино,
    # статья, город в цифрах и последней — цитата. Цитата — только если сводка не длиннее _MAX_BLOCKS строк: в насыщенный день она лишняя.
    blocks = sum((
        bool(rail_works), bool(weather_line), bool(air), len(holidays or []), bool(vacation.get("country")),
        bool(word_line or movie_rebus),
        bool(str((vacation.get("try_dish") or {}).get("name") or "").strip()),
        bool(str(vacation.get("country_fact") or "").strip()), bool(premiere), bool(event),
        bool(city_fact), bool(bike), len(sky or []), len(forecast_lines or []),
    ))

    if weather_line:  # «☁️ Облачно, до +6° · ветер до 1 м/с» — значок вместо подписи «Погода»
        _emoji_line(b, weather_icon, cap_sentence(weather_line))
    if air:  # «🌿 Пыльца · берёза — высокая» — только когда есть что сказать; воздух — в строке погоды
        emoji, label, line = air
        _emoji_line(b, emoji, f"{label} · {line}")

    # Плановые работы NS на станциях города — только в дни работ.
    works_list = [works for works in rail_works or [] if _works_text(works)]
    if len(works_list) == 1:
        # «🚧 Haarlem – Alkmaar · до 30 ноября · меньше поездов» — одной строкой (идут — без начала).
        from util import local_today
        works = works_list[0]
        period = _works_period(works.get("start"), works.get("end"), local_today())
        section = _works_section(works.get("title")).replace(" - ", " – ")
        b.line("🚧 " + " · ".join(part for part in (section, period, _works_level(works.get("level"))) if part))
        b.spacer()
    elif works_list:
        _works_group(b, works_list)
        b.spacer()

    if str(bike or "").strip():  # «🚲 Сухо 08:00–13:00, потом дождь.» — оставшиеся часы сегодня, только дома; фраза — с точкой
        _emoji_line(b, "🚲", finish_dot(cap_sentence(str(bike).strip())))


    # Праздники страны и событие города («Сегодня в городе:», одно в день) — в день праздника и накануне.
    for line in holidays or []:
        _city_today_line(b, line) if isinstance(line, dict) else _holiday_block(b, line)

    for line in vacation.get("country") or []:  # «🌍 ЮАР · столица Pretoria · ZAR (R) · …» — строкой, без подписей
        _emoji_line(b, *line.split(" ", 1))

    if word_line:
        term, translation = _split_word_translation(word_line)
        b.text_line("🧠 ")  # как у «Обучения» в главном меню; без подписи «Фраза дня»
        if term:
            b.text_line(term)
        if translation:
            b.text_line(" → ")
            b.add(translation, MessageEntity.SPOILER)
        b.newline()
        b.spacer()
    elif movie_rebus:
        emoji = str(movie_rebus.get("emoji") or "🎬 ❓").strip()
        answer = str(movie_rebus.get("answer") or "Ответ").strip()
        b.text_line(f"🎬 Ребус дня · {emoji} → ")
        b.add(answer, MessageEntity.SPOILER)
        b.newline()
        b.spacer()

    # В отпуске — блюдо, которое стоит попробовать сегодня (главное в меню Кухни).
    dish = vacation.get("try_dish") or {}
    if str(dish.get("name") or "").strip():  # «🍽 Попробовать · Банни чоу — хлеб с карри.»: название и очень коротко
        note = _short_note(dish.get("note"))
        _emoji_line(b, "🍽", "Попробовать · " + finish_dot(str(dish["name"]).strip() + (f" — {note}" if note else "")))

    # В отпуске — интересный факт о стране, свой на каждый день поездки.
    country_fact = str(vacation.get("country_fact") or "").strip()
    if country_fact:
        _emoji_line(b, "💡", finish_dot(_short_fact(country_fact)))

    # Ближайшее событие недели из «Событий» Досуга: «🎫 Muse · 28 ноября 2026 · Ziggo Dome, Amsterdam».
    if event and str(event.get("name") or "").strip():
        from ui import leisure as leisure_ui
        emoji, _label, meta = leisure_ui._event_meta(event)
        b.text_line(f"{emoji} ")  # значок говорит, что это: 🎫 концерт, 🏙️ событие города; подписи нет
        name, url = " ".join(str(event["name"]).split()), str(event.get("url") or "")
        b.link(name, url) if url.startswith("http") else b.text_line(name)
        values = [" ".join(str(value).split()) for value in meta if str(value or "").strip()]
        b.text_line(_dot(" · " + " · ".join(values)) if values else ".")  # точка в конце мероприятия
        b.newline()
        b.spacer()

    # Небо этой ночью для съёмки: «🌠 Сегодня ночью Геминиды · до 150 метеоров в час · луна не мешает · ясно».
    for emoji, text in sky or []:
        _emoji_line(b, emoji, text)

    # Премьера дня из Досуга — только сегодняшняя, одна строка.
    if premiere:
        _premiere_line(b, premiere)


    # Город в цифрах (CBS): «📊 В Alkmaar живёт 110 000 человек — данные CBS за 2025 год.»
    if str(city_fact or "").strip():
        _emoji_line(b, "📊", finish_dot(cap_sentence(str(city_fact))))

    quote_text = str(quote_text or "").strip().strip("«»\"")
    quote_author = str(quote_author or "").strip()
    if quote_text and blocks < _MAX_BLOCKS:
        # Последняя строка экрана — курсивом целиком и без эмодзи: «… — Винсент ван Гог».
        b.add(f"«{quote_text}»" + (f" — {quote_author}" if quote_author else ""), MessageEntity.ITALIC)
        b.newline()

    return b.build_stripped()


_TOMORROW_PREMIERE = {"movie": ("🎬", "Премьера фильма"), "series": ("📺", "Новый сериал"),
                      "music": ("🎧", "Новая музыка")}


def tomorrow_plan(plan, reply_markup=None) -> MessageSpec:
    """«**План на завтра · Чт, 26 ноября · Alkmaar, NL 🇳🇱**» одной строкой; ниже строки без подписей с
    двоеточием — значок вместо подписи: «❄️ Облачно, от 0° до +2° · …», «🚲 Сухо 16:00–22:00»; подпись-смысл — через «·»
    («🎫 Через 3 дня · Muse»); пусто — курсивом «Завтра без событий»."""
    from ui import leisure as leisure_ui
    from util import _MONTHS
    day = plan["day"]
    weekdays = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
    b = MessageBuilder()
    # Шапка — одной строкой, как у «Моего дня»: «**План на завтра · Вс, 6 декабря · Alkmaar, NL 🇳🇱**».
    date_label = f"{weekdays[day.weekday()]}, {day.day} {_MONTHS[day.month - 1]}"
    place = " ".join(part for part in (", ".join(p for p in (plan.get("city") or "", plan.get("cc") or "") if p),
                                       plan.get("flag") or "") if part)
    b.bold(" · ".join(part for part in ("План на завтра", date_label, place) if part))
    b.newline()
    weather_day = plan.get("weather") or {}
    lines = []  # погода одной строкой и велосипед — первым блоком; «Светло» и «Возьми» не показываем
    if weather_day.get("line"):
        lines.append((weather_day.get("icon") or "🌡️", None, weather_day["line"]))
    else:  # прогноз не получен — честно, а не молча без погоды
        lines.append(("🌦️", None, "Погода на завтра сейчас недоступна"))
    if plan.get("bike"):  # «🚲 Велосипед: сухо 08:00–13:00, потом дождь»
        lines.append(("🚲", None, plan["bike"]))
    for emoji, label, value in lines:  # каждый пункт — через пустую строку, значок вместо подписи
        b.spacer()
        b.line(f"{emoji} {_tagged(label, value)}")
    extra = []
    for line in plan.get("official") or []:  # «Код жёлтый KNMI — ветер, завтра с 10:00 до 18:00»
        extra.append(("⚠️", None, finish_dot(line)))
    for item in plan.get("concerts_soon") or []:  # «🎫 Через 3 дня: Muse · Ziggo Dome, Amsterdam»
        days = (date.fromisoformat(item["date"]) - plan["day"]).days + 1
        place = ", ".join(part for part in (item.get("venue"), item.get("city")) if part)
        extra.append(("🎫", f"Через {days} {'дня' if days < 5 else 'дней'}",
                      " · ".join(part for part in (item.get("artist") or item.get("title"), place) if part)))
    for item in plan.get("releases") or []:  # «🎧 Новая музыка · Muse — «Unravelling» · сингл»: тип — в описании
        kind = item.get("genre_label") or "альбом"
        extra.append(("🎧", "Новая музыка", f"{item.get('artist')} — «{item.get('title')}» · {kind}"))
    for works in plan.get("works") or []:
        # «🚧 Haarlem – Alkmaar · до 30 ноября · меньше поездов» — одной строкой, как в «Моём дне»
        period = _works_period(works.get("start"), works.get("end"), plan["day"], today_word="завтра")
        extra.append(("🚧", None, " · ".join(part for part in (_works_section(works.get("title")).replace(" - ", " – "),
                                                             period, _works_level(works.get("level"))) if part)))
    for works in plan.get("works_end") or []:  # «🚆 Поезда как обычно · Haarlem – Alkmaar — работы закончились»
        extra.append(("🚆", "Поезда как обычно",
                      f"{_works_section(works.get('title')).replace(' - ', ' – ')} — работы закончились"))
    # Праздники, события и премьеры — в конце, с описанием: чего ждать завтра.
    def with_about(values, about, min_words=3):
        """Праздник, событие и премьера — одной строкой, описание без переноса: «Фьорд · драма · 🇷🇴 RO · Румынская семья переезжает…» (описание без переноса)."""
        about = str(about or "").strip()
        if len(about.split()) < min_words:  # запасное «Сериал.» у премьеры без сути — в строке лишнее
            return " · ".join(values)
        return " · ".join([*values, finish_dot(about[:1].upper() + about[1:])])

    for holiday in plan.get("holidays") or []:  # «🎉 Праздник: Sinterklaasavond · Вечер подарков…»
        extra.append(("🎉", None, holiday["name"], [holiday.get("about") or ""]))
    for card in plan.get("events") or []:
        # «🏙️ Ice skating rink · Waagplein · до 3 января · Каток…», «🎫 Kehlani · 20:01 · Ziggo Dome… · описание» —
        # всё одной строкой, без переносов.
        emoji, label, _meta = leisure_ui._event_meta(card)
        until = (f"до {date.fromisoformat(card['end']).day} {_MONTHS_GENITIVE[date.fromisoformat(card['end']).month]}"
                 if str(card.get("end") or "")[:10] > plan["day"].isoformat() else "")
        details = [value for value in (card.get("time") or "", card.get("place") or "", until,
                                       "бесплатно" if card.get("free") else "",
                                       "твой артист" if card.get("mine") else "") if value]
        about = str(card.get("about") or "").strip()
        if card.get("kind") == "concert":
            extra.append((emoji, None, card["name"], [" · ".join(details), about]))
        else:
            extra.append((emoji, None, " · ".join([card["name"], *details]), [about]))
    for kind, item in plan.get("week_premieres") or []:  # «🎬 Премьера фильма: Название · драма · описание»
        pick = leisure_ui.today_week_premiere(kind, item)
        # Без «фильм» / «сериал» и даты; у музыки первым идёт тип релиза («сингл») — он нужен.
        meta = [value for value in pick["meta"][0 if kind == "music" else 1:] if value and not value[:1].isdigit()]
        # Название — ссылка, как в «Моём дне»: фильм и сериал — трейлер, альбом — YouTube Music.
        extra.append((*_TOMORROW_PREMIERE[kind],
                      with_about([pick["name"], *meta], leisure_ui._one_sentence(pick.get("about"))), (),
                      (pick["name"], pick.get("url") or "")))
    for card in plan.get("premieres") or []:
        emoji, _label, meta = leisure_ui._event_meta(card)
        values = [value for value in meta[:-1] if str(value or "").strip()]  # без даты — она завтра
        extra.append((emoji, "Премьера", with_about([card["name"], *values], card.get("about")), (),
                      (card["name"], str(card.get("url") or ""))))
    if extra:
        # Каждый пункт — одной строкой через пустую строку: детали и описание — через «·», без переносов.
        for entry in extra:
            emoji, label, value, below, link = (*entry, (), None)[:5]
            tail = [cap_sentence(str(line).strip().rstrip(".")) for line in below if str(line or "").strip()]
            b.spacer()
            text = f"{emoji} " + " · ".join([_tagged(label, value), *tail])
            name, url = link or ("", "")
            start = f"{emoji} {label} · " if label else f"{emoji} "
            if name and url.startswith(("https://", "http://")) and text.startswith(start + name):
                b.text_line(start)  # «🎬 Премьера фильма · » + название ссылкой + остаток строки
                b.link(name, url)
                b.line(text[len(start) + len(name):])
            else:
                b.line(text)
    elif weather_day.get("line"):  # «день свободен» — только когда погода известна
        b.spacer()
        b.italic("Завтра без особых событий — день можно планировать свободно.")
        b.newline()
    return b.build_stripped(reply_markup=reply_markup)

