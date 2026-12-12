from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import sky
import sun
from ui import myday as myday_ui

AMS = ZoneInfo("Europe/Amsterdam")


def _hourly(day, clouds):
    times, values = [], []
    for offset in range(48):
        moment = datetime.combine(day, datetime.min.time()) + timedelta(hours=offset)
        times.append(moment.strftime("%Y-%m-%dT%H:00"))
        values.append(clouds)
    return {"time": times, "cloudcover": values}


def test_full_moons_of_2026_fall_on_the_right_night():
    found, day = [], date(2026, 1, 1)
    while day.year == 2026:
        if sky.full_moon(day, AMS):
            found.append(day.strftime("%m-%d"))
        day += timedelta(days=1)
    # Полнолуния 2026 (UTC): 3 января 10:03 — ночь со 2-го; 24 декабря 01:28 — ночь с 23-го.
    assert found == ["01-02", "02-01", "03-03", "04-01", "05-01", "05-30", "06-29", "07-29", "08-27", "09-26",
                     "10-25", "11-24", "12-23"]


def test_geminids_night_with_clear_sky_and_dark_moon():
    day = date(2026, 12, 13)
    assert sky.tonight(52.6, day, AMS, _hourly(day, 10)) == [
        ("🌠", "Сегодня ночью Геминиды · до 150 метеоров в час · луна не мешает · ясно")]
    assert sky.tonight(52.6, day, AMS, _hourly(day, 95))[0][1].endswith("облачно, вряд ли увидишь")


def test_full_moon_line_and_nothing_on_ordinary_night():
    assert sky.tonight(52.6, date(2026, 12, 23), AMS, _hourly(date(2026, 12, 23), 50)) == [
        ("🌕", "Полнолуние · переменная облачность")]
    assert sky.tonight(52.6, date(2026, 12, 10), AMS, _hourly(date(2026, 12, 10), 10)) == []


def test_aurora_from_noaa_kp_forecast_only_when_strong_enough(monkeypatch):
    rows = [["time_tag", "kp", "observed", "noaa_scale"],
            ["2026-12-10 18:00:00", "3.00", "predicted", None],
            ["2026-12-10 21:00:00", "7.33", "predicted", "G3"]]
    import util
    monkeypatch.setattr(util, "_TTL_CACHE", {})
    monkeypatch.setattr(sky, "_download", lambda: rows)
    kp = sky.fetch_kp()
    day = date(2026, 12, 10)
    assert sky.tonight(52.6, day, AMS, _hourly(day, 10), kp) == [("🌌", "Возможно северное сияние · Kp 7 · ясно")]
    assert sky.tonight(40.4, day, AMS, _hourly(day, 10), kp) == []  # Мадрид — не бывает
    weak = [(datetime(2026, 12, 10, 21, tzinfo=timezone.utc), 5.0)]
    assert sky.tonight(52.6, day, AMS, None, weak) == []


def test_kp_new_json_format_and_cache_only_without_network(monkeypatch):
    import util
    monkeypatch.setattr(util, "_TTL_CACHE", {})
    assert sky.fetch_kp(network=False) is None
    monkeypatch.setattr(sky, "_download", lambda: [{"time_tag": "2026-12-10T21:00:00", "kp": 6.0}])
    assert sky.fetch_kp() == [(datetime(2026, 12, 10, 21, tzinfo=timezone.utc), 6.0)]
    assert sky.fetch_kp(network=False) == [(datetime(2026, 12, 10, 21, tzinfo=timezone.utc), 6.0)]


def test_blue_hour_end_after_golden_hour():
    golden = sun.evening_golden_range(52.63, 4.75, date(2026, 12, 12), AMS)
    blue = sun.evening_blue_end(52.63, 4.75, date(2026, 12, 12), AMS)
    assert golden and blue and blue > golden[-5:]  # синий час кончается после золотого


def test_my_day_shows_sky_line():
    text = myday_ui.day_summary("Вс, 13 декабря", "Alkmaar",
                                sky=[("🌠", "Сегодня ночью Геминиды · до 150 метеоров в час · ясно")]).text
    assert "🌠 Сегодня ночью Геминиды · до 150 метеоров в час · ясно" in text
