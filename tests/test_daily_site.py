"""Сайт «DM | Daily Manager» (docs/site.md): день собирается из кэшей без сети, отправляется подписанным и только изменившийся."""
import asyncio
import json
from datetime import datetime
from pathlib import Path

import pytest
import requests

import config
import daily_site
import myday
import settings
import util
import vacation
from fakes import RecordingBot
from ui import myday as myday_ui
from ui import site as site_ui

TODAY = "2026-12-22"
FIELDS = {
    "header": "Вт, 22 декабря", "city": "Alkmaar", "country": "Нидерланды", "flag": "🇳🇱", "weather_icon": "🌧️",
    "weather_line": "дождь днём, до +8° · ветер до 9 м/с · золотой час с 15:50 по 16:40, синий до 17:05",
    "air": ("🌿", "Пыльца", "берёза — высокая"),
    "word_line": "De kogel is door de kerk → Решение принято", "word_lang": "nl",
    "quote_text": "Я ищу, я стремлюсь.", "quote_author": "Винсент ван Гог",
    "rail_works": [{"title": "Alkmaar – Uitgeest – Hoorn", "start": None, "end": None, "level": "Меньше поездов."}],
    "holidays": ["Завтра: Kerstavond — сочельник",
                 {"name": "Knus", "url": "https://knus.example/", "time": "11:00–16:00", "place": "Grote Kerk",
                  "about": "тёплый рынок с 40 лавками"}],
    "premiere": {"kind": "movie", "title": "Уличный боец", "genres": "боевик, триллер", "country_label": "🇩🇪 DE",
                 "trailer_url": "https://www.youtube.com/watch?v=1"},
    "event": {"kind": "concert", "name": "Muse", "date": TODAY, "place": "Ziggo Dome", "url": "https://muse.example/"},
    "city_fact": "в Alkmaar живёт 110 000 человек", "bike": "сухо 08:00–13:00, потом дождь",
    "sky": [("🌠", "Сегодня ночью Урсиды · до 10 метеоров в час")],
}
HOURLY = {"time": [f"{TODAY}T{hour:02d}:00" for hour in range(24)], "temperature_2m": [hour / 3 for hour in range(24)],
          "precipitation_probability": [60 if hour > 12 else 10 for hour in range(24)]}


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 22, 10, 30, tzinfo=tz)


@pytest.fixture
def profile(monkeypatch):
    """Профиль в памяти, ключ сайта, готовый «Мой день»; остальные разделы пустые, сеть запрещена."""
    saved = {}
    monkeypatch.setattr(config, "SITE_SECRET", "общий ключ")
    monkeypatch.setattr(config, "SITE_URL", "https://dm.example")
    monkeypatch.setattr(daily_site, "datetime", _Clock)
    monkeypatch.setattr(daily_site.store, "get_profile", lambda cid: dict(saved.get(str(cid)) or {}))
    monkeypatch.setattr(daily_site.store, "mutate_profile", lambda cid, change: saved.__setitem__(
        str(cid), change(dict(saved.get(str(cid)) or {}))[0]))
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    monkeypatch.setattr(daily_site, "_sent", {})
    monkeypatch.setattr(util, "_TTL_CACHE", {})
    monkeypatch.setattr(myday, "_day_fields", {"42": {"date": TODAY, "fields": FIELDS, "hourly": HOURLY}})
    monkeypatch.setattr(daily_site, "_look", lambda _cid: {})
    monkeypatch.setattr(daily_site, "_dish", lambda _cid: {})
    monkeypatch.setattr(daily_site, "_films", lambda _cid: [])
    monkeypatch.setattr(daily_site, "_reads", lambda _cid: "")
    monkeypatch.setattr(requests, "put", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("сеть")))
    return saved


@pytest.fixture
def sent(monkeypatch):
    """Отправленные на сайт запросы; ответ — 204."""
    calls = []

    def put(url, data=None, headers=None, timeout=None):
        calls.append({"url": url, "data": data, "headers": headers})
        answer = requests.Response()
        answer.status_code = 204
        return answer

    monkeypatch.setattr(requests, "put", put)
    return calls


def test_signature_matches_the_site(monkeypatch):
    # Тот же пример проверяет web/worker.test.mjs: разойдутся — вход и отправка сломаются.
    monkeypatch.setattr(config, "SITE_SECRET", "общий ключ")
    assert daily_site.sign("login", "abcdefghijklmnopqrstuv.1800000000") == "lxnG_i6oMHKwx0440Btia77QRcDhgMN9ehxJcySX67s"
    worker_test = (Path(__file__).parent.parent / "web" / "worker.test.mjs").read_text(encoding="utf8")
    assert "lxnG_i6oMHKwx0440Btia77QRcDhgMN9ehxJcySX67s" in worker_test


