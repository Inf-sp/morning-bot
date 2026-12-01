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
    why = rest[0] if rest else ""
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
