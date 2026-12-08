import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import weather


def test_feels_text_says_if_it_will_be_cold_without_night():
    periods = [{"label": "Утром", "feels": [3.4, 4.1]}, {"label": "Днём", "feels": [5.2]},
               {"label": "Ночью", "feels": [-4.0]}]
    assert weather.feels_text(periods) == "🥶 Ощущается +3…+5°"
    assert weather.feels_text([{"label": "Днём", "feels": [9.0, 11.0]}]) == "🧣 Ощущается +9…+11°"
    assert weather.feels_text([{"label": "Днём", "feels": [16.0]}]) == "🙂 Ощущается +16°"
    assert weather.feels_text([{"label": "Днём", "feels": [24.0, 29.0]}]) == "🥵 Ощущается +24…+29°"
    assert weather.feels_text([{"label": "Днём", "feels": [-0.3, 2.0]}]) == "🥶 Ощущается 0…+2°"
    assert weather.feels_text([{"label": "Днём"}]) == ""