def test_login_link_hides_the_telegram_id(profile):
    link = daily_site.login_url("164794410", now=1_800_000_000)
    base, _sep, key = link.partition("#k=")
    user, until, signature = key.split(".")
    assert base == "https://dm.example/" and until == "1800000600"
    assert len(user) == 22 and "164794410" not in link
    assert signature == daily_site.sign("login", f"{user}.{until}")
    assert daily_site.user_code("164794410") == user != daily_site.user_code("42")


def test_day_is_built_from_the_summary_without_network(profile):
    day = daily_site.snapshot("42")
    assert day["date"] == TODAY and day["lang"] == "ru" and day["place"] == "Alkmaar, Нидерланды"
    assert day["weather"]["lead"] == "Дождь днём, до\u00a0+8°" and day["weather"]["note"] == "Ветер до 9 м/с."
    assert [hour["h"] for hour in day["weather"]["hours"]] == list(range(7, 23))
    assert day["weather"]["hours"][-1] == {"h": 22, "t": 7, "rain": 60}
    assert day["spans"] == [
        {"kind": "bike", "from": 8, "to": 13, "label": "Сухо для велосипеда"},
        {"kind": "golden", "from": 15.83, "to": 16.67, "label": "Золотой час 15:50–16:40"},
        {"kind": "event", "from": 11, "to": 16, "label": "Knus, 11:00–16:00"},
    ]
    assert day["phrase"] == {"text": "De kogel is door de kerk", "translation": "Решение принято", "lang": "nl"}
    assert day["quote"] == {"text": "Я ищу, я стремлюсь.", "author": "Винсент ван Гог"}
    rows = {row["label"]: row for row in day["more"]}
    assert rows["Поезда"]["text"] == "Alkmaar – Hoorn, меньше поездов"
    assert rows["Пыльца"]["text"] == "Берёза — высокая"
    assert rows["Завтра"]["text"] == "Kerstavond — сочельник"
    assert rows["Сегодня в городе"] == {"label": "Сегодня в городе", "name": "Knus", "url": "https://knus.example/",
                                        "text": "Knus, 11:00–16:00, Grote Kerk. Тёплый рынок с 40 лавками"}
    assert rows["Премьера в кино"]["text"] == "Уличный боец, боевик, триллер, DE"
    assert rows["Премьера в кино"]["name"] == "Уличный боец"  # ссылка — только на названии
    assert rows["Концерт"]["text"].startswith("Muse, 22 декабря") and rows["Концерт"]["url"] == "https://muse.example/"
    assert rows["Небо"]["text"] == "Сегодня ночью Урсиды, до 10 метеоров в час"
    assert rows["Город в цифрах"]["text"] == "В Alkmaar живёт 110 000 человек"
    assert "look" not in day and "dish" not in day and "watch" not in day  # нет данных — нет блока
    assert not any(mark in json.dumps(day, ensure_ascii=False) for mark in ("·", "🎬", "🌠", "164794410"))


def test_sections_come_from_ready_caches(profile, monkeypatch):
    monkeypatch.undo()  # настоящие _look, _dish, _films — только кэши разделов подменены
    import day_menu
    import leisure_hub
    import wardrobe
    monkeypatch.setattr(wardrobe, "_get_cached_look", lambda _cid: {"look_data": {
        "items": [{"name": "Тёмные джинсы", "zone": "Низ"}, {"name": "серая футболка", "zone": "Верх"},
                  {"name": "носки", "zone": "Аксессуары"}], "style_tip": "Подверни рукава."}})
    monkeypatch.setattr(day_menu, "get_cached_day_menu", lambda _cid: {"dishes": {
        "dinner": {"name": "Паста", "original": "Pasta", "minutes": 25, "kcal": 500, "ingredients": ["паста"], "how": "Свари."},
        "breakfast": {"name": "Блины"}}})
    monkeypatch.setattr(settings, "food_meals", lambda _cid: ["breakfast", "lunch", "dinner"])
    monkeypatch.setattr(leisure_hub, "today_data", lambda _cid: {"picks": [
        {"kind": "movie", "name": "Зодиак", "url": "https://y.example/", "meta": ["2007", "драма", ""],
         "runtime": "2 ч 37 мин", "about": "О деле маньяка."}]})
    assert daily_site._look("42") == {"items": ["Серая футболка", "Тёмные джинсы"], "tip": "Подверни рукава."}
    assert daily_site._dish("42") == {"name": "Паста", "note": "Pasta", "minutes": 25, "kcal": 500,
                                      "ingredients": ["паста"], "how": "Свари."}
    assert daily_site._films("42") == [{"kind": "movie", "name": "Зодиак", "meta": "2007, драма, 2 ч 37 мин",
                                        "about": "О деле маньяка.", "url": "https://y.example/"}]


