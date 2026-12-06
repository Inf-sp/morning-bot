import asyncio

import weather  # noqa: F401 — сначала weather: weather_location импортируется из него
import weather_location


class _Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)


def test_city_is_saved_with_its_original_name(monkeypatch):
    saved = []

    async def geocode(name):
        return {"latitude": 52.63, "longitude": 4.75, "name": "Alkmaar", "country": "NL", "country_code": "nl"}

    async def no_ai(*_a, **_k):
        raise AssertionError("название города не переводится ИИ")

    monkeypatch.setattr(weather_location, "geocode", geocode)
    monkeypatch.setattr(weather_location.ai, "allm", no_ai)
    monkeypatch.setattr(weather_location.store, "set_settings", lambda cid, lat, lon, city, *rest: saved.append(city))
    assert asyncio.run(weather_location.set_city_text(_Bot(), "42", "Алкмаар", show_brief=False))
    assert saved == ["Alkmaar"]
