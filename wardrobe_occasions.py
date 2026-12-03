"""«Создать образ»: поводы, подбор вещей под повод и подписи «Аксессуары / Докупить» без AI.

Повод меняет сам подбор: вещи, неуместные для повода, убираются из зоны (если есть замена), подходящие
поднимаются выше до перебора комбинаций. Текст правил — запасной: AI-стилист (wardrobe_stylist.choose)
пишет его под конкретный комплект, а здесь — проверка его ответа.
"""
import re

import wardrobe_rules as rules

# ключ → подпись, эмодзи заголовка, стили (None — из предпочтений), неуместное (убирается из зоны, если есть
# замена), уместное (выше в зоне и в оценке), мягко неуместное (ниже в оценке), маркеры поля occasions вещи.
PROFILES = {
    "daily": {"accessories_hint": "часы, рюкзак или сумка", "label": "Каждый день", "emoji": "🧢", "styles": None, "avoid": (), "prefer": (), "soft": (),
              "occasions": ("повседнев", "каждый день", "город")},
    "work": {"accessories_hint": "ремень, часы, сумка", "label": "Работа", "emoji": "💼", "styles": ("Классический", "Минимализм"),
             "avoid": ("худи", "толстовк", "спортив", "шорт", "джоггер", "майк", "тапоч", "сандал", "шлёпан"),
             "prefer": ("рубаш", "поло", "брюк", "чинос", "лофер", "ботин", "пиджак", "блейзер", "кардиган",
                        "свитер", "джемпер", "водолаз", "пальто", "formal", "smart"),
             "soft": ("кроссов", "карго", "оверсайз", "принт", "логотип"),
             "occasions": ("работ", "офис", "делов")},
    "walk": {"accessories_hint": "рюкзак, кепка или шапка по погоде", "label": "Прогулка", "emoji": "🌳", "styles": ("Повседневный", "Скандинавский"),
             "avoid": ("лофер", "туфл", "пиджак", "блейзер"),
             "prefer": ("кроссов", "кед", "ботин", "джинс", "чинос", "худи", "свитш", "ветровк", "куртк", "парк"),
             "soft": ("рубаш", "formal"),
             "occasions": ("прогул", "путешеств", "город")},
    "meet": {"accessories_hint": "часы, ремень", "label": "Встреча", "emoji": "☕", "styles": ("Минимализм", "Повседневный"),
             "avoid": ("спортив", "шорт", "джоггер", "тапоч", "шлёпан"),
             "prefer": ("рубаш", "поло", "лонгслив", "свитер", "джемпер", "кардиган", "водолаз", "джинс", "чинос",
                        "лофер", "кед", "ботин", "пальто"),
             "soft": ("худи", "кроссов", "карго"),
             "occasions": ("встреч", "свидан", "вечер")},
    "special": {"accessories_hint": "ремень, часы", "label": "Особый случай", "emoji": "✨", "styles": ("Классический",),
                "avoid": ("худи", "толстовк", "спортив", "шорт", "джоггер", "футболк", "майк", "карго", "кроссов",
                          "тапоч", "сандал", "ветровк"),
                "prefer": ("пиджак", "блейзер", "рубаш", "брюк", "лофер", "туфл", "ботин", "пальто", "водолаз",
                           "кардиган", "formal"),
                "soft": ("джинс", "кед"),
                "occasions": ("вечер", "праздн", "особ", "торжеств", "formal")},
}
ORDER = ("daily", "work", "walk", "meet", "special")
# Старые кнопки «Создать образ» из истории чата и повод, сохранённый в образе дня до смены списка.
ALIASES = {"shop": "daily", "guests": "meet", "date": "meet", "dinner": "special", "sport": "walk"}

