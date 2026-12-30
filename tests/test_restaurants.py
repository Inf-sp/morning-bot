"""Кухня → «Лучшие рестораны»: подбор по качеству кухни, статья Telegraph, кэш на город, сообщение со ссылкой."""
import asyncio

import pytest

import ai
import config
import research
import restaurants
import store
import telegraph
import util
from ui import menu as menu_ui


_REAL_COLLECT, _REAL_KICK, _REAL_THEME = restaurants._collect, restaurants.kick, restaurants.theme  # до заглушек conftest
_REAL_OSM = research.osm_places


@pytest.fixture(autouse=True)
def _no_pauses(monkeypatch):
    """Паузы источников (util.mark_failed) — только внутри теста; поиск подменяет сам тест."""
    monkeypatch.setattr(util, "_TTL_CACHE", {})
    monkeypatch.setattr(restaurants, "_collect", _REAL_COLLECT)
    monkeypatch.setattr(research, "osm_places", lambda *_a, **_k: [])  # OpenStreetMap — без сети

_MAPS = [
    {"name": "Neder", "rating": 4.8, "reviews": 81, "price": "€€€€", "type": "Dutch restaurant",
     "address": "Laat 85, 1811 EK Alkmaar", "description": "", "thumbnail": "https://img/neder.jpg", "place_id": "p1"},
    {"name": "Rue de la Plume", "rating": 4.7, "reviews": 144, "price": "€€€", "type": "Fine dining restaurant",
     "address": "Veerstraat 22, Alkmaar", "description": "", "thumbnail": "", "place_id": "p2"},
    {"name": "Bistro Heerlijk Nel", "rating": 4.7, "reviews": 237, "price": "€€", "type": "Bistro",
     "address": "Verdronkenoord 131, Alkmaar", "description": "", "thumbnail": "", "place_id": "p3"},
    {"name": "Restaurant Granville", "rating": 4.6, "reviews": 19, "price": "€€€€", "type": "French restaurant",
     "address": "Lombardsteeg 7, Alkmaar", "description": "", "thumbnail": "", "place_id": "p4"},
    {"name": "'t Stokpaardje", "rating": 4.5, "reviews": 159, "price": "€€€€", "type": "French restaurant",
     "address": "Vrouwenstraat 1, Alkmaar", "description": "", "thumbnail": "", "place_id": "p5"},
    {"name": "Koffiehuis De Waag", "rating": 4.9, "reviews": 400, "price": "€", "type": "Coffee shop",
     "address": "Waagplein 2", "description": "", "thumbnail": "", "place_id": "p6"},  # кафе — не ресторан
    {"name": "Hidden Gem", "rating": 5.0, "reviews": 4, "price": "€€", "type": "Restaurant",
     "address": "Laat 1", "description": "", "thumbnail": "", "place_id": "p7"},  # мало отзывов
    {"name": "Snackbar Mooi", "rating": 4.6, "reviews": 300, "price": "€", "type": "Fast food restaurant",
     "address": "Laat 3", "description": "", "thumbnail": "", "place_id": "p8"},
]


def _kv(monkeypatch):
    data = {}
    monkeypatch.setattr(store, "_load", lambda key: data.get(key))

    def mutate(key, change):
        new, _ = change(data.get(key))
        data[key] = new
    monkeypatch.setattr(store, "mutate_kv", mutate)
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL", "country": "Нидерланды"})
    return data


def _sources(monkeypatch, calls):
    monkeypatch.setattr(research, "serpapi_maps", lambda query, **_k: calls.append(query) or list(_MAPS))
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: [
        {"title": "Neder – Alkmaar – a MICHELIN Guide Restaurant", "url": "https://guide.michelin.com/nl/neder",
         "content": "Neder: everything on the plate comes from the Netherlands."}])

    def llm_json(prompt, *_a, **kwargs):
        calls.append(kwargs.get("tier"))
        return {"items": [{"name": "Neder", "about": "Современная нидерландская кухня из сезонных продуктов с ферм"},
                          {"name": "Rue de la Plume", "about": "Авторское меню-сюрприз и винные сочетания"}],
                "pick": "Всё на тарелке — из Нидерландов, и кухню отметил Michelin Guide"}
    monkeypatch.setattr(ai, "llm_json", llm_json)


