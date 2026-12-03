import re
import asyncio
import os
from datetime import datetime
from types import SimpleNamespace

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import weather
import weather_weekly
import weather_provider
import weather_warn
import settings
import bot
from ui import weather as weather_ui
from fakes import RecordingBot


def test_tomorrow_forecast_uses_compact_period_weather_line():
    line = weather._compact_forecast_line(
        "🌧️", 20, 52, 3.2, ["днём", "вечером"], 9,
    )

    assert line == "🌧️ Погода: до +20°C · Дождь днём и вечером · Ветер до 9 м/с"
    assert "52%" not in line
    assert "•" not in line
    assert "сильный" not in line.casefold()


def test_tomorrow_forecast_marks_wind_above_ten_as_strong():
    line = weather._compact_forecast_line("🌧️", 20, 0, None, [], 11)

    assert line == "🌧️ Погода: до +20°C · Сильный ветер до 11 м/с"


def test_full_forecast_uses_morning_periods_sun_and_practical_advice():
    message = weather_ui.full_forecast(
        "Полный прогноз • Пт, 21 августа · Alkmaar, NL 🇳🇱",
        None,
        [
            {"title": "☀️ Утром", "lines": ["Температура до +18°C", "Ветер 4 м/с"]},
            {"title": "🌧️ Днём", "lines": ["Температура до +20°C", "Дождь 70%"]},
            {"title": "🌧️ Ночью", "lines": ["Температура до +15°C", "Дождь 60%"]},
        ],
        "Восход 06:25 → Закат 21:02",
        "",
        "Завтра будет часто идти дождь, но возможны короткие сухие окна.",
    )

    assert message.text.startswith(
        "Полный прогноз • Пт, 21 августа · Alkmaar, NL 🇳🇱\n\n"
        "Восход 06:25 → Закат 21:02\n\n"
        "☀️ Утром"
    )
    assert "Сейчас" not in message.text
    assert "• Ветер 4 м/с" in message.text
    assert "🌧️ Днём" in message.text
    assert "🌧️ Ночью" in message.text
    assert "08:00–12:00" not in message.text
    assert "12:00–18:00" not in message.text
    assert "• Температура до +20°C" in message.text
    assert "• Дождь 70%" in message.text
    assert "Облачность" not in message.text
    assert "порывы" not in message.text
    assert "Вероятность" not in message.text
    assert "Осадки до" not in message.text
    assert "Восход 06:25 → Закат 21:02" in message.text
    assert message.text.index("Закат 21:02") < message.text.index("🌧️ Днём")
    assert "☀️ Солнце" not in message.text
    assert "Завтра будет часто идти дождь" in message.text


def test_full_forecast_at_23_keeps_the_rest_of_the_evening():
    parts = weather._full_forecast_parts(datetime(2026, 8, 25, 23, 0, tzinfo=weather.TZ))

    assert parts == [("Вечером", 18, 24)]


def test_full_forecast_in_the_morning_starts_with_the_current_morning():
    parts = weather._full_forecast_parts(datetime(2026, 8, 25, 9, 0, tzinfo=weather.TZ))

    assert parts == [("Утром", 8, 12), ("Днём", 12, 18), ("Вечером", 18, 24)]


def test_full_forecast_at_noon_starts_with_the_daytime_block():
    parts = weather._full_forecast_parts(datetime(2026, 8, 25, 12, 0, tzinfo=weather.TZ))

    assert parts == [("Днём", 12, 18), ("Вечером", 18, 24)]


def test_full_forecast_after_midnight_starts_with_the_coming_morning():
    parts = weather._full_forecast_parts(datetime(2026, 8, 26, 0, 15, tzinfo=weather.TZ))

    assert parts == [
        ("Утром", 8, 12),
        ("Днём", 12, 18),
        ("Вечером", 18, 24),
    ]


def test_daily_rain_code_without_real_rain_gives_no_rain_icon():
    # OWM ставит суточный код «дождь», даже если капнет только ночью.
    assert weather.weather_icon(61, 19, 0, 5, 0) == "☁️"
    assert weather.weather_icon(95, 19, 20, 5, 0) == "☁️"
    assert weather.weather_icon(61, 19, 0, 5, 0, clouds=10) == "☀️"
    assert weather.weather_icon(61, 19, 0, 5, 0, clouds=50) == "🌤️"
    assert weather.weather_icon(61, 19, 80, 5, 2) == "🌧️"
    assert weather._week_icon(95, 19, 20, 5, 0) == "☁️"


def test_period_icon_follows_period_rain_and_clouds():
    assert weather._period_weather_icon("Днём", 61, 20, 0, 6, 0) == "☁️"
    assert weather._period_weather_icon("Ночью", 0, 15, 0, 2, 0) == "☁️"  # ясная ночь — без луны
    assert weather._period_weather_icon("Ночью", 61, 15, 90, 2, 4) == "🌧️"
    assert weather._period_weather_icon("Вечером", 0, 15, 0, 2, 0) == "☁️"  # ясно
    assert weather._period_weather_icon("Вечером", 3, 15, 0, 9, 0) == "💨"  # ветер — знаком погоды
    assert weather._period_weather_icon("Вечером", 61, 15, 90, 2, 4) == "🌧️"  # дождь — как был
    assert weather._period_weather_icon("Вечером", 73, -2, 90, 2, 4) == "❄️"  # снег — как был
    assert weather.evening_icon("☀️", "Днём") == "☀️"


