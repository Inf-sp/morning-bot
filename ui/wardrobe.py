import re

from .builder import MessageBuilder, MessageSpec
from .text import ru_plural
from wardrobe_model import public_zone_name, zone_of


def _lower_first(text):
    return text[:1].lower() + text[1:] if text else text


def _upper_first(text):
    """Поднимает первую букву названия, не меняя регистр остальной строки."""
    for index, char in enumerate(text or ""):
        if char.isalpha():
            return text[:index] + char.upper() + text[index + 1:]
    return text


def _clean_text(value):
    return " ".join(str(value or "").split()).strip()


def _finish_dot(value):
    value = _clean_text(value)
    if value and value[-1] not in ".!?…":
        return value + "."
    return value


# Эмодзи заголовка — по группе стиля (`outfit_group`), тонкие стили его не меняют.
_STYLE_EMOJI = {"Повседневный": "🧢", "Классический": "🧥"}

def outfit_header(primary_style="", trip_flag=""):
    """Единый заголовок образа: эмодзи отражает выбранный стиль; в отпуске — флаг страны и «в отпуске»."""
    style = _clean_text(primary_style)
    if trip_flag:
        return f"{trip_flag} Гардероб в отпуске" + (f" · {style}" if style else "")
    emoji = outfit_emoji(style)
    return f"{emoji} Гардероб" + (f" · {style}" if style else "")


def outfit_group(look_data) -> str:
    """Группа стиля образа для заголовка: «Повседневный» или «Классический» (старые образы — по стилю)."""
    look_data = look_data or {}
    return _clean_text(look_data.get("style_group")) or (
        "Классический" if _clean_text(look_data.get("primary_style")) == "Классический" else "Повседневный")


def outfit_emoji(primary_style=""):
    """Тот же эмодзи стиля для карточки гардероба и кратких сводок."""
    return _STYLE_EMOJI.get(_clean_text(primary_style), "🧢")


def empty_wardrobe():
    b = MessageBuilder()
    b.section("🧶 Гардероб")
    b.spacer()
    b.line("Добавь вещи один раз — дальше я буду собирать образ за тебя.")
    b.spacer()
    b.line("Пришли список всей своей одежды одним сообщением. Я сам разложу всё по шкафу.")
    return b.build_stripped()


def render_wardrobe_message(look_data):
    """Образ дня в едином стиле с Готовкой: погода → вещи → строка о стиле.

    Погода — одной строкой-причиной сверху и только когда она повлияла на выбор.

    look_data: {primary_style, items[{name, zone}], how_to_wear[], weather_reason}
    """
    look_data = look_data or {}
    b = MessageBuilder()
    b.section(outfit_header(outfit_group(look_data), look_data.get("trip_flag") or ""))

    # Носки бот не советует — это решение пользователя (сохранённые раньше рекомендации не показываются).
    items = outfit_item_names(look_data)
    weather_reason = _clean_text(look_data.get("weather_reason"))
    # Старые сохранённые образы хранят строку со значком погоды.
    for icon in ("☂️", "💨", "🌡️", "☀️"):
        weather_reason = weather_reason.removeprefix(icon).strip()
    # Погода сверху одним абзацем: «🥶 На улице холодно из-за ветра. Дождь с 09:00 … Надень …».
    if weather_reason:
        b.spacer()
        b.line(weather_reason)

    if items:  # вещи группами: «**Одежда:**», «**Обувь и верхняя одежда:**», «**Аксессуары:**» — ниже пункты «•»
        _look_groups(b, look_data.get("items") or [])

    # Нижняя строка курсивом — шкаф: «Твой шкаф · 36 вещей · 12 рубашек и футболок»; совет уже сверху.
    closing = closing_line(look_data.get("stats") or {})
    if closing:
        b.spacer()
        b.italic(closing)
        b.newline()

    return b.build_stripped()


