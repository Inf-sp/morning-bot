"""«Полный прогноз» не ждёт медленные сервисы по очереди; подписи уведомлений помещаются на телефоне."""
import asyncio
import threading
import time
from datetime import datetime, timedelta

import pytest

import settings
import weather
import weather_provider
from ui import settings as settings_ui


def _forecast():
    now = datetime.now(weather.TZ)
    days = [(now + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(9)]
    hours = [f"{day}T{hour:02d}:00" for day in days for hour in range(24)]
    row = lambda value, size: [value] * size  # noqa: E731
    return {
        "current": {"temperature_2m": 5, "weathercode": 3},
        "hourly": {"time": hours, **{key: row(value, len(hours)) for key, value in {
            "precipitation_probability": 0, "precipitation": 0, "windspeed_10m": 3, "windgusts_10m": 5,
            "temperature_2m": 5, "apparent_temperature": 4, "cloudcover": 90, "weathercode": 3,
            "visibility": 20000}.items()}},
        "daily": {"time": days, "sunrise": [f"{d}T08:30" for d in days], "sunset": [f"{d}T16:30" for d in days],
                  **{key: row(value, 9) for key, value in {
                      "temperature_2m_max": 6, "temperature_2m_min": 2, "precipitation_probability_max": 0,
                      "precipitation_sum": 0, "weathercode": 3, "windspeed_10m_max": 4, "windgusts_10m_max": 6}.items()}},
    }


class _Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, **kwargs):
        self.sent.append((time.monotonic(), kwargs["text"]))


def _open(monkeypatch, **slow):
    """Открывает полный прогноз; сервисы из slow висят, пока экран не показан. Возвращает (секунды, текст)."""
    release = threading.Event()

    def answer(name, value):
        def call(*_args, **_kwargs):
            if name in slow:
                release.wait(4)
            return value
        return call

    monkeypatch.setattr(weather.store, "get_settings",
                        lambda _cid: {"city": "Alkmaar", "cc": "NL", "lat": 52.63, "lon": 4.75})
    monkeypatch.setattr(weather, "SCREEN_WAIT_SECONDS", 0.2, raising=False)
    monkeypatch.setattr(weather, "fetch_weather", answer("forecast", _forecast()))
    monkeypatch.setattr(weather, "fetch_current_conditions", answer("current", None))
    monkeypatch.setattr(weather, "fog_warning", answer("fog", (None, None)))
    bot = _Bot()

    async def run():
        started = time.monotonic()
        try:
            await weather.send_weather(bot, "42", "full")
        finally:
            release.set()
        return bot.sent[-1][0] - started

    return asyncio.run(run()), bot.sent[-1][1]


@pytest.mark.parametrize("name", ["current", "fog"])
def test_slow_details_do_not_hold_the_forecast(monkeypatch, name):
    seconds, text = _open(monkeypatch, **{name: True})
    assert seconds < 2
    assert text.startswith("Полный прогноз · ")


def test_slow_forecast_shows_the_saved_one(monkeypatch):
    monkeypatch.setattr(weather_provider, "_weather_cache_get", lambda *_a, **_k: _forecast())
    seconds, text = _open(monkeypatch, forecast=True)
    assert seconds < 2
    assert text.startswith("Полный прогноз · ")


def test_slow_forecast_without_a_saved_one_is_awaited(monkeypatch):
    monkeypatch.setattr(weather_provider, "_weather_cache_get", lambda *_a, **_k: None)
    monkeypatch.setattr(weather, "_FORECAST_MAX_WAIT", 0.3)
    _seconds, text = _open(monkeypatch, forecast=True)
    assert "Прогноз сейчас недоступен" in text


def test_notification_labels_fit_a_phone(monkeypatch):
    monkeypatch.setattr(settings, "get", lambda _cid, _key, default=None: default)
    for kind in dict(settings.NOTIF_TYPES):
        label = settings.user_notif_label("42", kind)
        assert len(label) <= 34, label


def test_notification_details_are_on_its_own_screen():
    text = settings_ui.notification_kind(
        "Погодное предупреждение · 08:00", details=settings._NOTIF_DETAILS["weather_warn"]).text
    assert "накануне в 19:00" in text and "Выбери, присылать ли" in text
