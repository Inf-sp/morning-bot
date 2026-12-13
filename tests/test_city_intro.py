"""Карточка города после смены: фото и сводка по статье Википедии, кэш на город, порядок сообщений."""
import asyncio

import ai
import city_intro
import config
import store
import weather_location
from ui import weather as weather_ui

import wikidata_books

_REAL_WIKI = city_intro._wiki  # до заглушки сети из conftest: запросы Википедии подменяет сам тест
_REAL_GOLDEN = wikidata_books.golden_hour_photo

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
    def llm_json(prompt, *_a, **kwargs):
        calls.append((prompt, kwargs.get("tier")))
        return {"about": "Город на Маасе, где подписали договор о Евросоюзе.",
                "mood": "Мощёные площади, кафе под липами и старые крепостные ворота.",
                "taste": "Vlaai - открытый пирог с фруктами", "fact": "Здесь в 1992 году подписали Маастрихтский договор.",
                "nearby": "Холм Sint-Pietersberg с подземными ходами и долина Geuldal"}
    monkeypatch.setattr(ai, "llm_json", llm_json)


def test_intro_from_wikipedia_with_golden_hour_photo_and_cache(monkeypatch):
    data, calls, pages = _kv(monkeypatch), [], []
    _answer(monkeypatch, calls)
    monkeypatch.setattr(city_intro, "_wiki", lambda city, country: pages.append((city, country)) or {
        "text": _TEXT, "image": "https://upload.wikimedia.org/maastricht.jpg"})
    monkeypatch.setattr(wikidata_books, "golden_hour_photo", lambda city: f"https://commons/{city}-sunset.jpg")
    found = city_intro.intro("Maastricht", "nl", "Netherlands")
    assert found == {"about": "Город на Маасе, где подписали договор о Евросоюзе",
                     "mood": "Мощёные площади, кафе под липами и старые крепостные ворота",
                     "taste": "Vlaai — открытый пирог с фруктами",
                     "fact": "Здесь в 1992 году подписали Маастрихтский договор",
                     "nearby": "Холм Sint-Pietersberg с подземными ходами и долина Geuldal",
                     "photo": "https://commons/Maastricht-sunset.jpg"}  # закат с Commons — раньше картинки статьи
    prompt, tier = calls[0]
    assert tier == "smart" and "а не рекламу" in prompt and "«живой город»" in prompt
    assert pages == [("Maastricht", "Netherlands")] and "maastricht|NL" in data[config.CITY_INTRO_KEY]
    assert city_intro.intro("Maastricht", "NL", "Netherlands") == found and len(calls) == 1  # второй раз — из кэша
    monkeypatch.setattr(wikidata_books, "golden_hour_photo", lambda city: "")
    data.clear()
    assert city_intro.intro("Maastricht", "NL", "Netherlands")["photo"] == "https://upload.wikimedia.org/maastricht.jpg"


def test_tourist_cliches_are_dropped():
    assert city_intro._clean("Популярный культурный пункт и живой город", 120) == ""
    assert city_intro._clean("Город является жемчужиной региона", 120) == ""
    assert city_intro._clean("Город каналов, сыра и старой Голландии", 70) == "Город каналов, сыра и старой Голландии"


def test_cliche_tagline_falls_back_to_mood_and_nearby_needs_names(monkeypatch):
    _kv(monkeypatch)
    monkeypatch.setattr(city_intro, "_wiki", lambda *_a: {"text": _TEXT, "image": ""})
    monkeypatch.setattr(wikidata_books, "golden_hour_photo", lambda city: "https://commons/x.jpg")
    monkeypatch.setattr(ai, "llm_json", lambda *_a, **_k: {
        "about": "Популярный туристический город", "mood": "Узкие улочки и старые фасады у воды",
        "taste": "", "fact": "", "nearby": "Красивая природа и пляжи"})
    found = city_intro.intro("Maastricht", "NL", "Netherlands")
    assert found["about"] == "Узкие улочки и старые фасады у воды" and found["mood"] == ""
    assert found["nearby"] == ""  # без названий — общие слова, не показываем


def test_no_article_gives_no_card_and_is_not_cached(monkeypatch):
    data, calls = _kv(monkeypatch), []
    _answer(monkeypatch, calls)
    monkeypatch.setattr(city_intro, "_wiki", lambda *_a: {})
    assert city_intro.intro("Nowhere", "NL", "Netherlands") == {}
    assert calls == [] and config.CITY_INTRO_KEY not in data