def _look_groups(b: MessageBuilder, items) -> None:
    """Вещи образа группами — общий вид образа дня и «Других образов»: «**Одежда:**» (верх, кофта, низ),
    «**Обувь и верхняя одежда:**», «**Аксессуары:**» (без носков) — пунктами «•», группы через пустую строку."""
    slots = _outfit_slots(items)
    groups = (("Одежда", [*slots["Верх"], *slots["Кофты"], *slots["Низ"], *slots["Другое"]]),
              ("Обувь и верхняя одежда", [*slots["Обувь"], *slots["Верхняя одежда"]]),
              ("Аксессуары", [name for name in slots["Аксессуары"] if "носк" not in name.casefold()]))
    for label, names in groups:
        if names:
            b.spacer()
            b.bold(f"{label}:")
            b.newline()
            for name in names:
                b.line(f"• {name}")


def occasion_intro_screen(forgotten=None) -> MessageSpec:
    """«Пересобрать»: экран-объяснение перед выбором повода — что это и что делать дальше; есть давно не надетая
    вещь под погоду — «Давно не было в образах: Фиолетовый флис — 7 недель.» (на образе дня этой строки нет)."""
    b = MessageBuilder()
    b.title("🔁 Пересобрать образ")
    b.line("Другой образ из твоего шкафа под конкретный повод: работа, прогулка, встреча или особый случай.")
    b.spacer()
    if (forgotten or {}).get("name"):
        b.line(f"Давно не было в образах: {forgotten['name']} — {_weeks(forgotten.get('days') or 7)}.")
        b.spacer()
    b.italic("Выбери повод ниже — образ дня останется прежним.")
    b.newline()
    return b.build_stripped()


def outfit_studio_screen(title, look, details="") -> MessageSpec:
    """«Пересобрать» — один образ на экран («✨ Другой образ» — следующий того же повода): «💼 Гардероб · Работа», сразу одно предложение
    о стиле с идеей для гардероба (без названия настроения и гаммы), вещи группами, как в образе дня,
    внизу «**Детали образа:** ремень, часы.». Без погоды, города и номера образа.
    look — {"name", "notes": [...], "about", "items": [{name, zone}]}."""
    title, look = title or {}, look or {}
    b = MessageBuilder()
    b.title(f"{title.get('occasion_emoji') or '🧢'} Гардероб · {title.get('occasion') or 'Каждый день'}")
    about = _clean_text(look.get("about"))  # названия настроения и гаммы на экране нет — только описание
    if about:
        b.line(_upper_first(about))
    _look_groups(b, look.get("items") or [])
    if isinstance(details, (list, tuple)):
        details = ", ".join(str(item) for item in details)
    # Сохранённое раньше «['ремень', 'часы'].» — без скобок и кавычек списка.
    details = _clean_text(re.sub(r"[\[\]'\"]", "", str(details or "")))
    if details:  # подсказка внизу экрана — курсивом, без жирной подписи
        b.spacer()
        b.italic(f"Детали образа: {details[:1].lower() + details[1:].rstrip('.')}.")
        b.newline()
    return b.build_stripped()


def _item_display(it):
    if not isinstance(it, dict):
        return it
    return it.get("short_name") or it.get("name")


_OUTFIT_SLOTS = ("Верх", "Кофты", "Верхняя одежда", "Низ", "Обувь", "Аксессуары", "Другое")


def _outfit_slots(items):
    """Раскладывает уже выбранные вещи, не решая, что войдёт в образ."""
    grouped = {slot: [] for slot in _OUTFIT_SLOTS}
    for item in items:
        name = _upper_first(_clean_text(_item_display(item)))
        if not name:
            continue
        zone = _clean_text(item.get("zone")) if isinstance(item, dict) else ""
        slot = zone if zone in grouped else zone_of(name)
        grouped[slot if slot in grouped else "Другое"].append(name)
    return grouped




