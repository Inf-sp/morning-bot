"""Жёсткие правила погоды и сочетаемость цветов для подбора образа.

Правила погоды — фильтр, а не бонус: вещь, которая их не проходит, не попадёт в
образ ни при каком стиле, предпочтениях или ответе AI. Работают и со старым
``weather_ctx`` без почасовых полей (тогда опираются на tmax/tmin).
"""

import re

# ---------- погода ----------
_SHORTS = ("шорт", "shorts", "бермуд")
_OPEN_SHOES = ("сандал", "шлёп", "шлеп", "сланц", "вьетнамк", "эспадрил", "мюли", "slides")
_SLEEVELESS = ("майк", "борцовк", "tank")
_RAIN_BAD_SHOES = ("замш", "suede", "текстил", "канвас", "canvas", "сетк", "mesh", "нубук")
_LIGHT_BOTTOM = ("лён", "лен", "льнян", "linen")

SHORTS_FEELS_MIN = 20   # °C «ощущается» в самый холодный час окна
SWEATER_FEELS_MAX = 18  # °C: кофта поверх футболки — только если холоднее (или холодное утро)
SHORTS_GUST_MAX = 8     # м/с
WARM_LAYER_FEELS_MAX = 12  # °C «ощущается»: холоднее — кофта (свитер, худи) в образе обязательна, если есть в шкафу
WARM_OUTER_FEELS_MAX = 8   # °C: холоднее — не ветровка и не лёгкая куртка, если в шкафу есть теплее
HEAVY_OUTER_FEELS_MAX = 3  # °C: пуховик и парка — только холоднее; теплее хватает обычной куртки, если она есть
RAINCOAT_FEELS_MIN = 5     # °C: лёгкий дождевик поверх кофты — от +5; холоднее в дождь нужна куртка теплее
FROST_FEELS_MAX = 0        # °C: в минус — самая тёплая верхняя одежда шкафа
WARM_ITEMS_FEELS_MIN = 10  # °C: теплее — без утеплённых ботинок и шерстяного свитера, если есть вещи легче
_LIGHT_OUTER = ("ветровк", "дождевик", "windbreaker", "анорак", "overshirt", "оверши", "шакет", "shacket")


def _facts(item):
    return " ".join(str(item.get(key) or "") for key in (
        "name", "subcategory", "material", "style",
    )).casefold()


def _has(item, markers):
    facts = _facts(item)
    return any(marker in facts for marker in markers)


def feels_low(ctx):
    """«Ощущается» в самый холодный час; без почасовых данных — tmin, иначе tmax."""
    for key in ("feels_min", "tmin", "tmax"):
        if ctx.get(key) is not None:
            return float(ctx[key])
    return None


def feels_high(ctx):
    for key in ("feels_max", "tmax"):
        if ctx.get(key) is not None:
            return float(ctx[key])
    return None


def summer_weather(ctx):
    """Можно шорты, открытую обувь и майки: тепло весь день, сухо и без порывов."""
    low = feels_low(ctx)
    gust = ctx.get("gust_max", ctx.get("wind_ms"))
    warm_enough = low is not None and low >= SHORTS_FEELS_MIN
    if ctx.get("feels_min") is None and ctx.get("tmin") is None:
        # Старый контекст без минимума: только явная жара.
        warm_enough = bool(ctx.get("hot"))
    return bool(
        warm_enough and not ctx.get("has_rain") and not ctx.get("strong_wind")
        and (gust is None or float(gust) <= SHORTS_GUST_MAX)
    )


def allowed(item, ctx):
    """Проходит ли вещь жёсткие правила погоды (одна вещь, без учёта комплекта)."""
    zone = item.get("zone")
    summer_only = (
        (zone == "Низ" and _has(item, _SHORTS))
        or (zone == "Обувь" and _has(item, _OPEN_SHOES))
        or (zone == "Верх" and _has(item, _SLEEVELESS))
    )
    if summer_only and not summer_weather(ctx):
        return False
    low, high = feels_low(ctx), feels_high(ctx)
    warmth = item.get("warmth")
    if zone == "Кофты" and low is not None and low >= SWEATER_FEELS_MAX and not ctx.get("layering"):
        return False  # в тепло кофта не нужна
    if zone in ("Верх", "Кофты", "Низ", "Обувь", "Верхняя одежда"):
        if warmth == "тёплые" and (ctx.get("hot") or (high is not None and high >= 22)):
            return False
        if warmth == "лёгкие" and zone in ("Низ", "Обувь") and low is not None and low < 12:
            return False
    if zone == "Низ" and ctx.get("has_rain") and _has(item, _LIGHT_BOTTOM) and low is not None and low < 18:
        return False
    if zone == "Обувь" and not rain_shoe_ok(item) and low is not None and low < WET_COLD_FEELS:
        return False  # кеды и замша в холод — снег, слякоть, гололёд: не советуем, даже если другой обуви нет
    return True