def test_rank_is_by_kitchen_quality_not_popularity():
    found = restaurants.rank(_MAPS, "neder alkmaar a michelin guide restaurant")
    names = [item["name"] for item in found]
    assert names[0] == "Neder" and found[0]["michelin"] and len(found) == restaurants._TOP
    assert not {"Koffiehuis De Waag", "Hidden Gem", "Snackbar Mooi"} & set(names)  # кафе, мало отзывов, фастфуд
    assert names.index("Rue de la Plume") < names.index("Bistro Heerlijk Nel")  # дороже и авторская — выше


def test_article_is_built_once_per_city_and_shared(monkeypatch):
    data, calls, pages = _kv(monkeypatch), [], []
    _sources(monkeypatch, calls)
    monkeypatch.setattr(telegraph, "create_page", lambda title, nodes, author="": pages.append((title, nodes, author))
                        or {"path": "Rest-12-13", "url": "https://telegra.ph/Rest-12-13"})
    found = restaurants.ensure("42")
    assert found["url"] == "https://telegra.ph/Rest-12-13" and found["items"][0]["name"] == "Neder"
    assert found["items"][0]["about"].startswith("Современная нидерландская")
    assert calls == ["best restaurants in Alkmaar Netherlands", "smart"]  # поиск на английском
    title, nodes, author = pages[0]
    assert title == "Лучшие рестораны · Alkmaar" and author == "Кухня"
    text = str(nodes)
    assert "Мой выбор №1" in text and "Топ ресторанов" in text and "Почему он: " in text
    assert "★ 4.8 · 81 отзыв · €€€€ · Laat 85 · Michelin Guide" in text
    assert "google.com/maps/search" in text and "По данным Google Maps и Michelin Guide" in text
    assert "alkmaar|NL" in data[config.RESTAURANTS_KEY]
    assert restaurants.ensure("43") == found and len(pages) == 1 and calls.count("smart") == 1  # другой — из кэша
    assert restaurants.cached("42")["url"] == found["url"]


def test_nothing_found_is_honest_and_not_asked_again_today(monkeypatch):
    _kv(monkeypatch)
    calls = []
    monkeypatch.setattr(research, "serpapi_maps", lambda query, **_k: calls.append(query) or [])
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: [])  # и гиды ничего не дали
    assert restaurants.ensure("42")["items"] == [] and restaurants.ensure("42")["items"] == []
    assert len(calls) == 1
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)
    asyncio.run(restaurants.send(Bot(), "42"))
    assert sent[0]["text"] == "Не нашёл ресторанов с хорошими оценками в Alkmaar. Открой все на карте."
    maps = sent[0]["reply_markup"].inline_keyboard[0][0]
    assert maps.url == "https://www.google.com/maps/search/?api=1&query=restaurants+Alkmaar+Netherlands"


def test_ready_article_comes_at_once_with_preview(monkeypatch):
    _kv(monkeypatch)
    _sources(monkeypatch, [])
    monkeypatch.setattr(telegraph, "create_page", lambda *_a, **_k: {"path": "R", "url": "https://telegra.ph/R"})
    restaurants.ensure("42")
    monkeypatch.setattr(research, "serpapi_maps", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("сеть")))
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)
    asyncio.run(restaurants.send(Bot(), "42"))
    msg = sent[0]
    assert msg["text"].startswith("Лучшие рестораны · Alkmaar, NL 🇳🇱\n\nЛучшие по качеству кухни, а не по популярности.")
    assert msg["text"].endswith("Мой выбор: Neder — современная нидерландская кухня из сезонных продуктов с ферм.")
    assert "link_preview_options" not in msg  # ссылка — в кнопке, без превью
    rows = msg["reply_markup"].inline_keyboard
    assert [(b.text, b.url) for b in rows[0]] == [("📰 Открыть статью", "https://telegra.ph/R")]
    assert [b.callback_data for b in rows[1]] == ["food_card", "m_menu"]


def test_without_telegraph_the_list_is_in_the_message():
    items = restaurants.rank(_MAPS)
    msg = menu_ui.restaurants_message("Лучшие рестораны", "", "Alkmaar", "NL", items, "", "")
    assert "Топ ресторанов:\n• Neder · ★ 4.8 · 81 отзыв · €€€€ · Laat 85\n" in msg.text


def test_kitchen_has_best_restaurants_button():
    home = [b.callback_data for row in menu_ui.food_card_kb().inline_keyboard for b in row]
    assert home.index("food_mine") < home.index("food_rest")
    trip = menu_ui.day_menu({}, cuisine_label="Южноафриканская", trip=True, trip_dish={"name": "Bobotie"})
    assert "food_rest" in [b.callback_data for row in trip.reply_markup.inline_keyboard for b in row]


