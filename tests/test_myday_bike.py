from datetime import date, datetime

import myday
import plan
import settings
from ui import myday as myday_ui

DAY = date(2026, 12, 12)


def _hourly(rain_from):
    times = [f"{DAY.isoformat()}T{hour:02d}:00" for hour in range(24)]
    return {"time": times, "precipitation_probability": [80 if hour >= rain_from else 0 for hour in range(24)],
            "precipitation": [1.0 if hour >= rain_from else 0 for hour in range(24)],
            "windspeed_10m": [3] * 24}


def test_bike_window_today_counts_only_remaining_hours():
    hourly = _hourly(13)
    assert plan.bike_window(hourly, DAY) == "сухо 07:00–13:00, потом дождь"
    assert plan.bike_window(hourly, DAY, 10) == "сухо 10:00–13:00, потом дождь"
    assert plan.bike_window(hourly, DAY, 12) == ""  # меньше двух часов — не окно
    assert plan.bike_window(hourly, DAY, 14) == ""  # дальше только дождь — это видно по погоде


def test_my_day_shows_bike_window_under_weather():
    text = myday_ui.day_summary("Сб, 12 декабря", "Alkmaar", weather_icon="☁️", weather_line="облачно, до +4°",
                                bike="сухо 10:00–13:00, потом дождь").text
    assert text.endswith("🚲 Сухо 10:00–13:00, потом дождь.")
    assert text.index("до +4°") < text.index("🚲")


def test_bike_window_uses_forecast_from_now():
    data = {"hourly": _hourly(13)}
    assert myday._bike_today(data, datetime(2026, 12, 12, 9, 30)) == "сухо 09:00–13:00, потом дождь"
    assert myday._bike_today(None, datetime(2026, 12, 12, 9, 30)) == ""


def test_bike_block_is_home_only_and_can_be_turned_off():
    assert ("bike", "Велоокно") in settings.MYDAY_BLOCKS
    assert "bike" in settings._MYDAY_HOME_ONLY
