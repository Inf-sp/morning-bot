import logging
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
import config
import store
import dictionary_morning
import util
import learning_settings as learning_preferences
from ui import settings as settings_ui
from ui.constants import cuisine_label
import rich_delivery
from ui.navigation import nav_row, notif_row

_log = logging.getLogger(__name__)


SETTINGS_KEY = "user_settings.json"
EVENING_WEATHER_TIME = "20:00"
NOTIF_TYPES = [
    ("weather_warn",     "Погодное предупреждение"),
    ("weekend_events",  "Концерты недели"),
    ("daily_words",     "Обучение языку"),
    ("evening_weather", "План на завтра"),  # погода и всё, что завтра: KNMI, праздники, события, премьеры
    ("ns_disruptions",  "Поезда NS"),
    ("flight_deals",    "Дешёвые билеты"),
    ("week_holidays",   "Праздники и мероприятия"),
    ("seasons",         "Новые сезоны"),  # за неделю до нового сезона сериала из фильмотеки  # по понедельникам: праздники и события города на неделю
    ("journal",         "Журнал недели"),  # вт — мода, чт — премьеры, сб — куда сходить поесть
    ("trip_day",        "План дня в отпуске"),  # только в отпуске (notification_available)
]

CUISINE_OPTIONS = [
    ("italian", cuisine_label("italian", "Итальянская")),
    ("japanese", cuisine_label("japanese", "Японская")),
    ("thai", cuisine_label("thai", "Тайская")),
    ("mexican", cuisine_label("mexican", "Мексиканская")),
    ("indian", cuisine_label("indian", "Индийская")),
    ("chinese", cuisine_label("chinese", "Китайская")),
    ("turkish", cuisine_label("turkish", "Турецкая")),
    ("french", cuisine_label("french", "Французская")),
    ("russian", cuisine_label("russian", "Русская")),
    ("georgian", cuisine_label("georgian", "Грузинская")),
]
# Прежние групповые кухни раскладываются на конкретные (старые профили не теряют выбор).
_LEGACY_CUISINES = {
    "asian": ("japanese", "chinese", "thai"),
    "mediterranean": ("italian", "turkish"),
    "eastern_european": ("russian", "georgian"),
}

STYLES = [
    "Минимализм",
    "Скандинавский",
    "Повседневный",
    "Городской",
    "Классический",
    "Спортивный",
]

# Пользователь выбирает две группы; подбор внутри учитывает тонкие стили группы. Минимализм — в обеих.
STYLE_GROUPS = [
    ("casual", "Повседневный", "На каждый день, комфорт и простые сочетания.",
     ("Повседневный", "Городской", "Скандинавский", "Спортивный", "Минимализм")),
    ("classic", "Классический", "Структурированные силуэты и более элегантные сочетания.",
     ("Классический", "Минимализм")),
]
_SHARED_STYLE = "Минимализм"

FIT_OPTIONS = [
    "свободная",
    "прямая",
    "приталенная",
]

PALETTE_OPTIONS = ["тёмные", "светлые", "яркие"]
PALETTE_ALIASES = {"цветные": "яркие"}
STYLE_AVOID_OPTIONS = ["крупные принты", "узкий крой"]

COLOR_OPTIONS = [
    "белый", "чёрный", "серый", "бежевый", "синий", "зелёный",
    "красный", "жёлтый", "оливковый", "розовый", "коричневый", "бордовый",
]

CONSTRAINT_OPTIONS = [
    "не предлагать облегающий верх",
    "не предлагать облегающий низ",
    "визуально вытягивать силуэт",
    "без узких штанин",
    "без коротких рукавов",
    "без ярких принтов",
    "закрывать плечи",
    "свободная посадка везде",
]

LAYERS_OPTIONS = [
    ("1", "1 слой"),
    ("2", "2 слоя"),
    ("3", "3 слоя и больше"),
]

def _all():
    return store._load(SETTINGS_KEY)

def get(cid, key, default=None):
    return _all().get(str(cid), {}).get(key, default)

def set_(cid, key, value):
    def change(d):
        d.setdefault(str(cid), {})[key] = value
        return d, None

    store.mutate_kv(SETTINGS_KEY, change)

WARN_TOMORROW_TIME = "19:00"
EVENING_QUIZ_TIME = "19:30"  # «Вечернее повторение»: викторина по слову дня — часть «Обучения языку»  # погодное предупреждение на завтра — вечером накануне

# Части дня для выбора времени рассылки: ключ, подпись, часы.
_DAY_PARTS = (("m", "Утром", range(7, 12)), ("d", "Днём", range(12, 17)), ("e", "Вечером", range(17, 23)))
_ALL_PARTS = ("m", "d", "e")
# Части дня, подходящие рассылке по смыслу; нет в списке — одно время без выбора.
NOTIF_PARTS = {
    "weather_warn": ("m",), "daily_words": _ALL_PARTS, "evening_weather": ("e",),
    "weekend_events": _ALL_PARTS, "week_holidays": _ALL_PARTS, "seasons": _ALL_PARTS,
    "journal": _ALL_PARTS,
    "trip_day": ("m",),  # «Мой день в отпуске» утром, по местному времени
}


def _slots(*parts):
    return tuple(f"{hour:02d}:00" for key, _label, hours in _DAY_PARTS if key in parts for hour in hours)


def day_part(slot) -> str:
    """Часть дня («m» / «d» / «e») для «HH:MM»."""
    hour = int(str(slot or "0").split(":")[0] or 0)
    return next((key for key, _label, hours in _DAY_PARTS if hour in hours), "m")


# Время рассылок: (по умолчанию, варианты). Поезда NS приходят при сбое — без времени.
NOTIF_TIMES = {
    "weather_warn":    ("08:00", _slots(*NOTIF_PARTS["weather_warn"])),
    "daily_words":     ("11:00", _slots(*NOTIF_PARTS["daily_words"])),
    "evening_weather": (EVENING_WEATHER_TIME, _slots(*NOTIF_PARTS["evening_weather"])),
    "weekend_events":  ("10:00", _slots(*NOTIF_PARTS["weekend_events"])),
    "week_holidays":   ("10:00", _slots(*NOTIF_PARTS["week_holidays"])),  # по понедельникам
    "seasons":         ("18:00", _slots(*NOTIF_PARTS["seasons"])),  # за неделю до сезона сериала из фильмотеки
    "journal":         ("10:00", _slots(*NOTIF_PARTS["journal"])),  # вторник, четверг, суббота
    "trip_day":        ("08:00", _slots(*NOTIF_PARTS["trip_day"])),
}
_NOTIF_TITLES = {
    "weather_warn": "Погодное предупреждение", "daily_words": "Обучение языку",
    "evening_weather": "План на завтра",
    "weekend_events": "Концерты недели", "ns_disruptions": "Поезда NS",
    "flight_deals": "Дешёвые билеты",
    "week_holidays": "Праздники и мероприятия", "trip_day": "План дня в отпуске", "seasons": "Новые сезоны",
    "journal": "Журнал недели",
}


# Блоки «Моего дня»: выключенный блок не показывается и не готовится.
# Блоки сводки «Мой день» — в порядке сводки. Только дома — премьера, город в цифрах, велоокно (велосипед — дома); только в отпуске — блюдо и
# факт о стране: на экране «Настроить день» показываются лишь те, что сейчас могут попасть в сводку.
MYDAY_BLOCKS = [
    ("weather", "Погода"), ("golden", "Золотой час"), ("air", "Воздух и пыльца"), ("rail", "Работы на ЖД"),
    ("bike", "Велоокно"),
    ("holidays", "Праздники и мероприятия"), ("word", "Фраза или ребус дня"), ("dish", "Что попробовать"),
    ("fact", "Факт о стране"), ("leisure", "Событие дня"), ("sky", "Небо для фото"), ("premiere", "Премьера или новая музыка"),
    ("city", "Город в цифрах"), ("quote", "Цитата"),
]
_MYDAY_HOME_ONLY, _MYDAY_TRIP_ONLY = {"premiere", "city", "bike"}, {"dish", "fact"}


def myday_blocks_now(cid) -> list:
    """Блоки, которые сейчас могут быть в сводке: дома без отпускных, в отпуске без домашних."""
    import vacation
    skip = _MYDAY_HOME_ONLY if vacation.active(cid) else _MYDAY_TRIP_ONLY
    return [(key, label) for key, label in MYDAY_BLOCKS if key not in skip]


def myday_block_on(cid, key) -> bool:
    return key not in (get(cid, "myday_off", []) or [])


async def send_pollen_allergy(bot, cid, toggle="", q=None):
    """«🌿 Аллергия на пыльцу»: виды пыльцы переключателями (set_pollen_<вид>); отмеченные — в «Моём дне» и утреннем
    предупреждении при средней и высокой концентрации; «Назад» — блоки «Моего дня»."""
    import air_quality
    chosen = air_quality.toggle_allergy(cid, toggle) if toggle else air_quality.allergy(store.get_settings(cid))
    if toggle:
        import myday
        myday.reset_day_cache(cid)  # строка «Пыльца» в сводке — по новому списку
    rows = [[InlineKeyboardButton(("✅ " if species in chosen else "□ ") + label, callback_data=f"set_pollen_{species}")]
            for species, (label, _genitive, _limits) in air_quality.SPECIES.items()]
    rows.append(nav_row("set_mydayprefs"))
    await rich_delivery.show(bot, cid, settings_ui.pollen_allergy(), reply_markup=InlineKeyboardMarkup(rows), query=q)


def location_text(data) -> str:
    """«Amsterdam, NL 🇳🇱»; старые профили без кода — страна словом."""
    cc = str(data.get("cc") or "").upper()
    country = cc or str(data.get("country") or "").strip()
    return " ".join(part for part in (", ".join(part for part in (data.get("city"), country) if part),
                                      util.flag_from_cc(cc) if len(cc) == 2 else "") if part)


