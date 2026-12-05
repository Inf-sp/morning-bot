"""«Проверить город» под «Планом на завтра»: погода, праздник, события и что открылось в этом месяце."""
import os
from datetime import date, datetime

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import city_check
import config
from ui import myday as myday_ui

FOUND = {"name": "Amsterdam", "country": "NL", "country_code": "nl", "latitude": 52.37, "longitude": 4.9}


def test_summary_screen_lists_events_and_openings():
    text = myday_ui.city_check({
        "city": "Amsterdam", "cc": "NL", "flag": "🇳🇱", "day": date(2026, 12, 6),
        "weather": {"icon": "☁️", "line": "облачно, от +4° до +7° · ветер до 3 м/с"},
        "holidays": [{"name": "Sinterklaasavond", "about": "вечер подарков и шуточных стихов"}],
        "events": [{"name": "Amsterdam Light Festival", "about": "световые инсталляции", "start": "2026-11-27",
                    "end": "2027-01-18"}, {"name": "Kerstmarkt", "about": "", "start": "2026-12-06",
                                            "end": "2026-12-06"}],
        "openings": [{"name": "Café Noord", "about": "кофейня у воды", "start": "2026-12-02", "end": "2026-12-02"}],
    }).text
    assert text.startswith("🏙️ Amsterdam, NL 🇳🇱 · Вс, 6 декабря\n\n☁️ Погода: облачно")
    assert "🎉 Праздник: Sinterklaasavond · Вечер подарков и шуточных стихов." in text
    assert ("События:\n• Amsterdam Light Festival — световые инсталляции · 27 ноября – 18 января\n"
            "• Kerstmarkt · 6 декабря") in text
    assert text.endswith("Открылось в декабре: Café Noord — кофейня у воды · 2 декабря")


def test_nothing_found_is_said_honestly():
    text = myday_ui.city_check({"city": "Hoorn", "cc": "NL", "flag": "🇳🇱", "day": date(2026, 12, 6),
                                "weather": {}, "holidays": [], "events": [], "openings": []}).text
    assert text.endswith("Событий и новых мест с подтверждённой датой не нашёл.")


def test_collect_survives_a_failed_source_and_caches(monkeypatch):
    saved = {}
    monkeypatch.setattr(city_check.store, "_load", lambda key: saved.get(key))
    monkeypatch.setattr(city_check.store, "mutate_kv",
                        lambda key, change: saved.__setitem__(key, change(saved.get(key))[0]))
    calls = []
    monkeypatch.setattr(city_check, "_weather", lambda place, now: {"line": "ясно"})
    monkeypatch.setattr(city_check, "_events", lambda *a: calls.append("events") or [{"name": "Fair"}])

    def broken(*_a):
        raise RuntimeError("search down")

    monkeypatch.setattr(city_check, "_openings", broken)
    now = datetime(2026, 12, 5, 20, 0, tzinfo=config.TZ)
    result = city_check.collect(FOUND, now)
    assert result["cc"] == "NL" and result["openings"] == [] and result["events"] == [{"name": "Fair"}]
    assert [h["name"] for h in result["holidays"]] == []  # 6 декабря в NL праздника нет
    city_check.collect(FOUND, now)
    assert calls == ["events"]  # второй раз — из кэша


def test_my_day_has_plan_button_and_no_week_forecast():
    import myday
    rows = [[b.callback_data for b in row] for row in myday._day_menu_kb().inline_keyboard]
    assert ["plan_tomorrow"] in rows and ["a_w_week"] not in rows
