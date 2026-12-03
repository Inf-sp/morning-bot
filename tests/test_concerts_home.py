import asyncio
import os
import time
from datetime import date

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import leisure_concerts
from ui import leisure as leisure_ui
from fakes import RecordingBot


def _labels(markup):
    return [[button.text for button in row] for row in markup.inline_keyboard]


def test_concerts_screen_has_no_artist_search_or_favorites(monkeypatch):
    class Bot:
        sent = []

        async def send_message(self, **kwargs):
            self.sent.append(kwargs)

    monkeypatch.setattr(leisure_concerts, "_ensure_artists", lambda _cid: ["Romy"])
    monkeypatch.setattr(leisure_concerts.config, "TICKETMASTER_API_KEY", "")
    bot = Bot()

    asyncio.run(leisure_concerts.find_concerts(bot, "42"))

    labels = _labels(bot.sent[0]["reply_markup"])
    flat = [label for row in labels for label in row]
    assert "🔍 Найти артиста" not in flat
    assert "❤️ Любимые артисты" not in flat


def test_concert_country_picker_returns_to_the_concert_list():
    class Bot:
        sent = []

        async def send_message(self, **kwargs):
            self.sent.append(kwargs)

    bot = Bot()
    asyncio.run(leisure_concerts.concert_pick_country(bot, "42"))

    buttons = bot.sent[0]["reply_markup"].inline_keyboard[-1]
    assert [(button.text, button.callback_data) for button in buttons] == [
        ("⬅️ Назад", "a_concerts_find"),
        ("#️⃣ Главная", "m_menu"),
    ]


def test_concerts_card_keeps_classic_text_and_link():
    message = leisure_ui.concerts_list(
        "Концерты · Нидерланды",
        [{
            "artist": "Romy",
            "date": "21 августа 2099",
            "place": "Biddinghuizen",
            "flag": "🇳🇱",
            "context": "Фестиваль · Lowlands 2099",
            "verification": "confirmed",
            "url": "https://example.com/romy",
        }],
    )

    assert "21 августа 2099 · Biddinghuizen 🇳🇱" in message.text
    assert "Концерт: 21 августа 2099 · Biddinghuizen 🇳🇱" in message.text
    assert "Подробнее" not in message.text
    link = next(entity for entity in message.entities if entity.type == "text_link")
    encoded = message.text.encode("utf-16-le")
    linked_text = encoded[
        link.offset * 2:(link.offset + link.length) * 2
    ].decode("utf-16-le")
    assert linked_text == "Romy"
    assert link.url == "https://example.com/romy"
    assert message.rich_message is None


def test_concerts_show_the_full_year_without_confirmation_and_with_full_country_label(monkeypatch):
    monkeypatch.setattr(leisure_concerts, "_today", lambda: date(2026, 8, 20))
    events = [
        {
            "id": f"romy-{date}",
            "_artist": "Romy",
            "_source": "ticketmaster",
            "dates": {"start": {"localDate": date}},
            "_embedded": {"venues": [{
                "city": {"name": "Amsterdam"},
                "country": {"countryCode": "NL"},
            }]},
            "url": "https://example.com/romy",
        }
        for date in ("2026-08-22", "2027-02-12", "2027-07-18")
    ]

    monkeypatch.setattr(leisure_concerts, "_ensure_artists", lambda _cid: ["Romy"])
    monkeypatch.setattr(leisure_concerts.store, "get_settings", lambda _cid: {
        "cc": "NL", "country": "NL",
    })
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_get", lambda _cid, _cc: events)
    monkeypatch.setattr(leisure_concerts.config, "TICKETMASTER_API_KEY", "test-key")

    bot = RecordingBot()
    asyncio.run(leisure_concerts.find_concerts(bot, "42"))

    message = bot.sent[0]
    assert message["reply_markup"].inline_keyboard[0][0].text == "🇳🇱 Нидерланды"
    assert message["text"].count("Romy") == 3
    assert "Подтверждён" not in message["text"]


