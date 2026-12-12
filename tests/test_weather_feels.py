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


def test_city_found_by_openweather_does_not_ask_ai(monkeypatch):
    import asyncio
    import weather_location

    async def lookup(variants):
        return [{"name": "Alkmaar", "country_code": "nl"}] if "Alkmaar" in variants else []

    async def no_ai(*_a, **_k):
        raise AssertionError("AI не нужен: город найден")

    monkeypatch.setattr(weather_location, "_lookup", lookup)
    monkeypatch.setattr(weather_location.ai, "allm", no_ai)
    assert asyncio.run(weather_location.geocode_options("Alkmaar"))[0]["name"] == "Alkmaar"

    async def official(*_a, **_k):
        return "Alkmaar"

    monkeypatch.setattr(weather_location.ai, "allm", official)  # прозвище: не нашлось — официальное имя у AI
    assert asyncio.run(weather_location.geocode_options("Алк"))[0]["name"] == "Alkmaar"


def test_day_outlook_says_sky_and_rain_for_the_rest_of_the_day():
    morning = {"label": "Утром", "icon": "☁️", "rain": 10, "rain_mm": 0, "tmax": 5}
    noon = {"label": "Днём", "icon": "🌤️", "rain": 0, "rain_mm": 0, "tmax": 5}
    evening = {"label": "Вечером", "icon": "☁️", "rain": 5, "rain_mm": 0, "tmax": 4}
    night = {"label": "Ночью", "icon": "🌧️", "rain": 100, "rain_mm": 3, "tmax": 5}
    assert weather.day_outlook([morning, noon, evening, night]) == "днём солнечно, без дождя до ночи"
    assert weather.day_outlook([morning, evening]) == "весь день пасмурно, без дождя"
    wet_morning = {**morning, "icon": "🌧️", "rain": 80, "rain_mm": 2}
    assert weather.day_outlook([wet_morning, noon, evening]) == "утром дождь, днём солнечно"
    assert weather.day_outlook([night]) == ""
