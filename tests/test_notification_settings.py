import asyncio
import os
from types import SimpleNamespace

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import bot
import settings


def _settings(monkeypatch, saved):
    monkeypatch.setattr(settings, "get", lambda _cid, key, default=None: saved.get(key, default))
    monkeypatch.setattr(settings, "set_", lambda _cid, key, value: saved.__setitem__(key, value))
    monkeypatch.setattr(settings.store, "get_settings", lambda _cid: {"cc": "NL"})


def test_notification_time_defaults_and_only_known_slots(monkeypatch):
    saved = {"notif_time_daily_words": "08:00", "notif_time_evening_weather": "03:00"}
    _settings(monkeypatch, saved)

    assert settings.notif_time("42", "daily_words") == "08:00"
    assert settings.notif_time("42", "evening_weather") == "20:00"  # неизвестное значение — по умолчанию
    assert settings.user_notif_label("42", "weekend_events") == "Концерты недели · пт 10:00"
    assert settings.user_notif_label("42", "ns_disruptions") == "Поезда NS · при сбое"


def test_job_slot_sends_only_to_users_who_chose_it(monkeypatch):
    saved = {"notif_time_daily_words": "08:00"}
    _settings(monkeypatch, saved)
    context = SimpleNamespace(job=SimpleNamespace(data="08:00"))

    assert bot._slot_due(context, "42", "daily_words")
    assert not bot._slot_due(SimpleNamespace(job=SimpleNamespace(data="11:00")), "42", "daily_words")
    assert bot._slot_due(SimpleNamespace(job=None), "42", "daily_words")  # ручной запуск — без фильтра


def test_every_time_option_has_a_scheduled_job(monkeypatch):
    monkeypatch.setattr(bot.config, "TELEGRAM_TOKEN", "123456:TESTTOKEN")
    names = {job.name for job in bot._build_application().job_queue.jobs()}

    for kind, (_default, options) in settings.NOTIF_TIMES.items():
        if kind == "trip_day":  # по местному времени поездки — одна задача каждые 15 минут
            assert "trip_day_repeating" in names
            continue
        if kind == "holidays":  # снята: праздники и концерты завтра — в «Плане на завтра», задания нет
            assert not any(name.startswith("holidays_") for name in names)
            continue
        for slot in options:
            assert f"{kind}_{slot.replace(':', '')}" in names


def test_notification_screen_toggles_and_picks_time(monkeypatch):
    saved = {}
    _settings(monkeypatch, saved)
    shown = []

    async def show(_bot, _cid, msg, reply_markup=None, query=None):
        shown.append((msg.text, [[b.text for b in row] for row in reply_markup.inline_keyboard],
                      [[b.callback_data for b in row] for row in reply_markup.inline_keyboard]))

    monkeypatch.setattr(settings.rich_delivery, "show", show)

    asyncio.run(settings.handle_callback(None, "42", "set_notiftime_evening_weather_1800"))
    asyncio.run(settings.handle_callback(None, "42", "set_notiftgl_evening_weather"))

    assert saved["notif_time_evening_weather"] == "18:00" and saved["notif_evening_weather"] is True
    text, labels, callbacks = shown[-1]
    assert text.startswith("🔔 План на завтра · 18:00")
    # «План на завтра» — только вечер: строки частей дня нет, сразу часы по 3 в ряд.
    assert labels[:3] == [["✅ Присылать"], ["□ 17:00", "✅ 18:00", "□ 19:00"], ["□ 20:00", "□ 21:00", "□ 22:00"]]
    assert callbacks[-1] == ["set_notif", "m_menu"]


def test_time_is_picked_by_part_of_day_then_hour(monkeypatch):
    saved = {"notif_time_daily_words": "14:00"}
    _settings(monkeypatch, saved)
    shown = []

    async def show(_bot, _cid, msg, reply_markup=None, query=None):
        shown.append([[(b.text, b.callback_data) for b in row] for row in reply_markup.inline_keyboard])

    monkeypatch.setattr(settings.rich_delivery, "show", show)

    asyncio.run(settings.handle_callback(None, "42", "set_notifopen_daily_words"))
    rows = shown[-1]
    assert [text for text, _cb in rows[1]] == ["□ Утром", "✅ Днём", "□ Вечером"]
    assert rows[1][0][1] == "set_notifper_daily_words_m"
    assert [text for row in rows[2:4] for text, _cb in row] == ["□ 12:00", "□ 13:00", "✅ 14:00", "□ 15:00", "□ 16:00"]

    asyncio.run(settings.handle_callback(None, "42", "set_notifper_daily_words_m"))  # часть дня — время не меняет
    rows = shown[-1]
    assert saved["notif_time_daily_words"] == "14:00"
    assert [text for text, _cb in rows[1]] == ["✅ Утром", "□ Днём", "□ Вечером"]
    assert [text for row in rows[2:4] for text, _cb in row] == ["□ 07:00", "□ 08:00", "□ 09:00", "□ 10:00", "□ 11:00"]

    asyncio.run(settings.handle_callback(None, "42", "set_notiftime_daily_words_0800"))
    assert saved["notif_time_daily_words"] == "08:00"
    assert ("✅ 08:00", "set_notiftime_daily_words_0800") in shown[-1][2]


