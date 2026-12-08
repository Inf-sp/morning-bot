import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import weather


def test_feels_text_says_in_words_if_it_will_be_cold_without_night():
    periods = [{"label": "Утром", "tmin": 4, "feels": [3.4, 4.1]}, {"label": "Днём", "tmin": 5, "feels": [5.2]},
               {"label": "Ночью", "tmin": 6, "feels": [-8.0]}]
    assert weather.feels_text(periods) == "🥶 На улице холодно"
    assert weather.feels_text([{"label": "Утром", "tmin": 7, "feels": [2.0, 4.0]}]) == "🥶 На улице холодно из-за ветра"
    assert weather.feels_text([{"label": "Днём", "tmin": -6, "feels": [-7.0]}]) == "🥶 На улице мороз"
    assert weather.feels_text([{"label": "Днём", "tmin": 10, "feels": [9.0, 11.0]}]) == "🧣 На улице прохладно"
    assert weather.feels_text([{"label": "Днём", "tmin": 16, "feels": [16.0]}]) == "🙂 На улице комфортно"
    assert weather.feels_text([{"label": "Днём", "tmin": 20, "feels": [20.0, 24.0]}]) == "😎 На улице тепло"
    assert weather.feels_text([{"label": "Днём", "tmin": 24, "feels": [24.0, 29.0]}]) == "🥵 На улице жарко"
    assert weather.feels_text([{"label": "Днём"}]) == ""