_LIGHT_COLORS = ("бел", "молоч", "кремов", "экрю", "айвори", "светл", "беж", "песоч")


def is_light(item):
    """Светлая вещь: в дождь её лучше не выбирать для низа."""
    return any(marker in main_color(item).casefold() for marker in _LIGHT_COLORS)


_CANVAS_SHOES = ("vans", "converse", "кед", "слипон", "slip-on")  # обычно тканевые — промокают
_WATERPROOF = ("кож", "leather", "gore", "мембран", "непромок", "waterproof", "резин")
WET_COLD_FEELS = 3  # °C «ощущается»: холоднее — снег, слякоть и гололёд возможны; тканевую обувь не советуем вовсе


def rain_shoe_ok(item):
    """Обувь для дождя и слякоти: не замша, не текстиль и не сетка; кеды, Vans, Converse — только кожаные или
    непромокаемые."""
    if _has(item, _RAIN_BAD_SHOES):
        return False
    return not (_has(item, _CANVAS_SHOES) and not _has(item, _WATERPROOF))


def temperature_mode(item) -> str:
    """Температурный режим вещи: «холод», «прохладно», «тепло» или несколько через « · » — по диапазону temp_range
    (ниже +5 — холод, +5…+15 — прохладно, от +15 — тепло), без него — по теплу вещи."""
    span = item.get("temp_range")
    if isinstance(span, (list, tuple)) and len(span) == 2 and all(isinstance(v, (int, float)) for v in span):
        low, high = span
        modes = [label for label, ok in (("холод", low < 5), ("прохладно", low < 15 and high >= 5),
                                         ("тепло", high >= 15)) if ok]
        if modes:
            return " · ".join(modes)
    return {"тёплые": "холод", "лёгкие": "тепло"}.get(item.get("warmth"), "прохладно")


def weather_status(item) -> str:
    """Для какой погоды вещь — по правилам подбора, для нидерландского климата (дождь, ветер, мягкая зима): «круглый
    год», «не для дождя и снега», «только летом», «для холода»… Показывается в карточке вещи."""
    zone = item.get("zone")
    if (zone == "Обувь" and _has(item, _OPEN_SHOES)) or (zone == "Низ" and _has(item, _SHORTS)) or (
            zone == "Верх" and _has(item, _SLEEVELESS)):
        return "только летом"
    if zone == "Обувь" and not rain_shoe_ok(item):
        return "не для дождя и снега"
    if zone == "Верхняя одежда":
        if item.get("rain_ok"):
            return "подходит для дождя"
        if light_outerwear(item):
            return "не от дождя и холода"
    if item.get("warmth") == "тёплые":
        return "для холода"
    if item.get("warmth") == "лёгкие" and zone in ("Низ", "Обувь"):
        return "не в холод"
    return "круглый год"


def colder_than(ctx, limit) -> bool:
    low = feels_low(ctx)
    return low is not None and low < limit


def light_outerwear(item) -> bool:
    """Ветровка, дождевик, лёгкая куртка — не греют в холод."""
    return item.get("warmth") == "лёгкие" or _has(item, _LIGHT_OUTER)


def needs_outerwear(ctx):
    low = feels_low(ctx)
    return bool(ctx.get("has_rain") or ctx.get("strong_wind") or (low is not None and low < 16))