def test_concerts_from_cache_are_shown_nearest_first(monkeypatch):
    monkeypatch.setattr(leisure_concerts, "_today", lambda: date(2026, 8, 20))
    dates = ("2026-11-20", "2026-08-25", "2026-09-10")
    events = [{
        "id": f"romy-{event_date}",
        "_artist": "Romy",
        "dates": {"start": {"localDate": event_date}},
        "_embedded": {"venues": [{
            "city": {"name": "Amsterdam"},
            "country": {"countryCode": "NL"},
        }]},
        "url": f"https://example.com/{event_date}",
    } for event_date in dates]

    class Bot:
        sent = []

        async def send_message(self, **kwargs):
            self.sent.append(kwargs)

    monkeypatch.setattr(leisure_concerts, "_ensure_artists", lambda _cid: ["Romy"])
    monkeypatch.setattr(leisure_concerts.store, "get_settings", lambda _cid: {
        "cc": "NL", "country": "Нидерланды",
    })
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_get", lambda *_args: events)
    monkeypatch.setattr(leisure_concerts.config, "TICKETMASTER_API_KEY", "test-key")

    bot = Bot()
    asyncio.run(leisure_concerts.find_concerts(bot, "42"))

    text = bot.sent[0]["text"]
    assert text.index("25 августа 2026") < text.index("10 сентября 2026")
    assert text.index("10 сентября 2026") < text.index("20 ноября 2026")


def test_concerts_keep_the_full_classic_list_instead_of_rich_blocks():
    events = [
        {"artist": artist, "date": f"{index} августа 2099", "place": "Амстердам"}
        for index, artist in enumerate(("Romy", "FKA twigs", "Bicep", "Mitski"), start=1)
    ]

    message = leisure_ui.concerts_list("Концерты · Нидерланды", events)

    assert message.rich_message is None
    assert all(event["artist"] in message.text for event in events)


def test_concert_cache_ignores_legacy_entry_without_search_version(monkeypatch):
    monkeypatch.setattr(leisure_concerts.store, "_load", lambda _key: {
        "42": {"ts": time.time(), "cc": "FR", "events": []},
    })

    assert leisure_concerts._concerts_cache_get("42", "FR") is None


def test_nearest_concerts_uses_the_full_classic_delivery(monkeypatch):
    event = {
        "id": "romy-2099",
        "_artist": "Romy",
        "_source": "ticketmaster",
        "dates": {"start": {"localDate": "2099-08-21"}},
        "_embedded": {"venues": [{"city": {"name": "Biddinghuizen"}}]},
        "url": "https://example.com/romy",
    }
    monkeypatch.setattr(leisure_concerts, "_ensure_artists", lambda _cid: ["Romy"])
    monkeypatch.setattr(leisure_concerts.store, "get_settings", lambda _cid: {
        "cc": "NL", "country": "Нидерланды",
    })
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_get", lambda _cid, _cc: [event])
    monkeypatch.setattr(leisure_concerts.config, "TICKETMASTER_API_KEY", "test-key")
    monkeypatch.setattr(leisure_concerts.config, "TELEGRAM_RICH_MESSAGES", True)

    class RichBot:
        def __init__(self):
            self.rich = []
            self.classic = []

        async def send_rich_message(self, **kwargs):
            self.rich.append(kwargs)

        async def send_message(self, **kwargs):
            self.classic.append(kwargs)

    rich_bot = RichBot()
    asyncio.run(leisure_concerts.find_concerts(rich_bot, "rich-concerts"))
    assert rich_bot.rich == []
    assert _labels(rich_bot.classic[0]["reply_markup"]) == [
        ["🇳🇱 Нидерланды"], ["⬅️ Назад", "#️⃣ Главная"],
    ]
    assert "Romy" in rich_bot.classic[0]["text"]


