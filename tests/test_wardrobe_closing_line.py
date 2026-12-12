"""Нижняя строка Гардероба: «Надень …» по погоде, иначе «Твой шкаф · N …» категории дня; строки «нет шарфа —
добавь» нет; давно не надетая вещь — на экране «Пересобрать»."""
import os
from datetime import date

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import wardrobe
from ui import wardrobe as wardrobe_ui

FROST = {"tmin": -6, "tmax": -1, "feels_min": -9, "feels_max": -3, "has_rain": False, "strong_wind": False}
MILD = {"tmin": 9, "tmax": 14, "feels_min": 8, "feels_max": 13, "has_rain": False, "strong_wind": False}


def _w(*items):
    zones = {}
    for zone, name, extra in items:
        zones.setdefault(zone, {}).setdefault("x", []).append({"id": name, "name": name, "warmth": "обычные",
                                                                "temp_range": [5, 26], **extra})
    return {"zones": zones}


def test_weather_with_advice_on_top_wardrobe_at_the_bottom():
    w = _w(("Верхняя одежда", "Зелёная куртка", {}), ("Аксессуары", "Чёрная шапка", {}))
    stats = wardrobe.wardrobe_counts(w, FROST)
    assert "gap" not in stats and "добавь" not in wardrobe_ui.closing_line(stats)
    msg = wardrobe_ui.render_wardrobe_message({
        "primary_style": "Повседневный", "stats": stats,
        "items": [{"name": "Чёрная футболка", "zone": "Верх"}, {"name": "Чёрная ветровка", "zone": "Верхняя одежда"}],
        "weather_reason": "На улице холодно из-за ветра. Дождь с 09:00 и порывы ветра до 16 м/с. "
                          "Надень непромокаемую куртку и шарф."})
    lines = msg.text.split("\n")
    assert lines[2] == ("На улице холодно из-за ветра. Дождь с 09:00 и порывы ветра до 16 м/с. "
                        "Надень непромокаемую куртку и шарф.")  # погода с советом — сверху
    assert lines[-1] == "Твой шкаф · 2 вещи · 1 куртка или пальто"  # внизу курсивом — шкаф, без повтора совета
    utf16 = msg.text.encode("utf-16-le")  # offsets entities — в UTF-16 (🧢 в заголовке — две единицы)
    italic = [utf16[2 * e.offset:2 * (e.offset + e.length)].decode("utf-16-le")
              for e in msg.entities if e.type == "italic"]
    assert italic == [lines[-1]] and msg.text.count("Надень") == 1 and "добавь" not in msg.text


def test_forgotten_item_moves_to_rebuild_screen():
    w = _w(("Верх", "Белая футболка", {"last_used": "2026-11-25"}),
           ("Верхняя одежда", "Зелёная куртка", {"last_used": "2026-11-01"}))
    stats = wardrobe.wardrobe_counts(w, MILD, today=date(2026, 11, 26))
    assert stats["forgotten"]["name"] == "Зелёная куртка"
    assert "Давно не было" not in wardrobe_ui.closing_line(stats)  # на образе дня — нет
    intro = wardrobe_ui.occasion_intro_screen(stats["forgotten"]).text
    assert "Давно не было в образах: Зелёная куртка — 3 недели." in intro
    assert "Давно не было" not in wardrobe_ui.occasion_intro_screen().text


def test_footer_counts_one_category_a_day():
    w = _w(*[("Верх", f"Футболка {n}", {}) for n in range(12)], ("Кофты", "Худи", {}), ("Кофты", "Свитер", {}))
    lines = {wardrobe_ui.closing_line(wardrobe.wardrobe_counts(w, today=date(2026, 12, day))) for day in (5, 6)}
    assert lines == {"Твой шкаф · 14 вещей · 12 рубашек и футболок", "Твой шкаф · 14 вещей · 2 свитера и худи"}
    only = _w(*[("Верх", f"Футболка {n}", {}) for n in range(3)])  # одна категория — без повтора числа
    assert wardrobe_ui.closing_line(wardrobe.wardrobe_counts(only)) == "Твой шкаф · 3 рубашки и футболки"


def test_plain_count_when_there_is_nothing_to_say():
    assert wardrobe_ui.closing_line({"items": 36, "gap": "", "forgotten": {}}) == "Твой шкаф · 36 вещей"


