import os
from datetime import date, datetime

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import ai
import research
import store
import wardrobe_rules as rules
import wardrobe_stylist
from ui.wardrobe import render_wardrobe_message
from wardrobe_outfit import top_outfits
from wardrobe_weather import wear_window

NOW = datetime(2026, 10, 9, 9, 30)


def pick_best_outfit(w, weather_ctx, history, prefs, previous_item_ids=None, selected_styles=None):
    """Лучший комплект или None — помощник тестов (top_outfits(..., limit=1))."""
    best = top_outfits(w, weather_ctx, history, prefs, previous_item_ids, selected_styles, limit=1)
    return best[0] if best else None


def _hourly(temp, feels, *, rain_from=None, gust=4, day="2026-10-09"):
    """Почасовой прогноз 00–23; feels — число или функция часа."""
    hours = range(24)
    feel = feels if callable(feels) else (lambda _h: feels)
    return {"hourly": {
        "time": [f"{day}T{h:02d}:00" for h in hours],
        "temperature_2m": [temp] * 24,
        "apparent_temperature": [feel(h) for h in hours],
        "precipitation_probability": [80 if rain_from is not None and h >= rain_from else 0 for h in hours],
        "precipitation": [0] * 24,
        "windspeed_10m": [min(gust, 6)] * 24,
        "windgusts_10m": [gust] * 24,
    }}


def _it(item_id, zone, name, color, **extra):
    return {"id": item_id, "zone": zone, "name": name, "colors": [color], **extra}


def _wardrobe(*items):
    zones = {}
    for item in items:
        zones.setdefault(item["zone"], {}).setdefault("Вещи", []).append(item)
    return {"zones": zones}


TEE = _it("tee", "Верх", "Белая футболка", "белый", warmth="лёгкие")
SHORTS = _it("shorts", "Низ", "Оливковые шорты", "оливковый", warmth="лёгкие")
JEANS = _it("jeans", "Низ", "Тёмно-синие джинсы", "тёмно-синий", material="деним")
SANDALS = _it("sandals", "Обувь", "Коричневые сандалии", "коричневый", warmth="лёгкие")
SUEDE = _it("suede", "Обувь", "Бежевые замшевые лоферы", "бежевый", material="замша")
SNEAKERS = _it("sneakers", "Обувь", "Белые кожаные кеды", "белый", material="кожа")
RAIN_JACKET = _it("rain", "Верхняя одежда", "Тёмно-синяя куртка", "тёмно-синий", rain_ok=True, wind_ok=True)
DENIM_JACKET = _it("denim", "Верхняя одежда", "Голубая джинсовая куртка", "голубой", material="деним")


def _ids(outfit):
    return {item["id"] for item in outfit}


def test_plus_18_rain_and_wind_never_gives_shorts():
    ctx = wear_window(_hourly(18, 15, rain_from=13, gust=12), NOW)
    assert ctx["window"] == (9, 22) and ctx["rain_from"] == 13 and ctx["gust_max"] == 12
    w = _wardrobe(TEE, SHORTS, JEANS, SANDALS, SUEDE, SNEAKERS, RAIN_JACKET, DENIM_JACKET)

    outfits = top_outfits(w, ctx, [], "", selected_styles=[])

    assert outfits
    for outfit in outfits:
        assert not _ids(outfit) & {"shorts", "sandals", "suede", "denim"}
        assert "rain" in _ids(outfit)
    reason = rules.weather_reason(ctx, outfits[0])
    assert reason == "Дождь с 13:00 и порывы ветра до 12 м/с. Надень непромокаемую куртку и закрытую обувь."
    # Образ дня — первым предложением «как ощущается», как в «Полном прогнозе».
    # Образ дня — одной фразой на день, без цифр: они в прогнозе.
    assert rules.weather_reason(ctx, outfits[0], feel=True) == (
        "На улице комфортно, днём дождь, сильный ветер. Надень непромокаемую куртку и закрытую обувь.")


def test_plus_28_dry_allows_shorts():
    ctx = wear_window(_hourly(28, lambda h: 21 if h < 11 else 28), NOW)
    w = _wardrobe(TEE, SHORTS, JEANS, SANDALS, SNEAKERS, RAIN_JACKET)

    outfit = pick_best_outfit(w, ctx, [], "", selected_styles=[])

    assert "shorts" in _ids(outfit)
    assert "rain" not in _ids(outfit)
    assert rules.weather_reason(ctx, outfit).startswith("Тепло до +28° и сухо")


