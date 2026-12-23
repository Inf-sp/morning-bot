"""Страницы сайта (docs/site.md): Гардероб, Кухня, Обучение и Досуг собираются из готового, без сети, ИИ и фоновых сборок."""
import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import requests

import config
import countries
import site_pages
import store
import telegram_runtime
import tmdb
import util
from ui import leisure as leisure_ui
from ui import menu as menu_ui
from ui import site as site_ui

CID = "site-pages"
TODAY = datetime.now(config.TZ).date()
TMDB, DEEZER = "https://image.tmdb.org/t/p", "https://cdn-images.dzcdn.net/images/artist"
SOON = (TODAY + timedelta(days=5)).isoformat()
ITEMS = [{"id": "a", "name": "Белая футболка", "zone": "Верх"}, {"id": "b", "name": "Синяя рубашка", "zone": "Верх"},
         {"id": "c", "name": "Чёрные джинсы", "zone": "Низ", "last_used": "2026-12-01"}]


@pytest.fixture
def data(monkeypatch):
    """Настоящее хранилище в памяти с данными одного пользователя; сеть, ИИ и фоновые сборки запрещены."""
    import ai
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
        "movie": [{"title": "Уличный боец", "date": SOON, "genres": "боевик, драма", "country_label": "🇩🇪 DE", "overview": "Турнир.",
                   "poster_vertical": f"{TMDB}/w500/s.jpg"}],
        "music": [{"artist": "Muse", "title": "Will", "date": SOON, "genre_label": "альбом", "url": "https://x.example/",
                   "cover": "https://is1-ssl.mzstatic.com/a.jpg"}]})
    monkeypatch.setattr(leisure_concerts, "cached_favorite_concerts", lambda _cid, limit: [
        {"artist": "Muse", "title": "Muse live", "date": SOON, "time": "20:00", "venue": "Ziggo Dome", "city": "Amsterdam",
         "price": "от 60 EUR", "url": "https://t.example/"}][:limit])
    monkeypatch.setattr(countries, "artist_photo", lambda name, fetch=True: deny() if fetch else f"{DEEZER}/{name}/1000x1000-0.jpg")
    saved[config.TITLE_POSTER_KEY] = {"movie|2007|зодиак": {"ts": time.time(), "value": f"{TMDB}/w500/z.jpg"}}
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
    assert leisure["premieres"][0]["meta"].startswith("боевик, драма, DE") and leisure["premieres"][1]["meta"].startswith("альбом")
    assert leisure["concerts"] == [{"name": "Muse", "date": SOON, "time": "20:00", "place": "Ziggo Dome, Amsterdam",
                                    "price": "от 60 EUR", "url": "https://t.example/", "photo": f"{DEEZER}/Muse/500x500-0.jpg"}]
    assert leisure["library"] == [{"name": "Зодиак", "kind": "movie", "year": "2007", "poster": f"{TMDB}/w342/z.jpg"}, {"name": "Severance"}]
    assert leisure["premieres"][0]["poster"] == f"{TMDB}/w342/s.jpg" and "poster" not in leisure["premieres"][1]
    assert " · " not in json.dumps(pages, ensure_ascii=False)


def test_only_two_picture_hosts_reach_the_site():
    """Обложка с чужого адреса или похожий домен — без картинки: браузер её всё равно не загрузит (web/public/_headers)."""
    assert site_ui.picture(f"{TMDB}/w500/a.jpg") == f"{TMDB}/w342/a.jpg"
    assert site_ui.picture("https://cdn-images.dzcdn.net/images/cover/x/1000x1000-000000-80-0-0.jpg").endswith("/500x500-000000-80-0-0.jpg")
    for url in (None, "", "http://image.tmdb.org/t/p/w500/a.jpg", "https://image.tmdb.org.evil.example/t/p/w500/a.jpg",
                "https://evil.example/x.dzcdn.net/a.jpg", "https://is1-ssl.mzstatic.com/a.jpg"):
        assert site_ui.picture(url) == ""


@pytest.fixture
def titles(data, monkeypatch):
    """TMDb, который знает только «Severance»; записывает, о чём спросили."""
    import leisure_hub
    asked = []

    def lookup(title, strict=False, kind="", year=""):
        assert strict  # похожее название не подходит: чужой постер хуже, чем никакого
        asked.append((title, kind, year))
        return {"poster_vertical": f"{TMDB}/w500/sev.jpg"} if title == "Severance" else None

    monkeypatch.setattr(store, "mutate_kv", lambda key, change: data.__setitem__(key, change(dict(data.get(key) or {}))[0]))
    monkeypatch.setattr(tmdb, "lookup_title", lookup)
    monkeypatch.setattr(leisure_hub, "today_data", lambda _cid: {"picks": [
        {"kind": "movie", "name": "Драйв", "meta": ["2011"]}, {"kind": "tv", "name": "Fargo", "meta": [], "poster": f"{TMDB}/w500/f.jpg"}]})
    monkeypatch.setattr(countries, "artist_photo", lambda name, fetch=True: "https://cdn-images.dzcdn.net/m.jpg")
    return asked


