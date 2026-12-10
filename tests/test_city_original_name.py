import asyncio

import weather  # noqa: F401 — сначала weather: weather_location импортируется из него
import weather_location

_ALKMAAR = {"latitude": 52.63, "longitude": 4.75, "name": "Alkmaar", "country": "NL", "country_code": "nl"}


class _Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)


def _patch(monkeypatch, options, saved):
    async def geocode_options(name):
        return options

    async def no_ai(*_a, **_k):
        raise AssertionError("название города не переводится ИИ")

    monkeypatch.setattr(weather_location, "geocode_options", geocode_options)
    monkeypatch.setattr(weather_location.ai, "allm", no_ai)
    monkeypatch.setattr(weather_location.store, "set_settings", lambda cid, lat, lon, city, *rest, **_kw: saved.append(city))


def test_city_is_saved_with_its_original_name(monkeypatch):
    saved = []
    _patch(monkeypatch, [_ALKMAAR], saved)
    assert asyncio.run(weather_location.set_city_text(_Bot(), "42", "Алкмаар", show_brief=False))
    assert saved == ["Alkmaar"]


def test_city_typed_in_russian_offers_the_right_spelling_on_a_button(monkeypatch):
    saved, bot = [], _Bot()
    _patch(monkeypatch, [_ALKMAAR], saved)
    assert not asyncio.run(weather_location.set_city_text(bot, "42", "Алкмаар", confirm=True))
    assert saved == []  # сначала выбор
    rows = bot.sent[0]["reply_markup"].inline_keyboard
    assert [(b.text, b.callback_data) for b in rows[0]] == [("Alkmaar, NL 🇳🇱", "city_pick_0")]
    assert rows[-1][0].callback_data == "m_menu"

    import myday
    import vacation

    async def no_brief(*_a, **_k):
        return None

    monkeypatch.setattr(myday, "send_plany", no_brief)
    monkeypatch.setattr(vacation, "forget", lambda cid: None)
    asyncio.run(weather_location.pick_city(bot, "42", 0))
    assert saved == ["Alkmaar"]


def test_city_typed_correctly_is_saved_without_a_question(monkeypatch):
    saved = []
    _patch(monkeypatch, [_ALKMAAR], saved)
    assert asyncio.run(weather_location.set_city_text(_Bot(), "42", "alkmaar", show_brief=False, confirm=True))
    assert saved == ["Alkmaar"]