def test_cold_morning_warm_day_adds_removable_layer():
    ctx = wear_window(_hourly(17, lambda h: 8 if h < 11 else 19), NOW)
    assert ctx["layering"] and ctx["feels_min"] == 8 and ctx["feels_max"] == 19
    w = _wardrobe(TEE, JEANS, SNEAKERS, DENIM_JACKET)

    outfit = pick_best_outfit(w, ctx, [], "", selected_styles=[])

    assert "denim" in _ids(outfit)
    assert "слой, который можно снять" in rules.weather_reason(ctx, outfit)


def test_storm_requires_windproof_outerwear():
    ctx = wear_window(_hourly(13, 10, gust=18), NOW)
    coat = _it("coat", "Верхняя одежда", "Серое шерстяное пальто", "серый", material="шерсть")
    windbreaker = _it("wind", "Верхняя одежда", "Оливковая ветровка", "оливковый", wind_ok=True)
    w = _wardrobe(TEE, JEANS, SNEAKERS, coat, windbreaker)

    for outfit in top_outfits(w, ctx, [], "", selected_styles=[]):
        assert "wind" in _ids(outfit) and "coat" not in _ids(outfit)


def test_window_after_22_moves_to_tomorrow():
    data = _hourly(15, 15, day="2026-10-10")
    ctx = wear_window(data, datetime(2026, 10, 9, 22, 40))
    assert ctx["window"] == (8, 22)
    assert wear_window({"hourly": {}}, NOW) is None


def test_colour_harmony_prefers_classic_pairs():
    def look(*colors):
        return [{"zone": zone, "colors": [color]} for zone, color in zip(("Верх", "Низ", "Обувь"), colors)]

    navy_brown = rules.harmony_score(look("белый", "тёмно-синий", "коричневый"))
    red_pink = rules.harmony_score(look("красный", "розовый", "белый"))
    two_brights = rules.harmony_score(look("жёлтый", "оранжевый", "чёрный"))
    assert navy_brown > red_pink and navy_brown > two_brights
    assert rules.harmony_score(look("белый", "оливковый", "бежевый")) > red_pink


def test_two_earth_tones_on_top_and_bottom_lose_to_a_contrast():
    def look(*colors):
        return [{"zone": zone, "colors": [color]} for zone, color in zip(("Верх", "Низ", "Обувь"), colors)]

    muddy = rules.harmony_score(look("коричневый", "оливковый", "чёрный"))  # тёплые приглушённые — без контраста
    assert muddy < rules.harmony_score(look("белый", "оливковый", "чёрный"))
    assert muddy < rules.harmony_score(look("коричневый", "тёмно-синий", "чёрный"))
    assert muddy < rules.harmony_score(look("коричневый", "бежевый", "чёрный"))


OUTFITS = [[TEE, JEANS, SNEAKERS], [TEE, JEANS, SUEDE]]


def _stylist(monkeypatch, answer):
    def fake(*_args, **_kwargs):
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(ai, "llm_json", fake)
    return wardrobe_stylist.choose(OUTFITS, {"tmax": 18}, ["Городской"], "", wardrobe_stylist.BASE_TRENDS)


def test_stylist_answer_is_validated(monkeypatch):
    good = {"choice": 2}
    assert _stylist(monkeypatch, good) == {"index": 1}  # только комплект: носки — решение пользователя
    assert _stylist(monkeypatch, {"choice": 2, "socks": "тёмно-синие"}) == {"index": 1}  # старый ответ — не повод
    assert _stylist(monkeypatch, {**good, "choice": 7}) is None
    assert _stylist(monkeypatch, RuntimeError("down")) is None
    assert _stylist(monkeypatch, None) is None


def test_trends_fall_back_to_base_without_search(monkeypatch):
    saved = {}
    monkeypatch.setattr(store, "_load", lambda key: saved.get(key))
    monkeypatch.setattr(store, "mutate_kv", lambda key, fn: saved.__setitem__(key, fn(saved.get(key))[0]))
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("no key")))

    trends = wardrobe_stylist.weekly_trends(("Городской",), today=date(2026, 10, 9))

    assert trends == list(wardrobe_stylist.BASE_TRENDS)
    entry = saved["wardrobe_trends_cache.json"]["styles"]["Городской"]
    assert entry["expires"] == "2026-10-10"