def outfit_item_names(look_data):
    """Все показанные в образе вещи в том же порядке, но одним списком."""
    look_data = look_data or {}
    slots = _outfit_slots(look_data.get("items") or [])
    # Футболка, поверх неё кофта, затем низ и обувь.
    names = [*slots["Верх"], *slots["Кофты"], *slots["Низ"], *slots["Обувь"]]
    names.extend(slots["Верхняя одежда"])
    names.extend(item for item in slots["Аксессуары"] if "носк" not in item.casefold())
    names.extend(slots["Другое"])
    return names


def _pluralize_items(n):
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return "вещь"
    if 2 <= n % 10 <= 4 and not (12 <= n % 100 <= 14):
        return "вещи"
    return "вещей"


def _weeks(days) -> str:
    weeks = max(1, int(days) // 7)
    return f"{weeks} {'неделю' if weeks % 10 == 1 and weeks % 100 != 11 else 'недели' if 2 <= weeks % 10 <= 4 and not 12 <= weeks % 100 <= 14 else 'недель'}"


_ZONE_FORMS = {  # «Твой шкаф · 12 рубашек и футболок» — категория дня
    "Верх": ("рубашка или футболка", "рубашки и футболки", "рубашек и футболок"),
    "Кофты": ("свитер или худи", "свитера и худи", "свитеров и худи"),
    "Низ": ("пара брюк или джинсов", "пары брюк и джинсов", "пар брюк и джинсов"),
    "Верхняя одежда": ("куртка или пальто", "куртки и пальто", "курток и пальто"),
    "Обувь": ("пара обуви", "пары обуви", "пар обуви"),
}


def closing_line(stats) -> str:
    """«Твой шкаф · 36 вещей · 12 рубашек и футболок» — всего и категория дня (каждый день другая); без всего —
    только категория; пустой шкаф — "". Строки «Для холода нет шарфа — добавь…» нет; давно не надетая вещь — на
    экране «Пересобрать»."""
    zone, items = stats.get("day_zone"), int(stats.get("items") or 0)
    count = (stats.get("zones") or {}).get(zone) if zone else 0
    forms = _ZONE_FORMS.get(zone)
    if count and forms:
        line = f"{count} {ru_plural(int(count), *forms)}"
        return f"{wardrobe_stats_line(items)} · {line}" if items > count else f"Твой шкаф · {line}"
    return wardrobe_stats_line(items) if items else ""


def wardrobe_stats_line(items) -> str:
    """«Твой шкаф · 36 вещей»."""
    items = int(items or 0)
    return f"Твой шкаф · {items} {_pluralize_items(items)}"


def _outfits_word(n):
    return ru_plural(n, "образ", "образа", "образов")


def wardrobe_home_screen(total):
    b = MessageBuilder()
    b.title(f"🎚️ Мой шкаф · {total} {_pluralize_items(total)}")
    b.italic("Нажми на категорию, чтобы посмотреть вещи или удалить лишнее.")
    b.newline()
    return b.build_stripped()


def category_screen(zone, items, total=None):
    b = MessageBuilder()
    count = len(items) if total is None else total
    b.section(f"{_clean_text(zone)} · {count} {_pluralize_items(count)}")
    return b.build_stripped()


_FIT_BADGES = {"match": "✅ Подходит", "duplicate": "🔁 Похожая уже есть", "conflict": "⛔ Не подходит"}


def fit_check_screen(item_name, kind, reason, names=(), similar=(), extra=0) -> MessageSpec:
    """«Надо ли оно мне?» — фото, ссылка или описание вещи из магазина: «🛍️ Надо ли оно мне? · Чёрный лонгслив»,
    жирный вердикт («✅ Подходит» / «🔁 Похожая уже есть» / «⛔ Не подходит»), под ним одно предложение — почему; ниже
    «**Отлично сочетается с:**» (подходит) или «**Похожие в шкафу:**» (повтор) пунктами «•»; на фото несколько вещей —
    внизу курсивом, сколько ещё распознано."""
    b = MessageBuilder()
    b.title(f"🛍️ Надо ли оно мне? · {_upper_first(_clean_text(item_name)) or 'Вещь'}")
    b.bold(_FIT_BADGES.get(kind, _FIT_BADGES["match"]))
    b.newline()
    if _clean_text(reason):
        b.line(_upper_first(_clean_text(reason)))
    names = [_upper_first(_clean_text(name)) for name in names or () if _clean_text(name)]
    similar = [_upper_first(_clean_text(name)) for name in similar or () if _clean_text(name)][:3]
    for label, values in (("Отлично сочетается с", names if kind != "duplicate" else []),
                          ("Похожие в шкафу", similar if kind == "duplicate" else [])):
        if values:
            b.spacer()
            b.bold(f"{label}:")
            b.newline()
            for value in values:
                b.bullet(value)
    if extra:
        b.spacer()
        b.italic(f"На фото ещё {extra} {ru_plural(extra, 'вещь', 'вещи', 'вещей')} — «Добавить в шкаф» сохранит все.")
        b.newline()
    return b.build_stripped()


def wear_with_screen(item_name, names) -> MessageSpec:
    """«Хочу надеть» из карточки вещи: «👕 Хочу надеть · Оливковое худи с капюшоном», ниже «**Отлично сочетается с:**»
    и вещи шкафа пунктами «•»; подобрать нечего — честная строка."""
    b = MessageBuilder()
    b.title(f"👕 Хочу надеть · {_upper_first(_clean_text(item_name)) or 'Вещь'}")
    names = [_upper_first(_clean_text(name)) for name in names or () if _clean_text(name)]
    if not names:
        b.line("К этой вещи в шкафу пока нечего подобрать — добавь вещи других категорий.")
        return b.build_stripped()
    b.bold("Отлично сочетается с:")
    b.newline()
    for name in names:
        b.bullet(name)
    return b.build_stripped()


_STYLE_RU = {  # стиль вещи от AI — латиницей; в карточке по-русски, с маленькой буквы
    "casual": "повседневный", "smart casual": "смарт-кэжуал", "smart_casual": "смарт-кэжуал",
    "formal": "классический", "classic": "классический", "business": "деловой", "office": "деловой",
    "sport": "спортивный", "sporty": "спортивный", "athleisure": "спортивный", "active": "спортивный",
    "streetwear": "городской", "street": "городской", "urban": "городской",
    "minimal": "минимализм", "minimalist": "минимализм", "minimalism": "минимализм",
    "outdoor": "для улицы и походов", "evening": "вечерний", "party": "вечерний", "home": "домашний",
    "loungewear": "домашний", "vintage": "винтажный", "scandinavian": "скандинавский",
}


def style_word(value) -> str:
    """«Smart casual» → «смарт-кэжуал»: стиль одной частью по-русски, с маленькой буквы."""
    key = " ".join(str(value or "").strip().casefold().split())
    return _STYLE_RU.get(key, key)


def _style_text(value) -> str:
    """«Streetwear / Casual» → «городской · повседневный стиль»; неизвестное — как есть, с маленькой буквы."""
    parts = []
    for part in str(value or "").replace(",", "/").split("/"):
        key = " ".join(part.strip().casefold().split())
        word = _STYLE_RU.get(key, key)
        if word and word not in parts:
            parts.append(word)
    if not parts:
        return ""
    text = " · ".join(parts)
    return f"{text} стиль" if parts[-1].endswith(("ый", "ий", "ой")) else text


def item_card(item, weather="", shown=None, last_days=None, temperature="", worn=None, hint=""):
    """Карточка вещи компактно: «**Категория:** куртки и ветровки», «**Описание:**» — свойства пунктами («• чёрный
    цвет», «• casual», «• подходит для дождя»), внизу курсивом сколько носил: «Носил 80 раз · 5 за месяц · последний —
    сегодня» (без счётчика носки — «В образах …»)."""
    item = item or {}
    b = MessageBuilder()
    b.section(_clean_text(item.get("name")) or "Вещь")
    b.spacer()
    b.labeled_line("Категория", public_zone_name(item.get("zone")))
    color = str(item.get("color") or "").strip()
    if color and color.casefold().endswith(("ый", "ий", "ой")):  # «чёрный» → «чёрный цвет»
        color = f"{color} цвет"
    about = [color, item.get("material"), item.get("length"), item.get("fit"),
             _style_text(item.get("style")),
             f"температура — {temperature}" if temperature else "", weather]
    b.labeled_list("Описание", [str(value).strip() for value in about if str(value or "").strip()])
    line = hint  # «Изменить»: подсказка вместо счётчика носки
    if not hint and worn is not None:  # счётчик носки: сколько раз вещь была в образе дня всего, за месяц и когда последний раз
        times = f"{worn} {ru_plural(worn, 'раз', 'раза', 'раз')}" if worn else "ещё ни разу"
        month = f" · {shown} за месяц" if worn and shown is not None else ""
        when = ("" if last_days is None else " · последний — сегодня" if last_days == 0
                else f" · последний — {last_days} {ru_plural(last_days, 'день', 'дня', 'дней')} назад")
        line = f"Носил {times}{month}{when}"
    elif not hint and shown is not None:
        times = f"{shown} {ru_plural(shown, 'раз', 'раза', 'раз')} за месяц" if shown else "ни разу за месяц"
        when = ("" if last_days is None else " · последний — сегодня" if last_days == 0
                else f" · последний — {last_days} {ru_plural(last_days, 'день', 'дня', 'дней')} назад")
        line = f"В образах {times}{when}"
    if line:  # финальная строка экрана — курсивом, без подписи
        b.spacer()
        b.italic(line)
        b.newline()
    return b.build_stripped()


def _success_item_title(item):
    name = _upper_first(_clean_text((item or {}).get("name")) or "Вещь")
    brand = _clean_text((item or {}).get("brand"))
    if brand and brand.casefold() not in name.casefold():
        return f"{name} {brand}"
    return name


def _success_item_details(item):
    """Короткие свойства для подтверждения сохранения, без словарных полей."""
    item = item or {}
    title = _success_item_title(item).casefold()
    details = []

    def add(value, *, is_color=False):
        value = _clean_text(value)
        color_stem = value.casefold()
        if is_color:
            for ending in ("ыми", "ими", "ого", "ему", "ому", "ые", "ие", "ый", "ий", "ая", "яя", "ое", "ее"):
                if color_stem.endswith(ending):
                    color_stem = color_stem[:-len(ending)]
                    break
        already_in_title = value.casefold() in title or (is_color and len(color_stem) >= 3 and color_stem in title)
        if value and not already_in_title and value.casefold() not in {
            detail.casefold() for detail in details
        }:
            details.append(value)

    # Цвет обычно уже часть естественного названия. Если нет — он остаётся полезной
    # характеристикой, но не повторяется.
    add(item.get("color"), is_color=True)
    add(item.get("length"))
    add(item.get("material"))
    fit = _clean_text(item.get("fit"))
    add({
        "свободная": "свободный крой",
        "прямая": "прямой крой",
        "приталенная": "приталенный крой",
    }.get(fit.casefold(), fit))

    warmth = _clean_text(item.get("warmth"))
    if warmth and warmth != "обычные":
        add("лёгкая ткань" if warmth == "лёгкие" and item.get("zone") == "Верх" else warmth)
    if item.get("rain_ok"):
        add("защита от дождя")
    if item.get("wind_ok"):
        add("защита от ветра")
    return details[:3]


def _success_item_category(item):
    item = item or {}
    return _clean_text(public_zone_name(item.get("zone"))) if item.get("zone") else ""


def _success_item_style(item):
    style = (item or {}).get("style")
    if isinstance(style, (list, tuple)):
        style = " · ".join(_clean_text(value) for value in style if _clean_text(value))
    return _upper_first(_clean_text(style))


def _success_item_metadata(builder, item):
    category = _success_item_category(item)
    if category:
        builder.newline()
        builder.text_line(f"Категория: {category}")
    style = _success_item_style(item)
    if style:
        builder.newline()
        builder.text_line(f"Стиль: {style}")


def add_batch_success(items):
    b = MessageBuilder()
    b.line("✅ Вещи добавлены в «Мой шкаф»")
    for item in items or []:
        b.spacer()
        b.bold(_success_item_title(item))
        details = _success_item_details(item)
        if details:
            b.text_line(" · " + " · ".join(details))
        _success_item_metadata(b, item)
    return b.build_stripped()


def search_results(query, items):
    b = MessageBuilder()
    b.section("🔍 Найдено")
    b.line(f"По запросу «{_clean_text(query)}»: {len(items)}.")
    if items:
        b.spacer()
        for index, item in enumerate(items, 1):
            b.line(f"{index}. {_clean_text(_item_display(item))}")
    return b.build_stripped()




def _trip_dates(start, end) -> str:
    """«20–27 октября», «30 октября – 3 ноября»."""
    from datetime import date
    from util import _MONTHS
    try:
        first, last = date.fromisoformat(str(start)), date.fromisoformat(str(end))
    except ValueError:
        return ""
    if first == last:
        return f"{first.day} {_MONTHS[first.month - 1]}"
    if first.month == last.month:
        return f"{first.day}–{last.day} {_MONTHS[last.month - 1]}"
    return f"{first.day} {_MONTHS[first.month - 1]} – {last.day} {_MONTHS[last.month - 1]}"


def _suitcase_count(zone, names) -> str:
    count = len(names)
    return (f"{count} {ru_plural(count, 'пара', 'пары', 'пар')}" if zone == "Обувь"
            else f"{count} {_pluralize_items(count)}")


def _weather_block(b: MessageBuilder, data) -> None:
    """Погода поездки и совет. Один город — одной строкой: «Днём от +16° до +34°, 3 дождливых дня, ветер до 8 м/с.
    Днём до +34° — …»; маршрут — абзац на город («**Кейптаун**, 19–26 октября: днём от …»), совет — своим абзацем."""
    from .vacation import weather_line
    tip = _finish_dot(_upper_first(_clean_text(data.get("tip")))) if _clean_text(data.get("tip")) else ""
    legs = [leg for leg in data.get("legs_wx") or [] if "tmax" in leg]
    if len(legs) > 1:
        for leg in legs:
            b.spacer()
            b.bold(_clean_text(leg.get("city")))
            b.text_line(f", {_trip_dates(leg.get('start'), leg.get('end'))}: "
                        f"{'обычно ' if leg.get('typical') else ''}{weather_line(leg)}.")
            b.newline()
        if tip:
            b.spacer()
            b.line(tip)
        return
    weather = weather_line(data.get("wx") or {}) or _clean_text(data.get("weather"))
    if weather:
        weather = f"Обычно в эти дни: {_finish_dot(weather)}" if data.get("typical") else _finish_dot(
            _upper_first(weather))
    line = " ".join(part for part in (weather, tip) if part)
    if line:
        b.line(line)


def suitcase_screen(data, saved=False, trip=False, offer=""):
    """Чек-лист чемодана: «🧳 Чемодан · ЮАР · 19 октября – 4 ноября · 17 дней» (страна поездки, а не город),
    погода поездки и конкретный совет одной строкой (маршрут — абзац на город, город жирным), категории — «Обувь
    (2 пары): белые кеды, …» абзацем на категорию; «Не хватает: …» — чего под погоду нет в шкафу; курсивом итог. Пустой шкаф —
    базовый набор с пометкой. Строки «сохранён» нет: что чемодан сохранён, видно по его кнопкам."""
    data = data or {}
    b = MessageBuilder()
    days = int(data.get("days") or 0)
    head = " · ".join(part for part in ("🧳 Чемодан в отпуске" if trip else "🧳 Чемодан", data.get("place"), _trip_dates(data.get("start"), data.get("end")),
                                       f"{days} {ru_plural(days, 'день', 'дня', 'дней')}" if days else "") if part)
    b.title(head)
    _weather_block(b, data)
    groups = data.get("groups") or []
    basic = bool(data.get("basic"))
    if basic and groups:
        b.spacer()
        b.line("В шкафу пока нет вещей — вот базовый набор под эту погоду:")
    for zone, names in groups:  # категория — подписью, вещи — пунктами: «Обувь (2 пары):», ниже «• белые кеды»
        label = public_zone_name(zone) if basic else f"{public_zone_name(zone)} ({_suitcase_count(zone, names)})"
        b.spacer()
        b.labeled_list(label, [_lower_first(_clean_text(name)) for name in names])
    if not groups:
        b.spacer()
        b.line("Под эту поездку из шкафа ничего не подошло — добавь вещи в «Настроить шкаф».")
    gaps = [_clean_text(gap) for gap in data.get("gaps") or [] if _clean_text(gap)]
    if gaps and not basic:
        b.spacer()
        b.line(f"Не хватает: {', '.join(gaps)} — в шкафу таких нет.")
    if groups and not basic:
        shoes = sum(len(names) for zone, names in groups if zone == "Обувь")
        things = sum(len(names) for zone, names in groups if zone != "Обувь")
        total = " и ".join(part for part in (
            f"{things} {_pluralize_items(things)}" if things else "",
            f"{shoes} {ru_plural(shoes, 'пара', 'пары', 'пар')} обуви" if shoes else "") if part)
        b.spacer()
        b.italic(f"Всего в списке: {total}")
        b.newline()
    if offer:  # сохранённый чемодан дома: что будет дальше
        b.spacer()
        b.italic(f"{offer} утром спрошу, включить ли режим отпуска.")
        b.newline()
    return b.build_stripped()


def _suitcase_head(title, data):
    days = int((data or {}).get("days") or 0)
    return " · ".join(part for part in (title, (data or {}).get("place"),
                                       f"{days} {ru_plural(days, 'день', 'дня', 'дней')}" if days else "") if part)


def suitcase_edit_screen(data):
    """«Что не берёшь?» (старая кнопка «Пересобрать» из истории чата): вещи чемодана кнопками — нажал, и вещь уходит
    сразу; «Добавить вещь» — из шкафа."""
    b = MessageBuilder()
    b.title(_suitcase_head("🧳 Что не берёшь?", data))
    b.line("Нажми на вещь, которую не берёшь, — уберу её сразу. Чтобы взять другую, нажми «Добавить вещь».")
    return b.build_stripped()


def suitcase_add_screen(data):
    """Категории шкафа для «Добавить вещь»."""
    b = MessageBuilder()
    b.title(_suitcase_head("🧳 Добавить в чемодан", data))
    b.line("Выбери категорию — покажу вещи из шкафа.")
    return b.build_stripped()


def suitcase_replace_screen(data):
    """«Заменить вещь»: вещи чемодана кнопками."""
    b = MessageBuilder()
    b.title(_suitcase_head("🧳 Заменить вещь", data))
    b.line("Нажми на вещь, которую хочешь заменить.")
    return b.build_stripped()


def suitcase_replace_item_screen(data, name, has_options=True):
    """Замена одной вещи: вещи шкафа той же категории, которых нет в чемодане."""
    b = MessageBuilder()
    b.title(_suitcase_head(f"🧳 Заменить — {name}", data))
    b.line("Выбери вещь из шкафа — она встанет на её место." if has_options
           else "В шкафу нет другой вещи этой категории.")
    return b.build_stripped()


def suitcase_add_zone_screen(data, zone):
    """Вещи одной категории: зелёные — уже в чемодане; нажми, чтобы положить или убрать."""
    b = MessageBuilder()
    b.title(_suitcase_head(f"🧳 {public_zone_name(zone)}", data))
    b.line("Зелёные — уже в чемодане. Нажми на вещь, чтобы положить её или убрать.")
    return b.build_stripped()


_HOT_LOOK, _COOL_LOOK, _WINDY_LOOK = 24, 17, 8  # как у подбора образа дня поездки (wardrobe_suitcase._day_context)


def suitcase_day_card(data, look, index, total, today=""):
    """Образ одного дня поездки: «🇿🇦 Образы в отпуске · ЮАР · 17 дней» (страна, не город); жирным день недели
    (поездка дольше недели — «· день N»; «· сегодня»; город этого дня), пометка об условиях, если она влияет на выбор,
    вещи списком «- …», как в «Гардероб» (носков нет — их выбирает пользователь); курсивом «Твой чемодан ·
    12 вещей · 17 образов».
    Дат и температуры нет. Листание — кнопками."""
    data, look = data or {}, look or {}
    days = int(data.get("days") or total or 0)
    b = MessageBuilder()
    b.title(" · ".join(part for part in (f"{data.get('flag') or '👕'} Образы в отпуске", data.get("place"),
                                         f"{days} {ru_plural(days, 'день', 'дня', 'дней')}" if days else "") if part))
    # Строк дня («Понедельник · день 8 · сегодня · Кейптаун») и погоды нет — сразу вещи; день — в «Моём дне».
    reason = _clean_text(look.get("reason")) if look.get("date") == today else ""
    if reason:  # почему такие вещи — обычным текстом, над списком (как у образа дня дома)
        b.line(reason)
        b.spacer()
    items = [_upper_first(_clean_text(name)) for name in look.get("items") or [] if _clean_text(name)]
    city = _clean_text(look.get("city") or data.get("city"))
    if items and city:  # как в погодном предупреждении: «Йоханнесбург:», ниже вещи с «•»
        b.bold(f"{city}:")
        b.newline()
    for item in items:
        b.line(f"• {item}")
    if not items:
        b.line("В шкафу нет вещей для образа.")

    packed = int(data.get("items") or 0)
    if packed:
        b.spacer()
        b.italic(f"Твой чемодан · {packed} {_pluralize_items(packed)} · {total} {_outfits_word(total)}")
        b.newline()
    return b.build_stripped()


def suitcase_ask(not_understood=False):
    """Вопрос перед сборкой чемодана дома: город и даты одной строкой."""
    b = MessageBuilder()
    b.title("🧳 Собрать чемодан")
    if not_understood:
        b.line("Не понял даты поездки.")
        b.spacer()
    b.line("Куда и когда едешь? Напиши город и даты — посмотрю погоду и соберу чемодан из твоего шкафа.")
    b.spacer()
    b.italic("Например: «Кейптаун, 20–27 октября», «Барселона на неделю с 5 ноября» или маршрутом — «Кейптаун "
             "19–27 октября, далее Йоханнесбург до 3 ноября».")
    b.newline()
    return b.build_stripped()


def suitcase_city_not_found(city):
    b = MessageBuilder()
    b.line(f"Не нашёл город «{_clean_text(city)}». Напиши его ещё раз вместе с датами.")
    return b.build_stripped()


def item_edit_screen(item, weather="", temperature="", **_rating):
    """«Изменить» кнопками: та же карточка вещи, внизу курсивом — как пользоваться переключателями."""
    return item_card(item, weather=weather, temperature=temperature,
                     hint="Нажми, чтобы включить или выключить, — сохраняется сразу.")


def edit_item_prompt(item):
    """«Изменить вещь»: что сейчас записано и как описать заново."""
    item = item or {}
    b = MessageBuilder()
    b.section("✏️ Изменить вещь")
    b.spacer()
    b.labeled_line("Сейчас", _upper_first(_clean_text(item.get("name")) or "вещь"), lowercase=False)
    if item.get("color"):
        b.labeled_line("Цвет", item["color"], lowercase=False)
    b.spacer()
    b.line("Опиши вещь заново одним сообщением — она заменит прежнюю.")
    b.italic("Например: голубая хлопковая футболка.")
    return b.build_stripped()
