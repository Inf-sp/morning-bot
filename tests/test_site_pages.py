"""Страницы сайта (docs/site.md): Гардероб, Кухня, Обучение и Досуг собираются из готового, без сети, ИИ и фоновых сборок."""
import json
from datetime import datetime, timedelta

import pytest
import requests

import config
import site_pages
import store
import util
from ui import site as site_ui

CID = "site-pages"
TODAY = datetime.now(config.TZ).date()
SOON = (TODAY + timedelta(days=5)).isoformat()
ITEMS = [{"id": "a", "name": "Белая футболка", "zone": "Верх"}, {"id": "b", "name": "Синяя рубашка", "zone": "Верх"},
         {"id": "c", "name": "Чёрные джинсы", "zone": "Низ", "last_used": "2026-12-01"}]


@pytest.fixture
def data(monkeypatch):
    """Настоящее хранилище в памяти с данными одного пользователя; сеть, ИИ и фоновые сборки запрещены."""
    import ai
    import countries
    import day_menu
    import leisure_concerts
    import leisure_hub
    import wardrobe
    saved = {}

    def deny(*_a, **_k):
        raise AssertionError("страницы собираются только из готового")

    for module, name in ((requests, "get"), (requests, "post"), (requests.Session, "request"), (ai, "llm_json"), (util, "build_off_loop")):
        monkeypatch.setattr(module, name, deny)
    monkeypatch.setattr(store, "_load", lambda key: json.loads(json.dumps(saved.get(key) or {})))
    monkeypatch.setattr(store, "get_profile", lambda _cid: json.loads(json.dumps(saved.get("profile") or {})))
    monkeypatch.setattr(store, "mutate_profile", lambda _cid, change: saved.__setitem__("profile", change(dict(saved.get("profile") or {}))[0]))
    monkeypatch.setattr(store, "get_list", lambda key, _cid: list(saved.get(key) or []))
    monkeypatch.setattr(store, "set_list", lambda key, _cid, items: saved.__setitem__(key, items))
    monkeypatch.setattr(store, "ensure_list_ids", lambda key, _cid: list(saved.get(key) or []))
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    monkeypatch.setattr(store, "learning_is_enabled", lambda _cid: True)
    monkeypatch.setattr(store, "get_learning_language", lambda _cid: "nl")
    monkeypatch.setattr(store, "load_wardrobe", lambda _cid: {"zones": {"Верх": {"Футболки": ITEMS[:1], "Рубашки": ITEMS[1:2]},
                                                                        "Низ": {"Джинсы": ITEMS[2:]}, "Обувь": {"Кеды": []}}})
    monkeypatch.setattr(store, "get_wardrobe_history", lambda _cid: [
        {"date": "2026-12-18", "item_ids": ["a"]}, {"date": "2026-12-20", "item_ids": ["a", "c"]}])
    monkeypatch.setattr(wardrobe, "_get_cached_look", lambda _cid: {"look_data": {"stats": {"forgotten": {"name": "Синяя рубашка", "days": 40}}}})
    monkeypatch.setattr(day_menu, "get_cached_day_menu", lambda _cid: {"cuisine": "italian", "dishes": {"dinner": {"name": "Паста"}}})
    monkeypatch.setattr(day_menu, "dish_fact", lambda cuisine, dish: f"{cuisine}: {dish['name']}")
    monkeypatch.setattr(day_menu, "planned_cuisine", lambda _cid, _day, previous: "japanese" if previous == "italian" else "")
    monkeypatch.setattr(leisure_hub, "hub_premieres", lambda _cid, _today: {
        "movie": [{"title": "Уличный боец", "date": SOON, "genres": "боевик, драма", "country_label": "🇩🇪 DE", "overview": "Турнир."}],
        "music": [{"artist": "Muse", "title": "Will", "date": SOON, "genre_label": "альбом", "url": "https://x.example/"}]})
    monkeypatch.setattr(leisure_concerts, "cached_favorite_concerts", lambda _cid, limit: [
        {"artist": "Muse", "title": "Muse live", "date": SOON, "time": "20:00", "venue": "Ziggo Dome", "city": "Amsterdam",
         "price": "от 60 EUR", "url": "https://t.example/"}][:limit])
    monkeypatch.setattr(countries, "artist_photo", lambda name, fetch=True: "" if fetch else f"https://p.example/{name}")
    saved[config.FAVORITE_MOVIES_KEY] = ["Зодиак (фильм, 2007)", {"id": "1", "name": "Severance"}]
    saved[config.FRIDGE_KEY] = [{"name": "курица", "cat": "мясо и птица", "on": True, "group": "chicken"},
                                {"name": "говядина", "cat": "мясо и птица", "on": False, "group": "beef"}]
    saved["profile"] = {"fridge_base_v": 5}
    saved[config.DICT_KEY] = [
        {"id": "w1", "term": "Gevolg", "article": "het", "translation": "следствие", "pos": "noun", "language": "nl", "srs_due_at": "2020-01-01"},
        {"id": "w2", "term": "Wachten", "translation": "ждать", "pos": "verb", "language": "nl", "srs_due_at": "2999-01-01"},
        {"id": "w3", "term": "House", "translation": "дом", "pos": "noun", "language": "en"}]
    return saved