def test_old_saved_times_stay_valid():
    old = {"weather_warn": ("07:00", "09:00"), "daily_words": ("08:00", "11:00", "14:00", "18:00"),
           "evening_weather": ("18:00", "21:00"), "seasons": ("10:00", "18:00"),
           "trip_day": ("08:00", "10:00")}
    for kind, slots in old.items():
        assert set(slots) <= set(settings.NOTIF_TIMES[kind][1])


def test_next_notification_line(monkeypatch):
    from datetime import datetime
    saved = {"notif_evening_weather": True, "notif_daily_words": False,
             "notif_weekend_events": True, "notif_journal": False}  # журнал — в test_style_journal
    _settings(monkeypatch, saved)
    thursday_evening = datetime(2026, 10, 8, 20, 0, tzinfo=settings.config.TZ)
    thursday_noon = datetime(2026, 10, 8, 12, 0, tzinfo=settings.config.TZ)

    assert settings.next_notification("42", thursday_noon) == "Следующая: План на завтра сегодня в 20:00"
    assert settings.next_notification("42", thursday_evening) == "Следующая: Концерты недели завтра в 10:00"
    saved.update(notif_evening_weather=False)
    wednesday_morning = datetime(2026, 10, 7, 8, 0, tzinfo=settings.config.TZ)
    # Анонсы концертов — по поводу; «следующая» обещает только пятничный обзор, а не «сегодня в 10:00».
    assert settings.next_notification("42", wednesday_morning) == "Следующая: Концерты недели в пятницу в 10:00"
    saved.update(notif_weekend_events=False)
    assert settings.next_notification("42", thursday_noon) == ""


def test_settings_summary_line(monkeypatch):
    saved = {"notif_evening_weather": True, "notif_daily_words": True, "notif_weather_warn": False,
             "notif_ns_disruptions": False, "notif_weekend_events": False,
             "cuisines": ["italian", "georgian"]}
    _settings(monkeypatch, saved)

    # + «Праздники и мероприятия», «Новые сезоны» и «Журнал недели» по умолчанию; праздники накануне — теперь в «Плане на завтра»
    assert settings.settings_summary("42").startswith("5 включено · следующая — ")
    saved["notif_week_holidays"] = False
    assert settings.settings_summary("42").startswith("4 включено · следующая — ")


def test_myday_blocks_toggle_and_reset_day_cache(monkeypatch):
    import myday
    saved, resets = {}, []
    _settings(monkeypatch, saved)
    monkeypatch.setattr(myday, "reset_day_cache", resets.append)

    async def show(*_a, **_k):
        return None

    monkeypatch.setattr(settings.rich_delivery, "show", show)

    asyncio.run(settings.handle_callback(None, "42", "set_mydaytgl_quote"))
    assert not settings.myday_block_on("42", "quote") and settings.myday_block_on("42", "weather")
    asyncio.run(settings.handle_callback(None, "42", "set_mydaytgl_quote"))
    assert settings.myday_block_on("42", "quote") and resets == ["42", "42"]


def test_myday_skips_disabled_blocks_without_preparing_them(monkeypatch):
    import myday
    import weather

    monkeypatch.setattr(settings, "myday_block_on", lambda _cid, key: key not in ("weather", "quote"))
    monkeypatch.setattr(myday.store, "get_settings", lambda _cid: {"city": "Alkmaar", "lat": 1, "lon": 2})
    monkeypatch.setattr(weather, "fetch_weather", lambda *_a: (_ for _ in ()).throw(AssertionError("weather off")))
    monkeypatch.setattr(myday, "_daily_literary_quote", lambda _cid: (_ for _ in ()).throw(AssertionError("off")))
    monkeypatch.setattr(myday.store, "learning_is_enabled", lambda _cid: False)
    monkeypatch.setattr(myday, "_movie_rebus_of_day", lambda _day: {})
    monkeypatch.setattr(myday, "_rail_works", lambda _cid: [])
    monkeypatch.setattr(myday, "_holidays", lambda _s, _cid=None: [])
    import wardrobe

    text, _entities = myday._build_day_text("42")

    assert "Погода" not in text and "©" not in text