def test_missing_posters_are_found_once_and_kept(data, titles, monkeypatch):
    site_pages.warm_pictures(CID)
    assert titles == [("Драйв", "movie", "2011"), ("Severance", "", "")]  # «Зодиак» уже есть, у Fargo и премьеры свой постер
    assert site_pages.build(CID)["leisure"]["library"][1]["poster"] == f"{TMDB}/w342/sev.jpg"
    site_pages.warm_pictures(CID)
    assert len(titles) == 2  # «не нашли» — до следующей ночи
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 31 * 86400)
    assert site_pages.build(CID)["leisure"]["library"][1]["poster"]  # месяц прошёл — постер на месте, пока не обновится
    site_pages.warm_pictures(CID)
    assert ("Зодиак", "movie", "2007") in titles[2:] and ("Severance", "", "") in titles[2:]


def test_tmdb_gives_the_vertical_poster_of_the_same_title(data, monkeypatch):
    """В карточке Telegram картинка горизонтальная, сайту нужен вертикальный постер того же фильма."""
    monkeypatch.setattr(config, "TMDB_API_KEY", "x")
    monkeypatch.setattr(store, "mutate_kv", lambda key, change: data.__setitem__(key, change(dict(data.get(key) or {}))[0]))
    monkeypatch.setattr(util, "_TTL_CACHE", {})
    monkeypatch.setattr(tmdb, "card_image", lambda *_a: "https://image.tmdb.org/t/p/w1280/wide.jpg")
    found = {"id": 1, "media_type": "movie", "title": "Прибытие", "overview": "О языке.", "poster_path": "/tall.jpg"}
    monkeypatch.setattr(tmdb, "_get", lambda *_a, **_k: {"results": [found]})
    assert countries.title_poster("Прибытие", "movie") == "https://image.tmdb.org/t/p/w500/tall.jpg"
    assert countries.title_poster("Совсем другое кино", "movie") == ""
    monkeypatch.setattr(tmdb, "_get", lambda *_a, **_k: None)  # TMDb не ответил
    assert countries.title_poster("Дюна", "movie") == "" and countries.title_poster("Прибытие", "movie")


def test_search_for_pictures_is_limited_in_time(data, titles, monkeypatch):
    monkeypatch.setattr(site_pages, "PICTURES_SECONDS", -1)
    site_pages.warm_pictures(CID)
    assert titles == []


def test_broken_section_does_not_take_the_others(data, monkeypatch):
    monkeypatch.setattr(store, "load_wardrobe", lambda _cid: 1 / 0)
    monkeypatch.setattr(store, "learning_is_enabled", lambda _cid: False)
    pages = site_pages.build(CID)
    assert "wardrobe" not in pages and pages["learning"] == {} and pages["kitchen"]["products"] and pages["leisure"]["library"]


def test_empty_sections_name_the_buttons_the_bot_really_shows():
    """Раздел пуст — сайт зовёт в бота. Кнопка из подсказки должна быть на том экране, который там откроется: у пустого шкафа и
    словаря он свой, без «Настроить…»."""
    import wardrobe
    screens = {
        "wardrobe": ("Гардероб", wardrobe._empty_wardrobe_screen()[1]), "kitchen": ("Кухня", menu_ui.food_card_kb()),
        "words": ("Обучение", menu_ui.learning_menu({"has_material": False, "lang_code": "nl"}).reply_markup),
        "learning": ("Обучение", menu_ui.learning_menu({"disabled": True}).reply_markup),
        "leisure": ("Досуг", leisure_ui.leisure_hub_kb())}
    page = (Path(site_pages.__file__).parent / "web/public/ui.js").read_text(encoding="utf-8")
    for name, (section, markup) in screens.items():
        hint = re.search(rf'^  {name}: "(.+)",$', page.partition("export const HINTS")[2], re.M)[1]
        labels = [button["text"] for row in telegram_runtime._enhance_markup(markup)["inline_keyboard"] for button in row]
        assert re.search(r"в боте: (.+), «(.+)»\.$", hint).groups() in {(section, label) for label in labels}, (hint, labels)


def test_topic_without_a_card_shows_the_full_text():
    card = {"topic": "Er", "meaning": "там", "explain": "Полный разбор.", "more": "Er is", "more_translation": "Есть"}
    assert site_ui.topic(card, None) == {"name": "Er", "meaning": "там", "text": "Полный разбор.",
                                         "examples": [{"text": "Er is", "translation": "Есть"}]}
    lesson = {"meaning": "Наличие", "explain": "Коротко.", "examples": [{"text": "a", "translation": "б"}]}
    assert site_ui.topic(card, lesson) == {"name": "Er", "meaning": "Наличие", "text": "Коротко.", "examples": lesson["examples"]}