def test_sun_clock_keeps_provider_local_time():
    assert weather._clock("2026-10-14T08:03") == "08:03"
    assert weather._clock("2026-10-14T06:03:00+00:00") == "08:03"


def _day_data(hours, temps, probs, mm, winds, clouds):
    return {
        "daily": {"time": ["2026-10-14", "2026-10-15"], "weathercode": [61, 3]},
        "hourly": {
            "time": [f"2026-10-14T{h:02d}:00" for h in hours] + ["2026-10-15T03:00"],
            "temperature_2m": temps + [12],
            "precipitation_probability": probs + [90],
            "precipitation": mm + [3],
            "windspeed_10m": winds + [9],
            "cloudcover": clouds + [100],
        },
    }


def test_today_outlook_matches_full_forecast_periods_and_skips_past_hours():
    data = _day_data(
        [7, 10, 13, 19], [19, 15, 16, 14], [80, 0, 10, 0], [2, 0, 0, 0], [9, 4, 5, 3], [100, 90, 90, 80],
    )
    now = datetime(2026, 10, 14, 10, 30, tzinfo=weather.TZ)

    labels = [p["label"] for p in weather.forecast_periods(data, now)]
    outlook = weather.today_outlook(data, now)

    assert labels == ["Утром", "Днём", "Вечером", "Ночью"]
    # 07:00 уже прошёл, ночь следующего дня в сводку дня не входит; «до» — максимум оставшегося дня.
    assert outlook["tmax"] == 16
    # Ветер и небо — текущего периода («Утром» 10–12), как его блок в «Полном прогнозе».
    assert outlook["wind_ms"] == 4
    assert weather.current_period_label(now) == "Утром"
    assert outlook["rain_periods"] == []
    assert weather.weather_icon(61, outlook["tmax"], outlook["rain"], outlook["wind_ms"],
                                outlook["rain_mm"], outlook["clouds"]) == "☁️"
    assert weather.sky_word(outlook["clouds"], 61) == "облачно"


def test_tomorrow_forecast_is_split_into_morning_day_and_evening():
    data = {
        "daily": {"time": ["2026-10-15", "2026-10-16"], "weathercode": [3, 61]},
        "hourly": {
            "time": ["2026-10-15T20:00", "2026-10-16T09:00", "2026-10-16T10:00", "2026-10-16T14:00",
                     "2026-10-16T20:00"],
            "temperature_2m": [11, 12, 14, 18, 15],
            "precipitation_probability": [0, 10, 5, 70, 0],
            "precipitation": [0, 0, 0, 2.5, 0],
            "windspeed_10m": [2, 3, 5, 11, 4],
            "cloudcover": [20, 30, 40, 100, 60],
        },
    }
    late_evening = datetime(2026, 10, 15, 21, 0, tzinfo=weather.TZ)  # рассылка накануне вечером

    blocks = [weather._period_lines(p) for p in weather.forecast_periods(data, late_evening, day=1)]

    assert [block[0][0].split(" ", 1)[1] for block in blocks] == ["Утром", "Днём", "Вечером"]  # весь день
    assert blocks[0][1:] == [("Температура", "до +14°C"), ("Осадки", "без дождя"), ("Ветер", "3–5 м/с")]
    assert blocks[1][1:] == [("Температура", "до +18°C"), ("Осадки", "🌧️ дождь 70%"), ("Ветер", "11 м/с, сильный")]
    assert blocks[2][1:] == [("Температура", "до +15°C"), ("Осадки", "без дождя"), ("Ветер", "4 м/с")]
    assert weather.forecast_periods(data, late_evening, day=2) == []  # нет данных на этот день


def test_weather_warning_lists_rain_periods_with_probabilities():
    data = {
        "hourly": {
            "time": [
                "2026-08-14T07:00", "2026-08-14T08:00", "2026-08-14T09:00",
                "2026-08-14T10:00", "2026-08-14T11:00", "2026-08-14T12:00",
                "2026-08-14T13:00",
            ],
            "precipitation_probability": [0, 60, 75, 0, 70, 70, 0],
        },
    }

    assert weather_warn._rain_when(data, "2026-08-14") == (
        "08:00–10:00 · дождь 60–75%\n11:00–13:00 · дождь 70%"
    )


def test_weather_adapter_keeps_sunset_from_current_conditions():
    payload = weather_provider._adapt_openweather(
        {"data": [{"dt": 1787284800, "sunrise": 1787276700, "sunset": 1787338920}]},
        {"data": []},
        {"data": [{"dt": 1787284800, "temp": {}, "weather": []}]},
    )

    assert payload["daily"]["sunrise"][0]
    assert payload["daily"]["sunset"][0]
    assert payload["daily"]["sunset"][0].endswith("21:02")


