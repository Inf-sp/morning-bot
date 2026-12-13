"""Карточка города после смены: фото и сводка по статье Википедии, кэш на город, порядок сообщений."""
import asyncio

import ai
import city_intro
import config
import store
import weather_location
from ui import weather as weather_ui

_REAL_WIKI = city_intro._wiki  # до заглушки сети из conftest: запросы Википедии подменяет сам тест

_TEXT = ("Maastricht is a city in the south-eastern Netherlands on the Meuse. It is known for the Vrijthof square, "
         "the Basilica of Saint Servatius and the caves of Mount Saint Peter (Sint-Pietersberg). The Maastricht Treaty was signed here "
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
                "sights": [{"name": "Vrijthof", "what": "главная площадь с кафе и рождественской ярмаркой"},
                           {"name": "Mount Saint Peter (Sint-Pietersberg)",
                            "what": "холм с лабиринтом подземных ходов, где добывали известняк"},
                           {"name": "Eiffel Tower", "what": "башня"}],
                "taste": "Vlaai — открытый пирог с фруктами", "fact": "Здесь в 1992 году подписали Маастрихтский договор."}
    monkeypatch.setattr(ai, "llm_json", llm_json)


def test_intro_from_wikipedia_keeps_only_places_from_article_and_caches(monkeypatch):
    data, calls, pages = _kv(monkeypatch), [], []
    _answer(monkeypatch, calls)
    monkeypatch.setattr(city_intro, "_wiki", lambda city, country: pages.append((city, country)) or {
        "text": _TEXT, "image": "https://upload.wikimedia.org/maastricht.jpg"})
    found = city_intro.intro("Maastricht", "nl", "Netherlands")
    assert found["sights"] == [  # местное название из скобок, с пояснением; «Eiffel Tower» в статье нет
        {"name": "Vrijthof", "what": "главная площадь с кафе и рождественской ярмаркой"},
        {"name": "Sint-Pietersberg", "what": "холм с лабиринтом подземных ходов, где добывали известняк"}]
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
        "about": "самый южный город Нидерландов на реке Маас",
        "sights": [{"name": "Vrijthof", "what": "главная площадь с кафе"},
                   {"name": "Sint-Pietersberg", "what": "Холм с подземными ходами"}],
        "taste": "Vlaai — открытый пирог с фруктами", "fact": "здесь в 1992 году подписали Маастрихтский договор"})
    assert msg.text == (
        "📍 Maastricht, NL 🇳🇱\n\n"
        "Самый южный город Нидерландов на реке Маас.\n\n"
        "🏛️ Что посмотреть:\n"
        "• Vrijthof — главная площадь с кафе.\n"
        "• Sint-Pietersberg — холм с подземными ходами.\n\n"
        "🍽 Попробуй · Vlaai — открытый пирог с фруктами.\n\n"
        "💡 Здесь в 1992 году подписали Маастрихтский договор.\n\n"
        "Мой день, погода и события — уже для Maastricht.")  # каждая строка — с точкой
    assert len(msg.text) <= 1024
    assert [[b.callback_data for b in row] for row in msg.reply_markup.inline_keyboard] == [["m_menu"]]
    assert weather_ui.city_card("Alkmaar", "nl", {"about": "город сыра"}).text.startswith("📍 Alkmaar, NL 🇳🇱")


def test_after_city_change_only_the_card_with_buttons_comes(monkeypatch):
    import myday
    order = []
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Maastricht", "cc": "nl"})
    monkeypatch.setattr(weather_location, "_city_intro", lambda _cid: {
        "about": "Самый южный город Нидерландов", "sights": [], "taste": "", "fact": "", "photo": "https://x/m.jpg"})

    async def warm(_cid):
        order.append("warm")

    async def send_plany(_bot, _cid):
        order.append("day")
    monkeypatch.setattr(myday, "warm_day_cache", warm)
    monkeypatch.setattr(myday, "send_plany", send_plany)

    class Bot:
        async def edit_message_reply_markup(self, **_k):
            pass

        async def send_photo(self, **kwargs):
            rows = [[b.callback_data for b in row] for row in kwargs["reply_markup"].inline_keyboard]
            order.append(("photo", kwargs["photo"], kwargs["caption"].splitlines()[0], rows))

    async def run():
        await weather_location._card_after_city(Bot(), "42", 77, "Maastricht")
        await asyncio.sleep(0)  # фоновая сборка «Моего дня»
    asyncio.run(run())
    # Сначала карточка, потом фоном сборка «Моего дня»; сам «Мой день» не приходит.
    assert order == [("photo", "https://x/m.jpg", "📍 Maastricht, NL 🇳🇱", [["m_menu"]]), "warm"]