def test_trends_are_searched_once_a_week(monkeypatch):
    saved, calls = {}, []
    monkeypatch.setattr(store, "_load", lambda key: saved.get(key))
    monkeypatch.setattr(store, "mutate_kv", lambda key, fn: saved.__setitem__(key, fn(saved.get(key))[0]))
    monkeypatch.setattr(research, "web_search", lambda query, **_k: calls.append(query) or [{"content": "x"}])
    monkeypatch.setattr(ai, "llm_json", lambda *_a, **_k: {"trends": ["Свободные брюки", "Олива и беж", "Тон в тон"]})

    first = wardrobe_stylist.weekly_trends(("Городской",), today=date(2026, 10, 9))
    again = wardrobe_stylist.weekly_trends(("Городской",), today=date(2026, 10, 12))

    assert first == again == ["Свободные брюки", "Олива и беж", "Тон в тон"]
    assert calls == ["men's urban streetwear street style trends fall 2026"]


def test_card_shows_weather_then_items_then_style_like_cooking():
    msg = render_wardrobe_message({
        "primary_style": "Городской", "items": [{"name": "Белая футболка", "zone": "Верх"}],
        "sock_recommendation": "Серые носки", "stats": {"items": 36},
        "weather_reason": "☂️ Дождь с 13:00, лучше выбрать непромокаемую верхнюю одежду.",
    })

    assert msg.text.splitlines() == [
        "🧢 Гардероб · Повседневный", "",
        "Дождь с 13:00, лучше выбрать непромокаемую верхнюю одежду.", "",
        "Одежда:", "• Белая футболка", "",  # носков нет: их выбирает пользователь
        "Твой шкаф · 36 вещей",
    ]
    assert "☂️" not in render_wardrobe_message({"items": [{"name": "Футболка", "zone": "Верх"}]}).text


def test_send_looks_without_ai_uses_window_weather(monkeypatch):
    import asyncio
    from datetime import timedelta

    import config
    import settings
    import wardrobe
    import weather

    today = datetime.now(config.TZ).date()
    days = [today, today + timedelta(days=1)]
    hourly = {key: [] for key in _hourly(18, 15)["hourly"]}
    for day in days:
        for key, values in _hourly(18, 15, rain_from=0, gust=12, day=day.isoformat())["hourly"].items():
            hourly[key] += values
    wdata = {"hourly": hourly, "daily": {
        "time": [d.isoformat() for d in days], "temperature_2m_min": [16, 16], "temperature_2m_max": [18, 18],
        "windspeed_10m_max": [6, 6], "precipitation_probability_max": [80, 80],
        "precipitation_sum": [3, 3], "weathercode": [61, 61],
    }}
    w = _wardrobe(TEE, SHORTS, JEANS, SANDALS, SNEAKERS, RAIN_JACKET)
    saved = {}

    async def same(_cid, wardrobe_data):
        return wardrobe_data

    monkeypatch.setattr(wardrobe, "_get_cached_look", lambda _cid: None)
    monkeypatch.setattr(store, "load_wardrobe", lambda _cid: w)
    monkeypatch.setattr(store, "wardrobe_to_text", lambda _w: "шкаф")
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"lat": 52.6, "lon": 4.7})
    monkeypatch.setattr(store, "get_wardrobe_history", lambda _cid: [])
    monkeypatch.setattr(weather, "fetch_weather", lambda *_a: wdata)
    monkeypatch.setattr(wardrobe, "_build_weather_rules", lambda *_a: ([], ""))
    monkeypatch.setattr(wardrobe, "migrate_item_attrs", same)
    monkeypatch.setattr(settings, "wardrobe_prefs_context", lambda _cid: "")
    monkeypatch.setattr(settings, "wardrobe_styles", lambda _cid: ["Городской"])
    monkeypatch.setattr(wardrobe, "save_outfit_feedback", lambda *_a: None)
    monkeypatch.setattr(wardrobe, "_save_cached_look", lambda _cid, ids, look_data: saved.update(ids=ids, look=look_data))
    monkeypatch.setattr(wardrobe_stylist, "weekly_trends", lambda _styles, *_a: list(wardrobe_stylist.BASE_TRENDS))
    monkeypatch.setattr(ai, "llm_json", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("AI down")))

    asyncio.run(wardrobe.send_looks(None, 1, silent=True))

    assert set(saved["ids"]) == {"tee", "jeans", "sneakers", "rain"}
    assert "На улице" in saved["look"]["weather_reason"]
    assert "комфортно, весь день дождь, сильный ветер. Надень" in saved["look"]["weather_reason"]  # без цифр
    assert "sock_recommendation" not in saved["look"] and "main_accent" not in saved["look"]