def test_city_change_confirmation_includes_country_flag():
    message = weather_ui.city_changed("Лилль", "FR", "fr")

    assert message.text == "✅ Готово. Город переключён на Лилль, FR 🇫🇷."


def test_week_forecast_header_shows_country_and_flag():
    message = weather_ui.week_forecast(
        "5–11 августа", "Лилль", "Тепло", [], "Возьми воду", country="FR", country_code="fr",
    )

    assert message.text.startswith("Неделя · 5–11 августа · Лилль, FR 🇫🇷")


def test_qualitative_outlook_describes_weather_without_numbers():
    days = [
        {"code": 61, "tmax": 19, "wind": 9, "rain_real": True},
        {"code": 3, "tmax": 18, "wind": 5, "rain_real": False},
    ]

    outlook = weather_weekly.qualitative_outlook(days)

    assert outlook.startswith("На следующей неделе")
    assert "дожд" in outlook
    assert not any(character.isdigit() for character in outlook)


def test_week_advice_has_no_useful_label():
    message = weather_ui.week_forecast(
        "1–7 сен", "Alkmaar", "Переменно", [],
        "На следующей неделе будет переменчиво.", country="NL", country_code="nl",
    )

    assert "Полезно" not in message.text
    assert message.text.endswith("На следующей неделе будет переменчиво.")


def test_weather_warning_defaults_to_eight(monkeypatch):
    monkeypatch.setattr(settings, "get", lambda *_a: None)
    assert settings.notif_time("42", "weather_warn") == "08:00"


def test_morning_myday_notification_is_removed():
    assert "morning_brief" not in dict(settings.NOTIF_TYPES)
    assert "morning_brief" not in settings._ADMIN_NOTIFICATION_META
    assert not hasattr(bot, "job_morning_brief")


def test_weather_warning_is_a_notification_option_enabled_by_default(monkeypatch):
    monkeypatch.setattr(settings, "get", lambda *_args: None)

    option = next(item for item in settings.get_notification_options() if item.key == "weather_warn")

    assert settings.notif_on("42", "weather_warn") is True
    assert option.button_label == "Погодное предупреждение · 08:00 и накануне 19:00, если есть повод"


def test_weather_warning_can_be_disabled(monkeypatch):
    monkeypatch.setattr(
        settings,
        "get",
        lambda _cid, key, default=None: False if key == "notif_weather_warn" else default,
    )

    assert settings.notif_on("42", "weather_warn") is False


def test_weather_warning_job_skips_disabled_users(monkeypatch):
    sent = []

    async def send_notification(*args):
        sent.append(args)

    monkeypatch.setattr(bot.access, "get_allowed_cids", lambda: ["42"])
    monkeypatch.setattr(settings, "notif_on", lambda *_args: False)
    monkeypatch.setattr(settings, "send_scheduled_notification", send_notification)

    asyncio.run(bot.job_weather_warn(SimpleNamespace(bot=object())))

    assert sent == []


def test_weather_warning_notification_links_to_notification_settings_and_home(monkeypatch):
    sent = []

    monkeypatch.setattr(settings.store, "get_settings", lambda _cid: {"lat": 52.6, "lon": 4.7})
    monkeypatch.setattr(weather, "fetch_weather", lambda *_args: {"daily": {}})
    monkeypatch.setattr(
        weather_warn,
        "build_warning",
        lambda *_args: weather_ui.weather_warning(
            ["🌧️ Ожидается сильный дождь."],
            "08:00–11:00",
            ["Возьми дождевик."],
        ),
    )

    asyncio.run(settings._send_scheduled_notification(RecordingBot(sent), "42", "weather_warn"))

    keyboard = sent[0]["reply_markup"].inline_keyboard
    assert [[(button.text, button.callback_data) for button in row] for row in keyboard] == [
        [("🎚️ Настроить уведомления", "set_notif_new"), ("#️⃣ Главная", "m_menu")],  # без «Отключить»
    ]


def test_evening_weather_is_at_twenty_and_has_settings_and_home_in_one_row(monkeypatch):
    calls = []
    notification_bot = object()
    import plan

    async def send(target_bot, cid, reply_markup=None, q=None):
        calls.append((target_bot, cid, "plan", None, reply_markup))

    monkeypatch.setattr(plan, "send", send)

    asyncio.run(settings._send_scheduled_notification(
        notification_bot, "42", "evening_weather",
    ))

    option = next(
        item for item in settings.get_notification_options()
        if item.key == "evening_weather"
    )
    keyboard = calls[0][4].inline_keyboard
    assert settings.EVENING_WEATHER_TIME == "20:00"
    assert option.button_label == "План на завтра · 20:00"
    assert calls[0][:4] == (notification_bot, "42", "plan", None)  # вечером — «План на завтра»
    assert [[(button.text, button.callback_data) for button in row] for row in keyboard] == [
        [("🎚️ Настроить уведомления", "set_notif_new"), ("#️⃣ Главная", "m_menu")],
    ]