def test_every_section_is_built_offline(data):
    pages = site_pages.build(CID)
    assert set(pages) == {"wardrobe", "kitchen", "learning", "leisure"}
    assert pages["wardrobe"] == {
        "closet": [{"name": "Футболки и рубашки", "items": [{"name": "Белая футболка", "last": "2026-12-20"}, {"name": "Синяя рубашка", "last": ""}]},
                   {"name": "Брюки и шорты", "items": [{"name": "Чёрные джинсы", "last": "2026-12-20"}]}],
        "forgotten": {"name": "Синяя рубашка", "days": 40}}
    assert pages["kitchen"] == {"fact": "italian: Паста", "cuisine": "Итальянская", "tomorrow": "Японская",
                                "products": [{"name": "Мясо и птица", "items": ["Курица"]}]}
    learning = pages["learning"]
    assert learning["lang"] == "nl" and learning["topic"]["name"] and learning["topic"]["examples"][0]["text"]
    assert learning["words"] == [["Wachten", "Ждать", "Глаголы", 0], ["Het gevolg", "Следствие", "Существительные", 1]]
    leisure = pages["leisure"]
    assert [item["name"] for item in leisure["premieres"]] == ["Уличный боец", "Muse — «Will»"]
    assert leisure["premieres"][0]["meta"].startswith("боевик, драма") and leisure["premieres"][1]["meta"].startswith("альбом")
    assert leisure["concerts"] == [{"name": "Muse", "date": SOON, "time": "20:00", "place": "Ziggo Dome, Amsterdam",
                                    "price": "от 60 EUR", "url": "https://t.example/", "photo": "https://p.example/Muse"}]
    assert leisure["library"] == [{"name": "Зодиак", "kind": "movie", "year": "2007"}, {"name": "Severance", "kind": "", "year": ""}]
    assert " · " not in json.dumps(pages, ensure_ascii=False)


def test_broken_section_does_not_take_the_others(data, monkeypatch):
    monkeypatch.setattr(store, "load_wardrobe", lambda _cid: 1 / 0)
    monkeypatch.setattr(store, "learning_is_enabled", lambda _cid: False)
    pages = site_pages.build(CID)
    assert "wardrobe" not in pages and pages["learning"] == {} and pages["kitchen"]["products"] and pages["leisure"]["library"]


def test_topic_without_a_card_shows_the_full_text():
    card = {"topic": "Er", "meaning": "там", "explain": "Полный разбор.", "more": "Er is", "more_translation": "Есть"}
    assert site_ui.topic(card, None) == {"name": "Er", "meaning": "там", "text": "Полный разбор.",
                                         "examples": [{"text": "Er is", "translation": "Есть"}]}
    lesson = {"meaning": "Наличие", "explain": "Коротко.", "examples": [{"text": "a", "translation": "б"}]}
    assert site_ui.topic(card, lesson) == {"name": "Er", "meaning": "Наличие", "text": "Коротко.", "examples": lesson["examples"]}