_GUIDE_PAGES = [
    {"url": "https://guide.michelin.com/nl/en/noord-holland/alkmaar/restaurant/neder", "title": "Neder – MICHELIN Guide",
     "content": "Neder, Laat 85, Alkmaar. At Neder everything on the plate comes from the Netherlands."},
    {"url": "https://www.thefork.com/restaurants/alkmaar", "title": "Best restaurants in Alkmaar",
     "content": "Rue de la Plume — 9.2/10 — creative surprise menu. Neder — 9.4/10 — Dutch fine dining. "
                "Bistro Nel — 8.8/10 — seasonal bistro. "
                "Koffiehuis De Waag — 9.0/10 — coffee."},
]


def _guides(monkeypatch, rows):
    monkeypatch.setattr(research, "serpapi_maps", lambda *_a, **_k: [])  # нет ключа или лимит кончился
    searches = []
    monkeypatch.setattr(research, "web_search", lambda query, **_k: searches.append(query) or list(_GUIDE_PAGES))

    def llm_json(prompt, *_a, schema=None, **_k):
        if '"restaurants"' in prompt:
            return {"restaurants": rows}
        return {"items": [], "pick": ""}
    monkeypatch.setattr(ai, "llm_json", llm_json)
    return searches


def test_without_serpapi_the_article_comes_from_guides_checked_against_pages(monkeypatch):
    _kv(monkeypatch)
    michelin, thefork = (page["url"] for page in _GUIDE_PAGES)
    searches = _guides(monkeypatch, [
        {"name": "Rue de la Plume", "type": "Fine dining restaurant", "address": "", "rating": "9.2/10",
         "url": thefork, "evidence": "Rue de la Plume — 9.2/10 — creative surprise menu"},
        {"name": "Neder", "type": "Dutch restaurant", "address": "Laat 85", "rating": "", "url": michelin,
         "evidence": "At Neder everything on the plate comes from the Netherlands"},
        {"name": "Neder", "type": "", "address": "", "rating": "9.9/10", "url": thefork,  # оценки нет в цитате
         "evidence": "Neder — 9.4/10 — Dutch fine dining"},
        {"name": "De Rijk", "type": "Restaurant", "address": "", "rating": "", "url": thefork,  # нет на странице
         "evidence": "De Rijk is great"},
        {"name": "Koffiehuis De Waag", "type": "Coffee shop", "address": "", "rating": "9.0/10", "url": thefork,
         "evidence": "Koffiehuis De Waag — 9.0/10 — coffee"},
        {"name": "Zuid", "type": "Restaurant", "address": "", "rating": "", "url": thefork,  # цитата выдумана
         "evidence": "Zuid serves the best steak"},
        {"name": "Bistro Nel", "type": "Bistro", "address": "", "rating": "8.8/10", "url": thefork,
         "evidence": "Bistro Nel — 8.8/10 — seasonal bistro"},
    ])
    monkeypatch.setattr(telegraph, "create_page", lambda *_a, **_k: {"path": "R", "url": "https://telegra.ph/R"})
    found = restaurants.ensure("42")
    assert [item["name"] for item in found["items"]] == ["Neder", "Rue de la Plume", "Bistro Nel"]  # Michelin первым
    neder, plume, _nel = found["items"]
    assert neder["sources"] == ["Michelin Guide", "TheFork"] and neder["address"] == "Laat 85"
    assert [label for label, _url in neder["reviews_urls"]] == ["Michelin Guide", "TheFork"]  # «Обзор …» в статье
    assert neder["guide_rating"] == ""  # «9.9/10» нет в цитате — оценки нет
    assert menu_ui.restaurant_meta(neder) == "Laat 85 · Michelin Guide"
    assert menu_ui.restaurant_meta(plume) == "TheFork 9.2/10"
    assert menu_ui.restaurants_sources(found["items"]) == "Michelin Guide и TheFork"
    assert all("{" not in query and "Alkmaar Netherlands" in query for query in searches) and len(searches) == 2


