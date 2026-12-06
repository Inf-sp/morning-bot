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
    notes = occasions.rule_notes(w, "work", MILD)
    assert set(notes) == {"accessories", "buy"}  # «Почему» нет
    assert notes["accessories"] == "ремень и серебряные часы."  # часы есть в шкафу — своим именем
    assert notes["buy"].startswith("Тёмно-синий блейзер")  # рубашка, брюки и лоферы уже есть
    full = _closet(SHIRT, TROUSERS, LOAFERS, BLAZER)
    assert occasions.rule_notes(full, "work")["buy"] == ""  # всё есть — строки нет


def test_ai_notes_are_checked_and_replaced_by_rules():
    w = _closet(SHIRT, TROUSERS, LOAFERS)
    good = occasions.checked_notes({"accessories": "кожаный ремень"}, w, "work")
    assert good == {"accessories": "Кожаный ремень."}
    bad = occasions.checked_notes({"accessories": "watch " * 30}, w, "work")
    assert bad == {"accessories": occasions.rule_notes(w, "work")["accessories"]}  # не по-русски, длинно — правила


def test_outfit_studio_screen_is_one_look_with_style_and_idea():
    from ui import wardrobe as wardrobe_ui
    look = [{"name": "Серая рубашка в клетку", "zone": "Верх", "colors": ["серый"]},
            {"name": "Чёрные брюки от дождя", "zone": "Низ"}, {"name": "Чёрные Timberland кроссовки", "zone": "Обувь"},
            {"name": "Чёрная Uniqlo ветровка", "zone": "Верхняя одежда"}]
    assert occasions.gamut_notes(look) == ["тёмная гамма"]
    msg = wardrobe_ui.outfit_studio_screen(
        wardrobe.occasion_title("work"),
        {"name": "Urban casual", "notes": ["тёмная гамма", "оливковый акцент"], "items": look,
         "about": "тёмная база — собранно без строгости, а тёмно-синий блейзер сделает образ офисным."},
        "ремень, часы.")
    assert msg.text == (
        "💼 Гардероб · Работа\n\n"
        "Тёмная база — собранно без строгости, а тёмно-синий блейзер сделает образ офисным.\n\n"
        "Одежда:\n• Серая рубашка в клетку\n• Чёрные брюки от дождя\n\n"
        "Обувь и верхняя одежда:\n• Чёрные Timberland кроссовки\n• Чёрная Uniqlo ветровка\n\n"
        "Детали образа: ремень, часы.")
    assert "01" not in msg.text and "Идея для гардероба" not in msg.text and "Вариант" not in msg.text


def test_studio_sequence_changes_mood_and_about_falls_back_to_rules():
    light = [{**TEE, "zone": "Верх"}, {**JEANS, "zone": "Низ"}, {**SNEAKERS, "zone": "Обувь"}]
    smart = [{**SHIRT, "zone": "Верх"}, {**TROUSERS, "zone": "Низ"}, {**LOAFERS, "zone": "Обувь"}]
    same = [{**TEE, "zone": "Верх"}, {**TROUSERS, "zone": "Низ"}, {**SNEAKERS, "zone": "Обувь"}]
    assert occasions.mood(smart) == "Smart casual"
    assert occasions.studio_sequence(light, [light, same, smart])[:2] == [light, smart]  # другое настроение вторым
    assert occasions.studio_names([smart, smart, smart])[:2] == ["Smart casual", "Fresh casual"]  # имена не повторяются
    w = _closet(SHIRT, TROUSERS, LOAFERS)
    rule = occasions.rule_look_about("Smart casual", w, "work")
    assert rule.startswith("Собранный образ без строгости") and "блейзер" in rule  # идея из основы повода
    assert occasions.checked_look_about("Строгий деловой образ с пиджаком.", "Minimal", w, "walk") == \
        occasions.rule_look_about("Minimal", w, "walk")  # «строгий» и пиджак на прогулке — правило
    good = "Светлая база с мятным акцентом, а лёгкий овершот добавит слой в прохладу."
    assert occasions.checked_look_about(good, "Fresh casual", w, "walk") == good