def test_one_broken_section_does_not_break_the_day(profile, monkeypatch):
    monkeypatch.setattr(daily_site, "_look", lambda _cid: 1 / 0)
    monkeypatch.setattr(daily_site, "_films", lambda _cid: [{"name": "Зодиак"}])
    day = daily_site.snapshot("42")
    assert "look" not in day and day["watch"] == [{"name": "Зодиак"}]


def test_past_hours_stay_on_the_ribbon(profile, monkeypatch):
    daily_site.snapshot("42")
    evening = {key: values[18:] for key, values in HOURLY.items()}  # к вечеру прогноз отдаёт часы только с 18
    monkeypatch.setitem(myday._day_fields, "42", {"date": TODAY, "fields": FIELDS, "hourly": evening})
    assert [hour["h"] for hour in daily_site.snapshot("42")["weather"]["hours"]] == list(range(7, 23))
    moved = {**FIELDS, "city": "Utrecht"}  # другой город — часы прежнего не остаются
    monkeypatch.setitem(myday._day_fields, "42", {"date": TODAY, "fields": moved, "hourly": evening})
    assert [hour["h"] for hour in daily_site.snapshot("42")["weather"]["hours"]] == list(range(18, 23))


def test_trip_hours_are_local(profile, monkeypatch):
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(vacation, "local_tz", lambda _cid: ZoneInfo("Africa/Johannesburg"))  # +1 час к Амстердаму зимой
    day = daily_site.snapshot("42")
    assert day["tz"] == "Africa/Johannesburg"
    assert day["weather"]["hours"][0] == {"h": 7, "t": 2, "rain": 10}  # 06:00 по Амстердаму


def test_unavailable_weather_has_no_ribbon(profile, monkeypatch):
    fields = {**FIELDS, "weather_line": "Погода сейчас недоступна — остальная сводка всё равно готова."}
    monkeypatch.setitem(myday._day_fields, "42", {"date": TODAY, "fields": fields, "hourly": {}})
    weather = daily_site.snapshot("42")["weather"]
    assert weather == {"lead": "", "note": "Погода сейчас недоступна — остальная сводка всё равно готова.", "hours": []}


def test_push_is_signed_and_carries_only_a_code(profile, sent):
    profile["42"] = {"site": {"on": True}}
    assert asyncio.run(daily_site.sync("42")) is True
    (call,) = sent
    headers, body = call["headers"], call["data"].decode()
    assert call["url"] == "https://dm.example/api/day"
    assert headers["X-DM-User"] == daily_site.user_code("42")
    assert headers["X-DM-Sign"] == daily_site.sign("day", f"{headers['X-DM-User']}.{headers['X-DM-Time']}\n{body}")
    assert json.loads(body)["place"] == "Alkmaar, Нидерланды" and json.loads(body)["updated"] == int(headers["X-DM-Time"])


def test_unchanged_day_is_not_sent_again_until_half_a_day(profile, sent, monkeypatch):
    profile["42"] = {"site": {"on": True}}
    asyncio.run(daily_site.sync("42"))
    assert asyncio.run(daily_site.sync("42")) is False and len(sent) == 1
    monkeypatch.setitem(myday._day_fields, "42", {"date": TODAY, "fields": {**FIELDS, "city_fact": ""}, "hourly": HOURLY})
    asyncio.run(daily_site.sync("42"))
    assert len(sent) == 2
    digest, moment = daily_site._sent["42"]
    daily_site._sent["42"] = (digest, moment - daily_site.RESEND_SECONDS)  # на сайте день стирается через двое суток
    asyncio.run(daily_site.sync("42"))
    assert len(sent) == 3


def test_simultaneous_pushes_send_the_day_once(profile, sent, monkeypatch):
    import time
    put = requests.put
    monkeypatch.setattr(requests, "put", lambda *a, **k: (time.sleep(0.05), put(*a, **k))[1])
    profile["42"] = {"site": {"on": True}}

    async def both():
        return await asyncio.gather(daily_site.sync("42"), daily_site.sync("42"))

    assert sorted(asyncio.run(both())) == [False, True] and len(sent) == 1