def test_both_sources_down_is_not_remembered_as_empty(monkeypatch):
    data = _kv(monkeypatch)
    monkeypatch.setattr(research, "serpapi_maps", lambda *_a, **_k: (_ for _ in ()).throw(ConnectionError("down")))
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: (_ for _ in ()).throw(ConnectionError("down")))
    assert restaurants.ensure("42")["items"] == []
    assert config.RESTAURANTS_KEY not in data  # сбой — не «ничего нет»: позже спросим снова


def test_kitchen_button_opens_ready_article_at_once(monkeypatch):
    import menu
    _kv(monkeypatch)
    assert restaurants.article_url("42") == ""
    button = menu_ui.food_card_kb().inline_keyboard[1][0]
    assert (button.callback_data, button.url) == ("food_rest", None)  # статьи нет — собирает по нажатию
    _sources(monkeypatch, [])
    monkeypatch.setattr(telegraph, "create_page", lambda *_a, **_k: {"path": "R", "url": "https://telegra.ph/R"})
    restaurants.ensure("42")
    assert menu._restaurants_url("42") == "https://telegra.ph/R"
    button = menu_ui.food_card_kb(restaurants_url="https://telegra.ph/R").inline_keyboard[1][0]
    assert (button.text, button.url, button.callback_data) == ("🍽 Куда сходить", "https://telegra.ph/R", None)
    trip = menu_ui.day_menu({}, cuisine_label="Южноафриканская", trip=True, trip_dish={"name": "Bobotie"},
                            restaurants_url="https://telegra.ph/R")
    assert "https://telegra.ph/R" in [b.url for row in trip.reply_markup.inline_keyboard for b in row]


def test_kitchen_builds_missing_article_in_background_once(monkeypatch):
    _kv(monkeypatch)
    built = []
    monkeypatch.setattr(restaurants, "ensure", lambda cid: built.append(cid) or {})

    async def run():
        _REAL_KICK("42")
        _REAL_KICK("42")  # второе открытие Кухни — без новой сборки (пауза 10 минут)
        await asyncio.sleep(0.05)
    asyncio.run(run())
    assert built == ["42"]


def test_theme_changes_every_week_and_is_the_same_all_week():
    from datetime import date, timedelta
    monday = date(2026, 12, 14)
    week = {_REAL_THEME(monday + timedelta(days=d))["key"] for d in range(7)}
    assert len(week) == 1  # понедельник–воскресенье — одна тема
    keys = [_REAL_THEME(monday + timedelta(weeks=w))["key"] for w in range(len(restaurants.THEMES))]
    assert sorted(keys) == sorted(t["key"] for t in restaurants.THEMES)  # за 5 недель — все темы по разу


def _theme(monkeypatch, key):
    topic = next(t for t in restaurants.THEMES if t["key"] == key)
    monkeypatch.setattr(restaurants, "theme", lambda _day=None: topic)
    return topic


_BREAKFAST = [
    {"name": "Bakkerij Bart", "rating": 4.8, "reviews": 120, "type": "Bakery", "address": "Laat 5"},
    {"name": "Brunch Club", "rating": 4.7, "reviews": 90, "type": "Brunch restaurant", "address": "Laat 7"},
    {"name": "Café De Toog", "rating": 4.9, "reviews": 300, "type": "Bar", "address": "Laat 9"},  # бар — нет
    {"name": "Neder", "rating": 4.8, "reviews": 81, "type": "Dutch restaurant", "address": "Laat 85"},  # не завтрак
    {"name": "De Ontbijtkamer", "rating": 4.6, "reviews": 50, "type": "Breakfast restaurant", "address": "Laat 11"},
]


def test_breakfast_week_takes_cafes_and_bakeries_but_not_bars(monkeypatch):
    topic = _theme(monkeypatch, "breakfast")
    assert [i["name"] for i in restaurants.rank(_BREAKFAST, topic=topic)] == ["Bakkerij Bart", "Brunch Club",
                                                                                "De Ontbijtkamer"]


def test_asian_week_takes_only_asian_kitchen(monkeypatch):
    topic = _theme(monkeypatch, "asian")
    found = [*_MAPS, {"name": "Umami Sushi", "rating": 4.7, "reviews": 200, "type": "Sushi restaurant",
                      "address": "Laat 50"},
             {"name": "Bangkok Kitchen", "rating": 4.6, "reviews": 80, "type": "Thai restaurant", "address": "Laat 60"}]
    assert [i["name"] for i in restaurants.rank(found, topic=topic)] == ["Umami Sushi", "Bangkok Kitchen"]