VEST = {"id": "v", "name": "Чёрный жилет без рукавов", "subcategory": "Другое", "temp_range": [5, 30]}
WIND = {"id": "r", "name": "Чёрная ветровка", "subcategory": "Ветровки", "rain_ok": True}
BOOTS = {"id": "o", "name": "Коричневые ботинки", "subcategory": "Ботинки", "temp_range": [5, 30]}
ZONES.update({"v": "Верх", "r": "Верхняя одежда", "o": "Обувь"})


def test_hoodie_never_goes_over_a_shirt_even_without_other_tops():
    w = _closet(SHIRT, HOODIE, JEANS, SNEAKERS)
    cool = {"tmax": 9, "tmin": 6, "feels_min": 5, "feels_max": 9}
    for outfit in wardrobe_outfit.top_outfits(w, cool, [], "", selected_styles=[]):
        assert not {"s", "h"} <= {item["id"] for item in outfit}  # рубашка мнётся — худи поверх нельзя


def test_second_variant_changes_bottom_and_shoes_not_only_the_top():
    first = [{**TEE, "zone": "Верх"}, {**JEANS, "zone": "Низ"}, {**SNEAKERS, "zone": "Обувь"}]
    only_top = [{**SHIRT, "zone": "Верх"}, {**JEANS, "zone": "Низ"}, {**SNEAKERS, "zone": "Обувь"}]
    other = [{**TEE, "zone": "Верх"}, {**TROUSERS, "zone": "Низ"}, {**BOOTS, "zone": "Обувь"}]
    assert wardrobe_outfit.most_different(first, [first, only_top, other]) is other
    assert wardrobe_outfit.most_different(first, [first]) is None


def test_vest_and_hoodie_are_two_middle_layers():
    tee, vest, hoodie = {**TEE, "zone": "Верх"}, {**VEST, "zone": "Верх"}, {**HOODIE, "zone": "Кофты"}
    wind = {**WIND, "zone": "Верхняя одежда"}
    assert "два средних слоя" in wardrobe_outfit.outfit_conflicts([tee, vest, hoodie, wind])
    assert "два средних слоя" not in wardrobe_outfit.outfit_conflicts([tee, vest, wind])
    assert "два средних слоя" not in wardrobe_outfit.outfit_conflicts([tee, hoodie, wind])
    w = _closet(TEE, VEST, HOODIE, JEANS, SNEAKERS, WIND)
    cool = {"tmax": 9, "tmin": 6, "feels_min": 5, "feels_max": 9}
    for outfit in wardrobe_outfit.top_outfits(w, cool, [], "", selected_styles=[], occasion="walk"):
        assert not {"v", "h"} <= {item["id"] for item in outfit}


def test_wear_with_lists_matching_items_from_the_closet(monkeypatch):
    from ui import wardrobe as wardrobe_ui
    w = _closet(TEE, SHIRT, HOODIE, JEANS, TROUSERS, SNEAKERS, LOAFERS)
    matches = wardrobe.wear_with(w, "h", MILD)
    ids = [item["id"] for item in matches]
    assert "h" not in ids and "s" not in ids  # худи поверх рубашки — никогда
    assert {"t"} <= set(ids) and {"j", "p"} & set(ids) and {"k", "l"} & set(ids)  # верх, низ и обувь к худи
    msg = wardrobe_ui.wear_with_screen("Серая худи с капюшоном", [item["name"] for item in matches])
    assert msg.text.startswith("👕 Хочу надеть · Серая худи с капюшоном\n\nОтлично сочетается с:\n• Белая футболка")
    assert "нечего" in wardrobe_ui.wear_with_screen("Шарф", []).text


def test_item_card_has_want_to_wear_button(monkeypatch):
    import routing
    assert routing.resolve_callback_handler("w_wear_abc")["handled"]


def test_canvas_sneakers_are_not_for_dutch_rain_and_snow():
    import wardrobe_rules as rules
    vans = {"name": "Чёрные Vans Old Skool", "zone": "Обувь", "subcategory": "Кеды"}
    leather = {"name": "Белые кожаные кеды", "zone": "Обувь", "subcategory": "Кеды"}
    assert not rules.rain_shoe_ok(vans) and rules.rain_shoe_ok(leather)
    assert rules.weather_status(vans) == "не для дождя и снега"
    assert rules.weather_status({"name": "Зелёная куртка", "zone": "Верхняя одежда", "rain_ok": True}) == \
        "подходит для дождя"
    cold = {"tmax": 2, "tmin": -1, "feels_min": -1, "feels_max": 2}
    assert not rules.allowed(vans, cold) and rules.allowed(leather, cold)  # слякоть и гололёд — без кед