def test_old_disable_button_still_toggles_but_notifications_have_no_disable_button(monkeypatch):
    saved = []
    edited = []
    markup = settings.notification_markup("daily_words", [[
        settings.InlineKeyboardButton("🧠 Обучение", callback_data="notify_learning"),
        settings.InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu"),
    ]])

    class Query:
        message = SimpleNamespace(reply_markup=markup)

        async def edit_message_reply_markup(self, **kwargs):
            edited.append(kwargs["reply_markup"])

    monkeypatch.setattr(settings, "notif_on", lambda *_args: True)
    monkeypatch.setattr(settings, "set_", lambda cid, key, value: saved.append((cid, key, value)))

    asyncio.run(settings.handle_callback(
        object(), "42", "set_notifpush_daily_words", Query(),
    ))

    keyboard = edited[0].inline_keyboard
    assert saved == [("42", "notif_daily_words", False)]  # старая кнопка из истории чата работает
    # Под рассылкой нет «Отключить / Включить уведомления» — только «Настроить уведомления | Главная».
    assert [[(button.text, button.callback_data) for button in row] for row in keyboard] == [
        [("🧠 Обучение", "notify_learning")],
        [("🎚️ Настроить уведомления", "set_notif_new"), ("#️⃣ Главная", "m_menu")],
    ]


def test_daytime_temperature_uses_only_hours_from_eight_to_twenty():
    data = {
        "hourly": {
            "time": [
                "2026-08-14T07:00", "2026-08-14T08:00", "2026-08-14T19:00",
                "2026-08-14T20:00", "2026-08-14T23:00",
            ],
            "temperature_2m": [8, 12, 21, 15, 9],
        },
    }

    assert weather._daytime_temperature_range(data, "2026-08-14", 7, 25) == (12, 21)


def test_full_and_week_forecast_share_cache_with_my_day():
    import weather_provider
    # «Мой день» (2 дня) и полный прогноз (9 дней) берут один ответ API.
    assert weather_provider._weather_cache_key(52.63, 4.75, 2) == weather_provider._weather_cache_key(52.63, 4.75, 9)


def test_forecast_shows_clear_message_when_weather_service_fails(monkeypatch):
    import asyncio
    import weather
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)

    monkeypatch.setattr(weather.store, "get_settings", lambda _cid: {"city": "Alkmaar", "lat": 52.63, "lon": 4.75})
    monkeypatch.setattr(weather, "fetch_weather", lambda *_a: (_ for _ in ()).throw(RuntimeError("401")))
    for mode in ("full", "week"):
        asyncio.run(weather.send_weather(Bot(), "42", mode))

    assert [m["text"].splitlines()[0] for m in sent] == ["🌦️ Прогноз сейчас недоступен — сервис погоды не ответил."] * 2
    assert "Что-то пошло не так" not in sent[0]["text"]


def test_week_day_ignores_night_rain_when_daytime_hours_are_dry():
    hours = list(range(24))
    data = {
        "daily": {
            "time": ["2026-10-15"], "weathercode": [61], "temperature_2m_max": [17],
            "temperature_2m_min": [9], "precipitation_probability_max": [90],
            "precipitation_sum": [4], "windspeed_10m_max": [12],
        },
        "hourly": {
            "time": [f"2026-10-15T{h:02d}:00" for h in hours],
            "temperature_2m": [10 if h < 8 else 15 for h in hours],
            # Дождь и ветер только ночью, днём сухо и малооблачно.
            "precipitation_probability": [90 if h < 6 else 0 for h in hours],
            "precipitation": [1 if h < 6 else 0 for h in hours],
            "windspeed_10m": [12 if h < 6 else 4 for h in hours],
            "cloudcover": [100 if h < 6 else 40 for h in hours],
        },
    }

    day = weather.day_conditions(data, 0)

    assert (day["tmax"], day["wind"], day["rain_real"], day["sky"]) == (15, 4, False, "partly")
    assert weather._week_icon(day["code"], day["tmax"], day["rain"], day["wind"], day["rain_mm"], day["clouds"]) == "🌤️"


def test_week_day_without_full_hourly_window_uses_daily_aggregate():
    data = {
        "daily": {
            "time": ["2026-10-20"], "weathercode": [61], "temperature_2m_max": [14],
            "temperature_2m_min": [8], "precipitation_probability_max": [80],
            "precipitation_sum": [3], "windspeed_10m_max": [7],
        },
        "hourly": {"time": ["2026-10-20T08:00"], "temperature_2m": [30]},
    }

    day = weather.day_conditions(data, 0)

    assert (day["tmax"], day["wind"], day["rain_real"]) == (14, 7, True)


def test_week_overview_needs_real_precipitation_for_snow():
    days = [{"code": 71, "rain_real": False, "wind": 3, "sky": "cloudy"} for _ in range(7)]

    assert weather_weekly.week_overview(days) == "В основном облачно…"
    assert "снег" not in weather_weekly.qualitative_outlook(days)


