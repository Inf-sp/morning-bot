"""«Создать образ»: подбор под повод и подписи «Почему / Аксессуары / Докупить»."""
import wardrobe
import wardrobe_occasions as occasions
import wardrobe_outfit

TEE = {"id": "t", "name": "Белая футболка", "subcategory": "Футболки", "warmth": "лёгкие", "temp_range": [5, 30]}
SHIRT = {"id": "s", "name": "Голубая рубашка", "subcategory": "Рубашки", "temp_range": [5, 30]}
HOODIE = {"id": "h", "name": "Серая худи с капюшоном", "subcategory": "Худи"}
SWEATER = {"id": "w", "name": "Серый свитер", "subcategory": "Свитеры"}
JEANS = {"id": "j", "name": "Синие джинсы", "subcategory": "Джинсы", "temp_range": [5, 30]}
TROUSERS = {"id": "p", "name": "Чёрные брюки", "subcategory": "Брюки", "temp_range": [5, 30]}
SNEAKERS = {"id": "k", "name": "Белые кроссовки", "subcategory": "Кроссовки", "temp_range": [5, 30]}
LOAFERS = {"id": "l", "name": "Коричневые лоферы", "subcategory": "Лоферы", "temp_range": [5, 30]}
BLAZER = {"id": "b", "name": "Тёмно-синий пиджак", "subcategory": "Пиджаки", "temp_range": [5, 30]}
JACKET = {"id": "c", "name": "Зелёная куртка", "subcategory": "Куртки", "rain_ok": True}
WATCH = {"id": "a", "name": "Серебряные часы", "subcategory": "Часы"}
MILD = {"tmax": 18, "tmin": 14, "feels_min": 14, "feels_max": 18}
ZONES = {"t": "Верх", "s": "Верх", "b": "Верх", "h": "Кофты", "w": "Кофты", "j": "Низ", "p": "Низ", "k": "Обувь",
         "l": "Обувь", "c": "Верхняя одежда", "a": "Аксессуары"}


def _closet(*items):
    zones = {}
    for item in items:
        zones.setdefault(ZONES[item["id"]], {}).setdefault(item["subcategory"], []).append(dict(item))
    return {"zones": zones}


def _look(w, occasion, **kwargs):
    outfits = wardrobe_outfit.top_outfits(w, MILD, [], "", selected_styles=occasions.styles(occasion) or [],
                                          occasion=occasion, **kwargs)
    return {item["id"] for item in outfits[0]} if outfits else set()


def test_work_look_has_no_hoodie_or_sneakers_when_there_is_a_choice():
    w = _closet(TEE, SHIRT, HOODIE, SWEATER, JEANS, TROUSERS, SNEAKERS, LOAFERS)
    look = _look(w, "work")
    assert {"s", "p", "l"} <= look and not {"h", "k"} & look


def test_special_takes_the_blazer_and_walk_takes_sneakers():
    w = _closet(TEE, SHIRT, BLAZER, JEANS, TROUSERS, SNEAKERS, LOAFERS)
    assert {"s", "p", "l"} <= _look(w, "special") and "k" not in _look(w, "special")
    assert "k" in _look(w, "walk") and "l" not in _look(w, "walk")


def test_only_unsuitable_item_in_zone_still_builds_a_look():
    w = _closet(TEE, JEANS, SNEAKERS)  # кроссовки — единственная обувь: «Особый случай» всё равно собирается
    assert _look(w, "special") == {"t", "j", "k"}


def test_daily_look_differs_from_the_day_look():
    w = _closet(TEE, SHIRT, JEANS, TROUSERS, SNEAKERS, LOAFERS)
    day = _look(w, "")
    assert _look(w, "daily", previous_item_ids=day) != day


def test_old_occasion_keys_map_to_new_ones():
    assert [occasions.key(old) for old in ("shop", "guests", "date", "dinner", "sport", "x")] == [
        "daily", "meet", "meet", "special", "walk", ""]
    assert [label for _key, label, _emoji, _styles in wardrobe.OCCASIONS] == [
        "Каждый день", "Работа", "Прогулка", "Встреча", "Особый случай"]


def test_rule_notes_suggest_missing_basics_and_name_owned_accessories():
    w = _closet(TEE, SHIRT, TROUSERS, LOAFERS, WATCH)
    notes = occasions.rule_notes([SHIRT, TROUSERS, LOAFERS], w, "work", MILD)
    assert notes["why"].endswith(".") and "работ" in notes["why"]
    assert notes["accessories"] == "ремень и серебряные часы."  # часы есть в шкафу — своим именем
    assert notes["buy"].startswith("Тёмно-синий блейзер")  # рубашка, брюки и лоферы уже есть
    full = _closet(SHIRT, TROUSERS, LOAFERS, BLAZER)
    assert occasions.rule_notes([SHIRT, TROUSERS, LOAFERS], full, "work")["buy"] == ""  # всё есть — строки нет


def test_ai_notes_are_checked_and_replaced_by_rules():
    w = _closet(SHIRT, TROUSERS, LOAFERS)
    items = [{**SHIRT, "zone": "Верх"}, {**TROUSERS, "zone": "Низ"}, {**LOAFERS, "zone": "Обувь"}]
    good = occasions.checked_notes({"why": "Рубашка и брюки держат деловой силуэт", "accessories": "кожаный ремень",
                                    "buy": "Тёмно-синий блейзер — соберёт рубашку и брюки в строгий образ"},
                                   items, w, "work")
    assert good == {"why": "Рубашка и брюки держат деловой силуэт.", "accessories": "Кожаный ремень.",
                    "buy": "Тёмно-синий блейзер — соберёт рубашку и брюки в строгий образ."}
    bad = occasions.checked_notes({"why": "Шёлковая рубашка " + "очень " * 40, "accessories": "watch",
                                   "buy": "Голубая рубашка — к брюкам"}, items, w, "work")
    rules = occasions.rule_notes(items, w, "work")
    assert bad == rules  # длинно, не по-русски, уже есть в шкафу — правила


def test_occasion_screen_shows_why_accessories_buy_without_stats():
    look = {"items": [{"name": "Голубая рубашка", "zone": "Верх"}], "city": "Alkmaar",
            "stats": {"total": 36}, **wardrobe.occasion_title("work"),
            "why": "Рубашка и брюки держат деловой силуэт.", "accessories": "Кожаный ремень и часы.",
            "buy": "Тёмно-синий блейзер — соберёт образ."}
    text = wardrobe._build_look_message(look)[0]
    assert text.startswith("💼 Гардероб · Работа")
    assert text.endswith("• Голубая рубашка\n\nПочему: рубашка и брюки держат деловой силуэт.\n\n"
                         "Аксессуары: кожаный ремень и часы.\n\nДокупить: тёмно-синий блейзер — соберёт образ.")
