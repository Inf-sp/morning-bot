"""Сайт «DM | Daily Manager» (docs/site.md): день собирается из кэшей без сети, отправляется подписанным и только изменившийся."""
import asyncio
import json
import re
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

import config
import daily_site
import myday
import settings
import site_pages
import telegram_runtime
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
TOMORROW = "2026-12-23"
HOURLY = {"time": [f"{day}T{hour:02d}:00" for day in (TODAY, TOMORROW) for hour in range(24)],
          "temperature_2m": [hour / 3 for hour in range(24)] + [-1] * 24,
          "precipitation_probability": [70 if 12 <= hour < 18 else 10 for hour in range(24)] + [10] * 24,
          "precipitation": [1 if 12 <= hour < 18 else 0 for hour in range(24)] + [0] * 24,
          "windspeed_10m": [4] * 48, "cloudcover": [90] * 18 + [10] * 30}
DAILY = {"time": [TODAY, TOMORROW], "weathercode": [61, 1]}
BUILT = {"date": TODAY, "fields": FIELDS, "hourly": HOURLY, "daily": DAILY}
MORNING = {"name": "Утро", "to": 12, "icon": "cloud", "t": 4, "text": "сухо"}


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
    monkeypatch.setattr(myday, "_day_fields", {"42": BUILT})
    monkeypatch.setattr(daily_site, "_look", lambda _cid: {})
    monkeypatch.setattr(daily_site, "_dish", lambda _cid: {})
    monkeypatch.setattr(daily_site, "_films", lambda _cid: [])
    monkeypatch.setattr(daily_site, "_reads", lambda _cid: "")
    monkeypatch.setattr(site_pages, "build", lambda _cid: {"kitchen": {"tomorrow": "Японская"}})
    monkeypatch.setattr(site_pages, "warm_pictures", lambda _cid: None)
    for method in ("put", "post"):
        monkeypatch.setattr(requests, method, lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("сеть")))
    return saved


@pytest.fixture
def sent(monkeypatch):
    """Отправленные на сайт запросы; ответ — 204."""
    calls = []

    def answer(url, data=None, headers=None, timeout=None):
        calls.append({"url": url, "data": data, "headers": headers})
        done = requests.Response()
        done.status_code = 204
        return done

    monkeypatch.setattr(requests, "put", answer)
    monkeypatch.setattr(requests, "post", answer)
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
    worker = (Path(__file__).parent.parent / "web" / "worker.js").read_text(encoding="utf8")
    assert f"const LINK_TTL = {daily_site.LINK_SECONDS};" in worker  # по нему сайт узнаёт, когда ссылка выдана
    assert daily_site.user_code("164794410") == user != daily_site.user_code("42")


def test_day_is_built_from_the_summary_without_network(profile):
    day = daily_site.snapshot("42")
    assert day["date"] == TODAY and day["lang"] == "ru" and day["place"] == "Alkmaar, Нидерланды"
    assert day["weather"]["lead"] == "Дождь днём, до\u00a0+8°" and day["weather"]["note"] == "Ветер до 9 м/с."
    assert day["weather"]["hours"][10] == {"h": 10, "t": 3} and len(day["weather"]["hours"]) == 24
    assert day["weather"]["parts"] == [
        MORNING, {"name": "День", "to": 18, "icon": "rain", "t": 6, "text": "дождь 70%"},
        {"name": "Вечер", "to": 24, "icon": "moon", "t": 8, "text": "сухо"},  # ясный вечер — луна, не туча
        {"name": "Ночь", "to": 32, "icon": "moon", "t": -1, "text": "сухо"},  # мороз без снега — не снежинка
    ]
    assert day["facts"] == [
        {"label": "Сухо для велосипеда", "time": "08:00–13:00"}, {"label": "Knus", "time": "11:00–16:00"},
        {"label": "Золотой час", "time": "15:50–16:40"}]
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