# ---------- цвет ----------
_FAMILIES = (
    ("navy", ("тёмно-син", "темно-син", "нави", "navy", "индиго", "деним", "джинс")),
    ("neutral", ("бел", "молоч", "кремов", "экрю", "айвори", "чёрн", "черн", "сер", "графит",
                 "антрацит", "беж", "песоч", "кэмел", "камел", "тауп", "слонов")),
    ("earth", ("корич", "шоколад", "коньяч", "табач", "хаки", "олив", "горчич", "терракот",
               "ржав", "кирпич", "охр", "мокко")),
    ("cool", ("голуб", "бирюз", "мят", "изумруд", "зелён", "зелен", "фиолет", "лаванд",
              "сирен", "син")),
    ("warm", ("бордов", "винн", "марсал", "красн", "оранж", "жёлт", "желт", "розов", "корал",
              "персик", "фукси", "малин")),
)
_BRIGHT = ("красн", "оранж", "жёлт", "желт", "фукси", "неон", "ярко", "салат", "малин", "лимон")
# Проверенные пары стилистов (семейство/оттенок + семейство/оттенок).
_GOOD_PAIRS = (
    ("navy", "earth"), ("navy", "neutral"), ("earth", "neutral"),
    ("olive", "beige"), ("grey", "burgundy"), ("navy", "camel"), ("olive", "navy"),
    ("brown", "cream"), ("burgundy", "navy"), ("green", "beige"),
)
_SHADE_MARKERS = {
    "olive": ("олив", "хаки"), "beige": ("беж", "песоч", "кремов", "экрю", "молоч"),
    "grey": ("сер", "графит"), "burgundy": ("бордов", "винн", "марсал"),
    "camel": ("кэмел", "камел", "коньяч"), "brown": ("корич", "шоколад", "мокко", "табач"),
    "cream": ("кремов", "молоч", "экрю", "айвори"), "green": ("зелён", "зелен", "изумруд"),
    "navy": ("тёмно-син", "темно-син", "нави", "navy", "индиго"),
}
_CLASH = (("красн", "розов"), ("оранж", "розов"), ("фиолет", "оранж"), ("красн", "оранж"),
          ("красн", "зелён"), ("красн", "зелен"))


def color_family(color):
    text = str(color or "").casefold()
    for family, markers in _FAMILIES:
        if any(marker in text for marker in markers):
            return family
    return "neutral" if not text else "other"


def main_color(item):
    colors = item.get("colors") or [item.get("color")]
    text = str(next((c for c in colors if c), "") or "")
    return text or str(item.get("name") or "")


def _shades(text):
    text = str(text or "").casefold()
    return {shade for shade, markers in _SHADE_MARKERS.items() if any(m in text for m in markers)}


def harmony_score(items):
    """Сочетаемость цветов комплекта: + за базу и проверенные пары, − за спорящие акценты."""
    colors = [main_color(item) for item in items if item.get("zone") != "Аксессуары"]
    if not colors:
        return 0.0
    families = [color_family(color) for color in colors]
    accents = [color for color, family in zip(colors, families) if family in ("cool", "warm", "other")]
    brights = [color for color in colors if any(marker in color.casefold() for marker in _BRIGHT)]
    score = 0.0
    if len(set(families)) == 1:
        score += 2  # тон в тон
    if not accents:
        score += 2  # спокойная нейтральная база
    elif len(accents) == 1:
        score += 3  # база плюс один акцент
    else:
        score -= 3 * (len(accents) - 1)
    if len(brights) >= 2:
        score -= 6
    texts = [color.casefold() for color in colors]
    for first, second in _CLASH:
        if any(first in a for a in texts) and any(second in b for b in texts):
            score -= 5
    family_set, shade_set = set(families), set().union(*(_shades(c) for c in colors))
    for first, second in _GOOD_PAIRS:
        pool = family_set | shade_set
        if first in pool and second in pool and first != second:
            score += 1.5
    score -= _MUDDY_PENALTY * _earth_neighbours(items)
    score -= _WARM_WITH_COLD_PENALTY * _warm_base_with_cold_accent(items)
    return score


_MUDDY_PENALTY = 5  # сильнее бонусов «база» и «проверенная пара»: такой комплект проигрывает контрастному
# Соседние слои: верх и низ, верх и кофта, кофта и куртка (без кофты — верх и куртка).
_NEIGHBOUR_ZONES = (("Верх", "Низ"), ("Верх", "Кофты"), ("Кофты", "Верхняя одежда"))