def test_week_theme_has_own_article_query_and_button(monkeypatch):
    data = _kv(monkeypatch)
    _theme(monkeypatch, "breakfast")
    calls = []
    _sources(monkeypatch, calls)
    monkeypatch.setattr(research, "serpapi_maps", lambda query, **_k: calls.append(query) or list(_BREAKFAST))
    titles = []
    monkeypatch.setattr(telegraph, "create_page",
                        lambda title, *_a, **_k: titles.append(title) or {"path": "B", "url": "https://telegra.ph/B"})
    found = restaurants.ensure("42")
    assert calls[0] == "best breakfast brunch in Alkmaar Netherlands"
    assert titles == ["Лучшие завтраки · Alkmaar"]
    assert set(data[config.RESTAURANTS_KEY]) == {"alkmaar|NL|breakfast"}  # «лучшие рестораны» не затёрты
    assert found["theme"]["title"] == "Лучшие завтраки"
    assert restaurants.article_url("42") == "https://telegra.ph/B"
    button = menu_ui.food_card_kb(restaurants_url=restaurants.article_url("42")).inline_keyboard[1][0]
    assert (button.text, button.url) == ("🍽 Куда сходить", "https://telegra.ph/B")  # подпись — одна, не тема


def test_new_week_opens_last_ready_article_until_its_own_is_built(monkeypatch):
    _kv(monkeypatch)
    _sources(monkeypatch, [])
    monkeypatch.setattr(telegraph, "create_page", lambda *_a, **_k: {"path": "R", "url": "https://telegra.ph/R"})
    restaurants.ensure("42")  # неделя «Лучших ресторанов»
    _theme(monkeypatch, "breakfast")  # новая неделя: статьи завтраков ещё нет
    assert restaurants.cached("42") == {}
    assert restaurants.article_url("42") == "https://telegra.ph/R"  # кнопка всё равно сразу открывает статью


_ITALIAN = [
    {"name": "Il Colosseo", "rating": 4.6, "reviews": 81, "type": "Italian restaurant", "address": "Schoutenstraat 12"},
    {"name": "Mamma Peppino", "rating": 4.5, "reviews": 123, "type": "Restaurant", "address": "Vrouwenstraat 16"},
    {"name": "Roberto bar e cucina", "rating": 4.1, "reviews": 103, "type": "Italian restaurant",
     "address": "Kennemerstraatweg 159"},
    {"name": "Pizza Beppe Mient", "rating": 5.0, "reviews": 7, "type": "Pizza restaurant", "address": "Mient 6"},
    {"name": "Restaurant Vito", "rating": 3.8, "reviews": 141, "type": "Italian restaurant", "address": "Turfmarkt 1"},
    {"name": "Neder", "rating": 4.8, "reviews": 81, "type": "Dutch restaurant", "address": "Laat 85"},  # чужая кухня
    {"name": "Nonna", "rating": 5.0, "reviews": 3, "type": "Italian restaurant", "address": "Laat 2"},  # 3 отзыва
    {"name": "Trattoria Bassa", "rating": 3.5, "reviews": 90, "type": "Italian restaurant", "address": "Laat 4"},
]


def test_fewer_than_three_checked_places_adds_a_looser_second_round(monkeypatch):
    topic = _theme(monkeypatch, "italian")
    names = [item["name"] for item in restaurants.rank(_ITALIAN, topic=topic)]
    assert names[0] == "Il Colosseo"  # проверенный (от 4.3 и 15 отзывов) — первым
    assert sorted(names[1:]) == sorted(["Mamma Peppino", "Roberto bar e cucina", "Pizza Beppe Mient",
                                        "Restaurant Vito"])  # тип «Restaurant» из выдачи темы — тоже


def test_article_always_has_three_places_or_none(monkeypatch):
    _kv(monkeypatch)
    _theme(monkeypatch, "italian")
    _sources(monkeypatch, [])
    monkeypatch.setattr(research, "serpapi_maps", lambda *_a, **_k: list(_ITALIAN[:1]) + list(_ITALIAN[5:]))
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: [])  # гиды ничего не добавили
    monkeypatch.setattr(telegraph, "create_page", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("статья")))
    assert restaurants.ensure("42")["items"] == []  # одно место — не статья


