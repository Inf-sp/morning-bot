"""«Проверить поездку» под «Планом на завтра»: погода, праздник, события и что открылось в этом месяце."""
import os
from datetime import date, datetime

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import city_check
import config
from ui import myday as myday_ui

FOUND = {"name": "Amsterdam", "country": "NL", "country_code": "nl", "latitude": 52.37, "longitude": 4.9}


def test_summary_screen_is_compact_like_the_owner_sample():
    text = myday_ui.city_check({
        "city": "Амстердам", "cc": "NL", "flag": "🇳🇱", "day": date(2026, 12, 6),
        "weather": {"icon": "☁️", "line": "облачно", "lead": "облачно", "low": 7.2, "high": 8.1, "wind": 2, "ice": ""},
        "light": {"rise": "08:34", "set": "16:29", "minutes": 475},
        "warnings": ["Код жёлтый KNMI — ветер, завтра с 10:00 до 18:00"],
        "works": [{"title": "Amsterdam Centraal – Schiphol Airport", "start": date(2026, 12, 6),
                   "end": date(2026, 12, 6), "level": "Меньше поездов."}],
        "holidays": [{"name": "Sinterklaasavond", "about": "Вечер подарков и шуточных стихов."}],
        "concerts": [{"name": "Kehlani", "about": "поп", "start": "2026-12-06", "end": "2026-12-06", "time": "20:00"},
                     {"name": "Fifi Bridgers", "about": "инди-рок", "start": "2026-12-07", "end": "2026-12-07"},
                     {"name": "Rock Fest", "about": "рок", "start": "2026-12-11", "end": "2026-12-13"}],
        "festive": [{"name": "Christmas Village Amsterdam", "about": "огни, шалаши, тёплые напитки",
                     "start": "2026-12-03", "end": "2026-12-27"}],
        "exhibitions": [{"name": "Van Gogh and the Roulins", "about": "портреты семьи почтальона, Van Gogh Museum",
                         "start": "2026-10-03", "end": "2027-01-11"}],
        "openings": [{"name": "Café Noord", "about": "кофейня у воды, выпечка", "start": "2026-12-02",
                      "end": "2026-12-02"}],
    }).text
    assert text.startswith(
        "🇳🇱 Амстердам · Вс, 6 декабря\n\n☁️ Облачно, +7…+8°\n💨 Ветер до 2 м/с\n"
        "🌅 08:34 → 🌇 16:29 · 7 ч 55 мин светлого времени\n⚠️ Код жёлтый KNMI — ветер, завтра с 10:00 до 18:00\n"
        "🚧 Amsterdam Centraal - Schiphol Airport")
    assert "\n🎉 Sinterklaasavond — вечер подарков и шуточных стихов\n\n🎤 Концерты\n" in text
    assert ("• 6 дек · 20:00 · Kehlani · поп\n• 7 дек · Fifi Bridgers · инди-рок\n• 11–13 дек · Rock Fest · рок"
            in text)
    assert "🎄 Праздники\n• до 27 дек · Christmas Village Amsterdam\n   огни, шалаши, тёплые напитки" in text
    assert "🖼️ Выставки\n• до 11 янв · Van Gogh and the Roulins\n" in text
    assert text.endswith("🍽️ Новые места\n• 2 дек · Café Noord\n   кофейня у воды, выпечка")


def test_short_dates():
    day = date(2026, 12, 6)
    assert [myday_ui._short_dates({"start": start, "end": end}, day) for start, end in (
        ("2026-12-06", "2026-12-06"), ("2026-12-03", "2026-12-27"), ("2026-12-11", "2026-12-13"),
        ("2026-12-28", "2027-01-03"))] == ["6 дек", "до 27 дек", "11–13 дек", "28 дек – 3 янв"]


def test_strong_wind_and_ice_in_weather_lines():
    lines = myday_ui._trip_weather({"icon": "🌧️", "line": "x", "lead": "дождь утром", "low": -1, "high": 2,
                                    "wind": 9, "ice": "гололёд утром"})
    assert lines == ["🌧️ Дождь утром, -1…+2° · гололёд утром", "💨 Сильный ветер до 9 м/с"]


