"""Ночной ливень и образ дня, хвосты описаний событий, «Обновить → События» в отпуске."""
import pytest

import leisure_hub
import local_events
import weather

_DAY = "2026-12-22"


def _outfit(rainy_hours, hourly=True):
    hours = range(24)
    data = {"hourly": {"time": [f"{_DAY}T{hour:02d}:00" for hour in hours],
                       "precipitation_probability": [90 if hour in rainy_hours else 0 for hour in hours],
                       "precipitation": [2 if hour in rainy_hours else 0 for hour in hours],
                       "windspeed_10m": [2] * 24}} if hourly else {}
    return weather.daytime_outfit_weather(data, _DAY, 8, 2, 90, 12, 65)


def test_night_downpour_does_not_dress_a_dry_day():
    night = _outfit(range(6))
    assert not night["rain_daytime"] and not night["heavy_rain"]
    assert _outfit(range(10, 16))["heavy_rain"]
    assert _outfit((), hourly=False)["heavy_rain"]  # часов нет — по суткам


@pytest.mark.parametrize("text", ["Кукольный театр для детей от 4 до 12", "Лыжная трасса длиной 5 км",
                                  "Живая музыка от DJ"])
def test_about_keeps_numbers_and_short_words(text):
    assert local_events._clip_about(text) == text


def test_about_drops_dangling_tail():
    assert local_events._clip_about("Домики и шатры с") == "Домики и шатры"
    long = "Зимняя освещённая трасса для лыжников и конькобежцев длиной 5 километров"
    assert local_events._clip_about(long, limit=long.index("5") + 4).endswith("длиной")


def test_events_refresh_covers_trip_afisha(monkeypatch):
    saved = {"afisha|cape town|ZA": {"ts": 999, "events": [{"name": "Jazz"}]}}
    monkeypatch.setattr(local_events, "_place", lambda _cid: ("Cape Town", "ZA", "cape town|ZA"))
    monkeypatch.setattr(local_events.store, "mutate_kv", lambda _key, change: saved.update(change(saved)[0]))
    local_events.expire("42")
    assert saved["afisha|cape town|ZA"] == {"ts": 0, "events": [{"name": "Jazz"}]}
    assert "trip_afisha" in leisure_hub.WARM_PARTS["events"]