# Аксессуары к поводу: (вид по подкатегории/названию, как назвать, если в шкафу его нет).
_ACCESSORIES = {
    "work": ((("ремен", "ремн"), "ремень"), (("час",), "часы")),
    "walk": ((("рюкзак",), "рюкзак"),),
    "meet": ((("час",), "часы"),),
    "special": ((("ремен", "ремн"), "ремень"), (("час",), "часы")),
}
# Основа повода по порядку: (маркеры вещи шкафа, что докупить). Первая, которой нет, — в «Докупить».
_ESSENTIALS = {
    "daily": ((("джинс",), "Прямые джинсы — база на каждый день"),
              (("кед",), "Белые кожаные кеды — к любому повседневному образу"),
              (("лонгслив", "свитш"), "Плотный лонгслив — слой на межсезонье"),
              (("овершот", "оверши", "ветровк"), "Лёгкий овершот — второй слой поверх футболки")),
    "work": ((("рубаш",), "Белая рубашка — база деловых образов"),
             (("брюк", "чинос"), "Тёмные брюки прямого кроя — к рубашке и свитеру"),
             (("лофер", "ботин", "туфл"), "Кожаные лоферы — завершат деловой образ"),
             (("пиджак", "блейзер"), "Тёмно-синий блейзер — соберёт рубашку и брюки в строгий образ")),
    "walk": ((("кроссов", "кед"), "Удобные кроссовки — на долгую прогулку"),
             (("ветровк", "куртк", "парк"), "Лёгкая ветровка — от ветра и мороси"),
             (("рюкзак",), "Небольшой рюкзак — руки свободны")),
    "meet": ((("рубаш", "поло"), "Оксфордская рубашка — аккуратно без строгости"),
             (("кед", "лофер"), "Белые кожаные кеды — к джинсам и рубашке"),
             (("свитер", "джемпер", "кардиган", "водолаз"), "Тонкий джемпер из мериноса — поверх рубашки"),
             (("пальто",), "Лаконичное пальто — на прохладный вечер")),
    "special": ((("пиджак", "блейзер"), "Тёмно-синий блейзер — основа нарядного образа"),
                (("рубаш",), "Белая рубашка — под пиджак"),
                (("брюк",), "Классические брюки — к пиджаку"),
                (("лофер", "туфл"), "Кожаные лоферы — завершат нарядный образ")),
}
_ACCESSORIES_MAX, _BUY_MAX = 80, 120


def key(value) -> str:
    """Ключ повода с учётом старых; неизвестный — ""."""
    value = ALIASES.get(str(value or ""), str(value or ""))
    return value if value in PROFILES else ""


def _facts(item) -> str:
    occasions = " ".join(str(value) for value in item.get("occasions") or [])
    return " ".join(str(item.get(name) or "") for name in ("name", "subcategory", "material", "formality")
                    ).casefold() + " " + occasions.casefold()


def _has(item, markers) -> bool:
    facts = _facts(item)
    return any(marker in facts for marker in markers)


def item_score(item, occasion) -> int:
    """Насколько вещь уместна для повода: +2 уместная, +2 повод в её occasions, −3 мягко неуместная."""
    profile = PROFILES.get(key(occasion))
    if not profile:
        return 0
    occasions = " ".join(str(value) for value in item.get("occasions") or []).casefold()
    return (2 * _has(item, profile["prefer"]) + 2 * any(marker in occasions for marker in profile["occasions"])
            - 3 * _has(item, profile["soft"]) - 6 * _has(item, profile["avoid"]))


def outfit_score(items, occasion) -> int:
    return sum(item_score(item, occasion) for item in items)


def filter_zone(items, occasion) -> list:
    """Вещи зоны под повод: без неуместных (если есть замена), уместные — первыми (до обрезки зоны перед перебором)."""
    profile = PROFILES.get(key(occasion))
    if not profile:
        return items
    items = [item for item in items if not _has(item, profile["avoid"])] or items
    return sorted(items, key=lambda item: -item_score(item, occasion))


def styles(occasion):
    profile = PROFILES.get(key(occasion))
    return list(profile["styles"]) if profile and profile["styles"] else None


def title(occasion) -> dict:
    """{"occasion": «Работа», "occasion_emoji": «💼», "occasion_key": «work»}; неизвестный — {}."""
    occasion = key(occasion)
    if not occasion:
        return {}
    profile = PROFILES[occasion]
    return {"occasion": profile["label"], "occasion_emoji": profile["emoji"], "occasion_key": occasion}