def test_weather_suggests_accessories_that_are_not_in_the_look():
    sunny = wear_window(_hourly(28, lambda h: 21 if h < 11 else 28), NOW)
    frost = wear_window(_hourly(-2, -6), NOW)
    chilly = wear_window(_hourly(6, 4), NOW)

    assert rules.weather_reason({**sunny, "sunny": True}, [TEE, SHORTS, SNEAKERS]).endswith(
        ". Надень лёгкие вещи и солнечные очки.")
    assert rules.weather_reason(frost, [TEE, JEANS, SNEAKERS]) == "Холодно, ощущается -6°. Надень шапку и перчатки."
    assert rules.weather_reason(chilly, [TEE, JEANS, SNEAKERS]) == "Холодно, ощущается +4°. Надень шарф."
    # Шапка есть в шкафу — она в списке образа, в строке остаются только перчатки.
    hat = _it("hat", "Аксессуары", "Чёрная шапка-бини", "чёрный")
    assert rules.weather_accessories(frost, [hat, _it("belt", "Аксессуары", "Ремень", "чёрный")]) == [hat]
    assert rules.weather_reason(frost, [TEE, JEANS, SNEAKERS, hat]) == "Холодно, ощущается -6°. Надень перчатки."
    # Придаточное закрывается запятой: «слой, который можно снять, шапку и перчатки».
    assert rules._and_list(["слой, который можно снять", "шапку", "перчатки"]) == "слой, который можно снять, шапку и перчатки"
    assert rules._and_list(["слой, который можно снять", "шарф"]) == "слой, который можно снять, и шарф"
    # Спокойная погода — короткая сводка сверху, без советов; без прогноза — ничего.
    assert rules.weather_reason(wear_window(_hourly(18, 17), NOW), [TEE, JEANS, SNEAKERS]) == "Сухо, до +18°, ветер до 4 м/с."
    assert rules.weather_reason({"tmax": None}, [TEE, JEANS, SNEAKERS]) == ""


HOODIE = _it("hoodie", "Кофты", "Серая худи с капюшоном", "серый")


def test_hoodie_is_a_layer_over_a_tee_in_cool_weather():
    ctx = wear_window(_hourly(13, 11), NOW)
    w = _wardrobe(TEE, HOODIE, JEANS, SNEAKERS)

    outfit = pick_best_outfit(w, ctx, [], "", selected_styles=[])

    assert {"tee", "hoodie"} <= _ids(outfit)  # футболка под худи
    from ui.wardrobe import outfit_item_names
    from wardrobe_outfit import outfit_display_order
    names = outfit_item_names({"items": [{"name": it["name"], "zone": it["zone"]}
                                         for it in sorted(outfit, key=outfit_display_order)]})
    assert names[:2] == ["Белая футболка", "Серая худи с капюшоном"]


def test_no_hoodie_in_warm_weather_and_never_alone():
    warm = wear_window(_hourly(24, 22), NOW)
    assert "hoodie" not in _ids(pick_best_outfit(_wardrobe(TEE, HOODIE, JEANS, SNEAKERS), warm, [], "",
                                                  selected_styles=[]))
    cool = wear_window(_hourly(13, 11), NOW)
    assert pick_best_outfit(_wardrobe(HOODIE, JEANS, SNEAKERS), cool, [], "", selected_styles=[]) is None


def test_sweaters_move_to_their_own_closet_category():
    w = {"_v": 2, "zones": {"Верх": {
        "Худи": [{"id": "h", "zone": "Верх", "name": "Серая худи"}],
        "Футболки": [{"id": "t", "zone": "Верх", "name": "Белая футболка"},
                     {"id": "s", "zone": "Верх", "name": "Синий свитшот"}],
    }}}

    assert store._move_sweaters(w) is True
    assert w["zones"]["Верх"] == {"Футболки": [{"id": "t", "zone": "Верх", "name": "Белая футболка"}]}
    assert {item["id"] for items in w["zones"]["Кофты"].values() for item in items} == {"h", "s"}
    assert w["zones"]["Кофты"]["Свитшоты"][0]["subcategory"] == "Свитшоты" and w["_v"] == 3
    assert store._move_sweaters(w) is False