def test_weekly_events_add_large_confirmed_music_events(monkeypatch):
    from datetime import datetime, timedelta

    first_day = (datetime.now(leisure_concerts.config.TZ).date() + timedelta(days=1)).isoformat()
    second_day = (datetime.now(leisure_concerts.config.TZ).date() + timedelta(days=2)).isoformat()

    personal = {
        "_artist": "Romy",
        "name": "Romy",
        "dates": {"start": {"localDate": first_day}},
        "_embedded": {"venues": [{"name": "Paradiso", "city": {"name": "Amsterdam"}}]},
    }
    festival = {
        "name": "Lowlands 2026",
        "dates": {"start": {"localDate": second_day}},
        "_embedded": {"venues": [{"name": "Biddinghuizen", "city": {"name": "Biddinghuizen"}}]},
    }

    monkeypatch.setattr(leisure_concerts.store, "get_settings", lambda _cid: {"cc": "NL", "country": "Нидерланды"})
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_get", lambda _cid, _cc: [personal])
    monkeypatch.setattr(leisure_concerts, "_popular_events_cache_get", lambda *_args: [festival])
    msg = asyncio.run(leisure_concerts._build_weekly_events_msg("42"))

    assert msg.text.startswith("🎫 Концерты недели\n\nRomy — ")  # главный концерт — абзацем
    assert ", Paradiso, Amsterdam." in msg.text
    assert "Популярное рядом:\n• Lowlands 2026 — " in msg.text


def test_weekly_concerts_are_skipped_when_there_are_none(monkeypatch):
    monkeypatch.setattr(leisure_concerts.store, "get_settings", lambda _cid: {"cc": "NL"})
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_get", lambda *_a: [])
    monkeypatch.setattr(leisure_concerts, "_popular_events_cache_get", lambda *_a: [])
    sent = []

    assert asyncio.run(leisure_concerts._build_weekly_events_msg("42")) is None
    asyncio.run(leisure_concerts.send_weekend_events(RecordingBot(sent), "42"))
    assert sent == []


def test_weekly_events_keep_six_unique_concerts_for_the_next_two_months(monkeypatch):
    from datetime import datetime, timedelta

    today = datetime.now(leisure_concerts.config.TZ).date()

    def event(name, artist, days):
        return {
            "name": name,
            "dates": {"start": {"localDate": (today + timedelta(days=days)).isoformat()}},
            "_embedded": {
                "attractions": [{"name": artist}],
                "venues": [{"name": "Ziggo Dome", "city": {"name": "Amsterdam"}}],
            },
        }

    black_keys = [
        event("The Black Keys | Premium Seats", "The Black Keys", 1),
        event("The Black Keys: PEACHES 'N KREAM | VIP Packages", "The Black Keys", 1),
        event("The Black Keys: PEACHES 'N KREAM", "The Black Keys", 1),
    ]
    other_events = [event(f"Artist {index}", f"Artist {index}", days)
                    for index, days in enumerate((2, 3, 4, 5, 55), start=1)]
    monkeypatch.setattr(leisure_concerts.store, "get_settings", lambda _cid: {"cc": "NL"})
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_get", lambda *_args: black_keys)
    monkeypatch.setattr(leisure_concerts, "_popular_events_cache_get", lambda *_args: other_events)

    msg = asyncio.run(leisure_concerts._build_weekly_events_msg("42"))

    assert msg.text.count("The Black Keys") == 1  # варианты одного пакета билетов схлопнуты
    # популярное — пунктами с новой строки
    assert msg.text.split("Популярное рядом:\n", 1)[1].count("• ") == leisure_concerts._WEEKLY_POPULAR_LIMIT
    # Без оценки известности — по площадке, затем по дате: три ближайших популярных артиста.
    assert "Artist 3" in msg.text and "Artist 4" not in msg.text


