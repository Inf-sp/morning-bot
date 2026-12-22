"""Гардероб → «Мода и магазины», «Журнал недели» и конец статьи «Куда сходить» (местная кухня, фестивали)."""
import asyncio
import time
from datetime import date, datetime

import pytest

import ai
import config
import food_season
import journal
import journal_events
import leisure_reads
import local_events
import notif_options
import research
import settings
import store
import style_journal
import telegraph
import util
import wardrobe
from fakes import RecordingBot

_ARTICLE_URL = style_journal.article_url  # до заглушки conftest
_COUNTRY_EVENTS = journal_events._country_events
TUESDAY = date(2026, 12, 22)
_NEWS = [("Brown suede jacket is the trend of the winter", "Brown suede is everywhere this season."),
         ("How to wear wide jeans now", "Wide jeans return with loafers and short coats."),
         ("Knit season: cable sweaters are back", "Cable knit sweaters return to the street."),
         ("Gift guide: 20 bags on sale", "Style deals.")]
_MAPS = [{"name": name, "rating": rating, "reviews": 60, "price": "", "type": kind, "address": "Laat 1, Alkmaar",
          "description": "", "thumbnail": "", "place_id": "p"} for name, rating, kind in (
    ("Zara", 4.9, "Clothing store"), ("Atelier Noord", 4.8, "Boutique"), ("De Snor", 4.6, "Men's clothing store"),
    ("Noordermall", 4.9, "Shopping mall"), ("Slecht", 3.1, "Clothing store"))]


@pytest.fixture
def city(monkeypatch):
    """Alkmaar, свои хранилище, ленты, карты, ИИ и Telegraph; calls — что спрашивали."""
    data, calls = {}, []
    monkeypatch.setattr(util, "_TTL_CACHE", {})
    monkeypatch.setattr(style_journal, "_today", lambda: TUESDAY)
    monkeypatch.setattr(style_journal, "theme", lambda _day=None: style_journal.THEMES[0])
    monkeypatch.setattr(store, "_load", lambda key: data.get(key))

    def mutate(key, change):
        data[key], result = change(data.get(key) or {})
        return result

    monkeypatch.setattr(store, "mutate_kv", mutate)
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL", "lat": 52.63, "lon": 4.75})
    monkeypatch.setattr(leisure_reads, "_feed", lambda source, _url: calls.append("feed") or ([
        {"title": title, "summary": text, "link": f"https://vogue.com/{index}", "date": "2026-12-20T10:00:00Z",
         "source": source} for index, (title, text) in enumerate(_NEWS)] if source == "Vogue" else []))
    monkeypatch.setattr(research, "serpapi_maps", lambda query, **_k: calls.append(query) or list(_MAPS))
    monkeypatch.setattr(research, "osm_places", lambda *_a, **_k: calls.append("osm") or [])
    monkeypatch.setattr(journal_events, "find", lambda *_a: ([], True))

    def llm(prompt, *_a, **kwargs):
        calls.append("ai")
        assert kwargs["privacy_level"] == "public"
        if '"trends"' not in prompt:
            return {"items": [{"name": "Atelier Noord", "about": "Одежда небольших марок", "want": "пальто на заказ"}]}
        ids = {title: int(prompt.split(f'"title": "{title}"')[0].rsplit('"id": ', 1)[1].split(",")[0])
               for title, _text in _NEWS[:3]}
        return {"trends": [
            {"id": ids[_NEWS[0][0]], "name": "Коричневая замша", "about": "Главная фактура зимы", "how": "Надень с джинсами",
             "evidence": "Brown suede is everywhere", "match": ["замш", "вещь"]},
            {"id": ids[_NEWS[1][0]], "name": "Широкие джинсы", "about": "Снова с лоферами", "how": "Подверни низ",
             "evidence": "выдуманная цитата", "match": ["джинс"]},
            {"id": ids[_NEWS[2][0]], "name": "Свитер с косами", "about": "Вернулся на улицы", "how": "Поверх рубашки",
             "evidence": "Cable knit sweaters return", "match": ["вязан"]}],
            "look": "Кремовый свитер + прямые джинсы + коричневые ботинки"}

    monkeypatch.setattr(ai, "llm_json", llm)
    pages = []
    monkeypatch.setattr(telegraph, "create_page", lambda title, nodes, author="": pages.append((title, nodes, author))
                        or {"path": f"Moda-{len(pages)}", "url": f"https://telegra.ph/Moda-{len(pages)}"})
    monkeypatch.setattr(telegraph, "edit_page", lambda path, title, nodes, author="": pages.append((title, nodes, author))
                        or {"path": path, "url": f"https://telegra.ph/{path}"})
    return data, calls, pages