def test_cached_look_is_rebuilt_when_rain_appears(monkeypatch):
    import wardrobe
    cached = {"item_ids": ["tee"], "look_data": {"items": [], "weather": {
        "rain": False, "wind": False, "cold": True, "summer": False}}}
    rainy = (wear_window(_hourly(18, 15, rain_from=0, gust=12), NOW), {"sunny": False})
    dry_same = (wear_window(_hourly(13, 11), NOW), {"sunny": False})

    assert wardrobe.weather_signature(*rainy) != cached["look_data"]["weather"]
    assert wardrobe.weather_signature(*dry_same) == cached["look_data"]["weather"]
    assert wardrobe.weather_signature({}, None) is None  # без погоды — не сравниваем


def test_outfit_built_around_chosen_item():
    from wardrobe_outfit import top_outfits
    warm = wear_window(_hourly(24, 22), NOW)
    w = _wardrobe(TEE, HOODIE, JEANS, SNEAKERS, RAIN_JACKET)

    # Кофта в тепле сама не попадает, но по «Собрать образ» — в каждом комплекте и с футболкой.
    outfits = top_outfits(w, warm, [], "", selected_styles=[], anchor_id="hoodie")
    assert outfits and all({"hoodie", "tee"} <= _ids(outfit) for outfit in outfits)
    assert all(RAIN_JACKET["id"] in _ids(o) for o in top_outfits(w, warm, [], "", selected_styles=[],
                                                              anchor_id=RAIN_JACKET["id"]))
    assert top_outfits(w, warm, [], "", selected_styles=[], anchor_id="missing") == []


def test_hoodie_never_goes_over_a_shirt():
    shirt = _it("shirt", "Верх", "Голубая рубашка", "голубой")
    cool = wear_window(_hourly(13, 11), NOW)
    outfits = top_outfits(_wardrobe(TEE, shirt, HOODIE, JEANS, SNEAKERS), cool, [], "", selected_styles=[])

    assert outfits and not any({"hoodie", "shirt"} <= _ids(outfit) for outfit in outfits)
    assert any({"hoodie", "tee"} <= _ids(outfit) for outfit in outfits)
    # Под худи только рубашка — образ с худи не собрать.
    assert top_outfits(_wardrobe(shirt, HOODIE, JEANS, SNEAKERS), cool, [], "", selected_styles=[],
                       anchor_id="hoodie") == []


def test_new_look_button_does_not_ask_the_ai_stylist(monkeypatch):
    import asyncio
    from datetime import timedelta

    import config
    import settings
    import wardrobe
    import weather

    today = datetime.now(config.TZ).date()
    days = [today, today + timedelta(days=1)]
    hourly = {key: [] for key in _hourly(18, 15)["hourly"]}
    for day in days:
        for key, values in _hourly(18, 15, rain_from=0, gust=12, day=day.isoformat())["hourly"].items():
            hourly[key] += values
    wdata = {"hourly": hourly, "daily": {
        "time": [d.isoformat() for d in days], "temperature_2m_min": [16, 16], "temperature_2m_max": [18, 18],
        "windspeed_10m_max": [6, 6], "precipitation_probability_max": [80, 80],
        "precipitation_sum": [3, 3], "weathercode": [61, 61],
    }}
    w = _wardrobe(TEE, SHORTS, JEANS, SANDALS, SNEAKERS, RAIN_JACKET)
    saved = {}

    async def same(_cid, wardrobe_data):
        return wardrobe_data

    monkeypatch.setattr(wardrobe, "_get_cached_look", lambda _cid: None)
    monkeypatch.setattr(store, "load_wardrobe", lambda _cid: w)
    monkeypatch.setattr(store, "wardrobe_to_text", lambda _w: "шкаф")
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"lat": 52.6, "lon": 4.7})
    monkeypatch.setattr(store, "get_wardrobe_history", lambda _cid: [])
    monkeypatch.setattr(weather, "fetch_weather", lambda *_a: wdata)
    monkeypatch.setattr(wardrobe, "_build_weather_rules", lambda *_a: ([], ""))
    monkeypatch.setattr(wardrobe, "migrate_item_attrs", same)
    monkeypatch.setattr(settings, "wardrobe_prefs_context", lambda _cid: "")
    monkeypatch.setattr(settings, "wardrobe_styles", lambda _cid: ["Городской"])
    monkeypatch.setattr(wardrobe, "save_outfit_feedback", lambda *_a: None)
    monkeypatch.setattr(wardrobe, "_save_cached_look", lambda _cid, ids, look_data: saved.update(ids=ids, look=look_data))
    monkeypatch.setattr(wardrobe_stylist, "weekly_trends", lambda _styles, *_a: list(wardrobe_stylist.BASE_TRENDS))
    monkeypatch.setattr(ai, "llm_json", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("AI down")))

    asked = []
    monkeypatch.setattr(wardrobe_stylist, "choose", lambda *_a, **_k: asked.append(1) or None)
    asyncio.run(wardrobe.send_looks(None, 1, silent=True))
    assert asked == [1]  # образ дня — стилист выбирает
    asyncio.run(wardrobe.send_looks(None, 1, silent=True, previous_item_ids=["tee"]))
    assert asked == [1] and saved["ids"]  # «Новый образ» — по оценке кода, без запроса к ИИ