def test_weekly_concerts_notification_buttons(monkeypatch):
    from ui.builder import MessageSpec

    sent = []

    from datetime import date
    mine = [{"artist": "Muse", "date": "2026-12-20", "url": "", "venue": "Ziggo Dome", "city": "Amsterdam"}]
    monkeypatch.setattr(leisure_concerts, "concert_alerts", lambda *_a: [])
    monkeypatch.setattr(leisure_concerts, "_build_weekly_events_msg", lambda _cid, **_k: _async((mine, [])))

    asyncio.run(leisure_concerts.send_weekend_events(RecordingBot(sent), "42", date(2026, 12, 4)))  # пятница

    keyboard = sent[0]["reply_markup"].inline_keyboard
    assert [[(button.text, button.callback_data) for button in row] for row in keyboard] == [
        [("🎫 Все концерты", "a_concerts_find")],
        [("🎚️ Настроить уведомления", "set_notif_new"), ("#️⃣ Главная", "m_menu")],
    ]
    assert sent[0]["disable_web_page_preview"] is True


async def _async(value):
    return value

    class ClassicBot:
        def __init__(self):
            self.classic = []

        async def send_message(self, **kwargs):
            self.classic.append(kwargs)

    classic_bot = ClassicBot()
    asyncio.run(leisure_concerts.find_concerts(classic_bot, "classic-concerts"))
    assert len(classic_bot.classic) == 1
    assert _labels(classic_bot.classic[0]["reply_markup"]) == [
        ["🇳🇱 Нидерланды"], ["⬅️ Назад", "#️⃣ Главная"],
    ]
    assert "Romy" in classic_bot.classic[0]["text"]
    assert classic_bot.classic[0]["disable_web_page_preview"] is True


REAL_ARTIST_NOTES = leisure_concerts.artist_notes


def _tm_event(name, days, venue="Ziggo Dome", attractions=(), segment="Music", genre="Pop"):
    from datetime import datetime, timedelta
    day = datetime.now(leisure_concerts.config.TZ).date() + timedelta(days=days)
    return {
        "name": name,
        "dates": {"start": {"localDate": day.isoformat()}},
        "classifications": [{"segment": {"name": segment}, "genre": {"name": genre}}],
        "_embedded": {"attractions": [{"name": a} for a in attractions],
                      "venues": [{"name": venue, "city": {"name": "Amsterdam"}}]},
    }


def test_popular_lists_world_famous_artists_as_bullets(monkeypatch):
    popular = [
        _tm_event("Niall Horan: Dinner Party Live On Tour", 4),
        _tm_event("Niall Horan | Venue Premium Packages", 4, "Ziggo Dome Club", genre="Community/Civic"),
        _tm_event("Niall Horan: Dinner Party Live On Tour", 5),
        _tm_event("Local Band", 3, "Paradiso", attractions=("Local Band",)),
        _tm_event("Stevie Wonder", 17, attractions=("Stevie Wonder",)),
        _tm_event("The Strokes", 1, attractions=("The Strokes",)),
        _tm_event("Placebo", 6, attractions=("Placebo",)),
    ]

    async def notes(names):
        fame = {"stevie wonder": 10, "the strokes": 9, "niall horan": 8, "local band": 2, "placebo": 8}
        return {name.casefold(): {"fame": fame[name.casefold()],
                                  "about": "Икона соула, пропускать нельзя." if name == "Stevie Wonder" else ""}
                for name in names}

    monkeypatch.setattr(leisure_concerts.store, "get_settings", lambda _cid: {"cc": "NL"})
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_get", lambda *_a: [
        _tm_event("Placebo", 6, attractions=("Placebo",))])
    monkeypatch.setattr(leisure_concerts, "_popular_events_cache_get", lambda *_a: popular)
    monkeypatch.setattr(leisure_concerts, "_concert_identity_text", lambda value: str(value).casefold())
    monkeypatch.setattr(leisure_concerts, "artist_notes", notes)

    text = asyncio.run(leisure_concerts._build_weekly_events_msg("42", 30, "🎫 Концерты на месяц")).text
    popular_block = text.split("Популярное рядом:\n", 1)[1]

    assert text.count("Niall Horan") == 1 and "Premium" not in text and "Dinner Party" not in text
    # Только звёзды мировой величины (Local Band — нет), по дате, пунктами;
    # Placebo уже в «Твоих артистах».
    assert [part[2:].split(" — ")[0] for part in popular_block.strip().split("\n")] == [
        "The Strokes", "Niall Horan", "Stevie Wonder"]
    assert "Local Band" not in text