def _earth_neighbours(items) -> int:
    """Сколько пар соседних слоёв обе землистых тонов (коричневая рубашка + оливковые брюки, коричневое худи +
    оливковый флис): тёплые приглушённые цвета рядом сливаются. Землистый хорош с нейтральным или тёмно-синим."""
    earth = {}
    for item in items:
        earth[item.get("zone")] = earth.get(item.get("zone")) or color_family(main_color(item)) == "earth"
    pairs = [*_NEIGHBOUR_ZONES, *([("Верх", "Верхняя одежда")] if "Кофты" not in earth else [])]
    return sum(1 for first, second in pairs if earth.get(first) and earth.get(second))


# Холодные цветные акценты, к которым нужна холодная база (серый, чёрный, белый, тёмно-синий, деним). Синий,
# голубой и зелёный с бежевым — классика, они не в счёт.
_COLD_ACCENTS = ("фиолет", "сирен", "лаванд", "мят", "бирюз")
_WARM_BASE = ("беж", "кремов", "молоч", "экрю", "айвори", "песоч", "кэмел", "камел", "слонов")
_WARM_WITH_COLD_PENALTY = 4  # бежевая футболка под фиолетовый флис проигрывает серой и чёрной


def _warm_base_with_cold_accent(items) -> int:
    """Сколько вещей тёплой базы (бежевый, кремовый, землистые) рядом с холодным акцентом (фиолетовый, мятный…)."""
    colors = [main_color(item).casefold() for item in items if item.get("zone") != "Аксессуары"]
    if not any(marker in color for color in colors for marker in _COLD_ACCENTS):
        return 0
    return sum(1 for color in colors if not any(marker in color for marker in _COLD_ACCENTS)
               and (color_family(color) == "earth" or any(marker in color for marker in _WARM_BASE)))


_PATTERNS = ("рисун", "принт", "надпис", "логотип", "клет", "полос", "камуфл", "цветоч", "горош", "орнамент",
             "узор", "леопард", "графич")


def _accent(item) -> str:
    """Цветной акцент вещи — корень цвета («фиолет», «бордов»), чтобы тон в тон считался одним; база — ""."""
    color = main_color(item).casefold()
    family = color_family(color)
    if family not in ("cool", "warm"):
        return ""
    return next((marker for marker in dict(_FAMILIES)[family] if marker in color), family)


def statement_count(items) -> int:
    """Заметные элементы комплекта: каждая вещь с рисунком или узором и каждый разный цветной акцент (тон в тон —
    один). Больше одного — образ перегружен: бежевая футболка с рисунком под фиолетовым флисом."""
    clothes = [item for item in items if item.get("zone") != "Аксессуары"]
    patterned = [item for item in clothes if _has(item, _PATTERNS)]
    accents = {_accent(item) for item in clothes if not any(item is other for other in patterned)} - {""}
    return len(patterned) + len(accents)


# ---------- строка-причина ----------
FROST_FEELS = 0    # °C «ощущается»: шапка и перчатки
COLD_FEELS = 6     # °C: шарф
WINDY_COLD_FEELS = 12


# Аксессуар по погоде (винительный падеж) → как его узнать в шкафу.
_ACCESSORY_KINDS = (
    ("шапку", ("шапк", "бини", "beanie")),
    ("перчатки", ("перчат", "варежк")),
    ("шарф", ("шарф", "снуд")),
    ("солнечные очки", ("солнцезащит", "солнечн", "очки от солнца", "sunglasses")),
)


def _accessory_kind(item):
    if item.get("zone") != "Аксессуары":
        return ""
    name = str(item.get("name") or "").casefold()
    return next((kind for kind, markers in _ACCESSORY_KINDS if any(marker in name for marker in markers)), "")


def accessory_advice(ctx, items=()):
    """Аксессуары по погоде (винительный падеж): шапка и перчатки, шарф, очки. Что уже есть в образе (items), —
    не советуем: оно в списке вещей."""
    low, high = feels_low(ctx), feels_high(ctx)
    advice = []
    if low is not None and low <= FROST_FEELS:
        advice += ["шапку", "перчатки"]
    elif low is not None and (low <= COLD_FEELS or (ctx.get("strong_wind") and low < WINDY_COLD_FEELS)):
        advice.append("шарф")
    if not ctx.get("has_rain") and (ctx.get("sunny") or (summer_weather(ctx) and high is not None and high >= 24)):
        advice.append("солнечные очки")
    worn = {_accessory_kind(item) for item in items}
    return [kind for kind in advice if kind not in worn]