async def send_myday_settings(bot, cid, q=None):
    """«Настроить день» (вход — кнопка под сводкой): локация и сколько блоков в сводке; кнопки «Сменить локацию»
    и «Выбрать предпочтения» — блоки сводки и аллергия на пыльцу."""
    blocks = myday_blocks_now(cid)
    shown = sum(1 for key, _label in blocks if myday_block_on(cid, key))
    rows = [
        [InlineKeyboardButton("📍 Сменить локацию", callback_data="set_city")],
        [InlineKeyboardButton("📰 Темы статей", callback_data="lz_rt")],
        [InlineKeyboardButton("📝 Выбрать предпочтения", callback_data="set_mydayprefs")],  # синяя, над «Назад»
        nav_row("m_myday"),
    ]
    evening = notif_time(cid, "evening_weather") if notif_on(cid, "evening_weather") else ""
    msg = settings_ui.myday_settings(location_text(store.get_settings(cid) or {}), shown, len(blocks), evening)
    await rich_delivery.show(bot, cid, msg, reply_markup=InlineKeyboardMarkup(rows), query=q)


async def send_myday_blocks(bot, cid, q=None):
    rows = []
    for key, label in myday_blocks_now(cid):
        rows.append([InlineKeyboardButton(("✅ " if myday_block_on(cid, key) else "□ ") + label,
                                          callback_data=f"set_mydaytgl_{key}")])
        if key == "air":  # пыльца — сразу под своим блоком, а не после «Цитаты»
            rows.append([InlineKeyboardButton("🌿 Аллергия на пыльцу", callback_data="set_pollen")])
    rows.append(nav_row("set_myday"))  # вход — «Выбрать предпочтения» в «Настроить день»
    await rich_delivery.show(bot, cid, settings_ui.myday_blocks(), reply_markup=InlineKeyboardMarkup(rows), query=q)


async def toggle_myday_block(bot, cid, key, q=None):
    if key in dict(MYDAY_BLOCKS):
        off = [item for item in (get(cid, "myday_off", []) or []) if item in dict(MYDAY_BLOCKS)]
        set_(cid, "myday_off", [item for item in off if item != key] if key in off else [*off, key])
        import myday
        myday.reset_day_cache(cid)  # сводка дня пересобирается без/с этим блоком
    await send_myday_blocks(bot, cid, q)


def notif_time(cid, kind) -> str:
    """Выбранное время рассылки «HH:MM» или время по умолчанию; "" — у рассылки нет времени."""
    default, options = NOTIF_TIMES.get(kind, ("", ()))
    saved = get(cid, f"notif_time_{kind}", None)
    return saved if saved in options else default


def notif_due(cid, kind, slot) -> bool:
    """Запуск рассылки в slot «HH:MM» касается пользователя, если он выбрал это время."""
    return not slot or notif_time(cid, kind) == slot


_NOTIF_DAYS = {"week_holidays": (0,)}  # понедельник; остальные — ежедневно (концерты: анонсы — каждый день, обзор — в пт)
# «Следующая» обещает только регулярное: анонсы концертов приходят по поводу, как погодное предупреждение, — в счёт
# идёт пятничный обзор.
_NEXT_DAYS = {**_NOTIF_DAYS, "weekend_events": (4,)}


def _journal_days(cid) -> tuple:
    import journal
    return journal.days(cid)


def next_notification(cid, now=None) -> str:
    """«Следующая: Обучение языку сегодня в 11:00» или "". Погодное предупреждение
    не считается: оно приходит только при важной погоде."""
    from datetime import datetime, timedelta
    now = now or datetime.now(config.TZ)
    best = None
    for kind in NOTIF_TIMES:
        # Предупреждение, праздники накануне, недельные праздники и новые сезоны приходят, только когда есть о чём сказать.
        if (kind in ("weather_warn", "week_holidays", "seasons") or not notification_available(cid, kind)
                or not notif_on(cid, kind)
                or notification_paused(cid, kind)):
            continue
        hour, minute = map(int, notif_time(cid, kind).split(":"))
        weekdays_due = _journal_days(cid) if kind == "journal" else _NEXT_DAYS.get(kind, range(7))
        for offset in range(8):
            moment = (now + timedelta(days=offset)).replace(hour=hour, minute=minute, second=0, microsecond=0)
            if moment > now and moment.weekday() in weekdays_due:
                if best is None or moment < best[0]:
                    best = (moment, kind)
                break
    if best is None:
        return ""
    moment, kind = best
    days = (moment.date() - now.date()).days
    weekdays = ("в понедельник", "во вторник", "в среду", "в четверг", "в пятницу", "в субботу", "в воскресенье")
    when = "сегодня" if days == 0 else "завтра" if days == 1 else weekdays[moment.weekday()]
    return f"Следующая: {_NOTIF_TITLES[kind]} {when} в {moment:%H:%M}"


_DAY_SHORT = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
# Что не помещается в подпись кнопки — строкой на экране самой рассылки.
_NOTIF_DETAILS = {
    "journal": "По вторникам — мода, по четвергам — премьеры, по субботам — куда сходить поесть, "
               "по воскресеньям — нидерландский язык, если ты его учишь.",
    "weather_warn": f"Приходит, только когда есть повод. О завтрашней погоде — накануне в {WARN_TOMORROW_TIME}.",
    "weekend_events": "Обзор — по пятницам. Анонсы и напоминания о твоих артистах приходят и в другие дни.",
}


def user_notif_label(cid, kind) -> str:
    """«Обучение языку · 11:00» с временем, выбранным пользователем."""
    title = _NOTIF_TITLES.get(kind, kind)
    if kind == "ns_disruptions":
        return f"{title} · при сбое"
    if kind == "flight_deals":
        return f"{title} · из Амстердама"
    time_label = notif_time(cid, kind)
    if kind == "weekend_events":
        time_label = f"пт {time_label}"
    elif kind == "week_holidays":
        time_label = f"пн {time_label}"
    elif kind == "journal":
        names = [_DAY_SHORT[day] for day in _journal_days(cid)]  # четыре дня с запятыми телефон обрежет
        time_label = f"{(', ' if len(names) < 4 else ' ').join(names)} {time_label}".strip()
    return f"{title} · {time_label}"


_LEGACY_NOTIF_KINDS = {
    "daily_words": ("daily_words_nl", "daily_words_en", "grammar_nl", "grammar_en"),
    "weekend_events": ("weekly_events", "favorite_artists"),
}

def notif_on(cid, kind):
    value = get(cid, f"notif_{kind}", None)
    if value is not None:
        return bool(value)
    # До появления переключателя погодные предупреждения приходили всем.
    # Сохраняем это поведение для старых профилей, пока пользователь сам их
    # не отключит.
    if kind in ("weather_warn", "ns_disruptions", "trip_day", "week_holidays",
                "seasons", "journal"):  # план дня в отпуске — тоже
        # Сбои NS включены по умолчанию: без города в Нидерландах они всё равно молчат.
        return True
    for legacy_kind in _LEGACY_NOTIF_KINDS.get(kind, ()):
        legacy_value = get(cid, f"notif_{legacy_kind}", None)
        if legacy_value is not None:
            return bool(legacy_value)
    if kind == "daily_words":
        return bool(get(cid, "notif_grammar", False))
    return False

def study_lang(cid):
    if not store.learning_is_enabled(cid):
        return "не изучаю"
    code = store.get_learning_language(cid)
    if code in ("nl", "en"):
        return "нидерландский" if code == "nl" else "английский"
    legacy = get(cid, "study_lang", "нидерландский")
    code = "en" if legacy == "английский" else "nl"
    store.set_learning_language(cid, code)
    return "нидерландский" if code == "nl" else "английский"


def cuisines(cid):
    saved = get(cid, "cuisines", [])
    if not isinstance(saved, list):
        return []
    valid = {key for key, _ in CUISINE_OPTIONS}
    migrated = [new for key in saved for new in _LEGACY_CUISINES.get(key, (key,))]
    return list(dict.fromkeys(key for key in migrated if key in valid))


def cuisine_labels(cid):
    selected = set(cuisines(cid))
    return [label for key, label in CUISINE_OPTIONS if key in selected]


def cuisine_context(cid):
    labels = cuisine_labels(cid)
    if not labels:
        return ""
    return "Предпочитаемые кухни пользователя: " + ", ".join(labels) + "."


def _mark_transient_edit(bot, cid, message):
    marker = getattr(bot, "mark_transient_message", None)
    if marker is not None:
        marker(cid, getattr(message, "message_id", None))


def _notif_label(kind: str, label: str) -> str:
    if kind == "weather_warn":
        return f"{label} (ежедневно в 08:00 и накануне в {WARN_TOMORROW_TIME}, если есть повод)"
    if kind == "weekend_events":
        return f"{label} (анонсы и напоминания твоих артистов, обзор — по пятницам)"
    if kind == "week_holidays":
        return f"{label} (по понедельникам в 10:00)"
    times = {
        "daily_words": "11:00",
        "evening_weather": EVENING_WEATHER_TIME,
    }
    if kind in times:
        return f"{label} (ежедневно в {times[kind]})"
    return label


def notification_markup(kind: str, rows, *, enabled: bool = True) -> InlineKeyboardMarkup:
    """Единая навигация плановых уведомлений: действия рассылки, ниже «Настроить уведомления | Главная».
    Кнопки «Отключить уведомления» нет; kind и enabled — для старых сообщений с ней (`set_notifpush_*`)."""
    actions = [button for row in rows for button in row
               if str(getattr(button, "callback_data", "") or "") not in ("m_menu", "set_notif_new")
               and not str(getattr(button, "callback_data", "") or "").startswith("set_notifpush_")]
    return InlineKeyboardMarkup([*[[button] for button in actions], notif_row()])

def settings_summary(cid) -> str:
    """«8 включено · следующая — План на завтра сегодня в 20:00»: двоеточие — только у жирной подписи."""
    enabled = sum(1 for kind, _label in NOTIF_TYPES
                  if notification_available(cid, kind) and notif_on(cid, kind) and not notification_paused(cid, kind))
    if not enabled:
        return "выключены"
    upcoming = next_notification(cid).removeprefix("Следующая: ")
    return f"{enabled} включено" + (f" · следующая — {upcoming}" if upcoming else "")