def test_artist_notes_ask_ai_once_and_keep_failures_out(monkeypatch):
    saved, calls = {}, []
    monkeypatch.setattr(leisure_concerts, "artist_notes", REAL_ARTIST_NOTES)
    monkeypatch.setattr(leisure_concerts.store, "_load", lambda _key: dict(saved))

    def mutate(_key, change):
        data, _ = change(dict(saved))
        saved.clear()
        saved.update(data)

    monkeypatch.setattr(leisure_concerts.store, "mutate_kv", mutate)

    async def ai_ok(prompt, *_a, **_k):
        calls.append(prompt)
        return {"items": [{"name": "Stevie Wonder", "fame": 10, "about_ru": "Икона соула, пропускать нельзя"},
                          {"name": "Unknown", "fame": "x", "about_ru": "?"}]}

    monkeypatch.setattr(leisure_concerts.ai, "allm_json", ai_ok)
    first = asyncio.run(leisure_concerts.artist_notes(["Stevie Wonder", "Unknown"]))
    again = asyncio.run(leisure_concerts.artist_notes(["Stevie Wonder"]))

    key = leisure_concerts._concert_identity_text("Stevie Wonder")
    assert first[key]["about"] == "Икона соула, пропускать нельзя." and first[key]["fame"] == 10
    assert again[key]["fame"] == 10 and len(calls) == 1  # повторно AI не спрашивается
    assert leisure_concerts._concert_identity_text("Unknown") not in saved  # неверный ответ не хранится


def test_month_concerts_show_at_least_three_of_my_artists_and_country_title(monkeypatch):
    mine = [_tm_event("Placebo", 5, attractions=("Placebo",)),
            _tm_event("Muse", 60, attractions=("Muse",)),
            _tm_event("Keane", 90, attractions=("Keane",)),
            _tm_event("Blur", 120, attractions=("Blur",))]
    monkeypatch.setattr(leisure_concerts.store, "get_settings", lambda _cid: {"cc": "NL", "country": "Нидерланды"})
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_get", lambda *_a: mine)
    monkeypatch.setattr(leisure_concerts, "_popular_events_cache_get", lambda *_a: [])

    text = asyncio.run(leisure_concerts.build_month_concerts_msg("42")).text

    assert text.startswith("🎫 Ближайшие концерты · Нидерланды")
    # Минимум пять своих: за 30 дней только Placebo — добираются более поздние (здесь всего четыре).
    assert [name for name in ("Placebo", "Muse", "Keane", "Blur") if name in text] == ["Placebo", "Muse", "Keane", "Blur"]


def test_trip_country_cache_does_not_erase_home_concerts(monkeypatch):
    saved = {}
    monkeypatch.setattr(leisure_concerts.store, "_load", lambda _key: saved)
    monkeypatch.setattr(leisure_concerts.store, "_save", lambda _key, value: saved.update(value))
    monkeypatch.setattr(leisure_concerts, "filter_concert_events", lambda events, _cc: list(events))
    future = {"_artist": "Wolf Alice", "dates": {"start": {"localDate": "2099-05-01"}}}
    past = {"_artist": "Old", "dates": {"start": {"localDate": "2000-01-01"}}}

    leisure_concerts._concerts_cache_set("42", "NL", [future, past])
    leisure_concerts._concerts_cache_set("42", "ES", [])  # отпуск в Испании

    # Домашняя афиша на месте; прошедший концерт просто не показывается, а не обнуляет кэш.
    assert leisure_concerts._concerts_cache_get("42", "NL") == [future]
    assert leisure_concerts._concerts_cache_get("42", "ES") == []