def test_article_has_if_you_want_cheatsheet():
    items = [{"name": "Il Colosseo", "want": "настоящей домашней пасты"},
             {"name": "Pizza Beppe Mient", "want": "неаполитанской пиццы"}, {"name": "Restaurant Vito", "want": ""}]
    nodes = menu_ui.restaurants_nodes(items, "")
    lists = [node for node in nodes if node["tag"] == "ul"]
    assert {"tag": "h3", "children": ["Если хочется…"]} in nodes
    assert [li["children"] for li in lists[0]["children"]] == [
        ["Настоящей домашней пасты — ", {"tag": "strong", "children": ["Il Colosseo"]}],
        ["Неаполитанской пиццы — ", {"tag": "strong", "children": ["Pizza Beppe Mient"]}]]


_OSM = [
    {"name": "Il Colosseo", "type": "Italian restaurant", "cuisine": "italian", "address": "Schoutenstraat 12",
     "website": "https://ilcolosseo.nl", "lat": 52.632, "lon": 4.748},
    {"name": "Mamma Peppino", "type": "Italian restaurant", "cuisine": "italian", "address": "Vrouwenstraat 16",
     "website": "", "lat": 52.631, "lon": 4.746},
    {"name": "Pizza Beppe Mient", "type": "Pizza restaurant", "cuisine": "pizza", "address": "Mient 6",
     "website": "https://beppe.nl", "lat": 52.640, "lon": 4.760},
    {"name": "Doner King", "type": "Kebab fast food", "cuisine": "kebab", "address": "Laat 9",
     "website": "", "lat": 52.631, "lon": 4.747},
]


def test_without_ratings_sources_openstreetmap_still_gives_three_places_and_map_link(monkeypatch):
    data = _kv(monkeypatch)
    data_settings = {"city": "Alkmaar", "cc": "NL", "country": "Нидерланды", "lat": 52.6316, "lon": 4.7485}
    monkeypatch.setattr(store, "get_settings", lambda _cid: data_settings)
    _theme(monkeypatch, "italian")
    _sources(monkeypatch, [])
    monkeypatch.setattr(research, "serpapi_maps", lambda *_a, **_k: [])  # лимит SerpAPI кончился
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: [])  # гиды молчат
    asked = []
    monkeypatch.setattr(research, "osm_places",
                        lambda lat, lon, amenities, cuisine, radius: asked.append((amenities, cuisine)) or list(_OSM))
    pages = []
    monkeypatch.setattr(telegraph, "create_page",
                        lambda title, nodes, **_k: pages.append(nodes) or {"path": "I", "url": "https://telegra.ph/I"})
    found = restaurants.ensure("42")
    assert asked == [("restaurant", "italian|pizza")]
    assert [item["name"] for item in found["items"]] == ["Il Colosseo", "Pizza Beppe Mient", "Mamma Peppino"]
    assert menu_ui.restaurants_sources(found["items"]) == "OpenStreetMap"
    links = [child for node in pages[0] for child in node.get("children", []) if isinstance(child, dict)
             and child.get("tag") == "a"]
    assert {"tag": "a", "attrs": {"href": "https://ilcolosseo.nl"}, "children": ["Сайт и меню"]} in links
    assert {"tag": "a", "attrs": {"href": "https://www.google.com/maps/search/?api=1&query=italian+restaurants+"
                                          "Alkmaar+Netherlands"},
            "children": ["Все итальянские рестораны на Google Картах"]} in links
    assert set(data[config.RESTAURANTS_KEY]) == {"alkmaar|NL|italian"}


def test_osm_places_reads_overpass_tags(monkeypatch):
    sent = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"elements": [
                {"type": "node", "lat": 52.63, "lon": 4.75, "tags": {
                    "name": "Il Colosseo", "amenity": "restaurant", "cuisine": "italian;regional",
                    "addr:street": "Schoutenstraat", "addr:housenumber": "12", "website": "https://ilcolosseo.nl"}},
                {"type": "way", "center": {"lat": 52.64, "lon": 4.76}, "tags": {
                    "name": "Beppe", "amenity": "restaurant", "cuisine": "pizza"}},
                {"type": "node", "lat": 52.6, "lon": 4.7, "tags": {"amenity": "restaurant"}}]}  # без имени — нет

    monkeypatch.setattr(research.requests, "post", lambda url, data, **_k: sent.update(url=url, **data) or Response())
    rows = _REAL_OSM(52.6316, 4.7485, "restaurant", "italian|pizza", 3000)
    assert sent["url"] == "https://overpass-api.de/api/interpreter"
    assert '[bbox:52.60457,4.70397,52.65863,4.79303];nwr["amenity"~"^(restaurant)$"]["name"]["cuisine"~"italian|pizza",i];' \
        in sent["data"]
    assert [(row["name"], row["type"], row["address"]) for row in rows] == [
        ("Il Colosseo", "Italian restaurant", "Schoutenstraat 12"), ("Beppe", "Pizza restaurant", "")]