def test_feel_line_replaces_cold_phrase():
    import wardrobe_rules
    reason = wardrobe_rules.weather_reason(FROST, [], feel=True)
    assert reason == "На улице мороз. Надень шапку и перчатки."  # без цифр; в мороз ветер — не причина
    assert wardrobe_rules.weather_reason(FROST, []) == "Холодно, ощущается -9°. Надень шапку и перчатки."
    assert wardrobe_rules.feel_line({"tmax": 5}) == ""  # без «ощущается» — без строки


def test_wardrobe_weather_is_one_phrase_for_the_day_without_numbers():
    import wardrobe_rules
    ctx = {"tmin": 6, "tmax": 8, "feels_min": 1, "feels_max": 4, "has_rain": True, "rain_from": 9,
           "window": (8, 22), "strong_wind": True, "gust_max": 16}
    items = [{"zone": "Верхняя одежда", "rain_ok": True}, {"zone": "Обувь"}, {"zone": "Низ", "over": True}]
    # По термометру прохладно (+6°), ощущается холодно — «из-за ветра»; дождь — отдельно и когда; закрытая обувь в
    # холод очевидна — не советуем.
    expected = ("На улице холодно из-за ветра, днём дождь. "
                "Надень непромокаемую куртку, дождевые брюки и шарф.")
    assert wardrobe_rules.weather_reason(ctx, items, feel=True) == expected
    # Образ, собранный утром со старой строкой: погода — заново фразой дня, совет — прежний, короче.
    old = ("На улице холодно из-за ветра. Дождь с 09:00 и порывы ветра до 16 м/с. Надень непромокаемую "
           "верхнюю одежду, закрытую обувь, брюки от дождя поверх обычных и шарф.")
    assert wardrobe_rules.with_day_opening(old, ctx) == expected
    warm = {"tmin": 15, "tmax": 18, "feels_min": 14, "feels_max": 18, "has_rain": True, "rain_from": 18}
    assert wardrobe_rules.day_opening(warm) == "На улице комфортно, вечером дождь"


def test_wardrobe_phrase_has_no_emoji_but_full_forecast_keeps_it():
    import weather
    import wardrobe_rules
    assert wardrobe_rules.day_opening(FROST) == "На улице мороз"
    periods = [{"label": "Днём", "feels": [-9, -3], "tmin": -6}]
    assert weather.feels_text(periods) == "🥶 На улице мороз"  # в «Полном прогнозе» значок остаётся


def test_december_day_is_not_always_cold_because_of_wind_and_rain():
    import weather
    import wardrobe_rules
    # Aachen, +4° весь день, ветер 3–6 м/с, дождь только утром: ветер не меняет «холодно», дождь — «утром».
    ctx = {"tmin": 4, "tmax": 5, "feels_min": 0, "feels_max": 2, "has_rain": True, "rain_from": 8, "rain_to": 10,
           "window": (8, 22)}
    items = [{"zone": "Верхняя одежда", "rain_ok": True}, {"zone": "Обувь"}]
    assert wardrobe_rules.weather_reason(ctx, items, feel=True) == (
        "На улице холодно, утром дождь. Надень непромокаемую куртку, шапку и перчатки.")
    assert wardrobe_rules.day_opening({**ctx, "rain_from": 8, "rain_to": 21}) == "На улице холодно, весь день дождь"
    assert wardrobe_rules.day_opening({**ctx, "rain_from": 18, "rain_to": 21, "strong_wind": True}) == (
        "На улице холодно и ветрено, вечером дождь")
    periods = [{"label": "Утром", "tmin": 4, "feels": [0.5]}, {"label": "Днём", "tmin": 4, "feels": [1.0]}]
    assert weather.feels_text(periods) == "🥶 На улице холодно"  # в +4° с ветром — не «из-за ветра»
    # Летом в дождь закрытая обувь по-прежнему советуется.
    summer = {"tmin": 17, "tmax": 20, "feels_min": 16, "feels_max": 20, "has_rain": True, "rain_from": 13,
              "rain_to": 15, "window": (8, 22)}
    assert "закрытую обувь" in wardrobe_rules.weather_reason(summer, items, feel=True)
