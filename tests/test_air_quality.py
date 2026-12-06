import os
from datetime import date

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import air_quality
import weather_warn
from ui import myday as myday_ui

DAY = date(2026, 4, 20)


def _data(aqi, birch, grass=None):
    hours = [f"2026-04-20T{hour:02d}:00" for hour in range(24)]
    return {"hourly": {"time": hours,
                       "european_aqi": [10] * 7 + [aqi] * 16 + [99],  # 23:00 — вне окна 7–22
                       "birch_pollen": [birch] * 24, "grass_pollen": [grass] * 24,
                       "alder_pollen": [None] * 24}}


def test_day_values_takes_daytime_peak_and_keeps_missing_pollen_as_none():
    values = air_quality.day_values(_data(65, 120), DAY)
    assert values["aqi"] == 65
    assert values["pollen"]["birch"] == 120 and values["pollen"]["alder"] is None
    assert air_quality.day_values(None, DAY) == {"aqi": None, "pollen": dict.fromkeys(air_quality.SPECIES)}


def test_summary_speaks_only_when_there_is_something_to_say():
    bad = air_quality.day_values(_data(65, 120, 20), DAY)
    assert air_quality.summary(bad, ["birch"]) == ("🌿", "Пыльца", "берёза — высокая")  # воздух здесь не пишется
    assert air_quality.air_note(bad) == ""  # 65 — ещё не «плохой»: по US AQI это Moderate
    assert air_quality.air_note(air_quality.day_values(_data(85, 2), DAY)) == "очень плохой воздух"
    assert air_quality.air_note(air_quality.day_values(_data(120, 2), DAY)) == "опасный воздух"
    pollen = air_quality.day_values(_data(30, 120, 20), DAY)
    assert air_quality.summary(pollen, ["birch", "grass"]) == ("🌿", "Пыльца", "берёза — высокая, трава — средняя")
    assert air_quality.summary(pollen, []) is None  # без аллергии пыльца не интересна
    assert air_quality.summary(air_quality.day_values(_data(30, 2), DAY), ["birch"]) is None


def test_warning_events_very_bad_air_for_all_and_pollen_only_for_allergy(monkeypatch):
    monkeypatch.setattr(air_quality, "fetch", lambda *_args: _data(85, 150))
    place = {"lat": 52.6, "lon": 4.7}
    assert air_quality.warning_events(place, DAY) == [
        ("😷", "Очень плохой воздух — индекс 85, лучше без пробежки.")]
    assert air_quality.warning_events({**place, "pollen_allergy": ["birch"]}, DAY)[1] == (
        "🌿", "Высокая концентрация пыльцы берёзы.")
    monkeypatch.setattr(air_quality, "fetch", lambda *_args: None)
    assert air_quality.warning_events(place, DAY) == []


def test_toggle_allergy_adds_and_removes(monkeypatch):
    import settings
    saved = {}
    monkeypatch.setattr(air_quality.store, "get_settings", lambda _cid: dict(saved))
    monkeypatch.setattr(settings, "set_", lambda _cid, key, value: saved.__setitem__(key, value))
    assert air_quality.toggle_allergy("42", "birch") == ["birch"]
    assert air_quality.toggle_allergy("42", "grass") == ["birch", "grass"]
    assert air_quality.toggle_allergy("42", "birch") == ["grass"]
    assert air_quality.toggle_allergy("42", "oak") == ["grass"]  # неизвестный вид — без изменений


def test_day_summary_shows_air_right_after_weather():
    msg = myday_ui.day_summary("Пн, 20 апр", "Alkmaar", weather_line="до +15°C",
                               air=("🌿", "Пыльца", "берёза — высокая"))
    weather_at, air_at = msg.text.find("До +15°C"), msg.text.find("🌿 Пыльца · ")
    assert 0 <= weather_at < air_at and "берёза — высокая" in msg.text


def test_morning_warning_carries_air_events_today_but_not_tomorrow(monkeypatch):
    monkeypatch.setattr(weather_warn.store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    monkeypatch.setattr(weather_warn, "_official", lambda *_args: [])
    monkeypatch.setattr(weather_warn, "_air_events",
                        lambda _place: [("😷", "Очень плохой воздух — индекс 85, лучше без пробежки.")])
    calm = {"daily": {"time": ["2026-04-20", "2026-04-21"], "temperature_2m_max": [14, 14],
                      "temperature_2m_min": [6, 6], "windspeed_10m_max": [3, 3], "windgusts_10m_max": [6, 6],
                      "precipitation_probability_max": [0, 0], "precipitation_sum": [0, 0],
                      "weathercode": [1, 1], "uv_index_max": [2, 2]},
            "hourly": {"time": [], "precipitation_probability": [], "windgusts_10m": []}}
    msg = weather_warn.build_warning(calm, "42")
    assert msg is not None and "Очень плохой воздух — индекс 85" in msg.text and msg.text.startswith("😷")
    assert weather_warn.build_warning(calm, "42", tomorrow=True) is None