def learning_line(cid) -> str:
    """«Нидерландский · Сложный (B1+)» или «не изучаю»."""
    from dictionary_seed_ui import LEVEL_LABELS
    if not store.learning_is_enabled(cid):
        return "не изучаю"
    code = store.get_learning_language(cid) or "nl"
    level = LEVEL_LABELS.get(store.get_level(cid, code), "").split(" ", 1)[-1]
    return " · ".join(part for part in (study_lang(cid).capitalize(), level) if part)


def _first_visit(cid, flag) -> bool:
    """Пояснение экрана — только при первом открытии: дальше оно шум. Отметка — одно поле профиля."""
    if (store.get_profile(cid) or {}).get(flag):
        return False
    store.mutate_profile(cid, lambda profile: ({**profile, flag: True}, None))
    return True


async def send_home(bot, cid, q=None):
    import daily_site
    notif = [InlineKeyboardButton("🔔 Все уведомления", callback_data="set_notif")]
    rows = [
        # Один столбец: самое важное — локация первой. Предпочтения — внутри разделов, не здесь.
        [InlineKeyboardButton("📍 Сменить локацию", callback_data="set_city")],
        notif,
        [vacation_button(cid)],
        *daily_site.settings_row(cid),
        [InlineKeyboardButton("📤 Экспорт данных", callback_data="as_export")],
        [InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")],
    ]
    data = store.get_settings(cid) or {}
    city = location_text(data)  # «Amsterdam, NL 🇳🇱»
    import vacation
    trip = vacation.state(cid)
    if trip:  # в отпуске — только то, что нужно в поездке: вернуться из отпуска и уведомления
        # «Мои данные» — шкаф, холодильник, словарь, библиотека: поправить, не выходя из отпуска.
        rows = [notif, [InlineKeyboardButton("🗂 Мои данные", callback_data="set_mydata")],
                [vacation_button(cid)], rows[-1]]  # «Вернуться из отпуска» — красная, над «Главной»
        msg = settings_ui.settings_trip(_trip_place_line(cid, data), (trip.get("home") or {}).get("city", ""),
                                        _trip_language_line(cid), settings_summary(cid),
                                        hint=_first_visit(cid, "settings_trip_hint_seen"))
    else:
        msg = settings_ui.settings_home(city, settings_summary(cid),
                                        hint=_first_visit(cid, "settings_hint_seen"), site=daily_site.enabled())
    markup = InlineKeyboardMarkup(rows)
    if daily_site.enabled():  # ссылка на сайт под рукой — к нажатию там свежий день
        util.background(daily_site.sync(cid), "site sync")
    if q is not None:
        try:
            await q.message.edit_text(msg.text, entities=msg.entities, reply_markup=markup)
            return
        except Exception:
            _log.debug("send_home: ignored error", exc_info=True)
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities,
                           reply_markup=markup, transient=True)


def _trip_place_line(cid, place) -> str:
    """«Кейптаун, ZA 🇿🇦 · до 4 ноября» — город и страна кодом, как в шапке «Моего дня» (домашний стиль); маршрут —
    «Maastricht → Aachen, NL, DE 🇩🇪 · до 3 ноября»."""
    import vacation
    cc = str(place.get("cc") or "").upper()
    legs = (vacation.state(cid) or {}).get("legs") or []
    where = ", ".join(part for part in (
        vacation.route_label(legs) if legs else place.get("city"),
        ", ".join(vacation.trip_countries(cid)) if legs else cc) if part)
    return " · ".join(part for part in (" ".join(part for part in (where, util.flag_from_cc(cc)) if part),
                                        vacation.until_label(cid)) if part)


def _trip_language_line(cid) -> str:
    """В отпуске «Обучение» — на языке страны: «Африкаанс — фразы на каждый день»; иначе обычный язык обучения."""
    import vacation
    if vacation.replaces_learning(cid):
        return f"{vacation.guide(cid).get('language_ru') or 'Местный язык'} — фразы на каждый день"
    return ""


_NOT_SET = "не выбрано"


def preferences_summary(cid) -> list:
    """Все предпочтения из разделов одним списком [(раздел, значение)] — только чтение."""
    import leisure_music
    learning = learning_line(cid)
    restrictions = dict(FOOD_RESTRICTIONS)
    music = dict((key, label) for key, label, _prompt in leisure_music._MUSIC_GENRES)
    import countries
    import movie_recommendation
    movie = [countries.regions_off_text(movie_recommendation.regions_off(cid)),
             f"от ⭐ {get(cid, 'movie_min_rating', '')}" if get(cid, "movie_min_rating", "") else ""]
    return [
        ("Обучение", learning),
        ("Кухни", ", ".join(label.split(" ", 1)[-1] for label in cuisine_labels(cid)) or _NOT_SET),
        ("Ограничения в еде", ", ".join(restrictions[key] for key in food_restrictions(cid)).capitalize() or "нет"),
        ("Стиль", " · ".join(style_group_labels(style_groups(cid))) or _NOT_SET),
        ("Музыка", ", ".join(music[key] for key in leisure_music._music_styles(cid)) or _NOT_SET),
        ("Кино", " · ".join(part for part in movie if part) or _NOT_SET),
    ]


async def send_my_data(bot, cid, q=None):
    """«🗂 Мои данные»: свои данные разделов в одном месте — в отпуске их можно поправить без выхода из него."""
    import learning_dictionary
    code = learning_dictionary._active_language_code(cid)
    rows = [
        [InlineKeyboardButton("👔 Мой шкаф", callback_data="w_closet")],
        [InlineKeyboardButton("🥕 Мои продукты", callback_data="as_fridge_home")],
        [InlineKeyboardButton("📖 Мой словарь", callback_data=f"a_dictlang_{code}")],
        [InlineKeyboardButton("🎬 Моя библиотека", callback_data="set_mylib")],
        nav_row("set_home"),
    ]
    await rich_delivery.show(bot, cid, settings_ui.my_data(), reply_markup=InlineKeyboardMarkup(rows), query=q)


def vacation_button(cid):
    """«✈️ Начать отпуск» или, пока отпуск идёт, «🏠 Вернуться из отпуска»."""
    import vacation
    if vacation.active(cid):
        return InlineKeyboardButton("🏠 Вернуться из отпуска", callback_data="set_vachome")
    return InlineKeyboardButton("✈️ Начать отпуск", callback_data="set_vac")


async def send_preferences(bot, cid, q=None):
    rows = [  # по одной в строке; внизу «Назад | Главная»
        [InlineKeyboardButton("☀️ Мой день", callback_data="set_myday")],
        [InlineKeyboardButton("🧠 Обучение", callback_data="set_pref_learning")],
        [InlineKeyboardButton("🥣 Кухни", callback_data="set_pref_cuisines")],
        [InlineKeyboardButton("🧵 Стиль", callback_data="set_pref_style")],
        [InlineKeyboardButton("🎧 Музыка", callback_data="set_pref_music")],
        [InlineKeyboardButton("🎬 Кино", callback_data="set_pref_movie")],
        nav_row("set_home"),
    ]
    msg = settings_ui.preferences_home(preferences_summary(cid))
    markup = InlineKeyboardMarkup(rows)
    if q is not None:
        try:
            await q.message.edit_text(msg.text, entities=msg.entities, reply_markup=markup)
            return
        except Exception:
            _log.debug("send_preferences: ignored error", exc_info=True)
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities,
                           reply_markup=markup, transient=True)


def send_failure_reason(error) -> tuple[str, bool]:
    """Почему уведомление не ушло — (причина по-русски, сбой Telegram?). Блокировка бота и удалённый чат — состояние
    пользователя, ошибка до отправки — наша; Telegram в админке от них не краснеет."""
    from telegram import error as tg
    text = str(error).casefold()
    if isinstance(error, tg.Forbidden) or "blocked" in text or "deactivated" in text:
        return "пользователь заблокировал бота", False
    if "chat not found" in text:
        return "чат удалён", False
    if isinstance(error, tg.RetryAfter):
        return "лимит Telegram", True
    if "too long" in text:
        return "слишком длинное сообщение", True
    if "parse entities" in text or "entity" in text:
        return "ошибка разметки", True
    if isinstance(error, tg.BadRequest):  # BadRequest — подкласс NetworkError, поэтому раньше сети
        return "Telegram отклонил сообщение", True
    if isinstance(error, (tg.TimedOut, tg.NetworkError)):
        return "Telegram не ответил", True
    if isinstance(error, tg.TelegramError):
        return "Telegram отклонил сообщение", True
    return "ошибка при подготовке", False


class _NotificationTrackingBot:
    """Count actual notification sends and failed delivery attempts."""

    _SEND_METHODS = {
        "send_message", "send_photo", "send_document", "send_animation",
        "send_audio", "send_video", "send_voice", "send_poll", "send_location",
        "send_media_group",
    }

    def __init__(self, bot, kind):
        self._bot = bot
        self._kind = kind
        self.failed = False

    def _record_failure(self, error):
        if self.failed:
            return
        self.failed = True
        import api_usage
        import tracking
        reason, telegram_fault = send_failure_reason(error)
        # «причина · уведомление» — строка Telegram в админке; Telegram краснеет только от своих сбоев.
        api_usage.record_request(
            "telegram", ok=False, units={"requests": 0, "failures": 1},
            error=f"{reason} · {_NOTIF_TITLES.get(self._kind, self._kind)}", monitor_result=telegram_fault,
        )
        tracking.log_error(
            "broadcast", str(error), kind=f"notif:{self._kind}", exc=error,
            section="Уведомления", action="не отправлено уведомление",
            service="Telegram",
        )

    def __getattr__(self, name):
        original = getattr(self._bot, name)
        if name not in self._SEND_METHODS:
            return original

        async def tracked_send(*args, **kwargs):
            try:
                result = await original(*args, **kwargs)
            except Exception as error:
                self._record_failure(error)
                raise
            import api_usage
            amount = len(result) if name == "send_media_group" and isinstance(result, (list, tuple)) else 1
            api_usage.record_request(
                "telegram", ok=True, units={"requests": 0, "messages": amount},
            )
            return result

        return tracked_send


