"""Кухня → «Лучшие рестораны»: подбор по качеству кухни, статья Telegraph, кэш на город, сообщение со ссылкой."""
import asyncio

import ai
import config
import research
import restaurants
import store
import telegraph
from ui import menu as menu_ui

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
    assert restaurants.ensure("42")["items"] == [] and restaurants.ensure("42")["items"] == []
    assert len(calls) == 1
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs["text"])
    asyncio.run(restaurants.send(Bot(), "42"))
    assert sent == ["Не нашёл ресторанов с хорошими оценками в Alkmaar. Попробуй позже."]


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
    assert "Мой выбор: Neder — современная нидерландская кухня из сезонных продуктов с ферм.\n\nhttps://telegra.ph/R" in (
        msg["text"])
    assert msg["link_preview_options"].url == "https://telegra.ph/R"
    assert [[b.callback_data for b in row] for row in msg["reply_markup"].inline_keyboard] == [["food_card", "m_menu"]]


def test_without_telegraph_the_list_is_in_the_message():
    items = restaurants.rank(_MAPS)
    msg = menu_ui.restaurants_message("Alkmaar", "NL", items, "", "")
    assert "Топ ресторанов:\n• Neder · ★ 4.8 · 81 отзыв · €€€€ · Laat 85\n" in msg.text


def test_kitchen_has_best_restaurants_button():
    home = [b.callback_data for row in menu_ui.food_card_kb().inline_keyboard for b in row]
    assert home.index("food_mine") < home.index("food_rest")
    trip = menu_ui.day_menu({}, cuisine_label="Южноафриканская", trip=True, trip_dish={"name": "Bobotie"})
    assert "food_rest" in [b.callback_data for row in trip.reply_markup.inline_keyboard for b in row]