def test_month_concerts_popular_takes_at_least_three_from_the_62_day_window(monkeypatch):
    popular = [_tm_event("Kehlani", 13, attractions=("Kehlani",)),
               _tm_event("Coldplay", 45, attractions=("Coldplay",)),
               _tm_event("Muse", 55, attractions=("Muse",)),
               _tm_event("Far Away", 90, attractions=("Far Away",))]
    monkeypatch.setattr(leisure_concerts.store, "get_settings", lambda _cid: {"cc": "NL", "country": "Нидерланды"})
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_get", lambda *_a: [])
    monkeypatch.setattr(leisure_concerts, "_popular_events_cache_get", lambda *_a: popular)

    text = asyncio.run(leisure_concerts.build_month_concerts_msg("42")).text

    # За 30 дней только Kehlani — добираются крупные концерты до 62 дней, дальше — нет.
    assert all(name in text for name in ("Kehlani", "Coldplay", "Muse")) and "Far Away" not in text


def test_web_search_fallback_does_not_always_cut_the_same_first_five_artists(monkeypatch):
    artists = [f"Artist {index}" for index in range(8)]
    searched = []

    async def tm_many(batch, *_a, **_k):
        return [], list(batch)

    async def external(artist, _cc, _cname="", force=False):
        searched.append(artist)
        return []

    monkeypatch.setattr(leisure_concerts, "_ticketmaster_events_many", tm_many)
    monkeypatch.setattr(leisure_concerts, "get_external_events_for_artist", external)
    # У первых пяти поиск уже сохранён — их берём из кэша, а новые поиски достаются следующим.
    monkeypatch.setattr(leisure_concerts, "_external_events_cache_get",
                        lambda artist, _cc: [] if artist in artists[:5] else None)
    monkeypatch.setattr(leisure_concerts, "filter_concert_events", lambda events, _cc: list(events))

    asyncio.run(leisure_concerts._fetch_concerts(artists, "NL", "Нидерланды"))

    assert set(artists[5:]) <= set(searched)


def test_tour_title_in_capitals_shows_the_artist_name():
    from datetime import datetime, timedelta
    today = datetime.now(leisure_concerts.config.TZ).date()
    end = today + timedelta(days=30)
    for attractions in ((), ("Kehlani",), ("Kehlani", "Support Act")):
        items = leisure_concerts.concert_items_between(
            [_tm_event("THE KEHLANI WORLD TOUR", 13, attractions=attractions)], today, end, 3)
        assert items[0]["artist"] == "Kehlani", attractions
    festival = leisure_concerts.concert_items_between(
        [_tm_event("Lowlands 2026", 13, attractions=("A", "B"))], today, end, 3)
    assert festival[0]["artist"] == "Lowlands 2026"


def test_month_concerts_fetch_popular_when_cache_is_missing(monkeypatch):
    calls, cache = [], {}
    monkeypatch.setattr(leisure_concerts.store, "get_settings", lambda _cid: {"cc": "NL", "country": "Нидерланды"})
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_get", lambda *_a: [])
    monkeypatch.setattr(leisure_concerts, "_popular_events_cache_get", lambda *_a: cache.get("events"))

    async def fetch(_cc, start, end):
        calls.append((end - start).days)
        cache["events"] = [_tm_event("Coldplay", 100, attractions=("Coldplay",))]
        return cache["events"]

    monkeypatch.setattr(leisure_concerts, "get_popular_music_events", fetch)
    text = asyncio.run(leisure_concerts.build_month_concerts_msg("42")).text
    assert calls == [leisure_concerts._POPULAR_HORIZON_DAYS] and "Coldplay" in text  # 4 месяца вперёд