async def send_weather_warn_tomorrow(bot, cid):
    """Вечером накануне — «Погодное предупреждение на завтра», если завтра гроза, шторм, сильный дождь, гололёд,
    снег, жара или мороз (тот же переключатель, что у утреннего предупреждения). Спокойно — ничего."""
    import asyncio
    import weather as _w
    import weather_warn as _ww
    s = store.get_settings(cid)
    data = await asyncio.to_thread(_w.fetch_weather, s["lat"], s["lon"], 2)
    msg = await asyncio.to_thread(_ww.build_warning, data, cid, tomorrow=True)  # MeteoAlarm и воздух — сеть
    if msg is not None:
        await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=notification_markup(
            "weather_warn", [[InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")]]))


async def _send_scheduled_notification(bot, cid, kind):
    if kind == "weather_warn":
        import asyncio
        import weather as _w
        import weather_warn as _ww
        s = store.get_settings(cid)
        data = await asyncio.to_thread(_w.fetch_weather, s["lat"], s["lon"], 2)
        msg = await asyncio.to_thread(_ww.build_warning, data, cid)  # MeteoAlarm и воздух — не в event loop
        # Тихий день без значимых погодных факторов — ничего не отправляем.
        if msg is not None:
            kb = notification_markup("weather_warn", [[
                InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu"),
            ]])
            await bot.send_message(
                chat_id=cid,
                text=msg.text,
                entities=msg.entities,
                reply_markup=kb,
            )
    elif kind == "daily_words":
        await dictionary_morning.send_daily_practice(bot, cid)
    elif kind == "weekend_events":
        import leisure_concerts
        await leisure_concerts.send_weekend_events(bot, cid)
    elif kind == "evening_weather":
        import plan  # «План на завтра»: погода, KNMI, праздники, события, концерты, премьеры, работы на ЖД
        await plan.send(bot, cid, reply_markup=InlineKeyboardMarkup([notif_row()]))
    elif kind == "ns_disruptions":
        import ns_alerts
        await ns_alerts.check_user(bot, cid)
    elif kind == "flight_deals":
        import flight_deals
        await flight_deals.check_user(bot, cid)
    elif kind == "week_holidays":
        await send_week_holidays(bot, cid)
    elif kind == "seasons":
        import leisure_movies  # «📺 Новый сезон через неделю» — сериалы из фильмотеки
        await leisure_movies.send_season_alerts(bot, cid)
    elif kind == "journal":
        import journal
        await journal.send(bot, cid)
    elif kind == "trip_day" and notification_available(cid, kind):
        import myday  # утром в отпуске — сводка «Мой день в отпуске»: погода, образ, что попробовать, фраза дня
        await myday.send_plany(bot, cid, reply_markup=InlineKeyboardMarkup([notif_row()]))


async def send_week_holidays(bot, cid):
    """Понедельник: праздники недели с коротким пояснением и события города (дома и в отпуске — по Настройкам).
    Ни праздников, ни событий — ничего."""
    import asyncio
    from datetime import datetime, timedelta
    import local_events
    import public_holidays
    from ui import myday as myday_ui
    from util import _MONTHS
    place = store.get_settings(cid)
    start = datetime.now(config.TZ).date()
    end = start + timedelta(days=6)
    holidays = await asyncio.to_thread(public_holidays.week_holidays, place.get("cc"), start, end)
    # Та же городская афиша, что «🎉 Праздники» в Досуге (разделы, площадка, «бесплатно»), только на неделю.
    events = await asyncio.to_thread(local_events.agenda, cid, start, end)
    import notif_options
    if notif_options.get(cid, "week_holidays", "free") == "free":  # «только бесплатные» в настройках рассылки
        events = [event for event in events if event.get("free")]
    if not holidays and not events:
        return
    period = (f"{start.day}–{end.day} {_MONTHS[end.month - 1]}" if start.month == end.month
              else f"{start.day} {_MONTHS[start.month - 1]} – {end.day} {_MONTHS[end.month - 1]}")
    msg = myday_ui.holidays_agenda(place.get("city", ""), period, holidays, events)
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, disable_web_page_preview=True,
                           reply_markup=InlineKeyboardMarkup([notif_row()]))


async def send_scheduled_notification(bot, cid, kind):
    """Send a scheduled notification and record only real sends/failures."""
    tracked_bot = _NotificationTrackingBot(bot, kind)
    try:
        return await _send_scheduled_notification(tracked_bot, cid, kind)
    except Exception as error:
        # Generation may fail before the first Telegram method is reached. It is
        # still one notification that the user did not receive.
        tracked_bot._record_failure(error)
        raise


class NotificationOption:
    """Одно тестируемое уведомление для админ-панели: ключ + заголовок + расписание.

    button_title — ровно тот заголовок, который видно в реальном пришедшем
    сообщении (см. send_scheduled_notification), не служебный ярлык — чтобы
    пользователь на экране «Уведомления» узнавал кнопку по тому, что ему
    приходит, а не гадал по короткому названию."""
    __slots__ = ("key", "title", "schedule_label", "time_label", "button_title", "button_label", "sort_key")

    def __init__(self, key: str, title: str, schedule_label: str, time_label: str = "",
                 button_title: str = "", sort_key: int = 9999):
        self.key = key
        self.title = title
        self.schedule_label = schedule_label
        self.time_label = time_label
        self.button_title = button_title or title
        self.button_label = f"{self.button_title} · {time_label}".strip(" ·") if time_label else self.button_title
        self.sort_key = sort_key


_ADMIN_NOTIFICATION_META = {
    "weather_warn":    ("08:00", "Погодное предупреждение"),
    "weekend_events":  ("10:00, обзор в пт", "Концерты недели"),
    "daily_words":     ("11:00", "Обучение языку"),
    "evening_weather": (EVENING_WEATHER_TIME, "План на завтра"),
    "ns_disruptions":  ("06:00–23:00, при сбое", "Поезда NS · сбои"),
    "flight_deals":    ("07:00–23:00, при публикации", "Дешёвые билеты · из Амстердама"),
    "week_holidays":   ("пн 10:00", "Праздники и мероприятия"),
    "journal":         ("вт, чт, сб, вс 10:00", "Журнал недели"),
    "trip_day":        ("08:00, в отпуске", "План дня в отпуске"),
}


def _time_sort_key(value: str) -> int:
    """Извлекает HH:MM из произвольного места строки (не только 'HH:MM' целиком) —
    time_label теперь может быть 'пт 10:00' или '08:00, если есть повод'."""
    import re
    m = re.search(r"(\d{1,2}):(\d{2})", str(value or ""))
    if not m:
        return 9999
    return int(m.group(1)) * 60 + int(m.group(2))


def notification_paused(cid, kind) -> bool:
    """«Обучение языку» в отпуске на паузе — рассылки в поездке только про её страну: не приходит и не считается.
    Исключение — язык страны тот, что ты учишь (Великобритания при изучении английского)."""
    if kind != "daily_words":
        return False
    import vacation
    if not vacation.active(cid):
        return False
    code = vacation.guide(cid).get("language_code") or ""  # гид ещё не собран — тоже пауза
    return not code or code != (store.get_learning_language(cid) or "")


def notification_available(cid, kind) -> bool:
    """«Поезда NS» и «Дешёвые билеты» (вылет из Амстердама) — только для Нидерландов; «План дня» — в отпуске."""
    if kind == "trip_day":
        import vacation
        return vacation.active(cid)
    if kind in ("ns_disruptions", "flight_deals"):
        return str((store.get_settings(cid) or {}).get("cc") or "").upper() == "NL"
    return True


def get_notification_options() -> list:
    """Все реально существующие уведомления с короткими универсальными названиями.
    Берём из NOTIF_TYPES (тот же список, что видит пользователь в своих настройках),
    т.к. каждый kind оттуда обрабатывается в send_scheduled_notification."""
    options = []
    for order, (kind, label) in enumerate(NOTIF_TYPES):
        time_label, button_title = _ADMIN_NOTIFICATION_META.get(kind, ("", label))
        options.append(NotificationOption(
            key=kind,
            title=label,
            schedule_label=_notif_schedule(kind),
            time_label=time_label,
            button_title=button_title,
            sort_key=_time_sort_key(time_label) * 100 + order,
        ))
    return sorted(options, key=lambda opt: opt.sort_key)


def _notif_schedule(kind: str) -> str:
    """Короткое человекочитаемое расписание уведомления для пикера в админке."""
    labelled = _notif_label(kind, "")
    # _notif_label возвращает "<label> (<когда>)" или просто label, если расписания нет —
    # достаём только скобочную часть с расписанием.
    if "(" in labelled and labelled.endswith(")"):
        return labelled[labelled.index("(") + 1:-1].capitalize()
    return "По расписанию"


async def send_notif(bot, cid, q=None):
    rows = []
    for opt in get_notification_options():
        if not notification_available(cid, opt.key):
            continue
        on = notif_on(cid, opt.key)
        mark = "✅" if on else "□"
        # Нажатие открывает экран рассылки: включить/выключить и выбрать время.
        rows.append([InlineKeyboardButton(f"{mark} {user_notif_label(cid, opt.key)}",
                                          callback_data=f"set_notifopen_{opt.key}")])
    rows.append(nav_row("set_home"))
    msg = settings_ui.notifications(next_notification(cid))
    text = msg.text
    kb = InlineKeyboardMarkup(rows)
    if q is not None:
        try:
            await q.message.edit_text(text, entities=msg.entities, reply_markup=kb)
            _mark_transient_edit(bot, cid, q.message)
            return
        except Exception:
            _log.debug("send_notif: ignored error", exc_info=True)
    await bot.send_message(chat_id=cid, text=text, entities=msg.entities,
                           reply_markup=kb, transient=True)

async def send_notif_kind(bot, cid, kind, q=None, part=None):
    """Экран одной рассылки: «✅ Присылать» (зелёная) / «□ Присылать», часть дня (Утром / Днём / Вечером) и её часы.
    part — показанная часть дня; по умолчанию — та, где стоит выбранное время."""
    if kind not in dict(NOTIF_TYPES):
        await send_notif(bot, cid, q)
        return
    on = notif_on(cid, kind)
    rows = [[InlineKeyboardButton(("✅ " if on else "□ ") + "Присылать", callback_data=f"set_notiftgl_{kind}")]]
    current = notif_time(cid, kind)
    slots = NOTIF_TIMES.get(kind, ("", ()))[1]
    parts = NOTIF_PARTS.get(kind, ())
    if len(slots) > 1:  # одно время (праздники — 18:00) не выбирается
        part = part if part in parts else day_part(current)
        if len(parts) > 1:
            rows.append([InlineKeyboardButton(("✅ " if key == part else "□ ") + label,
                                              callback_data=f"set_notifper_{kind}_{key}")
                         for key, label, _hours in _DAY_PARTS if key in parts])
        hours = [slot for slot in slots if day_part(slot) == part]
        for start in range(0, len(hours), 3):
            rows.append([InlineKeyboardButton(("✅ " if slot == current else "□ ") + slot,
                                              callback_data=f"set_notiftime_{kind}_{slot.replace(':', '')}")
                         for slot in hours[start:start + 3]])
    import notif_options  # доп. настройки рассылки: что именно присылать — каждая своим экраном выбора
    for index, item in enumerate(notif_options.OPTIONS.get(kind, ())):
        rows.append([InlineKeyboardButton(f"{item.title}: {notif_options.summary(cid, kind, item.key)}",
                                          callback_data=f"set_no_{notif_options.KINDS.index(kind)}_{index}")])
    if kind == "flight_deals":  # фильтры: бюджет, время в полёте, тип билета — каждый своим экраном выбора
        import flight_deals
        chosen = flight_deals.filters(cid)
        for name in ("budget", "hours", "trip"):
            rows.append([InlineKeyboardButton(f"{_FLIGHT_FILTER_TITLES[name]}: {_flight_filter_label(name, chosen[name])}",
                                              callback_data=f"set_fd_{name}")])
    rows.append(nav_row("set_notif"))
    msg = settings_ui.notification_kind(user_notif_label(cid, kind), has_time=len(slots) > 1,
                                        details=_NOTIF_DETAILS.get(kind, ""))
    await rich_delivery.show(bot, cid, msg, reply_markup=InlineKeyboardMarkup(rows), query=q)


_FLIGHT_FILTER_TITLES = {"budget": "Бюджет", "hours": "В полёте", "trip": "Билет"}


def _flight_filter_label(name, value) -> str:
    """«до €100» / «до 4 ч» / «туда-обратно»; без ограничения — «любой» / «любое»."""
    if name == "budget":
        return f"до €{value}" if value else "любой"
    if name == "hours":
        return f"до {value} ч" + (" · Европа" if value == 4 else "") if value else "любое"
    return {"return": "туда-обратно", "oneway": "в одну сторону"}.get(value, "любой")


async def send_notif_option(bot, cid, kind_index, option_index, q=None):
    """Экран одной доп. настройки рассылки: ✅ выбранное (у набора — включённые), □ остальные; «Назад» — к рассылке."""
    import notif_options
    try:
        kind = notif_options.KINDS[int(kind_index)]
        item = notif_options.OPTIONS[kind][int(option_index)]
    except (IndexError, ValueError):
        await send_notif(bot, cid, q)
        return
    value = notif_options.get(cid, kind, item.key)
    chosen = set(value) if item.kind == "multi" else {value}
    rows = [[InlineKeyboardButton(("✅ " if choice in chosen else "□ ") + label,
                                  callback_data=f"set_nov_{kind_index}_{option_index}_{number}")]
            for number, (choice, label) in enumerate(item.choices)]
    rows.append(nav_row(f"set_notifopen_{kind}"))
    msg = settings_ui.notif_option(_NOTIF_TITLES.get(kind, kind), item.title, item.hint,
                                   multi=item.kind == "multi")
    await rich_delivery.show(bot, cid, msg, reply_markup=InlineKeyboardMarkup(rows), query=q)


async def send_flight_filter(bot, cid, name, q=None):
    """Экран выбора одного фильтра «Дешёвых билетов»: ✅ выбранное, □ остальные; «Назад» — к рассылке."""
    import flight_deals
    values = {"budget": flight_deals.BUDGETS, "hours": flight_deals.HOURS, "trip": flight_deals.TRIP_FILTERS}[name]
    current = flight_deals.filters(cid)[name]
    rows = [[InlineKeyboardButton(("✅ " if value == current else "□ ") + _flight_filter_label(name, value),
                                  callback_data=f"set_fd_{name}_{value}")] for value in values]
    rows.append(nav_row("set_notifopen_flight_deals"))
    msg = settings_ui.flight_filter(_FLIGHT_FILTER_TITLES[name], name)
    await rich_delivery.show(bot, cid, msg, reply_markup=InlineKeyboardMarkup(rows), query=q)


async def toggle_notif(bot, cid, kind, q=None):
    if kind not in dict(NOTIF_TYPES):
        await send_notif(bot, cid, q)
        return
    set_(cid, f"notif_{kind}", not notif_on(cid, kind))
    await send_notif_kind(bot, cid, kind, q)


async def set_notif_time(bot, cid, kind, hhmm, q=None):
    slot = f"{hhmm[:2]}:{hhmm[2:]}"
    if slot in NOTIF_TIMES.get(kind, ("", ()))[1]:
        set_(cid, f"notif_time_{kind}", slot)
    await send_notif_kind(bot, cid, kind, q)


async def toggle_notification_from_message(cid, kind, q):
    """Меняет один тип рассылки, сохраняя полезное сообщение и его навигацию."""
    if kind not in dict(NOTIF_TYPES) or q is None:
        return
    enabled = not notif_on(cid, kind)
    set_(cid, f"notif_{kind}", enabled)
    current = getattr(getattr(q, "message", None), "reply_markup", None)
    rows = []
    for row in getattr(current, "inline_keyboard", []) or []:
        kept = [
            button for button in row
            if not str(getattr(button, "callback_data", "") or "").startswith("set_notifpush_")
        ]
        if kept:
            rows.append(kept)
    markup = notification_markup(kind, rows, enabled=enabled)
    try:
        await q.edit_message_reply_markup(reply_markup=markup)
    except Exception:
        try:
            await q.message.edit_reply_markup(reply_markup=markup)
        except Exception:
            _log.debug("toggle_notification_from_message: ignored error", exc_info=True)


async def notif_off_all(bot, cid, q=None):
    for kind, _ in NOTIF_TYPES:
        set_(cid, f"notif_{kind}", False)
    await send_notif(bot, cid, q)


async def send_personalization(bot, cid, q=None):
    """Безопасный редирект для уже отправленных кнопок старой персонализации."""
    rows = [
        nav_row("set_home"),
    ]
    msg = settings_ui.personalization()
    kb = InlineKeyboardMarkup(rows)
    await rich_delivery.show(bot, cid, msg, reply_markup=kb, query=q)


FOOD_MEALS = [("breakfast", "Завтрак"), ("lunch", "Обед"), ("dinner", "Ужин")]
FOOD_RESTRICTIONS = [("vegetarian", "Вегетарианское"), ("no_pork", "Без свинины"), ("no_lactose", "Без лактозы")]
_RESTRICTION_PROMPTS = {
    "vegetarian": "вегетарианское: без мяса, птицы и рыбы",
    "no_pork": "без свинины, бекона и ветчины",
    "no_lactose": "без молока, сливок, сыра и других молочных продуктов",
}


def food_meals(cid) -> list:
    """Приёмы пищи меню дня — всегда все три: выбора «Завтрак | Обед | Ужин» в предпочтениях больше нет, прежний
    сохранённый выбор (food_meals) не учитывается."""
    return [key for key, _label in FOOD_MEALS]


def food_restrictions(cid) -> list:
    saved = get(cid, "food_restrictions", []) or []
    return [key for key, _label in FOOD_RESTRICTIONS if key in saved]


def food_restrictions_prompt(cid) -> str:
    """«вегетарианское: без мяса…; без лактозы…» для запросов к AI или ""."""
    return "; ".join(_RESTRICTION_PROMPTS[key] for key in food_restrictions(cid))


def _reset_day_menu(cid):
    """Меню дня пересобирается с новыми приёмами пищи или ограничениями."""
    store.mutate_profile(cid, lambda profile: ({**profile, "cooking_day_menu": None}, None))


def _cuisines_kb(cid, back="as_fridge_home"):
    selected = set(cuisines(cid))
    buttons = [
        InlineKeyboardButton(
            ("✅ " if key in selected else "□ ") + label,
            callback_data=f"set_cuisine_{key}",
        )
        for key, label in CUISINE_OPTIONS
    ]
    rows = [[button] for button in buttons]
    restrictions = set(food_restrictions(cid))
    rows.extend([[InlineKeyboardButton(("✅ " if key in restrictions else "□ ") + label,
                                       callback_data=f"set_foodrestr_{key}")]
                 for key, label in FOOD_RESTRICTIONS])
    rows.append(nav_row(back))
    return InlineKeyboardMarkup(rows)


async def toggle_food_meal(bot, cid, key, q=None):
    """Старые кнопки «Завтрак / Обед / Ужин» из истории чата: выбора больше нет — просто экран предпочтений."""
    await send_cuisines(bot, cid, q)


async def toggle_food_restriction(bot, cid, key, q=None):
    if key in dict(FOOD_RESTRICTIONS):
        current = food_restrictions(cid)
        set_(cid, "food_restrictions", [item for item in current if item != key] if key in current else [*current, key])
        _reset_day_menu(cid)
    await send_cuisines(bot, cid, q)


async def send_cuisines(bot, cid, q=None):
    msg = settings_ui.cuisines()
    text = msg.text
    kb = _cuisines_kb(cid)
    if q is not None:
        try:
            await q.message.edit_text(text, entities=msg.entities, reply_markup=kb)
            _mark_transient_edit(bot, cid, q.message)
            return
        except Exception:
            _log.debug("send_cuisines: ignored error", exc_info=True)
    await bot.send_message(chat_id=cid, text=text, entities=msg.entities,
                           reply_markup=kb, transient=True)


async def toggle_cuisine(bot, cid, key, q=None):
    valid = {k for k, _ in CUISINE_OPTIONS}
    if key not in valid:
        await send_cuisines(bot, cid, q)
        return
    selected = cuisines(cid)
    if key in selected:
        selected = [k for k in selected if k != key]
    else:
        selected.append(key)
    set_(cid, "cuisines", selected)
    await send_cuisines(bot, cid, q)


def _normalize_wardrobe_styles(cur):
    if isinstance(cur, str):
        cur = [cur] if cur else []
    if isinstance(cur, list):
        aliases = {
            "минимализм": "Минимализм",
            "скандинавский": "Скандинавский",
            "скандинавский стиль": "Скандинавский",
            "smart casual": "Повседневный",
            "повседневный": "Повседневный",
            "streetwear": "Городской",
            "streetwear / городской": "Городской",
            "городской": "Городской",
            "классика": "Классический",
            "классический": "Классический",
            "спортивный": "Спортивный",
        }
        return [aliases.get(s, s) for s in cur if aliases.get(s, s) in STYLES]
    return []


def style_groups_of(styles) -> list:
    """Группы по тонким стилям (старые профили, проверка покупки); только «Минимализм» — обе группы."""
    styles = set(styles or ())
    found = [key for key, _label, _about, members in STYLE_GROUPS if styles & (set(members) - {_SHARED_STYLE})]
    return found or ([key for key, *_rest in STYLE_GROUPS] if _SHARED_STYLE in styles else [])


def style_group_labels(keys) -> list:
    return [label for key, label, _about, _members in STYLE_GROUPS if key in set(keys or ())]


def style_group_members(key) -> list:
    return next((list(members) for group, _label, _about, members in STYLE_GROUPS if group == key), [])


def style_groups(cid, raw=None) -> list:
    """Выбранные группы стиля; у старых профилей — из прежних шести стилей. raw — уже прочитанные настройки."""
    raw = raw if raw is not None else _all().get(str(cid), {})
    saved = raw.get("style_groups")
    if isinstance(saved, list):
        return [key for key, *_rest in STYLE_GROUPS if key in saved]
    return style_groups_of(_normalize_wardrobe_styles(raw.get("style", [])))


def wardrobe_styles(cid):
    """Тонкие стили для подбора: все стили выбранных групп, по порядку групп."""
    styles = []
    for key in style_groups(cid):
        styles += [style for style in style_group_members(key) if style not in styles]
    return styles


def _invalidate_wardrobe_recommendations(cid):
    """Следующий образ должен учитывать новые параметры стиля."""
    store.clear_wardrobe_daylook(cid)


async def set_style_group(bot, cid, i, q=None):
    """Переключатель группы стиля; старые кнопки шести стилей (set_style_*) просто открывают экран."""
    if 0 <= i < len(STYLE_GROUPS):
        key = STYLE_GROUPS[i][0]
        selected = style_groups(cid)
        selected = [k for k in selected if k != key] if key in selected else [*selected, key]
        set_(cid, "style_groups", [k for k, *_rest in STYLE_GROUPS if k in selected])
        _invalidate_wardrobe_recommendations(cid)
    await send_wardrobe_style(bot, cid, q=q)


async def set_fit(bot, cid, i, q=None):
    if 0 <= i < len(FIT_OPTIONS):
        set_(cid, "wardrobe_fit", FIT_OPTIONS[i])
        _invalidate_wardrobe_recommendations(cid)
    await send_wardrobe_style(bot, cid, q=q)


def _multi_selected(cid, key, options):
    """Список выбранных значений поля key, только те что входят в options (защита от
    устаревших/свободных значений старого текстового формата)."""
    cur = get(cid, key, [])
    if isinstance(cur, list):
        return [v for v in cur if v in options]
    return []


def wardrobe_colors_love(cid):
    return _multi_selected(cid, "wardrobe_colors_love", COLOR_OPTIONS)


def wardrobe_colors_avoid(cid):
    return _multi_selected(cid, "wardrobe_colors_avoid", COLOR_OPTIONS)


def wardrobe_constraints_list(cid):
    return _multi_selected(cid, "wardrobe_constraints", CONSTRAINT_OPTIONS)


# «Как тебе по температуре»: (ключ, подпись, сдвиг погоды для подбора образа, °C)
TEMP_FEEL = (("cold", "Мёрзну", -3), ("normal", "Обычно", 0), ("warm", "Жарко", 3))


def temp_feel(cid) -> str:
    value = get(cid, "wardrobe_temp", "normal")
    return value if value in {key for key, *_rest in TEMP_FEEL} else "normal"


def temp_offset(cid) -> int:
    """Сдвиг погоды для подбора образа: «Мёрзну» −3°, «Жарко» +3°, иначе 0."""
    return next(offset for key, _label, offset in TEMP_FEEL if key == temp_feel(cid))


async def set_temp_feel(bot, cid, key, q=None):
    if key in {k for k, *_rest in TEMP_FEEL}:
        set_(cid, "wardrobe_temp", key)
        _invalidate_wardrobe_recommendations(cid)
    await send_wardrobe_style(bot, cid, q=q)


SHIRT_LAYER_NOTE = "Любит рубашку расстёгнутой поверх футболки"  # маркер в prefs_text для подбора образа


def wardrobe_shirt_layer(cid) -> bool:
    return bool(get(cid, "wardrobe_shirt_layer", False))


async def toggle_shirt_layer(bot, cid, q=None):
    set_(cid, "wardrobe_shirt_layer", not wardrobe_shirt_layer(cid))
    _invalidate_wardrobe_recommendations(cid)
    await send_wardrobe_style(bot, cid, q=q)


def wardrobe_palette(cid):
    return _normalize_palette(get(cid, "wardrobe_palette", []))


def wardrobe_style_avoid(cid):
    return _multi_selected(cid, "wardrobe_style_avoid", STYLE_AVOID_OPTIONS)


def _normalize_palette(values):
    if not isinstance(values, list):
        return []
    normalized = [PALETTE_ALIASES.get(value, value) for value in values]
    return list(dict.fromkeys(value for value in normalized if value in PALETTE_OPTIONS))


def _toggle_palette(cid, idx):
    if not (0 <= idx < len(PALETTE_OPTIONS)):
        return
    chosen = PALETTE_OPTIONS[idx]
    selected = wardrobe_palette(cid)
    selected = [value for value in selected if value != chosen] if chosen in selected else [*selected, chosen]
    set_(cid, "wardrobe_palette", selected)
    _invalidate_wardrobe_recommendations(cid)


def _toggle_multi(cid, key, options, idx):
    if not (0 <= idx < len(options)):
        return
    chosen = options[idx]
    selected = _multi_selected(cid, key, options)
    if chosen in selected:
        selected = [v for v in selected if v != chosen]
    else:
        selected.append(chosen)
    set_(cid, key, selected)
    _invalidate_wardrobe_recommendations(cid)


def _multi_pick_kb(selected, options, prefix, back):
    buttons = [InlineKeyboardButton(("✅ " if v in selected else "□ ") + v, callback_data=f"{prefix}_{i}")
               for i, v in enumerate(options)]
    rows = [[button] for button in buttons]
    rows.append(nav_row(back))
    return InlineKeyboardMarkup(rows)


async def send_colors_love(bot, cid, q=None):
    msg = settings_ui.mydata_section("Любимые цвета", "Отметь, какие цвета предпочитаешь в образах.")
    kb = _multi_pick_kb(wardrobe_colors_love(cid), COLOR_OPTIONS, "set_colorlove", "set_wardrobe_style")
    if q is not None:
        try:
            await q.message.edit_text(msg.text, entities=msg.entities, reply_markup=kb)
            _mark_transient_edit(bot, cid, q.message)
            return
        except Exception:
            _log.debug("send_colors_love: ignored error", exc_info=True)
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities,
                           reply_markup=kb, transient=True)


async def set_colors_love_toggle(bot, cid, i, q=None):
    _toggle_multi(cid, "wardrobe_colors_love", COLOR_OPTIONS, i)
    await send_colors_love(bot, cid, q=q)


async def send_colors_avoid(bot, cid, q=None):
    msg = settings_ui.mydata_section("Не предлагать цвета", "Отметь цвета, которые не стоит предлагать.")
    kb = _multi_pick_kb(wardrobe_colors_avoid(cid), COLOR_OPTIONS, "set_coloravoid", "set_wardrobe_style")
    if q is not None:
        try:
            await q.message.edit_text(msg.text, entities=msg.entities, reply_markup=kb)
            _mark_transient_edit(bot, cid, q.message)
            return
        except Exception:
            _log.debug("send_colors_avoid: ignored error", exc_info=True)
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities,
                           reply_markup=kb, transient=True)


