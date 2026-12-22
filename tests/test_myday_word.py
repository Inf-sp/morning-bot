import asyncio
import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import myday
import config
from myday import _day_wind_text
from ui.myday import day_summary


def test_myday_inline_open_builds_a_missing_daily_cache(monkeypatch):
    class Status:
        replaced = None

        async def replace(self, text, **kwargs):
            self.replaced = (text, kwargs)

    monkeypatch.setattr(myday, "_load_day_cache", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(myday, "_build_day_text", lambda *_args, **_kwargs: ("Сводка готова", []))
    monkeypatch.setattr(
        myday,
        "_save_day_cache",
        lambda *_args: {"text": "Сводка готова", "entities": []},
    )
    status = Status()

    asyncio.run(myday.send_plany(object(), "42", status=status))

    assert status.replaced[0] == "Сводка готова"


def test_myday_menu_offers_detailed_day_and_week_weather():
    keyboard = myday._day_menu_kb().inline_keyboard
    callbacks = [button.callback_data for row in keyboard for button in row]

    # «Настроить день» — синяя, над «Главной».
    assert callbacks == ["a_w_full", "a_w_week", "lz_reads", "set_myday", "m_menu"]  # неделя — под полным прогнозом
    assert keyboard[0][0].text == "🗓️ Полный прогноз на сегодня"
    assert keyboard[1][0].text == "🗓️ Погода на неделю"
    assert keyboard[3][0].text == "🎚️ Настроить день"  # план на завтра — внутри


def test_day_summary_keeps_only_compact_weather_block():
    message = day_summary(
        "Вс, 26 июля",
        "Алкмар",
        weather_icon="🌧️",
        weather_line="до +21°C · Дождь днём и вечером · Ветер до 10 м/с",
    )

    assert "🌧️ До +21°C · Дождь днём и вечером · Ветер до 10 м/с" in message.text
    assert "влажност" not in message.text.lower()
    assert "100%" not in message.text


def test_day_wind_text_marks_only_wind_above_ten_as_strong():
    assert _day_wind_text(10) == "ветер до 10 м/с"
    assert _day_wind_text(11) == "сильный ветер до 11 м/с"


def test_myday_skips_language_material_when_learning_is_disabled(monkeypatch):
    monkeypatch.setattr(myday.store, "learning_is_enabled", lambda _cid: False)
    monkeypatch.setattr(myday.learning, "select_daily_material", lambda _cid: (_ for _ in ()).throw(AssertionError("no lookup")))

    assert myday._word_of_day("42") == ("", "")


def test_myday_trainer_line_is_the_phrase_of_the_day(monkeypatch):
    import live_language
    monkeypatch.setattr(myday.store, "learning_is_enabled", lambda _cid: True)
    monkeypatch.setattr(myday.store, "get_profile", lambda _cid: {})
    monkeypatch.setattr(myday.learning, "_active_language_code", lambda _cid: "nl")
    monkeypatch.setattr(live_language, "daily_phrase", lambda _cid, _lang: {
        "text": "Doe maar rustig aan.", "translation": "Не торопись"})

    assert myday._word_of_day("42") == ("Doe maar rustig aan → Не торопись.", "nl")
    monkeypatch.setattr(live_language, "daily_phrase", lambda _cid, _lang: {"text": "Succes!", "translation": "Удачи!"})
    assert myday._word_of_day("42") == ("Succes! → Удачи!", "nl")  # без лишней точки после «!»


def test_day_summary_keeps_capitalized_dictionary_translation_after_arrow():
    message = day_summary(
        "Ср, 15 июля",
        "Алкмар",
        flag="🇳🇱",
        word_line="Slim → Худой, умный.",
        word_lang="nl",
    )

    assert "🧠 Slim → Худой, умный." in message.text
    assert "→ Худой" in message.text


def test_yesterdays_day_cache_never_hides_todays_summary(monkeypatch):
    cid = "myday-new-summary"
    myday._day_cache.pop(cid, None)
    monkeypatch.setattr(myday.store, "get_profile", lambda _cid: {
        "myday_home_cache": {
            "date": "2026-07-27",
            "version": myday._DAY_CACHE_VERSION,
            "text": "Вчерашняя сводка.",
            "entities": [],
            "ts": 0,
        },
    })

    assert myday._load_day_cache(cid, "2026-07-28") is None


def test_daily_literary_quote_is_cached_as_a_book_quote(monkeypatch):
    saved = []
    monkeypatch.setattr(myday.store, "get_settings", lambda _cid: {"cc": "XX"})  # страны нет в списке
    monkeypatch.setattr(myday.store, "get_profile", lambda _cid: {})
    monkeypatch.setattr(myday.store, "get_list", lambda *_args: [])
    monkeypatch.setattr(
        myday.store, "mutate_profile",
        lambda _cid, change: saved.append(change({})[0]),
    )
    monkeypatch.setattr(myday, "_motivating_book_quote", lambda *_args: ({
        "id": "старик и море",
        "quote": "Человека можно уничтожить, но нельзя победить.",
        "src": "Эрнест Хемингуэй",
    }, []))

    quote = myday._daily_literary_quote("42")

    assert quote["quote"] == "Человека можно уничтожить, но нельзя победить."
    assert saved[0]["myday_quote_cache"]["kind"] == "book"
    assert saved[0]["myday_quote_history"] == ["старик и море"]


def test_motivating_quotes_do_not_repeat_before_pool_is_exhausted(monkeypatch):
    monkeypatch.setattr(myday.store, "get_list", lambda *_args: [])
    monkeypatch.setattr(myday.random, "choice", lambda values: values[0])
    first, history = myday._motivating_book_quote("42", [])
    second, _history = myday._motivating_book_quote("42", [first["id"]])

    assert first["id"] != second["id"]
    assert first["id"] not in history


def test_unseen_quote_from_favorite_book_has_priority(monkeypatch):
    monkeypatch.setattr(
        myday.store, "get_list",
        lambda key, _cid: ["Атомные привычки"] if key == config.FAVORITE_BOOKS_KEY else [],
    )
    quote, _history = myday._motivating_book_quote("42", [])

    assert quote["id"] == "атомные привычки"




def test_quote_comes_from_author_of_selected_country_without_repeats(monkeypatch):
    saved = []
    monkeypatch.setattr(myday.store, "get_settings", lambda _cid: {"cc": "za"})  # в отпуске — ЮАР
    monkeypatch.setattr(myday.store, "get_profile", lambda _cid: {"myday_quote_history": ["маленький принц", "ZA:0"]})
    monkeypatch.setattr(myday.store, "mutate_profile", lambda _cid, change: saved.append(change({})[0]))

    quote = myday._daily_literary_quote("42")

    assert quote["src"] == "Нельсон Мандела" and quote["id"] == "ZA:1"  # ZA:0 уже был
    assert saved[0]["myday_quote_cache"]["cc"] == "ZA"
    assert saved[0]["myday_quote_history"] == ["маленький принц", "ZA:0", "ZA:1"]
    # Все цитаты страны показаны — круг начинается заново.
    again, history = myday._country_quote("ZA", ["ZA:0", "ZA:1"])
    assert again["id"] in ("ZA:0", "ZA:1") and history == []


def test_day_summary_drops_the_quote_on_a_busy_day():
    from ui import myday as myday_ui
    calm = myday_ui.day_summary("Пт", "Alkmaar", weather_line="до +15°C", word_line="Doe maar → Не торопись",
                                quote_text="Цитата", quote_author="Автор")
    assert calm.text.endswith("\n\n«Цитата» — Автор")
    busy = myday_ui.day_summary(
        "Пт", "Alkmaar", weather_line="до +15°C", word_line="Doe maar → Не торопись",
        holidays=["Сегодня: Sint Maarten — день святого Мартина", "Сегодня: Lichtjesavond — вечер огней",
                  "Сегодня: Kermis — ярмарка"],
        rail_works=[{"title": "Alkmaar – Uitgeest"}, {"title": "Haarlem – Alkmaar"}],  # одним блоком
        premiere={"kind": "series", "name": "Медведь", "season_number": 5},
        event={"kind": "concert", "name": "Muse", "url": "https://t", "date": "2026-11-28", "place": "Ziggo Dome"},
        vacation={"country": ["🌍 ЮАР · столица Pretoria"]},  # статьи дня в сводке нет — блок страны вместо неё
        city_fact="В Alkmaar живёт 110 000 человек", quote_text="Цитата")
    assert "Цитата" not in busy.text and busy.text.count("\n\n") == 10  # десять строк — без цитаты
    assert "Образ" not in busy.text and "🍳" not in busy.text  # образа и блюда в «Моём дне» нет
    assert "📰" not in busy.text  # статьи — утренней рассылкой, не в сводке
    # Порядок: событие, кино, город в цифрах.
    order = [busy.text.index(part) for part in ("🎫 Muse", "📺 Премьера сериала", "📊 В Alkmaar")]
    assert order == sorted(order)


def test_quote_is_always_last():
    from ui import myday as myday_ui
    text = myday_ui.day_summary("Пт", "Alkmaar", weather_line="до +15°C", city_fact="Факт",
                                quote_text="Цитата").text
    assert text.endswith("\n\n«Цитата»") and text.index("📊") < text.index("«Цитата»")


def test_premiere_line_is_short():
    from ui import myday as myday_ui
    text = myday_ui.day_summary(
        "Ср", "Alkmaar",
        premiere={"kind": "movie", "title": "Билли и мир магии",
                  "genres": "приключения, анимация, семейный, фэнтези, комедия", "country_label": "🇺🇸 USA"}).text
    assert text.endswith("🎬 Премьера в кино · Билли и мир магии · приключения · анимация")  # два жанра, без USA


def test_event_of_day_shows_only_my_artists_concerts(monkeypatch):
    import leisure_events
    from datetime import date as _d
    concert = {"kind": "concert", "name": "Kehlani", "date": "2026-12-06", "end": "2026-12-06", "mine": False}
    fair = {"kind": "city", "name": "Ice skating rink", "date": "2026-12-05", "end": "2027-01-03"}
    monkeypatch.setattr(leisure_events, "feed", lambda cid, parts=(): [concert, fair])
    assert myday._event_of_day("42", _d(2026, 12, 6))["name"] == "Ice skating rink"  # чужой концерт — нет
    monkeypatch.setattr(leisure_events, "feed", lambda cid, parts=(): [concert])
    assert myday._event_of_day("42", _d(2026, 12, 6)) is None
    monkeypatch.setattr(leisure_events, "feed", lambda cid, parts=(): [{**concert, "mine": True}, fair])
    assert myday._event_of_day("42", _d(2026, 12, 6))["name"] == "Kehlani"  # свой — первым


def _day_profile(monkeypatch, text="Утренняя сводка.", ts=0):
    from datetime import datetime
    profile = {"myday_home_cache": {"date": datetime.now(config.TZ).strftime("%Y-%m-%d"),
                                    "version": myday._DAY_CACHE_VERSION, "period": "Ночью",
                                    "text": text, "entities": [], "ts": ts}}

    def mutate(_cid, change):
        updated = change(dict(profile))[0]
        profile.clear()
        profile.update(updated)

    monkeypatch.setattr(myday.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(myday.store, "mutate_profile", mutate)
    return profile


def test_slow_rebuild_shows_saved_summary_at_once_and_refreshes_cache(monkeypatch):
    import time
    cid = "myday-slow"
    myday._day_cache.pop(cid, None)
    profile = _day_profile(monkeypatch)
    monkeypatch.setattr(myday, "_REBUILD_WAIT", 0.05)

    def slow(*_a, **_k):
        time.sleep(0.3)
        return "Свежая сводка.", []

    monkeypatch.setattr(myday, "_build_day_text", slow)

    class Status:
        async def replace(self, text, **_kwargs):
            self.text = text

    status = Status()

    async def run():
        started = time.monotonic()
        await myday.send_plany(object(), cid, status=status)
        assert time.monotonic() - started < 0.25  # не ждём медленную сборку
        await asyncio.gather(*myday._PENDING_REBUILDS)

    asyncio.run(run())
    assert status.text == "Утренняя сводка."
    assert profile["myday_home_cache"]["text"] == "Свежая сводка."  # фоном — к следующему открытию
    myday._day_cache.pop(cid, None)


def test_daytime_refresh_rebuilds_only_old_summary_and_sleeps_at_night(monkeypatch):
    import time
    from datetime import datetime
    cid = "myday-refresh"
    myday._day_cache.pop(cid, None)
    built = []
    monkeypatch.setattr(myday, "_build_day_text", lambda *_a, **_k: built.append(1) or ("Сводка.", []))
    monkeypatch.setattr(myday, "_weather_period", lambda: "Ночью")
    now = datetime.now(config.TZ)
    _day_profile(monkeypatch, ts=time.time())
    assert not asyncio.run(myday.refresh_day_cache(cid, now.replace(hour=9, minute=0)))  # свежая — не трогаем
    myday._day_cache.pop(cid, None)
    _day_profile(monkeypatch, ts=0)
    assert not asyncio.run(myday.refresh_day_cache(cid, now.replace(hour=3, minute=0)))  # ночью — нет
    assert asyncio.run(myday.refresh_day_cache(cid, now.replace(hour=9, minute=0))) and built == [1]
    myday._day_cache.pop(cid, None)


def test_event_of_day_skips_a_city_event_already_shown_under_another_name(monkeypatch):
    import leisure_events
    from datetime import date as _d
    market = {"kind": "city", "name": "Magical Maastricht 2026 – Vrijthof Christmas Market",
              "date": "2026-11-27", "end": "2026-12-27"}
    rink = {"kind": "city", "name": "Ice skating rink", "date": "2026-12-05", "end": "2027-01-03"}
    monkeypatch.setattr(myday.store, "get_settings", lambda _cid: {"city": "Maastricht"})
    shown = ["Сегодня: Magisch Maastricht Vrijthof — зимняя ярмарка"]
    monkeypatch.setattr(leisure_events, "feed", lambda cid, parts=(): [market, rink])
    assert myday._event_of_day("42", _d(2026, 12, 11), shown)["name"] == "Ice skating rink"
    monkeypatch.setattr(leisure_events, "feed", lambda cid, parts=(): [market])
    assert myday._event_of_day("42", _d(2026, 12, 11), shown) is None
    assert myday._event_of_day("42", _d(2026, 12, 11))["name"] == market["name"]  # без строки 🎉 — показываем




def _profile(monkeypatch):
    import myday
    profiles = {}
    monkeypatch.setattr(myday.store, "get_profile", lambda cid: dict(profiles.get(cid, {})))

    def mutate(cid, change):
        profiles[cid], _ = change(dict(profiles.get(cid, {})))
    monkeypatch.setattr(myday.store, "mutate_profile", mutate)
    return profiles


def test_my_day_shows_one_city_event_without_repeats(monkeypatch):
    import myday
    _profile(monkeypatch)
    local = {"name": "Kas van Rouwen & Vieren", "url": "https://k", "start": "2026-12-12", "end": "2026-12-27",
             "time": "", "place": "", "about": "Рождественская программа с развлечениями и ярмаркой в саду"}
    card = {"kind": "city", "name": "Prachtkerst Schaatsbaan", "url": "https://p", "date": "2026-12-12",
            "end": "2027-01-03", "place": "Waagplein, 1811 Alkmaar", "about": "Каток на 400 м² у весов Waag, прокат"}
    holidays, event = myday._city_today(["🎉 Сегодня: Sinterklaas — праздник"], card, "", "42", "2026-12-13")
    assert event is None and holidays[0] == "🎉 Сегодня: Sinterklaas — праздник"
    assert [h["name"] for h in holidays[1:]] == ["Prachtkerst Schaatsbaan"] and holidays[1]["place"] == "Waagplein"
    holidays, event = myday._city_today([local], card, "", "42", "2026-12-13")
    assert event is None and len(holidays) == 1  # одно событие города, не список
    concert = {"kind": "concert", "name": "Muse", "date": "2026-12-13", "end": "2026-12-13", "mine": True}
    holidays, event = myday._city_today([local], concert)  # 🎫 концерт твоего артиста остаётся
    assert event is concert and [h["name"] for h in holidays] == [local["name"]]
    garden = {**local, "place": "Hortus"}
    twin = {**garden, "name": "Kerst in de Hortus", "place": "Hortus, Alkmaar", "time": "12:00–20:00"}  # тот же
    holidays, _event = myday._city_today([garden, twin], None)
    assert len(holidays) == 1 and holidays[0]["time"] == "12:00–20:00"


def test_my_day_city_event_changes_every_day_and_stays_within_a_day(monkeypatch):
    import myday
    _profile(monkeypatch)
    advent = {"name": "De Levende Adventskalender", "url": "https://a", "start": "2026-12-01", "end": "2026-12-24",
              "time": "", "place": "", "about": "Живой календарь на 24 дня"}
    assert myday._city_today([advent], None, "", "42", "2026-12-13")[0] == []  # непонятно, что это, — без него
    houses = {"name": "Alkmaarse Kersthuisjes", "url": "https://h", "start": "2026-12-01", "end": "2026-12-26",
              "time": "", "place": "Waagplein", "about": "Деревянные домики с глинтвейном, сыром и подарками у весов"}
    knus = {"name": "Knus", "url": "https://k", "start": "2026-12-13", "end": "2026-12-13", "time": "11:00–16:00",
            "place": "Grote Kerk", "about": "Тёплый рождественский рынок с 40 лавками мастеров"}
    rink = {"name": "Prachtkerst Schaatsbaan", "url": "https://p", "start": "2026-12-05", "end": "2027-01-03",
            "time": "", "place": "Canadaplein", "about": "Каток на 400 м² под открытым небом, прокат коньков"}
    pool = [advent, houses, knus, rink]

    def shown(day):
        return [h["name"] for h in myday._city_today(pool, None, "", "42", day)[0]]
    assert shown("2026-12-13") == ["Knus"]  # первым — событие только на сегодня, не фон месяца
    assert shown("2026-12-13") == ["Knus"]  # в тот же день — то же
    days = [shown(f"2026-12-{day}") for day in (14, 15, 16)]
    assert sorted(day[0] for day in days[:2]) == ["Alkmaarse Kersthuisjes", "Prachtkerst Schaatsbaan"]
    assert days[2] != days[1]  # после полного круга — не вчерашнее


def test_my_day_shows_today_in_city_in_one_line():
    from ui import myday as myday_ui
    knus = {"name": "Knus", "url": "https://k.example", "start": "2026-12-13", "end": "2026-12-13",
            "time": "11:00–16:00", "place": "Grote Kerk", "about": "Тёплый рынок с 40 лавками мастеров"}
    msg = myday_ui.day_summary("Вс, 13 декабря", "Alkmaar", holidays=["Сегодня: Sinterklaas — праздник", knus])
    assert "🎉 Сегодня в городе: 11:00–16:00 · Grote Kerk · Knus — тёплый рынок с 40 лавками мастеров.\n" in (
        msg.text + "\n")
    assert msg.text.index("Sinterklaas") < msg.text.index("Сегодня в городе")
    bold = [msg.text.encode("utf-16-le")[2 * e.offset:2 * (e.offset + e.length)].decode("utf-16-le")
            for e in msg.entities if e.type == "bold"]
    assert "Сегодня в городе:" in bold and "Knus" in bold
    assert [e.url for e in msg.entities if e.type == "text_link"] == ["https://k.example"]