def test_cold_morning_gets_a_warm_layer_and_not_a_windbreaker():
    shirt = _it("shirt", "Верх", "Голубая рубашка", "голубой")
    trousers = _it("trousers", "Низ", "Бежевые строгие брюки", "бежевый")
    boots = _it("boots", "Обувь", "Чёрные Timberland кроссовки", "чёрный")
    windbreaker = _it("wind", "Верхняя одежда", "Бежевая ветровка", "бежевый", wind_ok=True)
    coat = _it("coat", "Верхняя одежда", "Чёрное шерстяное пальто", "чёрный", warmth="тёплые")
    sweater = _it("sweater", "Кофты", "Серый свитер", "серый", warmth="тёплые")
    ctx = wear_window(_hourly(7, 4), NOW)  # ощущается +4°
    assert rules.colder_than(ctx, rules.WARM_OUTER_FEELS_MAX) and rules.light_outerwear(windbreaker)
    w = _wardrobe(TEE, shirt, trousers, boots, windbreaker, coat, sweater)
    outfits = top_outfits(w, ctx, [], "", selected_styles=[])
    assert outfits and all({"sweater", "coat"} <= _ids(outfit) and "wind" not in _ids(outfit) for outfit in outfits)
    # Тёплой куртки нет — ветровка остаётся (лучше, чем без верхней одежды), а свитер обязателен.
    outfits = top_outfits(_wardrobe(TEE, shirt, trousers, boots, windbreaker, sweater), ctx, [], "", selected_styles=[])
    assert all({"sweater", "wind"} <= _ids(outfit) for outfit in outfits)
    # Прохладно, но не холодно (+14°) — кофта по желанию, ветровка подходит.
    mild = wear_window(_hourly(16, 14), NOW)
    assert not rules.colder_than(mild, rules.WARM_LAYER_FEELS_MAX)