def test_nothing_found_is_said_honestly():
    text = myday_ui.city_check({"city": "Hoorn", "cc": "NL", "flag": "🇳🇱", "day": date(2026, 12, 6),
                                "weather": {}, "holidays": []}).text
    assert text.endswith("Концертов, выставок, праздников и новых мест с подтверждённой датой не нашёл.")


def test_abroad_shows_time_and_currency():
    text = myday_ui.city_check({"city": "Kraków", "cc": "PL", "flag": "🇵🇱", "day": date(2026, 12, 6),
                                "hours": 0, "money": {"code": "PLN", "symbol": "zł", "rate": 4.27}}).text
    assert "🕐 Как в Амстердаме\n💶 1 € = 4,27 zł" in text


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
    monkeypatch.setattr(city_check, "_exhibitions", lambda *a: [])
    monkeypatch.setattr(city_check, "_warnings", lambda *a: [])
    monkeypatch.setattr(city_check, "_works", lambda *a: [{"id": "1", "title": "A – B", "start": date(2026, 12, 6),
                                                           "end": date(2026, 12, 7)}])

    def broken(*_a):
        raise RuntimeError("search down")

    monkeypatch.setattr(city_check, "_openings", broken)
    now = datetime(2026, 12, 5, 20, 0, tzinfo=config.TZ)
    result = city_check.collect(FOUND, now)
    assert result["cc"] == "NL" and result["openings"] == [] and result["festive"] == [{"name": "Fair"}]
    assert [h["name"] for h in result["holidays"]] == []  # 6 декабря в NL праздника нет
    assert result["light"]["minutes"] > 400 and result["works"][0]["end"] == date(2026, 12, 7)
    again = city_check.collect(FOUND, now)
    assert calls == ["concerts"]  # второй раз — из кэша
    assert again["works"][0]["end"] == date(2026, 12, 7)  # даты работ из кэша — снова date


def test_my_day_has_plan_button_and_no_week_forecast():
    import myday
    rows = [[b.callback_data for b in row] for row in myday._day_menu_kb().inline_keyboard]
    assert ["plan_tomorrow"] in rows and ["a_w_week"] not in rows


class _Message:
    def __init__(self, bot, text, markup):
        self.bot, self.text, self.markup, self.deleted = bot, text, markup, False

    async def edit_text(self, text, reply_markup=None, **kwargs):
        self.text = text

    async def edit_reply_markup(self, reply_markup=None):
        self.markup = [[b.text for b in row] for row in reply_markup.inline_keyboard] if reply_markup else None

    async def delete(self):
        self.deleted = True


class _Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, reply_markup=None, **kwargs):
        message = _Message(self, text, [[b.text for b in row] for row in reply_markup.inline_keyboard]
                           if reply_markup else None)
        self.sent.append(message)
        return message


def _run_check(monkeypatch, found):
    import asyncio
    import weather_location

    async def geocode(name):
        return found

    monkeypatch.setattr(weather_location, "geocode", geocode)
    monkeypatch.setattr(city_check, "collect", lambda found: {"city": "Амстердам", "cc": "NL", "flag": "🇳🇱",
                                                              "day": date(2026, 12, 6)})
    bot = _Bot()
    asyncio.run(city_check.ask(bot, "1"))
    asyncio.run(city_check.check(bot, "1", "Амстердам"))
    return bot


def test_prompt_moves_below_the_city_with_green_waiting_and_becomes_the_summary(monkeypatch):
    bot = _run_check(monkeypatch, FOUND)
    old, new = bot.sent
    assert old.deleted and new.text.startswith("🇳🇱 Амстердам · Вс, 6 декабря")
    assert new.markup == [["🔍 Смотрю, что завтра в Амстердаме..."]]  # пришёл с зелёной плашкой


def test_unknown_city_asks_again_in_the_same_message(monkeypatch):
    bot = _run_check(monkeypatch, None)
    assert bot.sent[1].text.startswith("Не нашёл такой город")
    assert city_check.store.pending_input.pop("1") == city_check.PENDING
    assert city_check._prompts.pop("1") is bot.sent[1]