def test_article_has_checked_trends_and_local_shops(city):
    _data, calls, pages = city
    found = style_journal.ensure("42", TUESDAY)
    assert [trend["name"] for trend in found["trends"]] == ["Коричневая замша", "Свитер с косами"]  # цитаты нет — нет тренда
    assert [shop["name"] for shop in found["shops"]] == ["Atelier Noord", "De Snor"]  # без сетей, моллов и низких оценок
    title, nodes, author = pages[0]
    text = str(nodes)
    assert title == "Мода недели · 21–27 декабря" and author == "Гардероб"
    for part in ("Тренды", "Образ недели", "Независимые бутики · Alkmaar", "Служит дольше", "Читать в Vogue"):
        assert part in text
    assert "best independent clothing boutiques in Alkmaar Netherlands" in calls and "osm" not in calls


def test_week_is_built_once_and_costs_nothing_after(city):
    _data, calls, pages = city
    found = style_journal.ensure("42", TUESDAY)
    spent = len(calls)
    assert style_journal.ensure("43", TUESDAY) == found and len(calls) == spent and len(pages) == 1


def test_next_week_gets_its_own_page_and_new_trends(city):
    data, _calls, pages = city
    style_journal.ensure("42", TUESDAY)
    again = style_journal.ensure("42", date(2026, 12, 29))
    assert [trend["name"] for trend in again["trends"]] == []  # те же статьи и тренды второй раз не берём
    assert again["url"].endswith("Moda-2") and len(pages) == 2  # выпуск из чата не переписан
    assert "Коричневая замша" in data[config.JOURNAL_KEY]["trends"]["past"]


def test_failed_shops_are_added_to_the_same_page_later(city, monkeypatch):
    _data, _calls, pages = city
    down = {"on": True}

    def maps(*_a, **_k):
        if down["on"]:
            raise ConnectionError("503")
        return list(_MAPS)

    monkeypatch.setattr(research, "serpapi_maps", maps)
    first = style_journal.ensure("42", TUESDAY)
    assert first["shops"] == [] and first["url"]
    down["on"] = False
    util._TTL_CACHE.clear()
    second = style_journal.ensure("42", TUESDAY)
    assert len(second["shops"]) == 2 and second["url"] == first["url"] and len(pages) == 2


def test_closet_matches_stay_in_the_chat_only(city, monkeypatch):
    _data, _calls, pages = city
    item = {"id": "a", "name": "Замшевая куртка", "zone": "Верхняя одежда"}
    monkeypatch.setattr(store, "load_wardrobe", lambda _cid=None: {"zones": {"Верхняя одежда": {"Куртки": [item]}}})
    msg = style_journal.message("42", style_journal.ensure("42", TUESDAY))
    assert "Уже есть в твоём шкафу: Замшевая куртка" in msg.text
    assert "Замшевая куртка" not in str(pages)  # страница публична


def test_wardrobe_button_opens_the_ready_issue_and_builds_the_new_one(city, monkeypatch):
    built = []
    monkeypatch.setattr(style_journal, "article_url", _ARTICLE_URL)
    monkeypatch.setattr(util, "build_off_loop", lambda key, *_a: built.append(key))
    assert wardrobe.journal_button("42").callback_data == "w_style" and built
    style_journal.ensure("42", TUESDAY)
    built.clear()
    assert wardrobe.journal_button("42").url == "https://telegra.ph/Moda-1" and not built
    monkeypatch.setattr(style_journal, "_today", lambda: date(2026, 12, 29))
    assert wardrobe.journal_button("42").url == "https://telegra.ph/Moda-1" and built  # пока новый не готов