async def set_colors_avoid_toggle(bot, cid, i, q=None):
    _toggle_multi(cid, "wardrobe_colors_avoid", COLOR_OPTIONS, i)
    await send_colors_avoid(bot, cid, q=q)


async def send_city_input(bot, cid, back="m_settings"):
    """«📍 Напиши город — переключу.» на месте экрана, откуда пришёл, и последние 3 города кнопками «Alkmaar, NL 🇳🇱»;
    сообщение запоминается — в него встанет «✅ Город изменён…» (`weather_location.remember_prompt`)."""
    import weather_location
    store.pending_input[str(cid)] = "setcity"
    labels = [location_text(place) for place in weather_location.recent_cities(cid)]
    msg = settings_ui.city_input(labels, back)
    sent = await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=msg.reply_markup)
    weather_location.remember_prompt(cid, sent)


def _city_back(q) -> str:
    """Откуда нажали «Сменить локацию»: с «Настроить день» (под ним «Выбрать предпочтения») — туда, иначе Настройки."""
    markup = getattr(getattr(q, "message", None), "reply_markup", None)
    callbacks = [getattr(button, "callback_data", "") for row in getattr(markup, "inline_keyboard", None) or []
                 for button in row]
    return "set_myday" if "set_mydayprefs" in callbacks else "m_settings"