def test_no_intro_means_no_card_and_no_my_day(monkeypatch):
    import myday
    order, markups = [], []
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Maastricht", "cc": "NL"})

    async def warm(_cid):
        return True

    async def send_plany(_bot, _cid):
        order.append("day")
    monkeypatch.setattr(myday, "warm_day_cache", warm)
    monkeypatch.setattr(myday, "send_plany", send_plany)

    class Bot:
        async def edit_message_reply_markup(self, **kwargs):
            markups.append([[b.callback_data for b in row] for row in kwargs["reply_markup"].inline_keyboard])

        async def send_message(self, **kwargs):
            order.append(kwargs["text"])

    asyncio.run(weather_location._card_after_city(Bot(), "42", 77, "Maastricht"))
    assert order == [] and markups[-1] == [["m_menu"]]  # статьи нет — под подтверждением только «Главная»


def test_template_taste_and_population_fact_are_dropped():
    assert city_intro._taste("Оригинальное название - сыр") == ""
    assert city_intro._taste("Alkmaarse kaas - молодой гауда с сырного рынка на Waagplein") == (
        "Alkmaarse kaas — молодой гауда с сырного рынка на Waagplein")
    assert city_intro._fact("В городе находится 113,170 человек по состоянию на 2023 год") == ""
    assert city_intro._fact("Здесь в 1573 году горожане выдержали осаду испанцев").startswith("Здесь")


def test_wiki_takes_whole_intro_and_small_photo_in_one_request(monkeypatch):
    import wikidata_books
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"query": {"pages": {"727": {
                "title": "Amsterdam",
                "extract": "Amsterdam is the capital of the Netherlands.\n\nIt is known for its canals, the "
                           "Rijksmuseum, the Van Gogh Museum and the Anne Frank House.",
                "thumbnail": {"source": "https://upload.wikimedia.org/thumb/a/ab/Amsterdam.jpg/1280px-Amsterdam.jpg"}}}}}

    monkeypatch.setattr(wikidata_books.requests, "get", lambda url, params, **_k: calls.append(params) or Response())
    for name in ("search_titles", "article_summary", "search_image"):  # отдельные запросы больше не нужны
        monkeypatch.setattr(wikidata_books, name, lambda *_a: calls.append("extra") or "")
    page = _REAL_WIKI("Amsterdam", "Netherlands")
    assert "Rijksmuseum" in page["text"]  # вся вводная часть, не только первый абзац
    assert page["image"].endswith("1280px-Amsterdam.jpg")  # уменьшенная копия: полный файл больше лимита Telegram
    assert len(calls) == 1 and calls[0]["generator"] == "search" and calls[0]["pithumbsize"] == 1280


def test_card_falls_back_to_stock_photo_when_telegram_rejects(monkeypatch):
    import countries
    import myday
    sent = []
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Amsterdam", "cc": "NL"})
    monkeypatch.setattr(weather_location, "_city_intro", lambda _cid: {
        "about": "Столица Нидерландов", "sights": [], "taste": "", "fact": "", "photo": "https://up/huge.jpg"})
    monkeypatch.setattr(countries, "stock_photo", lambda topic: f"https://stock/{topic.replace(' ', '-')}.jpg")

    async def warm(_cid):
        pass
    monkeypatch.setattr(myday, "warm_day_cache", warm)

    class Bot:
        async def edit_message_reply_markup(self, **_k):
            pass

        async def send_photo(self, **kwargs):
            sent.append(kwargs["photo"])
            if kwargs["photo"] == "https://up/huge.jpg":
                raise RuntimeError("wrong file identifier/HTTP URL specified")

        async def send_message(self, **_k):
            sent.append("text")

    asyncio.run(weather_location._card_after_city(Bot(), "42", 77, "Amsterdam"))
    assert sent == ["https://up/huge.jpg", "https://stock/Amsterdam-city.jpg"]  # с фото, не текстом


def test_one_sight_says_what_it_is_in_one_line():
    msg = weather_ui.city_card("Maastricht", "NL", {"about": "столица Лимбурга на Маасе", "sights": [
        {"name": "Sint-Pietersberg", "what": "холм с лабиринтом подземных ходов, где добывали известняк"}]})
    assert "\n🏛️ Sint-Pietersberg — холм с лабиринтом подземных ходов, где добывали известняк.\n" in msg.text
    two = weather_ui.city_card("Maastricht", "NL", {"about": "город", "sights": [
        {"name": "Vrijthof", "what": "площадь"}, {"name": "Helpoort", "what": "ворота"}]})
    utf16 = two.text.encode("utf-16-le")  # offsets Telegram — в UTF-16
    assert "Что посмотреть:" in [utf16[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le")
                                 for e in two.entities if e.type == "bold"]