def test_month_concerts_show_world_stars_up_to_half_a_year_ahead(monkeypatch):
    popular = [_tm_event("THE KEHLANI WORLD TOUR", 13),
               _tm_event("Thirty Seconds To Mars", 153, "AFAS Live", attractions=("Thirty Seconds To Mars",)),
               _tm_event("Local Band", 20, "AFAS Live", attractions=("Local Band",))]

    async def notes(names):
        fame = {"kehlani": 8, "thirtysecondstomars": 9, "localband": 2}
        return {leisure_concerts._concert_identity_text(name): {"fame": fame[leisure_concerts._concert_identity_text(name)],
                                                                "about": ""} for name in names}

    monkeypatch.setattr(leisure_concerts.store, "get_settings", lambda _cid: {"cc": "NL", "country": "Нидерланды"})
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_get", lambda *_a: [])
    monkeypatch.setattr(leisure_concerts, "_popular_events_cache_get", lambda *_a: popular)
    monkeypatch.setattr(leisure_concerts, "artist_notes", notes)

    text = asyncio.run(leisure_concerts.build_month_concerts_msg("42")).text
    line = text.split("Популярное рядом:\n", 1)[1]
    assert line.startswith("• Kehlani — ") and "• Thirty Seconds To Mars — " in line


def test_new_artist_is_web_searched_with_next_year_even_when_ticketmaster_pauses(monkeypatch):
    queries, forced = [], []

    async def tm_many(batch, *_a, **_k):
        return [], []  # Ticketmaster на паузе (429): никто не проверен

    async def external(artist, _cc, _cname="", force=False):
        forced.append((artist, force))
        return []

    monkeypatch.setattr(leisure_concerts, "_ticketmaster_events_many", tm_many)
    monkeypatch.setattr(leisure_concerts, "get_external_events_for_artist", external)
    monkeypatch.setattr(leisure_concerts, "filter_concert_events", lambda events, _cc: list(events))
    asyncio.run(leisure_concerts._fetch_concerts(["Thirty Seconds to Mars"], "NL", "Нидерланды",
                                                 force_artists=["Thirty Seconds to Mars"]))
    assert forced == [("Thirty Seconds to Mars", True)]

    import research
    monkeypatch.setattr(research, "web_search", lambda query, *_a, **_k: queries.append(query) or [])
    year = leisure_concerts.util.local_today().year
    asyncio.run(leisure_concerts._collect_external_events_for_artist("Thirty Seconds to Mars", "NL", "Netherlands"))
    assert queries and f"{year} {year + 1}" in queries[0]


def test_artist_with_only_a_package_event_still_has_a_concert():
    from datetime import datetime, timedelta
    today = datetime.now(leisure_concerts.config.TZ).date()
    end = today + timedelta(days=200)
    only_package = {**_tm_event("Thirty Seconds To Mars | VIP Packages", 140), "_artist": "Thirty Seconds to Mars"}
    plain = {**_tm_event("Charli xcx", 85), "_artist": "Charli xcx"}
    package_twin = {**_tm_event("Charli xcx | Premium Packages", 85), "_artist": "Charli xcx"}
    items = leisure_concerts.concert_items_between([only_package, plain, package_twin], today, end, 5)
    assert [item["artist"] for item in items] == ["Charli xcx", "Thirty Seconds to Mars"]  # пакет-дубль — нет


def test_web_week_concerts_add_missed_favorites_and_popular(monkeypatch):
    import asyncio
    from datetime import date
    import ai
    import research
    import leisure_concerts as lc
    saved = {}
    monkeypatch.setattr(lc.store, "_load", lambda _key: saved)
    monkeypatch.setattr(lc.store, "mutate_kv", lambda _key, change: saved.update(change(dict(saved))[0]))
    calls = []
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: calls.append(1) or [
        {"title": "Concerts this week", "url": "https://x/agenda", "content": "Placebo at Ziggo Dome, Muse at Ahoy"}])
    monkeypatch.setattr(ai, "llm_json", lambda *_a, **_k: {"concerts": [
        {"artist": "Placebo", "date": "2026-12-05", "venue": "Ziggo Dome", "city": "Amsterdam", "url": "https://x/p"},
        {"artist": "Muse", "date": "2026-12-06", "venue": "Rotterdam Ahoy", "city": "Rotterdam", "url": "https://x/m"},
        {"artist": "Old", "date": "2026-11-01", "venue": "X", "city": "Y", "url": ""}]})  # вне недели — отсеивается
    events = lc.web_week_concerts("NL", date(2026, 12, 1))
    assert [event["_artist"] for event in events] == ["Placebo", "Muse"]
    assert lc.web_week_concerts("NL", date(2026, 12, 3)) == events and len(calls) == 2  # кэш недели, без нового поиска
    items = lc.concert_items_between(events, date(2026, 12, 1), date(2026, 12, 7), 5)
    assert [(item["artist"], item["venue"]) for item in items] == [("Placebo", "Ziggo Dome"), ("Muse", "Rotterdam Ahoy")]


