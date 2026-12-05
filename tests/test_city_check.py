"""«Проверить поездку» под «Планом на завтра»: погода, праздник, события и что открылось в этом месяце."""
import os
from datetime import date, datetime

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import city_check
import config
from ui import myday as myday_ui

FOUND = {"name": "Amsterdam", "country": "NL", "country_code": "nl", "latitude": 52.37, "longitude": 4.9}


def test_summary_screen_has_concerts_festivals_and_new_places():
    text = myday_ui.city_check({
        "city": "Амстердам", "city_to": "Амстердам", "cc": "NL", "flag": "🇳🇱", "day": date(2026, 12, 6),
        "weather": {"icon": "☁️", "line": "облачно, от +4° до +7° · ветер до 3 м/с"},
        "holidays": [{"name": "Sinterklaasavond", "about": "вечер подарков и шуточных стихов"}],
        "concerts": [{"name": "Fontaines D.C.", "about": "ирландский пост-панк, Paradiso", "start": "2026-12-08",
                      "end": "2026-12-08"}, {"name": "Raye", "about": "", "start": "2026-12-11", "end": "2026-12-11"}],
        "festive": [{"name": "Amsterdam Light Festival", "about": "Световые инсталляции над каналами",
                     "start": "2026-11-27", "end": "2027-01-18"}],
        "openings": [{"name": "Café Noord", "about": "кофейня у воды с выпечкой", "start": "2026-12-02",
                      "end": "2026-12-02"}],
    }).text
    assert text.startswith("Поездка в Амстердам, NL 🇳🇱 · Вс, 6 декабря\n\n☁️ Погода: облачно")
    assert "🎉 Праздник: Sinterklaasavond · Вечер подарков и шуточных стихов." in text
    assert "Концерты:\n• Fontaines D.C. — ирландский пост-панк, Paradiso · 8 декабря\n• Raye · 11 декабря" in text
    assert ("Праздники и фестивали: Amsterdam Light Festival — световые инсталляции над каналами · "
            "27 ноября – 18 января") in text
    assert text.endswith("Новые рестораны и кафе: Café Noord — кофейня у воды с выпечкой · открылось 2 декабря")


def test_nothing_found_is_said_honestly():
    text = myday_ui.city_check({"city": "Hoorn", "cc": "NL", "flag": "🇳🇱", "day": date(2026, 12, 6),
                                "weather": {}, "holidays": []}).text
    assert text.endswith("Концертов, праздников и новых мест с подтверждённой датой не нашёл.")


def test_city_in_prepositional_case():
    assert [city_check.in_city(name) for name in ("Амстердам", "Москва", "Казань", "Валенсия", "Осло", "Utrecht")] \
        == ["Амстердаме", "Москве", "Казани", "Валенсии", "Осло", "Utrecht"]
    assert [city_check.to_city(name) for name in ("Амстердам", "Москва", "Казань", "Валенсия", "Utrecht")] \
        == ["Амстердам", "Москву", "Казань", "Валенсию", "Utrecht"]


def test_collect_survives_a_failed_source_and_caches(monkeypatch):
    saved = {}
    monkeypatch.setattr(city_check.store, "_load", lambda key: saved.get(key))
    monkeypatch.setattr(city_check.store, "mutate_kv",
                        lambda key, change: saved.__setitem__(key, change(saved.get(key))[0]))
    calls = []
    monkeypatch.setattr(city_check, "_weather", lambda place, now: {"line": "ясно"})
    monkeypatch.setattr(city_check, "_concerts", lambda *a: calls.append("concerts") or [{"name": "Raye"}])
    monkeypatch.setattr(city_check, "_festive", lambda *a: [{"name": "Fair"}])

    def broken(*_a):
        raise RuntimeError("search down")

    monkeypatch.setattr(city_check, "_openings", broken)
    now = datetime(2026, 12, 5, 20, 0, tzinfo=config.TZ)
    result = city_check.collect(FOUND, now)
    assert result["cc"] == "NL" and result["openings"] == [] and result["festive"] == [{"name": "Fair"}]
    assert [h["name"] for h in result["holidays"]] == []  # 6 декабря в NL праздника нет
    city_check.collect(FOUND, now)
    assert calls == ["concerts"]  # второй раз — из кэша


def test_my_day_has_plan_button_and_no_week_forecast():
    import myday
    rows = [[b.callback_data for b in row] for row in myday._day_menu_kb().inline_keyboard]
    assert ["plan_tomorrow"] in rows and ["a_w_week"] not in rows


def test_waiting_is_a_green_button_and_message_becomes_the_summary(monkeypatch):
    import asyncio
    import weather_location

    class Message:
        def __init__(self):
            self.edits = []

        async def edit_text(self, text, **kwargs):
            self.edits.append(text)

        async def edit_reply_markup(self, reply_markup=None):
            pass

    class Bot:
        def __init__(self):
            self.sent = []

        async def send_message(self, chat_id, text, reply_markup=None, **kwargs):
            self.sent.append((text, [[b.text for b in row] for row in reply_markup.inline_keyboard]))
            self.message = Message()
            return self.message

    async def geocode(name):
        return FOUND

    monkeypatch.setattr(weather_location, "geocode", geocode)
    monkeypatch.setattr(city_check, "collect", lambda found: {"city": "Амстердам", "cc": "NL", "flag": "🇳🇱",
                                                              "day": date(2026, 12, 6)})
    bot = Bot()
    asyncio.run(city_check.check(bot, "1", "Амстердам"))
    assert bot.sent == [("Поездка в Амстердам", [["🔍 Смотрю, что завтра в Амстердаме..."]])]
    assert bot.message.edits[0].startswith("Поездка в Амстердам, NL")