def test_past_part_of_the_day_is_remembered(profile, monkeypatch):
    """Днём прогноз утра уже не отдаёт: на сайте остаётся утро, каким оно было; начатая часть дня прошлое не переписывает."""
    morning = daily_site.snapshot("42")["weather"]["parts"]
    saved = dict(profile["42"]["site"])
    evening = {key: values[18:] for key, values in HOURLY.items()}
    monkeypatch.setitem(myday._day_fields, "42", {**BUILT, "hourly": evening})
    monkeypatch.setattr(_Clock, "now", classmethod(lambda cls, tz=None: cls(2026, 12, 22, 19, 30, tzinfo=tz)))
    assert daily_site.snapshot("42")["weather"]["parts"] == morning
    assert profile["42"]["site"] == saved  # ничего нового — профиль не переписан
    moved = {**FIELDS, "city": "Utrecht"}  # другой город — утро прежнего не остаётся
    monkeypatch.setitem(myday._day_fields, "42", {**BUILT, "fields": moved, "hourly": evening})
    assert [part["name"] for part in daily_site.snapshot("42")["weather"]["parts"]] == ["Вечер", "Ночь"]


def test_old_ribbon_hours_leave_the_profile(profile):
    profile["42"] = {"site": {"on": True, "day": "2026-12-21 Alkmaar", "hours": [{"h": 7}]}}
    daily_site.snapshot("42")
    assert set(profile["42"]["site"]) == {"on", "day", "parts"} and profile["42"]["site"]["on"] is True


def test_part_of_the_day_names_the_weather():
    def part(label="Днём", icon="☁️", wet=False, sky="cloudy", **more):
        found = site_ui.part({"label": label, "icon": icon, "tmax": 1, "rain": 60, "winds": [5, 14], **more}, wet, sky)
        return found["icon"], found["text"]
    assert part(icon="❄️", wet=True) == ("snow", "снег 60%") and part(icon="🌩️", wet=True) == ("storm", "дождь 60%")
    assert part(icon="💨") == ("wind", "ветер до 14 м/с") and part(fog=True) == ("fog", "туман")
    assert part(sky="sunny") == ("sun", "сухо") and part(sky="partly") == ("partly", "сухо")
    assert part("Вечером", sky="partly") == ("moon", "сухо") and part("Ночью") == ("cloud", "сухо")


def test_trip_hours_are_local(profile, monkeypatch):
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(vacation, "local_tz", lambda _cid: ZoneInfo("Africa/Johannesburg"))  # +1 час к Амстердаму зимой
    day = daily_site.snapshot("42")
    assert day["tz"] == "Africa/Johannesburg"
    assert day["weather"]["hours"][0] == {"h": 1, "t": 0} and day["weather"]["hours"][6] == {"h": 7, "t": 2}


def test_unavailable_weather_is_one_line(profile, monkeypatch):
    fields = {**FIELDS, "weather_line": "Погода сейчас недоступна — остальная сводка всё равно готова."}
    monkeypatch.setitem(myday._day_fields, "42", {"date": TODAY, "fields": fields, "hourly": {}, "daily": {}})
    assert daily_site.snapshot("42")["weather"] == {"note": "Погода сейчас недоступна — остальная сводка всё равно готова."}
    monkeypatch.setitem(myday._day_fields, "42", {**BUILT, "fields": {**FIELDS, "weather_line": ""}})  # блок отключён
    assert "weather" not in daily_site.snapshot("42")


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
    monkeypatch.setitem(myday._day_fields, "42", {**BUILT, "fields": {**FIELDS, "city_fact": ""}})
    asyncio.run(daily_site.sync("42"))
    assert len(sent) == 2
    digest, moment = daily_site._sent["42", "day"]
    daily_site._sent["42", "day"] = (digest, moment - daily_site.RESEND_SECONDS)  # на сайте день стирается через двое суток
    asyncio.run(daily_site.sync("42"))
    assert len(sent) == 3