def _closet(w) -> list:
    from wardrobe_model import flat_items
    return [{**item, "zone": zone} for zone, _sub, item in flat_items(w)]


def _lower(text) -> str:
    text = " ".join(str(text or "").split()).rstrip(".")
    return text[:1].lower() + text[1:] if text[1:2].islower() else text


def _join(values) -> str:
    values = [value for value in values if value]
    return " и ".join(values) if len(values) <= 2 else ", ".join(values[:-1]) + " и " + values[-1]


def rule_notes(w, occasion, ctx=None) -> dict:
    """«Аксессуары / Докупить» без AI: accessories — вещи шкафа по поводу (своим именем) или вид, buy — первая вещь
    основы повода, которой нет в шкафу; всё есть — ""."""
    occasion = key(occasion)
    if not occasion:
        return {}
    ctx = ctx or {}
    closet = _closet(w)
    accessories = []
    for markers, fallback in _ACCESSORIES.get(occasion, ()):
        owned = next((item for item in closet if item["zone"] == "Аксессуары" and _has(item, markers)), None)
        accessories.append(_lower(owned["name"]) if owned else fallback)
    if occasion == "walk":
        accessories.append("шапка" if rules.colder_than(ctx, rules.WARM_LAYER_FEELS_MAX)
                           else "кепка" if ctx.get("sunny") else "")
    buy = next((text for markers, text in _ESSENTIALS[occasion]
                if not any(_has(item, markers) for item in closet)), "")
    return {"accessories": _join(accessories) + "." if any(accessories) else "", "buy": buy + "." if buy else ""}


def _russian(text, limit) -> str:
    text = " ".join(str(text or "").split())
    if not text or len(text) > limit or not re.search(r"[а-яё]", text, re.I) or re.search(r"[<>{}]|http", text):
        return ""
    text = text[:1].upper() + text[1:]
    return text if text[-1:] in ".!?" else text + "."


def _owned(buy, closet) -> bool:
    """«Белая рубашка — …» уже в шкафу: все значимые слова вещи (по основам) есть в названии одной вещи."""
    head = re.split(r"\s+[—–-]\s+", buy, maxsplit=1)[0].casefold()
    stems = [word[:5] for word in re.findall(r"[а-яёa-z]+", head) if len(word) > 3]
    return bool(stems) and any(all(stem in str(item.get("name") or "").casefold() for stem in stems)
                               for item in closet)


# Вещи, которые «Докупить» может упомянуть в пояснении: только те, что есть в показанных вариантах.
_GARMENTS = ("рубаш", "брюк", "джинс", "чинос", "футболк", "худи", "свитер", "пиджак", "блейзер", "куртк", "ветровк",
             "кроссов", "ботин", "лофер", "кед", "шорт")
_FORMAL_WORDS = ("строг", "делов")


def _buy_fits(buy, occasion, shown_items) -> bool:
    """«Вещь — зачем» по делу: зачем упоминает только вещи показанных вариантов (shown_items; не переданы — не
    проверяем), «строгий / деловой» — только на Работе и в Особом случае, сама вещь — не из неуместных для повода."""
    head, *rest = re.split(r"\s+[—–-]\s+", buy.casefold(), maxsplit=1)
    if not rest:  # фраза без тире: «Небольшой рюкзак освободит руки…» — вещь в первых словах, дальше — зачем
        words = head.split()
        head, rest = " ".join(words[:3]), [" ".join(words[3:])]
    why = rest[0]
    if shown_items is not None:
        names = " ".join(str(item.get("name") or "") for item in shown_items).casefold()
        if any(stem in why and stem not in names for stem in _GARMENTS):
            return False
    if occasion not in ("work", "special") and any(word in buy.casefold() for word in _FORMAL_WORDS):
        return False
    return not any(marker in head for marker in PROFILES[occasion]["avoid"])