# «rain» — словом: «trainingsbroek», «training pants» — это не брюки от дождя.
_RAIN_PANTS_RE = re.compile(r"от дождя|дождев|непромокаем|\brain\b|regenbroek|\bregen|over-?trouser")


def is_rain_pants(item) -> bool:
    """Брюки от дождя — надеваются поверх обычных, сами по себе не носятся: в подбор низа не идут, только поверх в
    сильный дождь (weather_rain_pants)."""
    facts = f"{item.get('name', '')} {item.get('subcategory', '')}".casefold()
    return bool(_RAIN_PANTS_RE.search(facts))


def weather_rain_pants(ctx, bottoms) -> list:
    """Сильный дождь — брюки от дождя из шкафа поверх обычных (одни); иначе []."""
    if not ctx.get("heavy_rain"):
        return []
    return next(([{**item, "zone": "Низ", "over": True}] for item in bottoms if is_rain_pants(item)), [])


def weather_accessories(ctx, accessories):
    """Аксессуары из шкафа под погоду — в список образа: в мороз шапка и перчатки, в холод шарф, в солнце очки;
    по одному каждого вида. Чего в шкафу нет — остаётся советом в строке о погоде."""
    wanted = accessory_advice(ctx)
    picked = {}
    for item in accessories:
        kind = _accessory_kind(item)
        if kind in wanted and kind not in picked:
            picked[kind] = item
    return [picked[kind] for kind, _markers in _ACCESSORY_KINDS if kind in picked]


def _and_list(values):
    """«a», «a и b», «a, b и c»; после придаточного — запятая: «слой, который можно снять, и шарф»."""
    values = list(dict.fromkeys(values))
    if len(values) == 1:
        return values[0]
    head = ", ".join(values[:-1])
    return f"{head}, и {values[-1]}" if len(values) == 2 and "," in values[0] else f"{head} и {values[-1]}"


def feel_line(ctx) -> str:
    """«🥶 На улице холодно из-за ветра» — как в «Полном прогнозе», по «ощущается» на часы носки; данных нет — ""."""
    if ctx.get("feels_min") is None or ctx.get("feels_max") is None:
        return ""
    import weather
    return weather.feels_phrase(ctx["feels_min"], ctx["feels_max"], ctx.get("tmin"))


_COLD_WORDS = ("мороз", "холодно", "прохладно")


def rain_when(ctx) -> str:
    """Когда дождь в часы носки: «утром» (кончится до 12), «вечером» (с 17), «весь день» (с начала до конца окна),
    иначе «днём»; часа нет — ""."""
    start, end = ctx.get("rain_from"), ctx.get("rain_to")
    if not isinstance(start, int):
        return ""
    window = ctx.get("window") or ()
    if isinstance(end, int) and len(window) == 2 and start <= window[0] and end >= window[1] - 2:
        return "весь день"
    if isinstance(end, int) and end < 12:
        return "утром"
    return "вечером" if start >= 17 else "днём"


def day_opening(ctx) -> str:
    """Погода на весь день одной фразой, без цифр (цифры — в прогнозе) и без эмодзи (значок — только в «Полном
    прогнозе»): «На улице холодно, утром дождь», «На улице прохладно и ветрено, весь день дождь», «На улице
    комфортно, вечером дождь»; без «ощущается» — "". Дождь — отдельной частью, не причиной холода."""
    feel = feel_line(ctx)
    if not feel:
        return ""
    feel = feel[feel.index("На улице"):] if "На улице" in feel else feel
    cold = any(feel.endswith(word) or f" {word} " in feel for word in _COLD_WORDS)
    wind = ctx.get("strong_wind") and "из-за ветра" not in feel
    if wind and cold:
        feel += " и ветрено"
    if ctx.get("has_rain"):
        when = rain_when(ctx)
        feel += f", {when} дождь" if when else ", дождь"
    if wind and not cold:
        feel += ", сильный ветер"
    return feel