def test_often_recommended_item_yields_to_forgotten_one():
    from datetime import date, timedelta
    today = date.today()
    history = [{"date": (today - timedelta(days=day)).isoformat(), "item_ids": ["k"]} for day in range(4, 12)]
    assert wardrobe_outfit.recommendation_counts(history, (today - timedelta(days=30)).isoformat()) == {"k": 8}
    base = [{**TEE, "zone": "Верх"}, {**JEANS, "zone": "Низ"}]
    sneakers, loafers = {**SNEAKERS, "zone": "Обувь"}, {**LOAFERS, "zone": "Обувь"}
    worn = wardrobe_outfit.score_outfit([*base, sneakers], MILD, history, "")
    fresh = wardrobe_outfit.score_outfit([*base, loafers], MILD, history, "")
    assert fresh > worn  # кроссовки советовали 8 раз за месяц — лоферы, которых не было, выше


def test_item_card_shows_weather_status_and_how_often_recommended(monkeypatch):
    from datetime import date
    from ui import wardrobe as wardrobe_ui
    monkeypatch.setattr(wardrobe.store, "get_wardrobe_history", lambda _cid: [
        {"date": "2026-12-01", "item_ids": ["k"]}, {"date": "2026-11-20", "item_ids": ["k"]}])
    rating = wardrobe.item_rating("42", {"id": "k", "name": "Чёрные Vans", "zone": "Обувь"}, date(2026, 12, 3))
    assert rating == {"weather": "не для дождя и снега", "shown": 2, "last_days": 2, "temperature": "прохладно",
                      "worn": 2}
    text = wardrobe_ui.item_card({"name": "Чёрные Vans", "zone": "Обувь"}, **rating).text
    assert "• температура — прохладно" in text and "• не для дождя и снега" in text
    assert "Носил 2 раза · 2 за месяц · последний — 2 дня назад" in text
    import wardrobe_rules as rules
    assert rules.temperature_mode({"temp_range": [-20, 18]}) == "холод · прохладно · тепло"
    assert rules.temperature_mode({"temp_range": [15, 35]}) == "тепло"
    assert rules.temperature_mode({"warmth": "тёплые"}) == "холод"


def test_details_from_a_list_are_plain_and_italic():
    from telegram import MessageEntity
    from ui import wardrobe as wardrobe_ui
    for details in (["ремень", "часы"], "['ремень', 'часы']."):  # список AI и уже сохранённая строка списка
        msg = wardrobe_ui.outfit_studio_screen({"occasion": "Работа", "occasion_emoji": "💼"}, {"items": []}, details)
        assert msg.text.endswith("Детали образа: ремень, часы.")
        assert msg.entities[-1].type == MessageEntity.ITALIC


def test_no_outfit_screen_says_what_exactly_is_missing():
    import wardrobe
    w = {"zones": {"Верх": {"Футболки": [{"id": "1", "name": "Белая футболка", "zone": "Верх"}]},
                   "Низ": {"Шорты": [{"id": "2", "name": "Синие шорты", "zone": "Низ"}]}, "Обувь": {}}}
    missing = wardrobe.missing_for_outfit(w, {"has_rain": True, "feels_min": 3, "tmin": 3, "tmax": 6})
    assert missing == ["брюки или джинсы для дождя", "обувь"]  # шорты есть, но не для дождя; обуви нет вовсе
    text = wardrobe._no_outfit_screen(None, missing=missing)[0]
    assert "<b>Не хватает:</b>\n• брюки или джинсы для дождя\n• обувь" in text
    assert wardrobe._no_outfit_screen(None, missing=["обувь"])[0].count("<b>Не хватает:</b> обувь") == 1


def test_item_card_style_is_russian_and_lowercase():
    from ui import wardrobe as wardrobe_ui
    text = wardrobe_ui.item_card({"name": "Серая худи", "zone": "Кофты", "color": "серый", "style": "Streetwear"}).text
    assert "• городской стиль" in text and "Streetwear" not in text
    assert wardrobe_ui._style_text("Casual / Sport") == "повседневный · спортивный стиль"