def test_every_place_has_a_row_of_links():
    item = {"name": "Neder", "address": "Laat 85, Alkmaar", "place_id": "p1", "website": "https://neder.nl",
            "reviews_urls": [["Michelin Guide", "https://guide.michelin.com/neder"]]}
    nodes = menu_ui.restaurants_nodes([item, {"name": "Vito"}, {"name": "Beppe"}], "")
    rows = [node["children"] for node in nodes if node["tag"] == "p" and node["children"]
            and isinstance(node["children"][0], dict) and node["children"][0].get("tag") == "a"]
    first = rows[0]
    assert [part if isinstance(part, str) else part["children"][0] for part in first] == [
        "Google Карты", " · ", "Сайт и меню", " · ", "Обзор Michelin Guide"]
    assert first[0]["attrs"]["href"].startswith("https://www.google.com/maps/search/?api=1&query=Neder")
    assert [part["children"][0] for part in rows[1]] == ["Google Карты"]  # без сайта — только карта


def test_old_article_stays_the_button_link_and_is_edited_in_place(monkeypatch):
    data = _kv(monkeypatch)
    data[config.RESTAURANTS_KEY] = {"alkmaar|NL": {"v": 1, "ts": 1, "items": [{"name": "Neder"}],
                                                   "path": "Old-12", "url": "https://telegra.ph/Old-12"}}
    assert restaurants.cached("42") == {}  # прежняя версия — не готовая подборка
    assert restaurants.article_url("42") == "https://telegra.ph/Old-12"  # но кнопка всё равно сразу ссылка
    _sources(monkeypatch, [])
    edited = []
    monkeypatch.setattr(telegraph, "create_page", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("новая")))
    monkeypatch.setattr(telegraph, "edit_page", lambda path, *_a, **_k: edited.append(path) or {
        "path": path, "url": f"https://telegra.ph/{path}"})
    assert restaurants.ensure("42")["url"] == "https://telegra.ph/Old-12" and edited == ["Old-12"]


def _kitchen_swap(monkeypatch, moved):
    import menu
    import telegram_runtime
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    edits = {"n": 0}
    monkeypatch.setattr(telegram_runtime, "message_content_edits", lambda *_a: edits["n"])
    monkeypatch.setattr(util, "background", lambda coro, _name: asyncio.ensure_future(coro))
    monkeypatch.setattr(restaurants, "article_url", lambda _cid: "https://telegra.ph/New")
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("🍽 Куда сходить", callback_data="food_rest")],
                                   [InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")]])
    swapped = []

    class Bot:
        async def edit_message_reply_markup(self, **kwargs):
            swapped.append(kwargs)

    async def run():
        building = asyncio.get_running_loop().create_future()
        menu._link_when_ready(Bot(), "42", type("M", (), {"message_id": 7})(), markup, building)
        edits["n"] += moved  # пользователь ушёл с экрана Кухни
        building.set_result({})
        await asyncio.sleep(0.01)
    asyncio.run(run())
    return swapped


def test_new_city_kitchen_button_becomes_the_link_on_the_open_screen(monkeypatch):
    swapped = _kitchen_swap(monkeypatch, moved=0)
    first = swapped[0]["reply_markup"].inline_keyboard[0][0]
    assert (swapped[0]["message_id"], first.text, first.url) == (7, "🍽 Куда сходить", "https://telegra.ph/New")
    assert swapped[0]["reply_markup"].inline_keyboard[1][0].callback_data == "m_menu"


def test_kitchen_button_is_not_touched_after_user_left_the_screen(monkeypatch):
    assert _kitchen_swap(monkeypatch, moved=1) == []


def test_one_failed_source_is_not_remembered_as_nothing_found(monkeypatch):
    data = _kv(monkeypatch)
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL", "country": "Нидерланды",
                                                             "lat": 52.63, "lon": 4.75})
    _theme(monkeypatch, "italian")
    monkeypatch.setattr(research, "serpapi_maps", lambda *_a, **_k: [])  # лимит SerpAPI кончился — без ошибки
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: [])
    monkeypatch.setattr(research, "osm_places", lambda *_a, **_k: (_ for _ in ()).throw(ConnectionError("429")))
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)
    asyncio.run(restaurants.send(Bot(), "42"))
    assert sent[0]["text"] == "⏳ Сейчас не получилось собрать статью. Попробуй через несколько минут."
    assert sent[0]["reply_markup"].inline_keyboard[0][0].url.startswith("https://www.google.com/maps/search/")
    assert config.RESTAURANTS_KEY not in data  # сбой не запомнен как «не нашёл» на сутки