_SHORTER = (("непромокаемую верхнюю одежду", "непромокаемую куртку"), ("брюки от дождя поверх обычных", "дождевые брюки"))
SANDAL_FEELS = 15  # °C: теплее бывает открытая обувь — в дождь советуем закрытую; холоднее она и так закрытая


def with_day_opening(reason, ctx) -> str:
    """Образ, собранный раньше: погода — заново фразой дня (без цифр), совет «Надень …» — прежний, короче, без
    очевидного (закрытая обувь в холод)."""
    opening = day_opening(ctx)
    if not opening:
        return reason
    _weather, sep, advice = f" {reason or ''}".partition(" Надень ")
    for old, new in _SHORTER:
        advice = advice.replace(old, new)
    high = feels_high(ctx)
    if high is not None and high < SANDAL_FEELS:
        kept = [part for part in re.split(r",? и |, ", advice.strip().rstrip(".")) if part and part != "закрытую обувь"]
        advice = f"{_and_list(kept)}." if kept else ""
    return f"{opening}." + (f" Надень {advice.strip()}" if sep and advice.strip() else "")


def weather_reason(ctx, items, feel=False):
    """«Дождь и порывы ветра до 16 м/с. Надень непромокаемую куртку и закрытую обувь.»

    Погода, затем что надеть — отдельным предложением, без тире. В спокойную погоду — сводка «Сухо, до +14°,
    ветер до 5 м/с.»; без прогноза — "". Аксессуар, который уже в образе (items), не советуется.
    feel (образ дня) — вместо погоды с цифрами одна фраза на весь день: «На улице холодно, утром дождь. Надень …»
    (`day_opening`); без «ощущается» — как обычно.
    """
    opening = day_opening(ctx) if feel else ""
    weather, consequences = [], []
    if ctx.get("has_rain"):
        hour = ctx.get("rain_from")
        weather.append(f"дождь с {hour:02d}:00" if isinstance(hour, int) and hour > (ctx.get("window") or (0,))[0]
                       else "дождь")
        outer = next((item for item in items if item.get("zone") == "Верхняя одежда"), None)
        if outer and outer.get("rain_ok"):
            consequences.append("непромокаемую куртку")
        high = feels_high(ctx)
        if any(item.get("zone") == "Обувь" for item in items) and (high is None or high >= SANDAL_FEELS):
            consequences.append("закрытую обувь")  # в холод обувь и так закрытая — совет не повторяется каждый день
        if any(item.get("over") for item in items):
            consequences.append("дождевые брюки")
    gust = ctx.get("gust_max")
    if ctx.get("strong_wind"):
        weather.append(f"порывы ветра до {gust} м/с" if gust else "сильный ветер")
        if not ctx.get("has_rain") and any(item.get("zone") == "Верхняя одежда" for item in items):
            consequences.append("ветрозащитный слой")
    parts = [" и ".join(weather)] if weather else []
    if ctx.get("layering") and ctx.get("feels_min") is not None:
        parts.append(f"утром ощущается {ctx['feels_min']:+d}°, днём до {ctx['feels_max']:+d}°")
        consequences.append("слой, который можно снять")
    if not parts and summer_weather(ctx) and feels_high(ctx) is not None and feels_high(ctx) >= 24:
        parts.append(f"тепло до {round(feels_high(ctx)):+d}° и сухо")
        consequences.append("лёгкие вещи")
    low = feels_low(ctx)
    if not parts and low is not None and low <= COLD_FEELS:
        parts.append(f"холодно, ощущается {round(low):+d}°")
    consequences.extend(accessory_advice(ctx, items))
    if not parts and ctx.get("tmax") is not None:
        # Погода ни на что не повлияла — всё равно коротко говорим, какая она.
        parts.append(f"сухо, до {round(float(ctx['tmax'])):+d}°")
        if ctx.get("wind_ms"):
            parts.append(f"ветер до {round(float(ctx['wind_ms']))} м/с")
    advice = f" Надень {_and_list(consequences)}." if consequences else ""
    if opening:
        return f"{opening}.{advice}"
    if not parts:
        return ""
    text = ", ".join(parts)
    return text[:1].upper() + text[1:] + "." + advice