def checked_notes(ai_notes, w, occasion, ctx=None, shown_items=None) -> dict:
    """Ответ AI-стилиста → подписи: каждое поле по-русски и в пределах длины; buy — не то, что уже есть в шкафу, и
    по делу (_buy_fits). Не прошло — поле из правил."""
    rules_notes = rule_notes(w, occasion, ctx)
    if not rules_notes:
        return {}
    ai_notes = ai_notes if isinstance(ai_notes, dict) else {}
    accessories = _russian(ai_notes.get("accessories"), _ACCESSORIES_MAX)
    buy = _russian(ai_notes.get("buy"), _BUY_MAX)
    buy = buy if buy and not _owned(buy, _closet(w)) and _buy_fits(buy, key(occasion), shown_items) else ""
    return {"accessories": accessories or rules_notes["accessories"], "buy": buy or rules_notes["buy"]}


# ---------- «Другие образы»: настроение образа (Fresh casual, Urban casual, Minimal, Smart casual) ----------
_LIGHT_WORDS = ("бел", "беж", "молоч", "кремов", "светл", "мят", "голуб", "пастел", "песоч", "розов", "лаванд", "экрю")
_DARK_WORDS = ("чёрн", "черн", "тёмн", "темн", "графит", "антрацит", "бордов")
_NEUTRAL_WORDS = ("бел", "беж", "сер", "чёрн", "черн", "графит", "молоч", "кремов", "экрю", "антрацит", "тёмно-син",
                  "темно-син", "деним", "джинс")
_SMART_WORDS = ("рубаш", "поло", "чинос", "лофер", "пиджак", "блейзер", "водолаз", "кардиган")
_CASUAL_WORDS = ("худи", "толстовк", "спортив", "карго")
MOODS = ("Fresh casual", "Urban casual", "Minimal", "Smart casual")


def _colors(item) -> str:
    return " ".join([*(str(color) for color in item.get("colors") or ()), str(item.get("name") or "")]).casefold()


def tone(outfit) -> int:
    """Светлее (+) или темнее (−): светлых вещей минус тёмных."""
    return sum(any(word in _colors(item) for word in _LIGHT_WORDS)
               - any(word in _colors(item) for word in _DARK_WORDS) for item in outfit)


def _masculine(word) -> str:
    """«Мятная / оливковое / синие» → «мятный / оливковый / синий» — для «мятный акцент»."""
    word = word.casefold()
    for ending, replacement in (("ая", "ый"), ("ое", "ый"), ("ые", "ый"), ("яя", "ий"), ("ее", "ий"), ("ие", "ий")):
        if word.endswith(ending):
            stem = word[:-len(ending)]
            return stem + ("ий" if replacement == "ый" and stem[-1:] in "кгхжшчщ" else replacement)
    return word


def accent(outfit) -> str:
    """Цветной акцент образа — «мятный», «оливковый»; одни нейтральные цвета — ""."""
    for item in outfit:
        colors = [str(color) for color in item.get("colors") or () if str(color).strip()]
        word = colors[0] if colors else (re.findall(r"[а-яё-]+", str(item.get("name") or "").casefold()) or [""])[0]
        if word and not any(neutral in word.casefold() for neutral in _NEUTRAL_WORDS) and len(word) > 3:
            return _masculine(word)
    return ""


def mood(outfit) -> str:
    """Настроение образа: собранный (рубашка, чиносы, лоферы, без худи) — Smart casual; без цветного акцента и ровный
    по тону — Minimal; светлее или со светлым акцентом (мятный, голубой) — Fresh casual; иначе — Urban casual."""
    facts = " ".join(_facts(item) for item in outfit)
    if any(word in facts for word in _SMART_WORDS) and not any(word in facts for word in _CASUAL_WORDS):
        return "Smart casual"
    color = accent(outfit)
    if not color and abs(tone(outfit)) <= 1:
        return "Minimal"
    light_accent = any(word in color for word in _LIGHT_WORDS)
    return "Fresh casual" if tone(outfit) > 0 or light_accent else "Urban casual"


