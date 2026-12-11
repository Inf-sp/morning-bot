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


def test_no_missing_item_hint_and_advice_goes_to_the_bottom():
    w = _w(("Верхняя одежда", "Зелёная куртка", {}), ("Аксессуары", "Чёрная шапка", {}))
    stats = wardrobe.wardrobe_counts(w, FROST)
    assert "gap" not in stats and "добавь" not in wardrobe_ui.closing_line(stats)
    msg = wardrobe_ui.render_wardrobe_message({
        "primary_style": "Повседневный", "stats": stats,
        "items": [{"name": "Чёрная футболка", "zone": "Верх"}, {"name": "Чёрная ветровка", "zone": "Верхняя одежда"}],
        "weather_reason": "Дождь с 09:00 и порывы ветра до 16 м/с. Надень непромокаемую верхнюю одежду и шарф."})
    lines = msg.text.split("\n")
    assert lines[2] == "Дождь с 09:00 и порывы ветра до 16 м/с."  # погода — сверху
    assert lines[-1] == "Надень непромокаемую верхнюю одежду и шарф."  # совет — последней строкой курсивом
    utf16 = msg.text.encode("utf-16-le")  # offsets entities — в UTF-16 (🧢 в заголовке — две единицы)
    italic = [utf16[2 * e.offset:2 * (e.offset + e.length)].decode("utf-16-le")
              for e in msg.entities if e.type == "italic"]
    assert italic == [lines[-1]] and "Твой шкаф" not in msg.text and "добавь" not in msg.text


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
    assert lines == {"Твой шкаф · 12 рубашек и футболок", "Твой шкаф · 2 свитера и худи"}


def test_plain_count_when_there_is_nothing_to_say():
    assert wardrobe_ui.closing_line({"items": 36, "gap": "", "forgotten": {}}) == "Твой шкаф · 36 вещей"