def test_today_outlook_sky_follows_current_period_not_day_average():
    # Днём малооблачно, вечером пасмурно: строка «Моего дня» в 13:00 — как блок «Днём».
    data = _day_data([13, 14, 19, 20], [17, 17, 16, 15], [0, 0, 0, 0], [0, 0, 0, 0], [4, 4, 3, 4], [40, 50, 95, 95])
    outlook = weather.today_outlook(data, datetime(2026, 10, 14, 13, 5, tzinfo=weather.TZ))

    assert (outlook["tmax"], round(outlook["wind_ms"])) == (17, 4)
    assert weather.sky_word(outlook["clouds"], 61) == "малооблачно"
    assert weather.weather_icon(61, outlook["tmax"], outlook["rain"], outlook["wind_ms"],
                                outlook["rain_mm"], outlook["clouds"]) == "🌤️"


def test_tomorrow_notification_has_city_country_flag_and_three_periods(monkeypatch):
    hours = ["2026-10-16T09:00", "2026-10-16T14:00", "2026-10-16T20:00"]
    data = {
        "daily": {"time": ["2026-10-15", "2026-10-16"], "weathercode": [3, 3], "temperature_2m_min": [8, 10],
                  "temperature_2m_max": [15, 18], "windspeed_10m_max": [4, 5],
                  "precipitation_probability_max": [0, 0], "precipitation_sum": [0, 0]},
        "hourly": {"time": hours, "temperature_2m": [12, 18, 15], "precipitation_probability": [0, 0, 0],
                   "precipitation": [0, 0, 0], "windspeed_10m": [3, 5, 4], "cloudcover": [60, 60, 60]},
    }
    sent = []

    monkeypatch.setattr(weather.store, "get_settings",
                        lambda _cid: {"lat": 52.6, "lon": 4.7, "city": "Alkmaar", "cc": "nl"})
    monkeypatch.setattr(weather, "fetch_weather", lambda *_args: data)
    monkeypatch.setattr(weather.ai, "allm", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no AI")))

    asyncio.run(weather.send_weather(RecordingBot(sent), "42", "tomorrow_plain"))

    lines = sent[0]["text"].split("\n")
    assert " Погода на завтра · " in lines[0] and "📍" not in lines[0] and lines[1] == ""
    assert lines[2] == "Город: Alkmaar, NL 🇳🇱" and lines[3] == ""  # как в погодном предупреждении
    # Каждая часть суток — жирная подпись и три строки «Подпись: значение», между частями — пустая строка.
    assert [line.split(" ", 1)[1] for line in (lines[4], lines[9], lines[14])] == ["Утром:", "Днём:", "Вечером:"]
    assert lines[5:9] == ["Температура: до +12°C", "Осадки: без дождя", "Ветер: 3 м/с", ""]
    assert len(lines) == 18 and "Метео-итог" not in sent[0]["text"]  # только три части суток, без AI-итога


def test_period_weather_uses_forecast_soon_and_last_year_later(monkeypatch):
    from datetime import date
    import weather_provider
    calls = []

    class Response:
        def __init__(self, daily):
            self.daily = daily

        def raise_for_status(self):
            return None

        def json(self):
            return {"daily": self.daily}

    def fake_get(url, timeout, params):
        calls.append((url, params["start_date"], params["end_date"]))
        if "archive" in url:
            return Response({"time": ["2026-01-05", "2026-01-06"], "temperature_2m_max": [27.4, 31.0],
                             "precipitation_sum": [0, 3.2], "windspeed_10m_max": [6, 9]})
        return Response({"time": ["2026-10-20", "2026-10-21"], "temperature_2m_max": [17.2, 24.0],
                         "precipitation_probability_max": [80, 10], "precipitation_sum": [4, 0],
                         "windspeed_10m_max": [5, 8.6]})

    monkeypatch.setattr(weather_provider.requests, "get", fake_get)
    today = date(2026, 10, 16)

    soon = weather_provider.period_weather(-33.9, 18.4, date(2026, 10, 20), date(2026, 10, 21), today)
    later = weather_provider.period_weather(-33.9, 18.4, date(2027, 1, 5), date(2027, 1, 6), today)

    assert {key: value for key, value in soon.items() if key != "daily"} == {
        "tmin": 17, "tmax": 24, "rainy": 1, "days": 2, "wind": 9, "typical": False}
    assert later["typical"] and later["rainy"] == 1  # архив: дождь — по выпавшим миллиметрам
    assert calls[1] == ("https://archive-api.open-meteo.com/v1/archive", "2026-01-05", "2026-01-06")  # год назад


def test_tomorrow_warning_uses_tomorrow_and_only_important_hazards(monkeypatch):
    monkeypatch.setattr(weather_warn.store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    monkeypatch.setattr(weather_warn, "_local_when", lambda when, _cid: when)
    hours = [f"2026-11-0{day}T{hour:02d}:00" for day in (3, 4) for hour in range(24)]
    data = {
        "daily": {"time": ["2026-11-03", "2026-11-04"], "temperature_2m_max": [12, 11],
                  "temperature_2m_min": [6, 7], "windspeed_10m_max": [5, 12], "windgusts_10m_max": [9, 22],
                  "precipitation_probability_max": [10, 90], "precipitation_sum": [0, 18],
                  "weathercode": [3, 65], "uv_index_max": [7, 1]},
        "hourly": {"time": hours,
                   "precipitation_probability": [0] * 24 + [0] * 12 + [90] * 6 + [0] * 6,
                   "windgusts_10m": [5] * 24 + [5] * 12 + [22] * 6 + [5] * 6},
    }
    today = weather_warn.build_warning(data, "42")
    assert today.text.startswith("☀️ Погодное предупреждение\n")  # сегодня — только высокий UV
    msg = weather_warn.build_warning(data, "42", tomorrow=True)
    assert msg.text.startswith("💨 Завтра · Погодное предупреждение\n\nГород: Alkmaar\n\nПричины:\n"
                               "• Порывы ветра до 22 м/с.\n• Ожидается дождь с вероятностью 90%.")
    assert "Когда: 12:00–18:00" in msg.text
    calm = {**data, "daily": {**data["daily"], "windgusts_10m_max": [9, 9], "precipitation_probability_max": [10, 10],
                              "weathercode": [3, 3], "uv_index_max": [1, 8]}}
    assert weather_warn.build_warning(calm, "42", tomorrow=True) is None  # UV завтра — не повод писать накануне


def test_tomorrow_period_marks_frost_and_ice():
    import weather
    cold = {"label": "Утром", "icon": "🌤️", "tmax": -1, "tmin": -3, "rain": 0, "rain_mm": 0, "winds": [2, 3]}
    assert weather._period_lines(cold)[:2] == [("❄️ Утром", None), ("Температура", "до -1°C")]  # минус — снежинка
    assert weather.period_title({**cold, "label": "Ночью", "icon": "🌧️", "rain": 80}) == "❄️ Ночью"  # гололёд — тоже снежинка
    wet = {**cold, "tmax": 1, "rain": 80, "rain_mm": 2.0}
    assert weather._period_lines(wet)[1:3] == [("Температура", "до +1°C · гололёд"), ("Осадки", "🌧️ дождь 80%")]
    warm = {**cold, "tmax": 5, "tmin": 2}
    assert weather._period_lines(warm)[:2] == [("🌤️ Утром", None), ("Температура", "до +5°C")]


def test_full_forecast_is_one_line_per_part_of_day():
    from ui import weather as weather_ui
    msg = weather_ui.full_forecast(
        "Полный прогноз · Чт, 26 ноября · Alkmaar, NL 🇳🇱", None,
        [{"icon": "❄️", "label": "Утром", "value": "-1° · ветер 5–6 м/с"},
         {"icon": "🌧️", "label": "Днём", "value": "+4° · ветер 5–6 м/с · дождь 70%"}],
        "Восход 08:21 → закат 16:34", "", "Золотой час будет с 15:36 по 17:00.")
    assert msg.text == ("Полный прогноз · Чт, 26 ноября · Alkmaar, NL 🇳🇱\n\nВосход 08:21 → закат 16:34\n\n"
                        "❄️ Утром -1° · ветер 5–6 м/с\n🌧️ Днём +4° · ветер 5–6 м/с · дождь 70%\n\n"
                        "Золотой час будет с 15:36 по 17:00.")
    assert weather.degrees(-0.3) == "0°" and weather.degrees(1.6) == "+2°"


def test_snowflake_only_for_snow_or_a_frosty_part_of_day():
    base = {"label": "Утром", "icon": "☁️", "rain": 0, "rain_mm": 0, "code": 3}
    assert weather.period_title({**base, "tmax": 2, "tmin": -1}) == "☁️ Утром"  # плюс без снега — без снежинки
    assert weather.period_title({**base, "tmax": -1, "tmin": -3}) == "❄️ Утром"  # мороз всю часть суток
    assert weather.period_title({**base, "tmax": 1, "tmin": 0, "rain": 80, "rain_mm": 2,
                                 "icon": "🌧️"}) == "❄️ Утром"  # осадки около нуля — снег
    assert weather.period_title({**base, "tmax": 3, "tmin": 1, "rain": 80, "rain_mm": 2, "code": 73,
                                 "icon": "🌧️"}) == "❄️ Утром"  # снежный код дня
    assert weather.period_title({**base, "tmax": 6, "tmin": 3, "rain": 80, "rain_mm": 2,
                                 "icon": "🌧️"}) == "🌧️ Утром"  # дождь в плюс


def test_week_icon_has_no_snowflake_in_plus_without_snow():
    # Снежный код дня (снег ночью), а днём +6° и дождь — дождь, не снежинка.
    assert weather._week_icon(73, 6, 80, 4, 3.0, 90) == "🌧️"
    assert weather._week_icon(73, 2, 80, 4, 3.0, 90) == "❄️"  # снег около нуля
    assert weather._week_icon(3, 4, 0, 4, 0, 90) == "☁️"  # плюс, сухо — облачно
    assert weather._week_icon(3, -1, 0, 4, 0, 90) == "❄️"  # мороз весь день
    assert weather.weather_icon(73, 6, 80, 4, 3.0, 90) == "🌧️"  # «Мой день» — то же правило


def _week_days(rows):
    return [{"abbrev": a, "name": n, "tmax": t, "rain": r, "rain_mm": 2 if r >= 50 else 0, "rain_real": r >= 50,
             "wind": wind, "sky": sky, "code": 3, "icon": "☁️"} for a, n, t, r, wind, sky in rows]


def test_week_is_a_short_story_with_trend_notes_best_day_and_weekend():
    from ui import weather as weather_ui
    days = _week_days([("Пт", "пятница", 1, 0, 4, "sunny"), ("Сб", "суббота", 1, 0, 5, "cloudy"),
                       ("Вс", "воскресенье", 4, 80, 7, "cloudy"), ("Пн", "понедельник", 4, 0, 6, "cloudy"),
                       ("Вт", "вторник", 5, 0, 6, "cloudy"), ("Ср", "среда", 8, 70, 12, "cloudy"),
                       ("Чт", "четверг", 8, 0, 7, "partly")])
    intro, advice = weather_weekly.week_story(days)
    assert intro == "Теплеет с +1° до +8° к среде."
    assert advice == "Лучший день — пятница: солнечно, без дождя, +1°. Выходные: сб сухо, вс дождь."
    for day in days:
        day["note"] = weather_weekly.day_note(day)
    text = weather_ui.week_forecast("27 ноя – 3 дек", "Alkmaar", intro, days, advice).text
    assert "Вс · ☁️ +4° · дождь 80%\n" in text and "Ср · ☁️ +8° · дождь 70% · ветер 12 м/с\n" in text
    assert "Пт · ☁️ +1°\n" in text  # без пометки — короткая строка
    dry = _week_days([("Пн", "понедельник", 6, 0, 4, "partly")] * 7)
    assert weather_weekly.week_story(dry)[0] == "Погода около +6°. Без дождя всю неделю."
    mixed = _week_days([("Пт", "пятница", 3, 0, 4, "partly"), ("Сб", "суббота", 9, 0, 4, "partly"),
                        ("Вс", "воскресенье", 6, 0, 4, "partly"), ("Пн", "понедельник", 6, 0, 4, "partly")])
    assert weather_weekly.week_story(mixed)[0] == "Погода от +3° до +9°. Без дождя всю неделю."  # не «Ровно:»


def test_full_forecast_golden_hour_is_its_own_line_and_advice_is_italic_last():
    from ui import weather as weather_ui
    msg = weather_ui.full_forecast(
        "Полный прогноз · Пт, 27 ноября · Alkmaar, NL 🇳🇱", None,
        [{"icon": "❄️", "label": "Вечером", "value": "-1° · ветер 3 м/с"}],
        "Восход 08:23 → закат 16:33", "Золотой час будет с 15:35 по 16:59.",
        "Без дождя. Завтра будет прохладно, тёплый слой пригодится.")
    assert msg.text.endswith("❄️ Вечером -1° · ветер 3 м/с\n\nЗолотой час будет с 15:35 по 16:59.\n\n"
                             "Без дождя. Завтра будет прохладно, тёплый слой пригодится.")
    raw = msg.text.encode("utf-16-le")
    italic = [raw[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le") for e in msg.entities
              if e.type == "italic"]
    assert italic == ["Без дождя. Завтра будет прохладно, тёплый слой пригодится."]


def test_clear_evening_sky_is_clear_not_sunny():
    assert weather.sky_word(10, 0) == "солнечно"
    assert weather.sky_word(10, 0, "Вечером") == "ясно" and weather.sky_word(10, 0, "Ночью") == "ясно"
    assert weather.evening_icon("☀️", "Вечером") == "☁️"
    assert weather.sky_word(50, 1, "Вечером") == "малооблачно"


def test_fog_in_forecast_hours_shows_in_periods_and_tomorrow_line():
    import plan
    hours = ["2026-10-16T09:00", "2026-10-16T10:00", "2026-10-16T14:00", "2026-10-16T20:00"]
    data = {
        "daily": {"time": ["2026-10-15", "2026-10-16"], "weathercode": [3, 3], "temperature_2m_min": [2, 3],
                  "temperature_2m_max": [6, 8], "windspeed_10m_max": [3, 3],
                  "precipitation_probability_max": [0, 0], "precipitation_sum": [0, 0]},
        "hourly": {"time": hours, "temperature_2m": [3, 4, 8, 5], "precipitation_probability": [0, 0, 0, 0],
                   "precipitation": [0, 0, 0, 0], "windspeed_10m": [2, 2, 3, 2], "cloudcover": [10, 10, 10, 10],
                   "weathercode": [0, 45, 0, 0], "visibility": [800, 300, 20000, 20000]},
    }
    periods = weather.forecast_periods(data, datetime(2026, 10, 15, 21, 0, tzinfo=weather.TZ), day=1)
    morning = periods[0]
    assert morning["label"] == "Утром" and morning["fog"] and morning["icon"] == "☁️"
    assert not periods[1]["fog"] and not periods[1].get("fog_pct")  # днём тумана нет — небо как есть
    day = plan.weather_day(periods)
    assert day["icon"] == "☁️" and day["line"].startswith("туман утром, ")
    assert re.search(r"· туман \d+%", dict(weather._period_lines(morning))["Осадки"])  # словами, как дождь


def test_full_forecast_fog_from_visibility_and_knmi_not_only_model(monkeypatch):
    from datetime import datetime, timedelta
    import config
    import weather
    now = datetime(2026, 11, 29, 19, 0, tzinfo=config.TZ)
    place = {"cc": "NL", "lat": 52.6, "lon": 4.7}
    periods = [{"label": "Вечером", "icon": "☁️"}, {"label": "Ночью", "icon": "☁️"}]
    # Модель тумана не видит, а видимость сейчас 300 м — туман в текущей части суток.
    monkeypatch.setattr(weather, "fog_warning", lambda *_a: (None, None))
    assert weather.mark_fog(periods, {"weathercode": 3, "visibility": 300}, place, now) == {}
    assert periods[0]["fog"] and periods[0]["icon"] == "☁️" and not periods[1].get("fog")
    # Предупреждение KNMI с 02:00 — туман ночью, с кодом KNMI.
    periods = [{"label": "Вечером", "icon": "☁️"}, {"label": "Ночью", "icon": "☁️"}]
    later = {"onset": now.replace(hour=2) + timedelta(days=1), "level_ru": "жёлтый"}
    monkeypatch.setattr(weather, "fog_warning", lambda *_a: ("later", later))
    assert weather.mark_fog(periods, {"visibility": 20000}, place, now) == {"label": "Ночью", "level": "жёлтый"}
    assert periods[1]["fog"] and not periods[0].get("fog")


def test_warning_fog_uses_daytime_hours_like_the_forecasts():
    import weather
    import weather_warn
    def data(codes, visibility):
        hours = [f"2026-12-01T{h:02d}:00" for h in range(24)]
        return {"daily": {"time": ["2026-12-01"], "weathercode": [45]},
                "hourly": {"time": hours, "weathercode": codes, "visibility": visibility}}
    night_fog = data([45] * 6 + [3] * 18, [200] * 6 + [20000] * 18)  # туман только до 06:00
    assert not weather.fog_daytime(night_fog, "2026-12-01")
    assert not weather_warn.collect_context(night_fog, "42").fog  # суточный код 45 — не повод для рассылки
    morning = data([3] * 24, [20000] * 8 + [400] * 3 + [20000] * 13)  # модель: пасмурно, видимость 400 м в 08–11
    assert weather.fog_daytime(morning, "2026-12-01") and weather_warn.collect_context(morning, "42").fog


def test_one_day_reads_the_same_on_week_tomorrow_and_plan():
    import plan
    import weather
    import weather_provider
    import weather_weekly
    from datetime import datetime
    assert {"weathercode", "visibility"} <= set(weather_provider._WEEK_HOURLY)  # туман в часах «завтра» и плана
    hours = [f"2026-12-01T{h:02d}:00" for h in range(24)]
    data = {"daily": {"time": ["2026-11-30", "2026-12-01"], "weathercode": [3, 45], "temperature_2m_min": [1, -2],
                      "temperature_2m_max": [6, 9], "precipitation_probability_max": [0, 10],
                      "precipitation_sum": [0, 0], "windspeed_10m_max": [3, 12]},
            "hourly": {"time": hours, "temperature_2m": [2 + h * 0.25 for h in range(24)],
                       "precipitation_probability": [0] * 24, "precipitation": [0] * 24,
                       "windspeed_10m": [9] * 24, "cloudcover": [90] * 24, "weathercode": [3] * 24,
                       "visibility": [20000] * 24}}
    summary = weather.day_summary(data, 1)
    # Окно 08–20: от +4° до +6,75°, ветер 9 — «сильный»; суточный код 45 (туман ночью) — не туман днём.
    assert (summary["tmin"], summary["tmax"], summary["fog"]) == (4.0, 6.75, False)
    assert summary["icon"] == "💨" and weather_weekly.day_note({**summary, "rain_real": False}) == "ветер 9 м/с"
    periods = weather.forecast_periods(data, datetime(2026, 11, 30, 21, 0, tzinfo=weather.TZ), day=1)
    line = plan.weather_day(periods, summary)["line"]
    assert "от +4° до +7°" in line and "сильный ветер до 9 м/с" in line  # план = неделя = прогноз на завтра


def test_week_fog_is_a_cloud_icon_and_a_share_like_rain():
    import weather
    import weather_weekly
    hours = [f"2026-12-04T{h:02d}:00" for h in range(24)]
    visibility = [20000] * 8 + [300] * 5 + [20000] * 11  # туман 5 из 12 дневных часов
    data = {"daily": {"time": ["2026-12-03", "2026-12-04"], "weathercode": [3, 45], "temperature_2m_min": [1, 2],
                      "temperature_2m_max": [6, 4], "precipitation_probability_max": [0, 0],
                      "precipitation_sum": [0, 0], "windspeed_10m_max": [3, 3]},
            "hourly": {"time": hours, "temperature_2m": [4] * 24, "precipitation_probability": [0] * 24,
                       "precipitation": [0] * 24, "windspeed_10m": [3] * 24, "cloudcover": [60] * 24,
                       "weathercode": [3] * 24, "visibility": visibility}}
    day = weather.day_summary(data, 1)
    assert day["single_icon"] == "☁️" and day["fog_pct"] == 42
    assert weather_weekly.day_note(day) == "туман 42%"
