import asyncio
import os
from datetime import date

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import city_news
from ui import weather as weather_ui

TODAY = date(2026, 12, 9)
PAGE = {"url": "https://example.nl/new", "title": "New in Maastricht",
        "content": "Café Zuid opened in March 2026 on the Markt. Museum Noord opens in February 2027."}


def _extract(monkeypatch, places):
    monkeypatch.setattr(city_news.ai, "llm_json", lambda *_a, **_k: {"places": places})
    return city_news._extract("Maastricht", [PAGE], TODAY)


def test_only_places_with_quoted_opening_month_are_kept(monkeypatch):
    found = _extract(monkeypatch, [
        {"name": "Café Zuid", "about": "кафе на площади", "status": "opened", "month": "2026-03",
         "url": PAGE["url"], "evidence": "Café Zuid opened in March 2026"},
        {"name": "Museum Noord", "about": "музей", "status": "soon", "month": "2027-02",
         "url": PAGE["url"], "evidence": "Museum Noord opens in February 2027"},
        {"name": "Bar Fake", "about": "бар", "status": "opened", "month": "2026-05",
         "url": PAGE["url"], "evidence": "Bar Fake opened in May 2026"},  # цитаты нет на странице
        {"name": "Old Shop", "about": "магазин", "status": "opened", "month": "2025-04",
         "url": PAGE["url"], "evidence": "Café Zuid opened in March 2026"},  # прошлый год
    ])

    assert [p["name"] for p in found["opened"]] == ["Café Zuid"]
    assert [p["name"] for p in found["soon"]] == ["Museum Noord"]


def test_soon_beyond_six_months_is_dropped(monkeypatch):
    found = _extract(monkeypatch, [
        {"name": "Museum Noord", "about": "музей", "status": "soon", "month": "2027-09",
         "url": PAGE["url"], "evidence": "Museum Noord opens in February 2027"}])

    assert found["soon"] == []


def test_message_lists_opened_and_soon_with_months():
    msg = weather_ui.city_news("Maastricht", "🇳🇱", 2026,
                               [{"name": "Café Zuid", "about": "кафе на площади", "month": "2026-03", "url": "https://a"},
                                {"name": "KOMBU", "about": "ресторан в подвале.", "month": "2026-05"}],
                               [{"name": "Museum Noord", "about": "музей", "month": "2027-02", "url": ""}])

    # Месяц — метаданные впереди; одно место — в строке подписи, несколько — пунктами.
    assert msg.text == (
        "🆕 Новое в Maastricht · 2026 🇳🇱\n\n"
        "Открылось:\n• Март · Café Zuid — кафе на площади\n• Май · KOMBU — ресторан в подвале\n\n"
        "Скоро откроется: февраль 2027 · Museum Noord — музей\n\n"
        "Даты открытия лучше проверить перед походом")
    links = [e.url for e in msg.entities if e.type == "text_link"]
    assert links == [  # название — ссылка на Google Maps (с городом), а не на источник
        "https://www.google.com/maps/search/?api=1&query=Caf%C3%A9+Zuid%2C+Maastricht",
        "https://www.google.com/maps/search/?api=1&query=KOMBU%2C+Maastricht",
        "https://www.google.com/maps/search/?api=1&query=Museum+Noord%2C+Maastricht"]


def test_nothing_found_or_already_sent_sends_nothing(monkeypatch):
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)

    monkeypatch.setattr(city_news, "_place", lambda _cid: ("Maastricht", "NL", "Netherlands", "maastricht|NL"))
    monkeypatch.setattr(city_news, "news", lambda _cid: {"opened": [], "soon": []})
    monkeypatch.setattr(city_news, "_sent_recently", lambda _cid, _key: False)
    assert asyncio.run(city_news.send(Bot(), "42")) is False

    monkeypatch.setattr(city_news, "news", lambda _cid: {"opened": [{"name": "X", "about": "", "month": "2026-03"}],
                                                         "soon": []})
    monkeypatch.setattr(city_news, "_sent_recently", lambda _cid, _key: True)
    assert asyncio.run(city_news.send(Bot(), "42")) is False
    assert sent == []


def test_tags_are_kept_only_from_the_known_list(monkeypatch):
    found = _extract(monkeypatch, [
        {"name": "Café Zuid", "about": "грузинское кафе", "status": "opened", "month": "2026-03",
         "url": PAGE["url"], "evidence": "Café Zuid opened in March 2026", "tags": ["Georgian", "lgbt", "spaceship"]}])

    assert found["opened"][0]["tags"] == ["georgian", "lgbt"]


def test_own_interests_first_then_the_rest():
    places = [{"name": "Shop", "tags": ["shop"]}, {"name": "Queer Bar", "tags": ["bar", "lgbt"]},
              {"name": "Khachapuri", "tags": ["georgian"]}, {"name": "Museum", "tags": ["history"]}]

    shown, matched = city_news.for_user(places, {"lgbt", "georgian"}, limit=3)

    assert [p["name"] for p in shown] == ["Queer Bar", "Khachapuri", "Shop"]
    assert matched == 2


def test_no_match_softens_to_the_general_list():
    places = [{"name": "Shop", "tags": ["shop"]}, {"name": "Museum", "tags": []}]

    shown, matched = city_news.for_user(places, {"lgbt"})

    assert [p["name"] for p in shown] == ["Shop", "Museum"] and matched == 0


def test_interests_come_from_cuisines_and_read_themes(monkeypatch):
    import settings
    monkeypatch.setattr(settings, "cuisines", lambda _cid: ["georgian"])
    monkeypatch.setattr(settings, "get", lambda _cid, key, default=None: ["lgbt", "design"])

    assert city_news.interests("42") == {"georgian", "lgbt", "design", "art", "shop"}