def test_trip_day_comes_at_8_local_time_once_a_day(monkeypatch):
    import asyncio
    from datetime import datetime as real_datetime
    from zoneinfo import ZoneInfo
    import vacation

    saved = {}
    _settings(monkeypatch, saved)
    monkeypatch.setattr(bot.access, "get_allowed_cids", lambda: ["42"])
    monkeypatch.setattr(settings, "notification_available", lambda _cid, _kind: True)
    monkeypatch.setattr(vacation, "local_tz", lambda _cid: ZoneInfo("Africa/Johannesburg"))
    sent = []

    async def send(_bot, cid, kind):
        sent.append((cid, kind))

    monkeypatch.setattr(settings, "send_scheduled_notification", send)
    clock = {"now": real_datetime(2026, 10, 28, 6, 0, tzinfo=ZoneInfo("UTC"))}  # 08:00 в Кейптауне, 07:00 в Амстердаме

    class FakeDatetime(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"].astimezone(tz) if tz else clock["now"]

    monkeypatch.setattr(bot, "datetime", FakeDatetime)
    context = type("C", (), {"bot": object()})()
    asyncio.run(bot.job_trip_day(context))
    asyncio.run(bot.job_trip_day(context))  # следующая проверка через 15 минут — без повтора
    assert sent == [("42", "trip_day")]
    clock["now"] = real_datetime(2026, 10, 29, 5, 0, tzinfo=ZoneInfo("UTC"))  # 07:00 в Кейптауне — рано
    asyncio.run(bot.job_trip_day(context))
    assert len(sent) == 1


def test_week_holidays_digest_has_holidays_with_about_and_city_events(monkeypatch):
    import asyncio
    from datetime import date, datetime
    import local_events
    import public_holidays

    holidays = public_holidays.week_holidays.__wrapped__ if hasattr(public_holidays.week_holidays, "__wrapped__") \
        else public_holidays.week_holidays
    monkeypatch.setattr(public_holidays, "holidays_between", lambda *_a: [])
    found = holidays("NL", date(2026, 11, 9), date(2026, 11, 15))
    assert found == [{"date": "2026-11-11", "name": "Sint-Maarten",
                      "about": "дети с фонариками ходят по домам, поют и получают сладости"}]
    assert holidays("DE", date(2026, 11, 9), date(2026, 11, 15)) == []  # традиции — только для Нидерландов
    assert public_holidays._nth_weekday(2026, 9, 1, 3) == date(2026, 9, 15)  # Prinsjesdag — 3-й вторник сентября

    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)

    class Monday(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 9, 10, tzinfo=tz)

    import datetime as dt_module
    monkeypatch.setattr(dt_module, "datetime", Monday)
    monkeypatch.setattr(settings.store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    monkeypatch.setattr(local_events, "agenda", lambda _cid, _s, _e, fetch=True: [
        {"name": "Filmfestival Alkmaar", "about": "", "start": "2026-11-03", "end": "2026-11-10", "url": "",
         "section": "culture"},
        {"name": "Sinterklaasintocht Alkmaar", "about": "прибытие Синтерклааса", "start": "2026-11-14",
         "end": "2026-11-14", "url": "https://inalkmaar.nl/sint", "section": "season", "place": "Waagplein",
         "free": True}])
    asyncio.run(settings.send_week_holidays(Bot(), "42"))
    assert sent[0]["text"] == (
        "🎉 Праздники и мероприятия · Alkmaar · 9–15 ноября\n\n"
        "Праздники:\n• 11 ноября · Sint-Maarten — дети с фонариками ходят по домам, поют и получают сладости\n\n"
        "Зима и праздники сезона:\n• 14 ноября · Waagplein · Sinterklaasintocht Alkmaar — прибытие Синтерклааса · "
        "бесплатно\n\n"
        "Концерты и культура:\n• 3–10 ноября · Filmfestival Alkmaar\n\n"
        "Бесплатных событий · 1")  # та же афиша по разделам, что «Праздники» в Досуге
    sent.clear()
    monkeypatch.setattr(local_events, "agenda", lambda *_a, **_k: [])
    monkeypatch.setattr(public_holidays, "week_holidays", lambda *_a: [])
    asyncio.run(settings.send_week_holidays(Bot(), "42"))
    assert sent == []  # пустая неделя — без сообщения


def test_week_events_merge_city_events_and_home_afisha(monkeypatch):
    from datetime import date
    import local_events
    fest = {"name": "Popronde Alkmaar", "about": "", "start": "2026-11-13", "end": "2026-11-13", "url": ""}
    later = {**fest, "name": "Winterfair", "start": "2026-11-28", "end": "2026-11-28"}
    monkeypatch.setattr(local_events, "events", lambda _cid, fetch=True: [fest, later])
    calls = []
    monkeypatch.setattr(local_events, "trip_afisha", lambda _cid, fetch=True, home=False: calls.append(home) or [fest])
    found = local_events.week_events("42", date(2026, 11, 9), date(2026, 11, 15))
    assert [event["name"] for event in found] == ["Popronde Alkmaar"] and calls == [True]


def test_myday_settings_list_only_blocks_that_can_be_shown(monkeypatch):
    import vacation
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    home = [key for key, _label in settings.myday_blocks_now("42")]
    assert "premiere" in home and "city" in home and "dish" not in home and "fact" not in home
    monkeypatch.setattr(vacation, "active", lambda _cid: True)
    trip = [key for key, _label in settings.myday_blocks_now("42")]
    assert "dish" in trip and "fact" in trip and "premiere" not in trip and "city" not in trip


def test_myday_settings_has_location_and_preferences_inside(monkeypatch):
    import vacation
    from fakes import RecordingBot
    sent = []
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    monkeypatch.setattr(settings.store, "get_settings", lambda _cid: {"city": "Amsterdam", "cc": "NL"})
    monkeypatch.setattr(settings, "get", lambda _cid, key, default=None: ["quote"] if key == "myday_off" else default)
    monkeypatch.setattr(settings, "notif_on", lambda _cid, kind: kind == "evening_weather")
    monkeypatch.setattr(settings, "notif_time", lambda _cid, kind: "20:00")
    asyncio.run(settings.handle_callback(RecordingBot(sent), "42", "set_myday"))
    rows = [[b.callback_data for b in row] for row in sent[-1]["reply_markup"].inline_keyboard]
    assert rows == [["set_city"], ["lz_rt"], ["set_mydayprefs"], ["m_myday", "m_menu"]]
    assert sent[-1]["text"] == (
        "☀️ Настроить день\n\nЛокация: Amsterdam, NL 🇳🇱 — по ней погода, поезда, праздники и события дня\n\n"
        "План на завтра: приходит сам в 20:00 — погода и всё, что ждёт завтра\n\n"
        "Темы статей: о чём дайджест «Статьи» — наука, дизайн, книги и другое\n\n"
        "Предпочтения: что показывать в сводке (сейчас 11 из 12 блоков) и аллергия на пыльцу")
    asyncio.run(settings.handle_callback(RecordingBot(sent), "42", "set_mydayprefs"))
    callbacks = [b.callback_data for row in sent[-1]["reply_markup"].inline_keyboard for b in row]
    assert "set_mydaytgl_weather" in callbacks and "set_pollen" in callbacks and "set_myday" in callbacks
    # Пыльца — сразу под «Воздух и пыльца»; названия — как в сводке; заголовок — не «Мой день».
    assert callbacks.index("set_pollen") == callbacks.index("set_mydaytgl_air") + 1
    labels = [b.text for row in sent[-1]["reply_markup"].inline_keyboard for b in row]
    assert "✅ Премьера или новая музыка" in labels
    assert sent[-1]["text"].startswith("☀️ Предпочтения дня\n\n")


def test_myday_marks_its_premiere_as_shown(monkeypatch):
    import leisure_hub
    import myday

    monkeypatch.setattr(settings, "myday_block_on", lambda _cid, key: key == "premiere")
    monkeypatch.setattr(myday.store, "get_settings", lambda _cid: {"city": "Alkmaar", "lat": 1, "lon": 2})
    monkeypatch.setattr(myday.store, "learning_is_enabled", lambda _cid: False)
    monkeypatch.setattr(myday, "_rail_works", lambda _cid: [])
    premiere = {"kind": "movie", "id": 7, "title": "Ray Gunn", "name": "Рэй Ганн"}
    monkeypatch.setattr(myday, "_premiere_of_day", lambda _cid: premiere)
    marked = []
    monkeypatch.setattr(leisure_hub, "mark_premieres_shown", lambda cid, entries, day: marked.append((cid, entries)))
    myday._build_day_text("42")
    assert marked == [("42", [("movie", premiere)])]