async def send_constraints(bot, cid, q=None):
    """Ограничения: практические правила подбора (не факты тела) — напр. «не предлагать
    облегающий верх», «визуально вытягивать силуэт»."""
    msg = settings_ui.mydata_section("Ограничения", "Отметь, что учитывать при подборе образа.")
    kb = _multi_pick_kb(wardrobe_constraints_list(cid), CONSTRAINT_OPTIONS, "set_constraint", "set_wardrobe_style")
    await rich_delivery.show(bot, cid, msg, reply_markup=kb, query=q)


async def set_constraint_toggle(bot, cid, i, q=None):
    _toggle_multi(cid, "wardrobe_constraints", CONSTRAINT_OPTIONS, i)
    await send_constraints(bot, cid, q=q)


def wardrobe_prefs_context(cid):
    """Собирает все предпочтения гардероба одной строкой для промпта подбора образа.
    Формулировки — явные инструкции, а не общее пожелание (§ Персонализация в CLAUDE.md)."""
    parts = []
    styles = wardrobe_styles(cid)
    if styles:
        if len(styles) == 1:
            parts.append(f"Стиль пользователя: {styles[0]}.")
        else:
            extra = ", ".join(styles[1:])
            parts.append(f"Основной стиль пользователя: {styles[0]} (дополнительные ориентиры: {extra}).")
    style_custom = get(cid, "wardrobe_style_custom", "")
    if style_custom:
        parts.append(f"Стиль своими словами: {style_custom}.")
    if wardrobe_shirt_layer(cid):
        parts.append(f"{SHIRT_LAYER_NOTE} — предлагай эту связку, когда погода позволяет.")
    fit = get(cid, "wardrobe_fit", "")
    if fit:
        parts.append(f"Предпочитаемая посадка одежды: {fit}.")
    palette = wardrobe_palette(cid)
    if palette:
        parts.append(f"Предпочитаемая палитра: {', '.join(palette)}.")
    style_avoid = wardrobe_style_avoid(cid)
    if style_avoid:
        parts.append(f"Не предлагать: {', '.join(style_avoid)}.")
    colors_love = wardrobe_colors_love(cid)
    if colors_love:
        parts.append(f"Любимые цвета — предпочитай их в подборе: {', '.join(colors_love)}.")
    colors_avoid = wardrobe_colors_avoid(cid)
    if colors_avoid:
        parts.append(f"Нежелательные цвета — не предлагать: {', '.join(colors_avoid)}.")
    constraints = wardrobe_constraints_list(cid)
    if constraints:
        parts.append(f"Ограничения — обязательно учитывай: {', '.join(constraints)}.")
    layers = get(cid, "wardrobe_layers", "")
    if layers:
        layers_label = dict(LAYERS_OPTIONS).get(layers, "")
        parts.append(f"Слои: {layers_label}.")
    return "\n".join(parts)