def test_pages_go_only_after_the_screen_named_them(profile, sent, monkeypatch):
    """Прежнее согласие — только на день: шкаф и словарь уходят, когда экран «Сайт» назвал их; без изменений — не уходят."""
    profile["42"] = {"site": {"on": True}}
    asyncio.run(daily_site.sync("42"))
    assert [call["url"] for call in sent] == ["https://dm.example/api/day"]
    profile["42"] = {"site": {"on": daily_site.CONSENT}}
    assert asyncio.run(daily_site.sync("42")) is True and asyncio.run(daily_site.sync("42")) is False
    (pages,) = sent[1:]
    headers, body = pages["headers"], pages["data"].decode()
    assert pages["url"] == "https://dm.example/api/pages" and json.loads(body)["kitchen"] == {"tomorrow": "Японская"}
    assert headers["X-DM-Sign"] == daily_site.sign("pages", f"{headers['X-DM-User']}.{headers['X-DM-Time']}\n{body}")
    monkeypatch.setattr(site_pages, "build", lambda _cid: {"kitchen": {"tomorrow": "Тайская"}})
    asyncio.run(daily_site.sync("42"))
    assert [call["url"] for call in sent[2:]] == ["https://dm.example/api/pages"]  # день прежний — ушли только разделы


def test_pictures_are_searched_only_for_those_who_agreed(profile, sent, monkeypatch):
    """Ночной сбор — только у тех, кому экран «Сайт» назвал фильмотеку и артистов; потом разделы уходят ещё раз."""
    import bot
    searched = []
    monkeypatch.setattr(site_pages, "warm_pictures", searched.append)
    monkeypatch.setattr(bot.access, "get_allowed_cids", lambda: ["1", "42", "7"])
    profile |= {"1": {}, "42": {"site": {"on": daily_site.CONSENT}}, "7": {"site": {"on": True}}}
    asyncio.run(bot.job_site_pictures(None))
    assert searched == ["42"] and [call["url"].rsplit("/", 1)[-1] for call in sent] == ["day", "pages"]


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
    return next((b for row in markup.inline_keyboard for b in row if "Открыть в Telegram" in b.text), None)


_WAY_IN = "«Меню» слева от поля ввода, «Открыть сайт»"  # «в меню» — непонятно: меню есть и на «Главной», сайта там нет