def _press(monkeypatch, callback, found, slow=False):
    """Нажатие кнопки раздела, пока статьи нет: (новые кнопки экрана, отправленные сообщения)."""
    from types import SimpleNamespace

    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    import language_journal
    import tracking
    module = {"w_style": style_journal, "learn_week": language_journal}[callback]

    def ensure(_cid):
        if slow:
            time.sleep(1.2)
        return found

    monkeypatch.setattr(module, "ensure", ensure)
    monkeypatch.setattr(tracking, "remaining_action_seconds", lambda: 1.0 if slow else None)
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("📰 Статья", callback_data=callback)],
                                   [InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")]])
    edits, bot = [], RecordingBot()

    async def edit(**kwargs):
        edits.append(kwargs["reply_markup"].inline_keyboard)

    bot.edit_message_reply_markup = edit

    async def run():
        q = SimpleNamespace(message=SimpleNamespace(reply_markup=markup, message_id=7))
        await journal.link_button(bot, "42", q, callback)
        await asyncio.sleep(0.6 if slow else 0)

    asyncio.run(run())
    return edits, bot.sent


@pytest.mark.parametrize("callback", ["w_style", "learn_week"])
def test_pressed_button_becomes_the_link_without_a_message(monkeypatch, callback):
    edits, sent = _press(monkeypatch, callback, {"url": "https://telegra.ph/A"})
    assert edits[0][0][0].url == "https://telegra.ph/A" and edits[0][1][0].callback_data == "m_menu" and sent == []


def test_without_a_page_the_button_shows_the_contents(city, monkeypatch):
    """Telegraph не отдал страницу: на экране содержание статьи, а не «не собралась»."""
    import language_journal
    monkeypatch.setattr(telegraph, "create_page", lambda *_a, **_k: None)
    monkeypatch.setattr(language_journal, "_known", lambda *_a: [])
    monkeypatch.setattr(style_journal, "closet_matches", lambda *_a: [])
    for callback, found, part in (("w_style", style_journal.ensure("42"), "Коричневая замша"),
                                  ("learn_week", language_journal.offline("42"), "Интересный факт:")):
        assert not found["url"]
        edits, sent = _press(monkeypatch, callback, found)
        assert edits == [] and len(sent) == 1 and part in sent[0]["text"] and "не собралась" not in sent[0]["text"]
        assert [b.callback_data for b in sent[0]["reply_markup"].inline_keyboard[-1]][-1] == "m_menu"


def test_silent_sources_still_give_an_article(city, monkeypatch):
    _data, _calls, pages = city
    monkeypatch.setattr(style_journal, "trends", lambda _day: ({}, False))
    monkeypatch.setattr(style_journal, "shops", lambda *_a: ([], False))
    issue = style_journal.ensure("42")
    care = [node for node in pages[-1][1] if node["tag"] == "p" and isinstance(node["children"][0], dict)
            and node["children"][0]["tag"] == "strong"]
    assert issue["url"] and len(care) == 3 and "google.com/maps" in str(pages[-1][1])


def test_open_screen_gets_the_link_by_itself(monkeypatch):
    """Экран с кнопкой отправлен раньше, чем статья готова: кнопка сама становится ссылкой, без нажатия."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from telegram.ext import ExtBot

    import telegram_runtime
    posts = []

    async def post(_self, endpoint, data=None, **_kwargs):
        posts.append((endpoint, data))
        return {"message_id": 9}

    monkeypatch.setattr(ExtBot, "_post", post)
    monkeypatch.setattr(style_journal, "ensure", lambda _cid: {"url": "https://telegra.ph/A"})
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("📰 Мода и магазины", callback_data="w_style")]])

    async def run():
        bot = telegram_runtime.MenuCleanupBot("1:x")
        await bot._post("sendMessage", {"chat_id": 42, "text": "Гардероб", "reply_markup": markup})
        for _ in range(50):
            await asyncio.sleep(0.01)
            if len(posts) > 1:
                break

    asyncio.run(run())
    assert posts[1][0] == "editMessageReplyMarkup" and posts[1][1]["message_id"] == 9
    assert "https://telegra.ph/A" in str(posts[1][1]["reply_markup"])


def test_slow_article_still_replaces_the_button(monkeypatch):
    edits, sent = _press(monkeypatch, "w_style", {"url": "https://telegra.ph/A"}, slow=True)
    assert edits[0][0][0].url == "https://telegra.ph/A" and sent == []


def test_journal_days_and_choice(monkeypatch):
    chosen = {"issues": ("fashion", "premieres", "food")}
    monkeypatch.setattr(notif_options, "get", lambda _cid, _kind, key: chosen[key])
    monkeypatch.setattr(settings, "get", lambda _cid, _key, default=None: default)
    week = {day: journal.issue("42", date(2026, 12, day)) for day in range(21, 28)}
    # воскресный выпуск о языке — test_language_journal
    assert week == {21: "", 22: "fashion", 23: "", 24: "premieres", 25: "", 26: "food", 27: ""}
    assert settings.user_notif_label("42", "journal") == "Журнал недели · вт, чт, сб 10:00"
    assert settings.notif_on("42", "journal")  # приходит без настройки
    chosen["issues"] = ("food",)
    assert journal.issue("42", date(2026, 12, 22)) == ""
    assert settings.user_notif_label("42", "journal") == "Журнал недели · сб 10:00"


def test_journal_sends_the_article_with_notification_buttons(city, monkeypatch):
    monkeypatch.setattr(journal, "issue", lambda _cid: "fashion")
    monkeypatch.setattr(store, "load_wardrobe", lambda _cid=None: {"zones": {}})
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)

    asyncio.run(journal.send(Bot(), "42"))
    rows = sent[0]["reply_markup"].inline_keyboard
    assert rows[0][0].url.startswith("https://telegra.ph/") and [b.callback_data for b in rows[-1]] == [
        "set_notif_new", "m_menu"]
    assert sent[0]["text"].startswith("Мода недели · ")


def test_dutch_food_follows_the_season():
    winter = [dish["name"] for dish in food_season.dutch("Alkmaar", TUESDAY)]
    assert len(winter) == 3 and "Witte asperges" not in winter and "Kaasmarkt" not in winter
    assert food_season.dutch("Alkmaar", date(2026, 5, 12))[0]["name"] == "Kaasmarkt"
    assert food_season.dutch("Utrecht", date(2026, 5, 12))[0]["name"] == "Witte asperges"
    assert not any(" — " in dish["about"] for dish in food_season.dutch("Alkmaar", TUESDAY))  # тире уже после названия
    assert winter != [dish["name"] for dish in food_season.dutch("Alkmaar", date(2026, 12, 29))]


def test_country_food_events_are_searched_once_a_week(monkeypatch):
    monkeypatch.setattr(journal_events, "_country_events", _COUNTRY_EVENTS)
    data, searches = {}, []
    monkeypatch.setattr(util, "_TTL_CACHE", {})
    monkeypatch.setattr(store, "_load", lambda key: data.get(key))
    monkeypatch.setattr(store, "mutate_kv", lambda key, change: data.__setitem__(key, change(data.get(key) or {})[0]))
    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    monkeypatch.setattr(local_events, "agenda", lambda *_a, **_k: [
        {"name": "Kerstmarkt", "about": "ярмарка с едой", "start": "2026-12-23", "end": "2026-12-23", "url": ""},
        {"name": "Orgelconcert", "about": "орган", "start": "2026-12-23", "end": "2026-12-23", "url": ""}])
    monkeypatch.setattr(research, "web_search", lambda query, **_k: searches.append(query) or [
        {"title": "Food festival", "url": "https://x.nl/a", "content": "Foodtruck Fest, Utrecht, 9 January 2027."}])
    monkeypatch.setattr(ai, "llm_json", lambda prompt, *_a, **_k: {"events": [
        {"name": "Foodtruck Fest", "about": "двадцать кухонь на колёсах", "start": "2027-01-09", "end": "2027-01-09",
         "url": "https://x.nl/a", "evidence": "Utrecht, 9 January 2027", "place": "", "status": "confirmed"}]}
        if "только события о еде" in prompt else {})
    found, ready = journal_events.find("42", "food", TUESDAY)
    assert ready and [event["name"] for event in found] == ["Kerstmarkt", "Foodtruck Fest"]
    journal_events.find("43", "food", TUESDAY)
    assert len(searches) == 1 and "Netherlands" in searches[0]


def test_next_notification_knows_journal_days(monkeypatch):
    monkeypatch.setattr(settings, "get", lambda _cid, _key, default=None: default)
    monkeypatch.setattr(settings, "notification_available", lambda _cid, kind: kind == "journal")
    monkeypatch.setattr(settings, "notif_on", lambda *_a: True)
    monkeypatch.setattr(settings, "notification_paused", lambda *_a: False)
    text = settings.next_notification("42", datetime(2026, 12, 22, 12, 0, tzinfo=config.TZ))
    assert text == "Следующая: Журнал недели в четверг в 10:00"