def studio_second(first, outfits):
    """Второй образ «Других образов»: другое настроение, чем у первого, и из таких — самый отличный по вещам; другого
    настроения нет — просто самый отличный. Других комплектов нет — None."""
    from wardrobe_outfit import most_different
    others = [outfit for outfit in outfits if mood(outfit) != mood(first)]
    return most_different(first, [first, *others]) if others else most_different(first, outfits)


# ---------- «Другие образы»: один образ на экран — подпись гаммы, описание стиля с идеей ----------
_MOOD_PHRASES = {
    "Fresh casual": "Светлая база и свежий акцент — легко и свежо",
    "Urban casual": "Тёмная база и один цветной акцент — спокойно и по-городскому",
    "Minimal": "Простые сочетания без лишних деталей — чисто и собранно",
    "Smart casual": "Собранный образ без строгости — аккуратно и уместно",
}
_STUDIO_MAX = 6  # образов в наборе на повод
_ABOUT_MAX = 200


def studio_sequence(first, outfits, limit=_STUDIO_MAX) -> list:
    """Набор «Других образов»: первый, затем каждый следующий — другого настроения, чем уже выбранные, и самый
    отличный по вещам от предыдущего (studio_second); до limit."""
    chosen, left = [first], [outfit for outfit in outfits if outfit is not first]
    while left and len(chosen) < limit:
        used = {mood(outfit) for outfit in chosen}
        fresh = [outfit for outfit in left if mood(outfit) not in used] or left
        nxt = studio_second(chosen[-1], [chosen[-1], *fresh]) or fresh[0]
        chosen.append(nxt)
        left = [outfit for outfit in left if outfit is not nxt]
    return chosen


def studio_names(looks) -> list[str]:
    """Названия образов набора: настроение (mood); уже было в наборе — по гамме: светлый «Fresh casual», тёмный
    «Urban casual», если такого ещё нет; иначе — как есть."""
    names = []
    for look in looks:
        name = mood(look)
        if name in names:
            by_tone = "Fresh casual" if tone(look) >= 0 else "Urban casual"
            other = "Urban casual" if by_tone == "Fresh casual" else "Fresh casual"
            name = next((option for option in (by_tone, other) if option not in names), name)
        names.append(name)
    return names


def gamut_notes(look) -> list[str]:
    """Подпись образа в скобках: «тёмная гамма · оливковый акцент» (без сравнения с другим образом)."""
    value = tone(look)
    parts = ["светлая гамма"] if value > 0 else ["тёмная гамма"] if value < 0 else []
    if accent(look):
        parts.append(f"{accent(look)} акцент")
    return parts


def rule_look_about(name, w, occasion) -> str:
    """Описание без AI: фраза настроения и идея из основы повода («к нему подойдут кожаные лоферы»)."""
    phrase = _MOOD_PHRASES.get(name, _MOOD_PHRASES["Minimal"])
    idea = (rule_notes(w, occasion) or {}).get("buy", "")
    item = re.split(r"\s+[—–-]\s+", idea, maxsplit=1)[0].rstrip(".").strip()
    return f"{phrase}; к нему подойдёт {item[:1].lower() + item[1:]}." if item else f"{phrase}."


def checked_look_about(about, name, w, occasion) -> str:
    """Описание образа от AI — по-русски, до _ABOUT_MAX, без штампов, «строгий / деловой» только на Работе и в Особом
    случае, предложенная вещь не из неуместных для повода и не уже в шкафу; иначе — правило (rule_look_about)."""
    text = _russian(about, _ABOUT_MAX)
    low = text.casefold()
    occasion = key(occasion) or "daily"
    cliches = ("атмосферн", "мечтательн", "драйв", "с душой", "в духе")
    if (not text or any(word in low for word in cliches)
            or (occasion not in ("work", "special") and any(word in low for word in _FORMAL_WORDS))
            or any(marker in low for marker in PROFILES[occasion]["avoid"])):
        return rule_look_about(name, w, occasion)
    return text