def test_city_card_text():
    msg = weather_ui.city_card("Alkmaar", "NL", {
        "about": "город каналов, сыра и старой Голландии",
        "mood": "Узкие улочки, исторические фасады, уютные дворики и набережные",
        "taste": "Alkmaarse kaas — традиционный голландский сыр с многовековой историей",
        "fact": "Сырный рынок на Waagplein — городская традиция уже несколько столетий",
        "nearby": "пляжи Bergen и Egmond, дюны и старые деревни Северной Голландии"})
    assert msg.text == (
        "📍 Alkmaar, NL 🇳🇱\n\n"
        "Город каналов, сыра и старой Голландии.\n\n"
        "Узкие улочки, исторические фасады, уютные дворики и набережные.\n\n"
        "🧀 Вкус города: Alkmaarse kaas — традиционный голландский сыр с многовековой историей.\n\n"
        "🏛 Интересный факт: Сырный рынок на Waagplein — городская традиция уже несколько столетий.\n\n"
        "🌿 Что рядом: Пляжи Bergen и Egmond, дюны и старые деревни Северной Голландии.\n\n"
        "Мой день, погода и события — Alkmaar.")  # каждая строка — с точкой
    assert len(msg.text) <= 1024
    utf16 = msg.text.encode("utf-16-le")  # offsets Telegram — в UTF-16
    assert [utf16[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le") for e in msg.entities
            if e.type == "bold"][1:] == ["Вкус города:", "Интересный факт:", "Что рядом:"]
    assert [[b.callback_data for b in row] for row in msg.reply_markup.inline_keyboard] == [["m_menu"]]
    short = weather_ui.city_card("Maastricht", "nl", {"about": "город на Маасе", "taste": "Vlaai — пирог с фруктами"})
    assert short.text.startswith("📍 Maastricht, NL 🇳🇱") and "🥧 Вкус города: Vlaai" in short.text
    assert "Интересный факт" not in short.text and "Что рядом" not in short.text


def test_after_city_change_only_the_card_with_buttons_comes(monkeypatch):
    import myday
    order = []
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Maastricht", "cc": "nl"})
    monkeypatch.setattr(weather_location, "_city_intro", lambda _cid: {
        "about": "Самый южный город Нидерландов", "taste": "", "fact": "", "photo": "https://x/m.jpg"})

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
                           "Rijksmuseum, the Van Gogh Museum and the Anne Frank House.\n\n== Cuisine ==\n"
                           "Raw herring is sold from street stalls.\n\n== See also ==\nList of cities",
                "thumbnail": {"source": "https://upload.wikimedia.org/thumb/a/ab/Amsterdam.jpg/1280px-Amsterdam.jpg"}}}}}

    monkeypatch.setattr(wikidata_books.requests, "get", lambda url, params, **_k: calls.append(params) or Response())
    for name in ("search_titles", "article_summary", "search_image"):  # отдельные запросы больше не нужны
        monkeypatch.setattr(wikidata_books, name, lambda *_a: calls.append("extra") or "")
    page = _REAL_WIKI("Amsterdam", "Netherlands")
    assert "Rijksmuseum" in page["text"]  # вся вводная часть, не только первый абзац
    assert "Cuisine: Raw herring" in page["text"] and "List of cities" not in page["text"]  # разделы о характере
    assert "exintro" not in calls[0]
    assert page["image"].endswith("1280px-Amsterdam.jpg")  # уменьшенная копия: полный файл больше лимита Telegram
    assert len(calls) == 1 and calls[0]["generator"] == "search" and calls[0]["pithumbsize"] == 1280


def test_card_falls_back_to_stock_photo_when_telegram_rejects(monkeypatch):
    import countries
    import myday
    sent = []
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Amsterdam", "cc": "NL"})
    monkeypatch.setattr(weather_location, "_city_intro", lambda _cid: {
        "about": "Столица Нидерландов", "taste": "", "fact": "", "photo": "https://up/huge.jpg"})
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


def test_golden_hour_photo_is_the_city_at_sunset_wide_and_small(monkeypatch):
    calls = []

    def page(index, title, width=4000, height=2600, mime="image/jpeg"):
        return {"index": index, "title": title, "imageinfo": [{
            "width": width, "height": height, "mime": mime, "thumburl": f"https://upload/{index}-1280px.jpg"}]}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"query": {"pages": {
                "1": page(1, "File:Alkmaar Grote Kerk.jpg"),  # без заката
                "2": page(2, "File:Sunset over Amsterdam.jpg"),  # другой город
                "3": page(3, "File:Alkmaar zonsondergang portrait.jpg", width=2000, height=3000),  # вертикальное
                "4": page(4, "File:Alkmaar sunset small.jpg", width=800, height=500),  # маленькое
                "5": page(5, "File:Alkmaar canal at sunset.jpg"),
                "6": page(6, "File:Alkmaar sunrise.jpg")}}}

    monkeypatch.setattr(wikidata_books.requests, "get", lambda url, params, **_k: calls.append((url, params))
                        or Response())
    assert _REAL_GOLDEN("Alkmaar") == "https://upload/5-1280px.jpg"
    url, params = calls[0]
    assert "commons.wikimedia.org" in url and params["iiurlwidth"] == 1280 and '"Alkmaar"' in params["gsrsearch"]