def test_site_opens_from_the_command_menu_not_from_settings(profile, sent, monkeypatch):
    """В Настройках про сайт ничего: ни строки, ни кнопки, ни отправки дня. Кнопка из старого сообщения открывает экран «Сайт»."""
    monkeypatch.setattr(settings.store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    monkeypatch.setattr(settings.store, "learning_is_enabled", lambda _cid: False)
    profile["42"] = {"site": {"on": daily_site.CONSENT}}
    messages = []

    async def scenario():
        bot = RecordingBot(messages)
        await settings.send_home(bot, "42")
        await asyncio.gather(*util._BACKGROUND_TASKS)
        assert "Сайт" not in messages[-1]["text"] and _site_button(messages[-1]["reply_markup"]) is None and sent == []
        await settings.handle_callback(bot, "42", "set_site")
        await asyncio.gather(*util._BACKGROUND_TASKS)

    asyncio.run(scenario())
    markup = messages[-1]["reply_markup"]
    assert _site_button(markup).web_app.url.startswith("https://dm.example/#k=")
    assert [b.callback_data for b in markup.inline_keyboard[-1]] == ["m_menu"]  # «Назад» вела бы в Настройки, где сайта нет
    assert [call["url"].rsplit("/", 1)[-1] for call in sent] == ["day", "pages"]
    hints = (Path(site_pages.__file__).parent / "web/public/ui.js").read_text(encoding="utf-8")
    assert "Настройки, «Открыть сайт»" not in hints
    for name in ("consent", "stale"):  # кнопка из старого сообщения откроет ту же устаревшую ссылку — зовём за новой
        assert _WAY_IN in re.search(rf'^  {name}: "(.+)",$', hints, re.M)[1]


def test_site_opens_inside_telegram_or_in_the_browser(profile, sent):
    """Окно Telegram и браузер — с одним ключом входа; после обработки кнопок окно остаётся окном, порядок — как написан."""
    messages = []

    async def scenario():
        await daily_site.send_screen(RecordingBot(messages), "42")
        await asyncio.gather(*util._BACKGROUND_TASKS)

    asyncio.run(scenario())
    markup = messages[-1]["reply_markup"]
    rows = telegram_runtime._enhance_markup(markup)["inline_keyboard"]
    assert [[button["text"] for button in row] for row in rows] == [
        ["Открыть в Telegram"], ["Открыть в браузере"], ["Отключить сайт"], ["Главная"]]
    window, browser = rows[0][0], rows[1][0]
    assert window["web_app"]["url"] == browser["url"] and browser["url"].startswith("https://dm.example/#k=")
    assert "url" not in window and "web_app" not in browser


def _callbacks(message):
    return [button.callback_data for row in message["reply_markup"].inline_keyboard for button in row if button.callback_data]


def test_switching_off_erases_the_site_until_it_is_opened_again(profile, sent):
    """«Отключить сайт»: согласие снято, сайт стирает данные и входы. «Открыть сайт» включает всё обратно."""
    profile["42"] = {"city": "Alkmaar", "site": {"on": daily_site.CONSENT}}
    messages, bot = [], RecordingBot([])
    bot.sent = messages

    async def scenario():
        await daily_site.send_screen(bot, "42")
        await asyncio.gather(*util._BACKGROUND_TASKS)
        assert _callbacks(messages[-1]) == ["set_siteoff", "m_menu"] and len(sent) == 2
        await settings.handle_callback(bot, "42", "set_siteoff")
        assert await daily_site.sync("42") is False  # согласия нет — ничего не уходит

    asyncio.run(scenario())
    headers = sent[2]["headers"]
    assert sent[2]["url"] == "https://dm.example/api/off" and len(sent) == 3
    assert headers["X-DM-Sign"] == daily_site.sign("off", f"{daily_site.user_code('42')}.{headers['X-DM-Time']}\n")
    assert profile["42"] == {"city": "Alkmaar"}
    assert messages[-1]["text"].startswith("✅ Сайт отключён\n") and "всех устройствах" in messages[-1]["text"]
    assert "в боте всё на месте" in messages[-1]["text"] and _WAY_IN in messages[-1]["text"]
    assert _callbacks(messages[-1]) == ["m_menu"] and _site_button(messages[-1]["reply_markup"]) is None

    async def again():
        await daily_site.send_screen(bot, "42")
        await asyncio.gather(*util._BACKGROUND_TASKS)

    asyncio.run(again())  # день тот же, но на сайте его уже нет — уходит ещё раз
    assert "словарь" in messages[-1]["text"]
    assert [call["url"].rsplit("/", 1)[-1] for call in sent[3:]] == ["day", "pages"]


def test_site_that_does_not_answer_is_not_called_erased(profile, monkeypatch):
    def down(*_a, **_k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(requests, "post", down)
    profile["42"] = {"site": {"on": daily_site.CONSENT}}
    messages = []
    asyncio.run(settings.handle_callback(RecordingBot(messages), "42", "set_siteoff"))
    assert "site" not in profile["42"]  # новое туда всё равно больше не уходит
    assert "Не получилось" in messages[-1]["text"] and "двое суток" in messages[-1]["text"] and "✅" not in messages[-1]["text"]
    assert _callbacks(messages[-1]) == ["set_siteoff", "m_menu"]  # можно попробовать ещё раз


def test_push_that_waited_is_dropped_when_the_site_is_off(profile, sent):
    """Отправка ждала своей очереди, а сайт за это время отключили — день не ложится обратно."""
    profile["42"] = {"site": {"on": daily_site.CONSENT}}

    async def scenario():
        lock = daily_site._locks.setdefault("42", threading.Lock())
        with lock:
            push = asyncio.create_task(daily_site.sync("42"))
            await asyncio.sleep(0.05)
            profile["42"] = {}
        return await push

    assert asyncio.run(scenario()) is False and sent == []


def test_deleted_user_disappears_from_the_site(profile, sent, monkeypatch):
    """Удаление человека стирает его и на сайте; стёртый профиль при этом не появляется заново."""
    import admin
    monkeypatch.setattr(admin.access, "is_owner", lambda cid: cid == "1")
    monkeypatch.setattr(admin.access, "revoke_user", lambda _cid: None)
    monkeypatch.setattr(admin.store, "purge_user", lambda cid: profile.pop(cid))

    async def listing(*_a, **_k):
        return None

    monkeypatch.setattr(admin, "send_user_delete_list", listing)
    profile["42"] = {"site": {"on": daily_site.CONSENT}}

    async def scenario():
        await admin.do_user_delete(None, "1", "42")
        await asyncio.gather(*util._BACKGROUND_TASKS)

    asyncio.run(scenario())
    assert [call["url"] for call in sent] == ["https://dm.example/api/off"] and profile == {}


def test_side_menu_has_the_site_between_menu_and_settings(profile, monkeypatch):
    import bot
    assert [(c.command, c.description) for c in bot._commands()] == [
        ("menu", "Главное меню"), ("site", "Открыть сайт"), ("settings", "Настройки")]
    assert [c.command for c in bot._commands(owner=True)] == ["menu", "site", "settings", "admin"]
    monkeypatch.setattr(config, "SITE_SECRET", "")  # сайт не подключён — пункта нет
    assert [c.command for c in bot._commands()] == ["menu", "settings"]


@pytest.mark.parametrize("before", [{}, {"site": {"on": True}}])
def test_site_command_explains_once_then_only_the_link(profile, sent, monkeypatch, before):
    """Пункт бокового меню: сообщение с кнопкой входа; что уходит на сайт — в первый раз и когда стало уходить больше (раньше
    назван был только день)."""
    import bot
    messages, update = [], SimpleNamespace(effective_chat=SimpleNamespace(id=42))

    async def scenario():
        context = SimpleNamespace(bot=RecordingBot(messages))
        await bot.site_command(update, context)
        await bot.site_command(update, context)
        await asyncio.gather(*util._BACKGROUND_TASKS)

    profile["42"] = before
    asyncio.run(scenario())
    first, second = messages
    for part in ("шкаф", "продукты", "словарь", "фильмотека", "концерты", "без имени и данных Telegram", "10 минут"):
        assert part in first["text"]
    assert second["text"].startswith("🖥 Сайт") and "фильмотека" not in second["text"] and "10 минут" in second["text"]
    for message in messages:  # ссылки на экране не видно, есть кнопки: о них и речь
        assert "Не пересылай это сообщение" in message["text"] and "сылка" not in message["text"]
    assert all(_site_button(m["reply_markup"]).web_app.url.startswith("https://dm.example/#k=") for m in messages)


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


def test_weather_heading_and_facts_are_robust():
    assert site_ui.weather("ясно, до -3°") == {"lead": "Ясно, до\u00a0−3°", "note": ""}
    assert site_ui.weather("")["lead"] == "" and site_ui.facts({}) == [] and site_ui.rows({}) == []
    assert site_ui.facts({"event": {"name": "Muse", "time": "23:30"}, "bike": "сухо 9:00–13:00"}) == [
        {"label": "Сухо для велосипеда", "time": "9:00–13:00"}, {"label": "Muse", "time": "23:30"}]
    assert site_ui.facts({"event": {"name": "Muse", "time": ""}}) == []  # без времени — в «Ещё сегодня»


def test_site_icons_share_one_frame_and_two_colours():
    """Иконки — из одного набора: общий кадр, погода только винная и жёлтая, у каждого значка погоды есть файл."""
    folder = Path("web/public/icons")
    sky = {name: (folder / f"sky-{name}.svg").read_text(encoding="utf8")
           for name in ("sun", "partly", "cloud", "rain", "snow", "storm", "fog", "wind", "moon")}
    sections = {name: (folder / f"{name}.svg").read_text(encoding="utf8")
                for name in ("today", "wardrobe", "kitchen", "learning", "leisure")}
    for name, icon in {**sky, **sections}.items():
        assert re.search(r'viewBox="-?\d+ -\d+ 908 908"', icon), name
    assert {colour for icon in sky.values() for colour in re.findall(r'fill="([^"]+)"', icon)} == {"#3D0820", "#FFC94D"}
    assert not any("fill=" in icon for icon in sections.values())  # цвет задаёт страница