def test_look_card_ends_with_wardrobe_size_not_tips_or_outfit_count():
    # Старый кэш с советом о сочетании и числом образов — внизу всё равно только «Твой шкаф · 36 вещей».
    look = {"items": [{"name": "Белая футболка", "zone": "Верх"}], "stats": {"items": 36, "outfits": 466},
            "closing": "Черный и оливковый — спокойное сочетание, которое работает в любую погоду."}
    message = render_wardrobe_message(look)
    italic = [message.text.encode("utf-16-le")[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le")
              for e in message.entities if e.type == "italic"]
    assert message.text.endswith("\n\nТвой шкаф · 36 вещей") and italic[-1] == "Твой шкаф · 36 вещей"
    assert "сочетание" not in message.text and "образов" not in message.text


def test_opening_wardrobe_does_not_wait_for_trend_search_and_limits_the_stylist(monkeypatch):
    import asyncio
    import wardrobe
    import wardrobe_stylist
    seen = {}
    monkeypatch.setattr(wardrobe_stylist, "_fetch_trends", lambda *_a: seen.setdefault("search", True) or [])
    monkeypatch.setattr(wardrobe_stylist.store, "_load", lambda _key: {})
    assert wardrobe_stylist.weekly_trends(("Городской",), None, False) == list(wardrobe_stylist.BASE_TRENDS)
    assert "search" not in seen  # пользователь ждёт — без поиска трендов
    assert wardrobe_stylist.INTERACTIVE_BUDGET_S <= 6
    assert isinstance(wardrobe._WarmCacheStatus(), wardrobe._WarmCacheStatus)
    assert asyncio.iscoroutinefunction(wardrobe.send_looks)


def test_created_look_is_its_own_screen_and_keeps_the_day_look(monkeypatch):
    import asyncio
    from datetime import timedelta

    import config
    import settings
    import wardrobe
    import weather

    today = datetime.now(config.TZ).date()
    days = [today, today + timedelta(days=1)]
    hourly = {key: [] for key in _hourly(18, 15)["hourly"]}
    for day in days:
        for key, values in _hourly(18, 15, day=day.isoformat())["hourly"].items():
            hourly[key] += values
    wdata = {"hourly": hourly, "daily": {
        "time": [d.isoformat() for d in days], "temperature_2m_min": [15, 15], "temperature_2m_max": [18, 18],
        "windspeed_10m_max": [4, 4], "precipitation_probability_max": [0, 0],
        "precipitation_sum": [0, 0], "weathercode": [1, 1],
    }}
    shirt = _it("shirt", "Верх", "Голубая рубашка", "голубой")
    trousers = _it("trousers", "Низ", "Чёрные брюки", "чёрный")
    loafers = _it("loafers", "Обувь", "Коричневые лоферы", "коричневый")
    w = _wardrobe(TEE, shirt, JEANS, trousers, SNEAKERS, loafers)
    saved, asked = {}, []

    async def same(_cid, wardrobe_data):
        return wardrobe_data

    monkeypatch.setattr(wardrobe, "_get_cached_look", lambda _cid: {"item_ids": ["tee", "jeans", "sneakers"]})
    monkeypatch.setattr(store, "load_wardrobe", lambda _cid: w)
    monkeypatch.setattr(store, "wardrobe_to_text", lambda _w: "шкаф")
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"lat": 52.6, "lon": 4.7})
    monkeypatch.setattr(store, "get_wardrobe_history", lambda _cid: [])
    monkeypatch.setattr(weather, "fetch_weather", lambda *_a: wdata)
    monkeypatch.setattr(wardrobe, "_build_weather_rules", lambda *_a: ([], ""))
    monkeypatch.setattr(wardrobe, "migrate_item_attrs", same)
    monkeypatch.setattr(settings, "wardrobe_prefs_context", lambda _cid: "")
    monkeypatch.setattr(settings, "wardrobe_styles", lambda _cid: ["Городской"])
    monkeypatch.setattr(wardrobe, "_save_cached_look", lambda *_a, **_k: saved.update(day=True))
    monkeypatch.setattr(store, "clear_wardrobe_daylook", lambda *_a: saved.update(cleared=True))
    monkeypatch.setattr(wardrobe_stylist, "weekly_trends", lambda _styles, *_a: list(wardrobe_stylist.BASE_TRENDS))

    profile = {}
    monkeypatch.setattr(store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(store, "mutate_profile", lambda _cid, change: profile.update(change(dict(profile))[0]))

    def describe(looks, names, _ctx, _styles, _prefs, occasion, _closet, _budget):
        asked.append(occasion)
        return {"about": ["Собранный образ без строгости, а тёмно-синий блейзер сделает его офисным."] * len(looks),
                "accessories": "кожаный ремень"}

    class Message:
        def __init__(self, bot):
            self.bot = bot

        async def edit_text(self, text, **kwargs):
            self.bot.sent.append({"text": text, **kwargs})

    class Bot:
        def __init__(self):
            self.sent = []

        async def send_message(self, **kwargs):
            self.sent.append(kwargs)

    class Query:
        def __init__(self, bot):
            self.message = Message(bot)

    monkeypatch.setattr(wardrobe_stylist, "describe_studio", describe)
    bot = Bot()
    asyncio.run(wardrobe.send_occasion(bot, 1, "work"))
    assert asked == ["work"] and "day" not in saved and "cleared" not in saved  # образ дня не тронут
    text = bot.sent[0]["text"]
    assert text.startswith("💼 Гардероб · Работа\n\nСобранный образ без строгости")  # без названия настроения
    assert "Голубая рубашка" in text and "Коричневые лоферы" in text and "01 ·" not in text
    assert "Собранный образ без строгости, а тёмно-синий блейзер сделает его офисным." in text
    assert text.endswith("Детали образа: кожаный ремень.") and "Идея для гардероба" not in text
    rows = bot.sent[0]["reply_markup"].inline_keyboard
    # «Настроить шкаф» и «Назад | Главная»: «Назад» — снова выбор повода, там и другой образ.
    assert [[(b.text, b.callback_data) for b in row] for row in rows] == [[("🎚️ Настроить шкаф", "w_closet")],
                                                                           [("⬅️ Назад", "w_create"),
                                                                            ("#️⃣ Главная", "m_menu")]]
    asyncio.run(wardrobe.studio_page(bot, 1, "w_occ_p_work_1", q=Query(bot)))
    assert asked == ["work"]  # листание — из набора дня, без AI
    second = bot.sent[1]["text"]
    assert second != text and "casual" not in second  # другой образ, названия настроения на экране нет
    assert "Чёрные брюки" not in second or "Коричневые лоферы" not in second  # не только другой верх


def _closet_without_zone_fields():
    """Шкаф, где у вещей нет поля zone (старые записи): зона — только ключ шкафа."""
    return {"zones": {
        "Верх": {"Футболки": [{"id": "t1", "name": "Бежевая футболка с оранжевым принтом", "colors": ["бежевый", "оранжевый"]},
                              {"id": "t2", "name": "Белая футболка", "colors": ["белый"]},
                              {"id": "t3", "name": "Чёрная футболка", "colors": ["чёрный"]}]},
        "Кофты": {"Худи": [{"id": "h1", "name": "Серая худи с капюшоном", "colors": ["серый"]}]},
        "Низ": {"Брюки": [{"id": "b1", "name": "Серые шорты", "colors": ["серый"]},
                          {"id": "b2", "name": "Чёрные джинсы", "colors": ["чёрный"]}]},
        "Обувь": {"Кроссовки": [{"id": "s1", "name": "Чёрные Timberland кроссовки", "colors": ["чёрный"], "rain_ok": True}]},
        "Верхняя одежда": {"Куртки": [{"id": "o1", "name": "Чёрная Uniqlo ветровка", "colors": ["чёрный"], "rain_ok": True}]},
    }}


def test_basic_black_or_white_tee_under_hoodie_and_no_shorts_in_cold_rain():
    cold_rain = {"tmax": 8, "tmin": 4, "feels_min": 2, "feels_max": 6, "has_rain": True, "wind_ms": 6}
    outfits = top_outfits(_closet_without_zone_fields(), cold_rain, [], "", limit=4)
    assert outfits
    for outfit in outfits:
        names = {item["name"] for item in outfit}
        assert "Серые шорты" not in names  # нет поля zone — правило «шорты только летом» всё равно действует
        if "Серая худи с капюшоном" in names:
            assert names & {"Белая футболка", "Чёрная футболка"}
            assert "Бежевая футболка с оранжевым принтом" not in names


def test_basic_tee_rank():
    from wardrobe_outfit import basic_tee_rank
    assert basic_tee_rank({"zone": "Верх", "name": "Белая футболка", "colors": ["белый"]}) == 0
    assert basic_tee_rank({"zone": "Верх", "name": "Серая футболка", "colors": ["серый"]}) == 1
    assert basic_tee_rank({"zone": "Верх", "name": "Чёрная футболка с принтом", "colors": ["чёрный"]}) == 2
    assert basic_tee_rank({"zone": "Верх", "name": "Голубая рубашка", "colors": ["голубой"]}) == 2


def test_rain_pants_are_never_the_bottom_only_over_trousers_in_heavy_rain():
    import wardrobe_outfit
    import wardrobe_rules
    w = {"zones": {"Низ": {"Брюки": [{"id": "rp", "name": "Чёрные брюки от дождя"},
                                     {"id": "jn", "name": "Чёрные брюки"}]}}}
    dry = {"tmin": 4, "tmax": 7, "has_rain": False}
    bottoms = wardrobe_outfit.select_outfit_candidates(w, dry)["Низ"]
    assert [it["id"] for it in bottoms] == ["jn"]  # сами по себе не носятся
    rainy = {**dry, "has_rain": True}
    assert [it["id"] for it in wardrobe_outfit.select_outfit_candidates(w, rainy)["Низ"]] == ["jn"]
    items = [{**it, "zone": "Низ"} for it in w["zones"]["Низ"]["Брюки"]]
    assert wardrobe_rules.weather_rain_pants(rainy, items) == []  # обычный дождь — без них
    over = wardrobe_rules.weather_rain_pants({**rainy, "heavy_rain": True}, items)
    assert [it["id"] for it in over] == ["rp"]  # ливень — поверх брюк
    assert "дождевые брюки" in wardrobe_rules.weather_reason({**rainy, "heavy_rain": True}, over)
    assert not wardrobe_rules.is_rain_pants({"name": "Trainingsbroek"})


def test_stylist_cache_key_ignores_small_weather_changes():
    import wardrobe_stylist
    base = {"feels_min": 4, "feels_max": 8, "has_rain": True, "gust_max": 9}
    assert wardrobe_stylist._weather_bucket(base) == wardrobe_stylist._weather_bucket({**base, "feels_min": 5})
    assert wardrobe_stylist._weather_bucket(base) != wardrobe_stylist._weather_bucket({**base, "has_rain": False})
    assert wardrobe_stylist._weather_bucket(base) != wardrobe_stylist._weather_bucket({**base, "feels_min": -3})