def test_nothing_is_sent_without_consent_key_or_ready_day(profile, sent, monkeypatch):
    assert asyncio.run(daily_site.sync("42")) is False  # сайт из бота не открывали
    profile["42"] = {"site": {"on": True}}
    profile["7"] = {"site": {"on": True}}
    assert asyncio.run(daily_site.sync("7")) is False  # его день ещё не собран — чужой не уходит
    monkeypatch.setattr(config, "SITE_SECRET", "")
    assert asyncio.run(daily_site.sync("42")) is False
    assert sent == []


def test_site_failure_pauses_pushes(profile, monkeypatch):
    calls = []

    def down(*_a, **_k):
        calls.append(1)
        raise requests.ConnectionError("down")

    monkeypatch.setattr(requests, "put", down)
    profile["42"] = {"site": {"on": True}}
    assert asyncio.run(daily_site.sync("42")) is False and asyncio.run(daily_site.sync("42")) is False
    assert calls == [1]


def _site_button(markup):
    return next((b for row in markup.inline_keyboard for b in row if "Открыть сайт" in b.text), None)


def test_first_open_explains_then_settings_link_directly(profile, sent, monkeypatch):
    monkeypatch.setattr(settings.store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    monkeypatch.setattr(settings.store, "learning_is_enabled", lambda _cid: False)
    messages = []

    async def scenario():
        bot = RecordingBot(messages)
        await settings.send_home(bot, "42")
        assert "Сайт: твой день на одном экране — в браузере" in messages[-1]["text"]
        assert _site_button(messages[-1]["reply_markup"]).callback_data == "set_site" and sent == []
        await settings.handle_callback(bot, "42", "set_site")
        await asyncio.gather(*util._BACKGROUND_TASKS)
        assert "без имени и данных Telegram" in messages[-1]["text"]
        assert _site_button(messages[-1]["reply_markup"]).url.startswith("https://dm.example/#k=")
        assert len(sent) == 1  # день ушёл сразу
        await settings.send_home(bot, "42")
        assert _site_button(messages[-1]["reply_markup"]).url.startswith("https://dm.example/#k=")
        await asyncio.gather(*util._BACKGROUND_TASKS)

    asyncio.run(scenario())
    assert len(sent) == 1


def test_no_button_and_old_callback_opens_settings_without_key(profile, monkeypatch):
    monkeypatch.setattr(config, "SITE_SECRET", "")
    monkeypatch.setattr(settings.store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    monkeypatch.setattr(settings.store, "learning_is_enabled", lambda _cid: False)
    messages = []
    asyncio.run(settings.handle_callback(RecordingBot(messages), "42", "set_site"))
    assert messages[-1]["text"].startswith("🎚️ Настройки") and "Сайт" not in messages[-1]["text"]
    assert _site_button(messages[-1]["reply_markup"]) is None


def test_summary_text_is_built_from_the_same_fields(monkeypatch):
    """Поля для сайта — ровно те, из которых собран текст «Моего дня»; сброс посреди сборки их не сохраняет."""
    monkeypatch.setattr(settings, "myday_block_on", lambda _cid, key: key == "bike")
    monkeypatch.setattr(myday.store, "get_settings", lambda _cid: {"city": "Alkmaar", "lat": 1, "lon": 2})
    monkeypatch.setattr(myday.store, "learning_is_enabled", lambda _cid: False)
    monkeypatch.setattr(myday.store, "mutate_profile", lambda *_a: None)
    monkeypatch.setattr(myday, "_day_fields", {})
    monkeypatch.setattr(myday, "_day_generation", {})
    monkeypatch.setattr(myday, "_bike_today", lambda *_a: "сухо 08:00–13:00")
    text, _entities = myday._build_day_text("42")
    today = datetime.now(config.TZ).date().isoformat()
    built = myday.day_fields("42", today)
    assert built["fields"]["bike"] == "сухо 08:00–13:00" and myday_ui.day_summary(**built["fields"]).text == text
    assert myday.day_fields("42", "2020-01-01") is None and myday.day_fields("7", today) is None

    monkeypatch.setattr(myday, "_bike_today", lambda *_a: myday.reset_day_cache("42") or "сухо 08:00–13:00")
    myday._build_day_text("42")
    assert myday.day_fields("42", today) is None


def test_weather_heading_and_spans_are_robust():
    assert site_ui.weather("ясно, до -3°") == {"lead": "Ясно, до\u00a0−3°", "note": ""}
    assert site_ui.weather("")["lead"] == "" and site_ui.spans({}) == [] and site_ui.rows({}) == []
    late = site_ui.spans({"event": {"name": "Muse", "time": "23:30"}})  # вне ленты 7–22 — без отрезка
    assert late == []
