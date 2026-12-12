"""Карточка города после смены: фото и сводка по статье Википедии, кэш на город, порядок сообщений."""
import asyncio

import ai
import city_intro
import config
import store
import weather_location
from ui import weather as weather_ui

_TEXT = ("Maastricht is a city in the south-eastern Netherlands on the Meuse. It is known for the Vrijthof square, "
         "the Basilica of Saint Servatius and the caves of Sint-Pietersberg. The Maastricht Treaty was signed here "
         "in 1992. Local specialty is vlaai.")


def _kv(monkeypatch):
    data = {}
    monkeypatch.setattr(store, "_load", lambda key: data.get(key))

    def mutate(key, change):
        new, _ = change(data.get(key))
        data[key] = new
    monkeypatch.setattr(store, "mutate_kv", mutate)
    return data


def _answer(monkeypatch, calls):
    def llm_json(prompt, *_a, **_k):
        calls.append(prompt)
        return {"about": "Самый южный город Нидерландов на реке Маас.",
                "sights": ["Vrijthof", "Basilica of Saint Servatius", "Eiffel Tower"],
                "taste": "Vlaai — открытый пирог с фруктами", "fact": "Здесь в 1992 году подписали Маастрихтский договор."}
    monkeypatch.setattr(ai, "llm_json", llm_json)


def test_intro_from_wikipedia_keeps_only_places_from_article_and_caches(monkeypatch):
    data, calls, pages = _kv(monkeypatch), [], []
    _answer(monkeypatch, calls)
    monkeypatch.setattr(city_intro, "_wiki", lambda city, country: pages.append((city, country)) or {
        "text": _TEXT, "image": "https://upload.wikimedia.org/maastricht.jpg"})
    found = city_intro.intro("Maastricht", "nl", "Netherlands")
    assert found["sights"] == ["Vrijthof", "Basilica of Saint Servatius"]  # «Eiffel Tower» в статье нет
    assert found["about"] == "Самый южный город Нидерландов на реке Маас"
    assert found["photo"] == "https://upload.wikimedia.org/maastricht.jpg"
    assert pages == [("Maastricht", "Netherlands")] and "maastricht|NL" in data[config.CITY_INTRO_KEY]
    assert city_intro.intro("Maastricht", "NL", "Netherlands") == found and len(calls) == 1  # второй раз — из кэша


def test_no_article_gives_no_card_and_is_not_cached(monkeypatch):
    data, calls = _kv(monkeypatch), []
    _answer(monkeypatch, calls)
    monkeypatch.setattr(city_intro, "_wiki", lambda *_a: {})
    assert city_intro.intro("Nowhere", "NL", "Netherlands") == {}
    assert calls == [] and config.CITY_INTRO_KEY not in data


def test_city_card_text():
    msg = weather_ui.city_card("Maastricht", "NL", {
        "about": "самый южный город Нидерландов на реке Маас", "sights": ["Vrijthof", "Basilica of Saint Servatius"],
        "taste": "Vlaai — открытый пирог с фруктами", "fact": "здесь в 1992 году подписали Маастрихтский договор"})
    assert msg.text == (
        "📍 Maastricht, NL 🇳🇱\n\n"
        "Самый южный город Нидерландов на реке Маас.\n\n"
        "🏛️ Vrijthof · Basilica of Saint Servatius\n\n"
        "🍽 Попробуй · Vlaai — открытый пирог с фруктами\n\n"
        "💡 Здесь в 1992 году подписали Маастрихтский договор.\n\n"
        "Мой день, погода и события — уже для Maastricht")
    assert len(msg.text) <= 1024


def test_after_city_change_card_with_photo_comes_before_my_day(monkeypatch):
    import myday
    order = []
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Maastricht", "cc": "NL"})
    monkeypatch.setattr(weather_location, "_city_intro", lambda _cid: {
        "about": "Самый южный город Нидерландов", "sights": [], "taste": "", "fact": "", "photo": "https://x/m.jpg"})

    async def warm(_cid):
        return True

    async def send_plany(_bot, _cid):
        order.append("day")
    monkeypatch.setattr(myday, "warm_day_cache", warm)
    monkeypatch.setattr(myday, "send_plany", send_plany)

    class Bot:
        async def edit_message_reply_markup(self, **_k):
            pass

        async def send_photo(self, **kwargs):
            order.append(("photo", kwargs["photo"], kwargs["caption"].splitlines()[0]))

    asyncio.run(weather_location._day_after_city(Bot(), "42", 77, "m_settings", "Maastricht"))
    assert order == [("photo", "https://x/m.jpg", "📍 Maastricht, NL 🇳🇱"), "day"]


def test_no_intro_means_no_card(monkeypatch):
    import myday
    order = []
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Maastricht", "cc": "NL"})

    async def warm(_cid):
        return True

    async def send_plany(_bot, _cid):
        order.append("day")
    monkeypatch.setattr(myday, "warm_day_cache", warm)
    monkeypatch.setattr(myday, "send_plany", send_plany)

    class Bot:
        async def edit_message_reply_markup(self, **_k):
            pass

        async def send_message(self, **kwargs):
            order.append(kwargs["text"])

    asyncio.run(weather_location._day_after_city(Bot(), "42", 77, "m_settings", "Maastricht"))
    assert order == ["day"]  # статьи нет (сеть в тестах выключена) — сразу «Мой день»