def _wardrobe_style_kb(cid, raw=None):
    selected = set(style_groups(cid, raw))
    rows = [[InlineKeyboardButton(("✅ " if key in selected else "□ ") + label, callback_data=f"set_stgroup_{i}")]
            for i, (key, label, _about, _members) in enumerate(STYLE_GROUPS)]
    layered = bool((raw or {}).get("wardrobe_shirt_layer")) if raw is not None else wardrobe_shirt_layer(cid)
    rows.append([InlineKeyboardButton(("✅ " if layered else "□ ") + "Рубашка поверх футболки",
                                      callback_data="set_shirtlayer")])
    feel = (raw or {}).get("wardrobe_temp") if raw is not None else temp_feel(cid)
    feel = feel if feel in {key for key, *_rest in TEMP_FEEL} else "normal"
    rows.append([InlineKeyboardButton(("✅ " if key == feel else "□ ") + label, callback_data=f"set_wtemp_{key}")
                 for key, label, _offset in TEMP_FEEL])
    rows.append(nav_row("w_closet"))
    return InlineKeyboardMarkup(rows)


async def send_wardrobe_style(bot, cid, q=None):
    """Стиль гардероба — один экран, все переключатели нажимаются сразу (стиль и
    посадка — toggle с галочкой на месте, без перехода на отдельный подэкран)."""
    msg = settings_ui.wardrobe_style([(label, about) for _key, label, about, _members in STYLE_GROUPS])
    kb = _wardrobe_style_kb(cid, _all().get(str(cid), {}))  # настройки читаются один раз
    if q is not None:
        try:
            await q.message.edit_text(msg.text, entities=msg.entities, reply_markup=kb)
            _mark_transient_edit(bot, cid, q.message)
            return
        except Exception:
            _log.debug("send_wardrobe_style: ignored error", exc_info=True)
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities,
                           reply_markup=kb, transient=True)