def test_web_week_concerts_without_search_results_do_not_call_ai(monkeypatch):
    from datetime import date
    import ai
    import research
    import leisure_concerts as lc
    saved = {}
    monkeypatch.setattr(lc.store, "_load", lambda _key: saved)
    monkeypatch.setattr(lc.store, "mutate_kv", lambda _key, change: saved.update(change(dict(saved))[0]))
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: [])
    monkeypatch.setattr(ai, "llm_json", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("ИИ без данных")))
    assert lc.web_week_concerts("NL", date(2026, 12, 1)) == []


def test_labeled_list_one_item_inline_many_as_bullets():
    from ui.builder import MessageBuilder
    one = MessageBuilder().title("Рецепт").labeled_list("Не хватает", ["зелень"]).build_stripped().text
    many = MessageBuilder().title("Рецепт").labeled_list("Не хватает", ["зелень", "лук"]).build_stripped().text
    assert one == "Рецепт\n\nНе хватает: зелень" and many == "Рецепт\n\nНе хватает:\n• зелень\n• лук"


def _profile_memory(monkeypatch):
    profile = {}
    monkeypatch.setattr(leisure_concerts.store, "get_profile", lambda _cid: dict(profile))

    def mutate(_cid, fn):
        new, _result = fn(dict(profile))
        profile.clear()
        profile.update(new)

    monkeypatch.setattr(leisure_concerts.store, "mutate_profile", mutate)
    return profile


def test_concert_alerts_announce_new_and_remind_a_week_before(monkeypatch):
    from datetime import date
    _profile_memory(monkeypatch)
    monkeypatch.setattr(leisure_concerts.store, "get_settings", lambda _cid: {"cc": "NL"})
    events = [_tm_event("Muse", 20, attractions=("Muse",))]
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_get", lambda *_a: events)
    from datetime import timedelta
    concert_day = date.fromisoformat(events[0]["dates"]["start"]["localDate"])
    today = concert_day - timedelta(days=20)
    assert leisure_concerts.concert_alerts("42", today) == []  # первая проверка — только запомнить
    events.append(_tm_event("Placebo", 30, attractions=("Placebo",)))
    alerts = leisure_concerts.concert_alerts("42", today)
    assert [(kind, item["artist"]) for kind, item in alerts] == [("new", "Placebo")]
    assert leisure_concerts.concert_alerts("42", today) == []  # повтора нет
    week_before = concert_day - timedelta(days=leisure_concerts._ALERT_SOON_DAYS)
    assert [(kind, item["artist"]) for kind, item in leisure_concerts.concert_alerts("42", week_before)] == [
        ("soon", "Muse")]
    assert leisure_concerts.concert_alerts("42", week_before) == []


def test_friday_digest_needs_a_concert_of_my_artist(monkeypatch):
    from datetime import date
    sent = []
    monkeypatch.setattr(leisure_concerts, "concert_alerts", lambda *_a: [])
    popular = [{"artist": "WWE", "date": "2027-01-17", "url": ""}]
    monkeypatch.setattr(leisure_concerts, "_build_weekly_events_msg", lambda _cid, **_k: _async(([], popular)))
    asyncio.run(leisure_concerts.send_weekend_events(RecordingBot(sent), "42", date(2026, 12, 4)))
    assert sent == []  # одни чужие концерты — рассылки нет