def test_osm_place_with_several_cuisines_fits_the_theme(monkeypatch):
    topic = _theme(monkeypatch, "italian")
    found = [{"name": "Da Mario", "type": "Regional restaurant", "cuisine": "regional, italian", "website": "",
              "distance": 0.2}]
    assert [item["name"] for item in restaurants.rank(found, source="osm", topic=topic)] == ["Da Mario"]


def test_overpass_busy_uses_the_reserve_server(monkeypatch):
    servers = []

    class Response:
        def __init__(self, url):
            self.url = url

        def raise_for_status(self):
            if "overpass-api.de" in self.url:
                raise ConnectionError("429 Too Many Requests")

        def json(self):
            return {"elements": [{"type": "node", "lat": 52.63, "lon": 4.75,
                                  "tags": {"name": "Il Colosseo", "amenity": "restaurant", "cuisine": "italian"}}]}

    monkeypatch.setattr(research.requests, "post", lambda url, **_k: servers.append(url) or Response(url))
    rows = _REAL_OSM(52.63, 4.75, "restaurant", "italian|pizza", 3000)
    assert [row["name"] for row in rows] == ["Il Colosseo"]
    assert servers == list(research._OVERPASS_SERVERS[:2])  # основной упал — ответил первый запасной


def test_cafes_week_takes_coffee_places_but_not_bars(monkeypatch):
    topic = _theme(monkeypatch, "cafes")
    found = [{"name": "Koffiehuis De Waag", "rating": 4.9, "reviews": 400, "type": "Coffee shop", "address": "Waagplein 2"},
             {"name": "Bakkerij Bart", "rating": 4.8, "reviews": 120, "type": "Bakery", "address": "Laat 5"},
             {"name": "Café De Toog", "rating": 4.9, "reviews": 300, "type": "Bar", "address": "Laat 9"},
             {"name": "Neder", "rating": 4.8, "reviews": 81, "type": "Dutch restaurant", "address": "Laat 85"}]
    assert [i["name"] for i in restaurants.rank(found, topic=topic)] == ["Koffiehuis De Waag", "Bakkerij Bart"]
    assert {t["key"] for t in restaurants.THEMES} >= {"cafes", "vegetarian", "mediterranean", "burgers"}


def test_new_article_takes_places_not_shown_in_other_articles_first(monkeypatch):
    data = _kv(monkeypatch)
    data[config.RESTAURANTS_KEY] = {"alkmaar|NL|italian": {"v": 4, "ts": 1, "url": "https://telegra.ph/I", "items": [
        {"name": "Neder"}, {"name": "Rue de la Plume"}]}}  # уже были в другой статье города
    _sources(monkeypatch, [])
    monkeypatch.setattr(telegraph, "create_page", lambda *_a, **_k: {"path": "R", "url": "https://telegra.ph/R"})
    names = [item["name"] for item in restaurants.ensure("42")["items"]]
    assert set(names[:3]) == {"Bistro Heerlijk Nel", "Restaurant Granville", "'t Stokpaardje"}  # свежие — первыми
    assert set(names[3:]) == {"Neder", "Rue de la Plume"}  # повторы — только после них

def test_foreign_map_results_dropped_and_honest_message(monkeypatch):
    """Google Maps может вернуть места из другой страны/города — фильтр по адресу."""
    _kv(monkeypatch)
    monkeypatch.setattr(research, "serpapi_maps", lambda *_a, **_k: [
        {
            "name": "Holy Land Cafe",
            "rating": 5.0,
            "reviews": 50,
            "price": "€€€",
            "type": "Cafe",
            "address": "123 Main St, Beverly Hills, USA",
            "description": "",
            "thumbnail": "",
            "place_id": "f1",
        }
    ])
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: [])  # гиды ничего не дали
    found = restaurants.ensure("42")
    assert found["items"] == []
    assert found["pick"] == ""