async def handle_callback(bot, cid, data, q=None):
    if data == "set_home":
        await send_home(bot, cid)
    elif data == "set_preferences":
        await send_preferences(bot, cid, q)
    elif data == "set_pref_learning":
        await learning_preferences.send_learning_settings(bot, cid, q=q, back="set_preferences")
    elif data == "set_pref_cuisines":
        await send_cuisines(bot, cid, q)
    elif data == "set_pref_style":
        await send_wardrobe_style(bot, cid, q)
    elif data == "set_pref_music":
        import leisure_music
        await leisure_music.send_music_preferences(bot, cid, q)
    elif data == "set_pref_movie":
        import leisure_movies
        await leisure_movies.send_movie_prefs(bot, cid, q)
    elif data in ("set_pref_books", "set_pref_games") or data.startswith("set_game_"):
        # Разделов книг и игр больше нет: старые кнопки их настроек ведут к предпочтениям.
        await send_preferences(bot, cid, q)
    elif data == "set_lifehacks" or data.startswith(("set_lh_", "set_lhtopic_")):
        # Лайфхаков больше нет: кнопки из старых сообщений ведут к блокам «Моего дня».
        await send_myday_blocks(bot, cid, q)
    elif data in {"set_mydata_leisure", "set_mydata_leisure_p", "set_mydata_cinema", "set_mydata_books", "set_mydata_music"}:
        # Кнопки из старых сообщений: общая страница «Досуг» больше не существует.
        await send_home(bot, cid)
    elif data == "set_food":
        import menu
        await menu.send_food_menu(bot, cid, q=q)
    elif data == "set_travel":
        # Раздел «Поездки» удалён: старая кнопка ведёт в настройки.
        await send_home(bot, cid)
    elif data == "set_fridge":
        import fridge
        await fridge.send_fridge(bot, cid, back="set_food")
    elif data == "set_fridge_g":
        import menu
        await menu.send_food_menu(bot, cid)
    elif data == "set_mydata":
        await send_my_data(bot, cid, q)
    elif data == "set_mylib":  # библиотека из «Моих данных»: в отпуске lz_lib ведёт на Досуг поездки
        import leisure_hub
        from ui import leisure as leisure_ui
        await leisure_hub._show(bot, cid, leisure_ui.leisure_library_menu(back="set_mydata"), q)
    elif data == "set_notif":
        await send_notif(bot, cid, q)
    elif data == "set_notif_new":
        await send_notif(bot, cid)
    elif data in (
        "set_refresh_data",
        "set_refresh_review", "set_refresh_review_apply",
        "set_refresh_review_delete", "set_refresh_review_skip",
    ):
        # Кнопки ручного обновления удалены. Старые сообщения безопасно
        # возвращают к актуальным настройкам и не запускают сетевую обработку.
        await send_home(bot, cid, q=q)
    elif data == "set_priorities":
        await send_personalization(bot, cid, q)
    elif data.startswith("set_prio_"):
        # Compat-редирект для старых сообщений: раздел "Приоритеты" стал "Персонализацией".
        await send_personalization(bot, cid, q)
    elif data == "set_wardrobe_settings":
        import wardrobe
        await wardrobe.send_wardrobe_zones(bot, cid, q=q)
    elif data == "set_wardrobe_style":
        await send_wardrobe_style(bot, cid, q)
    elif data in ("set_wardrobe_prefs", "set_stylepick", "set_fitpick", "set_layerspick"):
        # Compat-редирект: настройки гардероба переехали из Персонализации в раздел
        # «Гардероб» → «Настройки гардероба» → «Стиль», слои убраны из UI.
        await send_wardrobe_style(bot, cid, q)
    elif data.startswith("set_stgroup_"):
        await set_style_group(bot, cid, int(data[len("set_stgroup_"):]), q)
    elif data.startswith("set_style_"):  # кнопки прежних шести стилей из истории чата
        await send_wardrobe_style(bot, cid, q)
    elif data.startswith("set_wtemp_"):
        await set_temp_feel(bot, cid, data[len("set_wtemp_"):], q)
    elif data == "set_shirtlayer":
        await toggle_shirt_layer(bot, cid, q)
    elif data.startswith("set_fit_"):
        await set_fit(bot, cid, int(data[len("set_fit_"):]), q)
    elif data.startswith("set_palette_"):
        _toggle_palette(cid, int(data[len("set_palette_"):]))
        await send_wardrobe_style(bot, cid, q)
    elif data.startswith("set_stylelimit_"):
        _toggle_multi(cid, "wardrobe_style_avoid", STYLE_AVOID_OPTIONS, int(data[len("set_stylelimit_"):]))
        await send_wardrobe_style(bot, cid, q)
    elif data.startswith("set_styleavoid_"):
        # Старые кнопки содержат другой порядок вариантов: только открываем
        # актуальный экран, чтобы не включить неверное ограничение по индексу.
        await send_wardrobe_style(bot, cid, q)
    elif data.startswith("set_layers_"):
        # Compat: кнопки слоёв в старых сообщениях больше никуда не ведут отдельно.
        await send_wardrobe_style(bot, cid, q)
    elif data == "set_colors_love":
        await send_colors_love(bot, cid, q)
    elif data.startswith("set_colorlove_"):
        await set_colors_love_toggle(bot, cid, int(data[len("set_colorlove_"):]), q)
    elif data == "set_colors_avoid":
        await send_colors_avoid(bot, cid, q)
    elif data.startswith("set_coloravoid_"):
        await set_colors_avoid_toggle(bot, cid, int(data[len("set_coloravoid_"):]), q)
    elif data == "set_constraints":
        await send_constraints(bot, cid, q)
    elif data.startswith("set_constraint_"):
        await set_constraint_toggle(bot, cid, int(data[len("set_constraint_"):]), q)
    elif data == "set_cuisines":
        await send_cuisines(bot, cid, q)
    elif data.startswith("set_cuisine_"):
        await toggle_cuisine(bot, cid, data[len("set_cuisine_"):], q)
    elif data.startswith("set_foodmeal_"):
        await toggle_food_meal(bot, cid, data[len("set_foodmeal_"):], q)
    elif data.startswith("set_foodrestr_"):
        await toggle_food_restriction(bot, cid, data[len("set_foodrestr_"):], q)
    elif data.startswith("set_no_"):
        kind_index, _sep, option_index = data[len("set_no_"):].partition("_")
        await send_notif_option(bot, cid, kind_index, option_index, q)
    elif data.startswith("set_nov_"):
        import notif_options
        parts = data[len("set_nov_"):].split("_")
        try:
            kind = notif_options.KINDS[int(parts[0])]
            item = notif_options.OPTIONS[kind][int(parts[1])]
            notif_options.choose(cid, kind, item.key, item.choices[int(parts[2])][0])
        except (IndexError, ValueError):
            pass
        await send_notif_option(bot, cid, parts[0], parts[1] if len(parts) > 1 else "0", q)
    elif data in ("set_fd_budget", "set_fd_hours", "set_fd_trip"):
        await send_flight_filter(bot, cid, data[len("set_fd_"):], q)
    elif data.startswith("set_fd_"):
        import flight_deals
        name, _sep, value = data[len("set_fd_"):].partition("_")
        if name in ("budget", "hours"):
            value = int(value) if value.isdigit() else -1
        flight_deals.set_filter(cid, name, value)
        await send_flight_filter(bot, cid, name, q)
    elif data in ("set_waste", "set_waste_del"):  # старые кнопки вывоза мусора из истории чата — экран рассылки
        await send_notif_kind(bot, cid, "evening_weather", q)
    elif data.startswith("set_notiftgl_"):
        await toggle_notif(bot, cid, data[len("set_notiftgl_"):], q)
    elif data == "set_myday":
        await send_myday_settings(bot, cid, q)
    elif data == "set_mydayprefs":
        await send_myday_blocks(bot, cid, q)
    elif data == "set_myday_new":  # «Настроить» под «Моим днём»: новым сообщением, сводка остаётся
        await send_myday_settings(bot, cid)
    elif data.startswith("set_mydaytgl_"):
        await toggle_myday_block(bot, cid, data[len("set_mydaytgl_"):], q)
    elif data.startswith("set_notifopen_"):
        await send_notif_kind(bot, cid, data[len("set_notifopen_"):], q)
    elif data.startswith("set_notifper_"):  # часть дня: только показывает её часы, время не меняет
        kind, _sep, part = data[len("set_notifper_"):].rpartition("_")
        await send_notif_kind(bot, cid, kind, q, part=part)
    elif data.startswith("set_notiftime_"):
        kind, _sep, hhmm = data[len("set_notiftime_"):].rpartition("_")
        await set_notif_time(bot, cid, kind, hhmm, q)
    elif data.startswith("set_notifpush_"):
        await toggle_notification_from_message(cid, data[len("set_notifpush_"):], q)
    elif data == "set_notif_off_all":
        await notif_off_all(bot, cid, q)
    elif data == "set_learning_global":
        await learning_preferences.send_learning_settings(bot, cid, q=q, back="m_settings")
    elif data == "set_learning_mydata":
        await learning_preferences.send_learning_settings(bot, cid, q=q, back="set_priorities")
    elif (data == "set_learning" or data == "toggle_learning_language"
          or data.startswith("set_learning_language_") or data.startswith("set_learning_level_")):
        await learning_preferences.handle_learning_settings_callback(bot, cid, q, data)
    elif data == "set_site":  # «Открыть сайт»: ссылка входа на 10 минут (docs/site.md)
        import daily_site
        await daily_site.send_screen(bot, cid, q)
    elif data == "set_vac":  # экран «✈️ Отпуск»: чемодан и режим отпуска; в отпуске — Настройки
        import vacation
        if vacation.active(cid):
            await send_home(bot, cid, q)
        else:
            await vacation.send_screen(bot, cid, q)
    elif data.startswith("set_vacx_"):  # «+3 дня» / «+неделя» накануне возвращения
        import vacation
        await vacation.extend(bot, cid, data[len("set_vacx_"):], q)
    elif data == "set_vac_city":
        import vacation
        await vacation.ask_city(bot, cid)
    elif data == "set_vac_no":  # «Не сейчас» под утренним вопросом — вопрос убирается
        try:
            await q.message.delete()
        except Exception:
            pass
    elif data == "set_vac_trip":
        import vacation
        await vacation.start_suitcase_trip(bot, cid, q)
    elif data.startswith("set_vacd_"):
        import vacation
        await vacation.set_days(bot, cid, data[len("set_vacd_"):], q)
    elif data == "set_pollen":  # «🌿 Аллергия на пыльцу»
        await send_pollen_allergy(bot, cid, q=q)
    elif data.startswith("set_pollen_"):  # вид пыльцы — переключатель на месте
        await send_pollen_allergy(bot, cid, data[len("set_pollen_"):], q)
    elif data == "set_vachome":
        import vacation
        if not await vacation.return_home(bot, cid):
            await vacation.notice_over(bot, cid)
    elif data == "set_city":
        await send_city_input(bot, cid, _city_back(q))
    elif data == "set_city_prev":  # старая кнопка «Вернуть Alkmaar» — последний город
        import weather_location
        await weather_location.return_previous(bot, cid)
    elif data.startswith("set_city_r_"):  # недавний город «Alkmaar, NL 🇳🇱»
        import weather_location
        index = data[len("set_city_r_"):]
        await weather_location.return_previous(bot, cid, int(index) if index.isdigit() else -1)
    elif data == "set_body":
        # Compat-редирект для старых сообщений: поле переехало в "Ограничения".
        await send_constraints(bot, cid)
    elif data == "set_wardrobe_g":
        import wardrobe
        await wardrobe.send_wardrobe_zones(bot, cid, q=q)
    elif data == "set_ward_add":
        store.pending_input[cid] = "wardrobe_add_set"
        kb = InlineKeyboardMarkup([nav_row("set_wardrobe_g")])
        msg = settings_ui.wardrobe_item_input()
        await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=kb)
    elif data == "adm_home":
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.send_home(b, c, q))
    elif data in ("adm_system", "adm_api_ai"):
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.send_home(b, c, q))
    elif data == "adm_api_check":
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.send_api_check(b, c, q))
    elif data == "adm_refresh_cards":
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.send_card_refresh_menu(b, c, q))
    elif data == "adm_refresh_leisure":
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.send_leisure_refresh_menu(b, c, q))
    elif data.startswith("adm_refresh_card_"):
        import admin as _adm
        card = data[len("adm_refresh_card_"):]
        await _admin_guard(bot, cid, lambda b, c, key=card: _adm.refresh_card(b, c, key, q))
    elif data == "adm_logs":
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.send_logs(b, c, q))
    elif data == "adm_logs_file":
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.send_logs_file(b, c, q))
    elif data == "adm_logs_clear":
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.clear_logs(b, c, q))
    elif data == "adm_users":
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.send_users(b, c, q))
    elif data == "adm_user_del":
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.send_user_delete_list(b, c, q))
    elif data.startswith("adm_user_delconfirm_"):
        target = data[len("adm_user_delconfirm_"):]
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c, t=target: _adm.send_user_delete_confirm(b, c, t, q))
    elif data.startswith("adm_user_delok_"):
        target = data[len("adm_user_delok_"):]
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c, t=target: _adm.do_user_delete(b, c, t, q))
    elif data == "adm_invite_del":
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.delete_invites(b, c, q))
    elif data in ("adm_invite", "adm_invite_create"):  # adm_invite — старая кнопка экрана-описания
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.create_invite(b, c, q))
    elif data in ("adm_welcome_preview", "adm_welcome_edit"):
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.send_welcome(b, c, q))
    elif data.startswith("adm_"):  # старая кнопка админки без ветки — экран админки, а не тишина
        import admin as _adm
        await _admin_guard(bot, cid, lambda b, c: _adm.send_home(b, c, q))
    else:  # старая кнопка настроек без ветки (setadd_*, setdel_*, …) — экран Настроек
        await send_home(bot, cid, q)


# ===== АДМИНИСТРАТОР =====

def _is_admin(cid) -> bool:
    return bool(config.CHAT_ID) and str(cid) == str(config.CHAT_ID)


async def _admin_guard(bot, cid, fn):
    """Выполнить fn(bot, cid) только если cid — администратор."""
    if not _is_admin(cid):
        msg = settings_ui.admin_only()
        await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities)
        return
    await fn(bot, cid)


async def send_admin(bot, cid):
    """Главный экран администратора (Дом). Делегирует в модуль admin."""
    if not _is_admin(cid):
        msg = settings_ui.admin_only()
        await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities)
        return
    import admin as _admin
    await _admin.send_home(bot, cid)
