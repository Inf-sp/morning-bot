"""Хаб «🍿 Досуг»: меню, блоки из кэшей, кнопки, старые callbacks и прогрев."""
import asyncio
import os
from datetime import datetime, timedelta

import pytest

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import bot_callbacks
import cleanup
import config
import home_cache
import leisure_concerts
import leisure_hub
import leisure_movies
import menu
import routing
import store
from ui import leisure as leisure_ui
from ui import menu as menu_ui
from fakes import RecordingBot


def _labels(markup):
    return [[button.text for button in row] for row in markup.inline_keyboard]


def _callbacks(markup):
    return [button.callback_data for row in markup.inline_keyboard for button in row]


def _boom(*_args, **_kwargs):
    raise AssertionError("network or AI called on hub open")


def _memory_store(monkeypatch):
    memory = {config.SETTINGS_FILE: {"42": {"cc": "NL", "city": "Alkmaar"}}}

    def load(key):
        return memory.get(key, {})

    def save(key, value):
        memory[key] = value

    def mutate(key, callback):
        data, result = callback(memory.get(key, {}))
        memory[key] = data
        return result

    monkeypatch.setattr(store, "_load", load)
    monkeypatch.setattr(store, "_save", save)
    monkeypatch.setattr(store, "mutate_kv", mutate)
    return memory


def _seed_caches(monkeypatch):
    today = datetime.now(config.TZ).date()
    soon = (today + timedelta(days=5)).isoformat()
    monkeypatch.setattr(leisure_concerts, "_ensure_artists", lambda _cid: ["Muse"])
    leisure_concerts._concerts_cache_set("42", "NL", [{
        "_artist": "Muse", "url": "https://tickets.example/muse",
        "dates": {"start": {"localDate": soon}},
        "_embedded": {"venues": [{"city": {"name": "Amsterdam"}, "country": {"countryCode": "NL"}}]},
    }])
    leisure_movies._movie_premieres_cache_set("NL", today + timedelta(days=7), [
        {"id": 1, "title": "Дюна", "trailer_url": "https://youtube.example/dune"},
    ])


def test_main_menu_has_leisure_hub_instead_of_four_sections():
    assert _labels(menu.main_menu_kb()) == [
        ["☀️ Мой день"],
        ["👔 Гардероб", "🥣 Кухня"],
        ["🧠 Обучение", "🍿 Досуг"],
        ["🎚️ Настройки"],
    ]
    assert "m_leisure" in _callbacks(menu.main_menu_kb())
    assert menu.is_main_menu_markup(menu.main_menu_kb())
    old_menu = menu_ui.ikb([
        [("☀️ Мой день", "m_myday")], [("👔", "m_wardrobe"), ("🥣", "m_food")],
        [("🧠", "m_learn")], [("🎬", "m_movie"), ("🎧", "m_music")], [("🎚️", "m_settings")],
    ])
    assert menu.is_main_menu_markup(old_menu)


def test_week_premieres_list_the_same_items_hub_shows_each_day(monkeypatch):
    import leisure_hub
    from datetime import date, timedelta

    movies = [{"title": f"Фильм {i}", "overview": "Описание.", "popularity": 10 - i, "date": "2026-10-15"}
              for i in range(9)]
    series = [{"kind": "tv", "name": "Суд", "network": "HBO", "release_date": "2026-10-14", "overview": "Описание.", "genres": "Драма",
               "origin_country": ["US"], "url": "https://tmdb.example/tv/1"},
              {"kind": "tv", "name": "Без жанра", "overview": "Описание.", "origin_country": ["US"]},
              {"kind": "tv", "name": "Без страны", "overview": "Описание.", "genres": "Драма"}]
    monkeypatch.setattr(leisure_hub.leisure_movies, "_movie_premieres_cache_get", lambda *_a, **_k: movies)
    monkeypatch.setattr(leisure_hub, "_cached_series", lambda *_a, **_k: series)
    monkeypatch.setattr(leisure_hub, "new_music", lambda *_a: [])
    monday = date(2026, 10, 12)

    films = leisure_hub.week_data("42", "movie", day=monday + timedelta(days=2))

    # Все премьеры недели, а не «одна в день»: девять фильмов четверга — все девять, популярные первыми.
    assert [weekday for weekday, _item in films] == ["Чт"] * 9
    assert [item["title"] for _weekday, item in films] == [f"Фильм {i}" for i in range(9)]

    items = leisure_ui.week_items("movie", films)
    card = leisure_ui.premiere_card([("movie", item) for item in items], 0)
    # Карточка ленты: имя, метаданные, описание; ← 1/9 → по кругу, «Назад» — в хаб.
    # Что это за карточка — первой строкой метаданных, сразу дата премьеры.
    assert card.text == "🎬 Фильм 0\n\nФильм · в кино с 15 октября 2026\n\nОписание."
    # Сверху «Пропустить» (стандартного цвета), листание, ниже — «Подобрать фильм» и настройки.
    assert _labels(card.reply_markup) == [["Отметить"], ["◀️", "1/9", "▶️"], ["Найти другой фильм"],
                                          ["🎚️ Настроить досуг"], ["⬅️ Назад", "#️⃣ Главная"]]
    assert _callbacks(card.reply_markup) == ["lz_prem_skip_k_0", "lz_prem_k_8", "noop", "lz_prem_k_1", "movie_reco",
                                             "movie_favorites", "m_leisure", "m_menu"]
    import telegram_runtime  # в чате листание без «1/7»
    shown = telegram_runtime._enhance_markup(card.reply_markup)["inline_keyboard"]
    assert [b["text"] for b in shown[1]] == ["←", "→"] and "style" not in shown[0][0]
    music = leisure_ui.premiere_card([("music", {"title": "SUIATSU", "artist": "Stray Kids"})], 0, "m")
    assert _labels(music.reply_markup)[:2] == [["Отметить"], ["Подобрать исполнителя"]]
    assert _labels(leisure_ui.premiere_card([], 0, "m").reply_markup)[:2] == [["Подобрать исполнителя"], ["Найти концерты"]]
    assert not card.reply_markup.inline_keyboard[1][0].api_kwargs  # стандартного цвета
    raw = card.text.encode("utf-16-le")
    marked = [(e.type, raw[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le")) for e in card.entities]
    assert ("bold", "Фильм 0") in marked

    # Сериалы — без даты выхода не попадают (без жанра или страны — попадают, если вышли на неделе).
    series_items = leisure_ui.week_items("series", leisure_hub.week_data("42", "series", day=monday))
    tab = leisure_ui.premiere_card([("series", item) for item in series_items], 0, "s")
    assert tab.text == "📺 Суд\n\nСериал · с 14 октября 2026 · драма · 🇺🇸 USA · HBO\n\nОписание."
    raw = tab.text.encode("utf-16-le")
    marked = [(e.type, raw[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le")) for e in tab.entities]
    assert ("bold", "Суд") in marked and ("text_link", "Суд") in marked  # имя — жирная ссылка
    assert _labels(tab.reply_markup) == [["Отметить"], ["Найти другой сериал"], ["🎚️ Настроить досуг"],
                                         ["⬅️ Назад", "#️⃣ Главная"]]  # одна — без стрелок; Сериалы — свой экран

    album = leisure_ui.premiere_card([("music", {
        "title": "Blue Rev", "artist": "Alvvays", "date": "2026-10-16", "genre_label": "Инди", "country_label": "🇨🇦 CA",
        "url": "https://music.example/a", "about": "Мечтательный инди-поп.",
        "note": "Мечтательный инди-поп с шумными гитарами. Третий альбом группы. Лишнее третье предложение."})])
    # Сначала исполнитель; описание премьеры — не больше двух предложений.
    assert album.text == ("🎧 Alvvays — «Blue Rev»\n\nМузыкальный альбом · 16 октября 2026 · Инди · 🇨🇦 CA\n\n"
                          "Мечтательный инди-поп с шумными гитарами. Третий альбом группы.")
    empty = leisure_ui.premiere_card([])
    assert empty.text == "🎬 Премьеры недели\n\nПремьер на эту неделю пока нет."
    assert _callbacks(empty.reply_markup) == ["movie_reco", "movie_favorites", "m_leisure",
                                              "m_menu"]  # раздел и настройки — и без премьер
    assert leisure_ui.premiere_card([], 0, "s").text.startswith("📺 Сериалы недели")


def test_premieres_feed_mixes_five_best_of_each_kind_newest_first(monkeypatch):
    import leisure_hub
    from datetime import date

    movies = [{"id": i + 1, "title": f"Фильм {i}", "overview": "Описание.", "popularity": 10 - i,
               "date": f"2026-10-{8 + i:02d}"} for i in range(9)]
    series = [{"kind": "tv", "id": 100 + i, "name": f"Сериал {i}", "overview": "Описание.", "genres": "Драма",
               "origin_country": ["US"], "popularity": 9 - i, "release_date": day}
              for i, day in enumerate(("2026-10-13", "2026-10-16", "2026-10-01", "2026-10-12"))]
    albums = [{"title": f"Альбом {i}", "artist": f"A{i}", "date": day}
              for i, day in enumerate(("2026-10-09", "2026-10-14", "2026-10-02", "2026-10-13"))]
    monkeypatch.setattr(leisure_hub.leisure_movies, "_movie_premieres_cache_get", lambda *_a, **_k: movies)
    monkeypatch.setattr(leisure_hub, "_cached_series", lambda *_a, **_k: series)
    monkeypatch.setattr(leisure_hub, "weekly_music", lambda *_a: albums)
    monkeypatch.setattr(leisure_hub, "_notes", lambda _key: {"movie|5|": "Описание премьеры."})

    feed = leisure_hub.premieres_feed("42", day=date(2026, 10, 14))

    # До пяти лучших каждого вида; вышедшие — от самых новых, ещё не вышедший — в конце.
    names = [item.get("title") if kind != "series" else item["name"] for kind, item in feed]
    by_kind = {kind: sum(1 for entry_kind, _item in feed if entry_kind == kind) for kind in ("movie", "series", "music")}
    # Все премьеры недели (12–18 октября); меньше семи — добираются ближайшие: фильмы 10–11 октября, сериал
    # 1 октября, альбомы 2 и 9 октября.
    assert by_kind == {"movie": 7, "series": 4, "music": 4}
    assert by_kind["movie"] + by_kind["series"] >= 5  # Кино — минимум пять, новые сезоны считаются
    assert names[0] in ("Альбом 1", "Фильм 6") and names[-1] == "Сериал 1"  # 14 октября — оба
    days = [item.get("release_date") or item.get("date") for _kind, item in feed]
    released = [day for day in days if day <= "2026-10-14"]
    assert days[:len(released)] == sorted(released, reverse=True)  # вышедшие — от новых, затем ближайшие
    assert days[len(released):] == sorted(days[len(released):])
    assert dict((item.get("title"), item["note"]) for _kind, item in feed)["Фильм 4"] == "Описание премьеры."


def test_premiere_flip_replaces_photo_in_place(monkeypatch):
    import leisure_hub
    films = [("Пн", {"title": "A", "poster": "a.jpg", "overview": "Первый.", "note": "Первый."}),
             ("Вт", {"title": "B", "poster": "b.jpg", "overview": "Второй.", "note": "Второй."})]
    monkeypatch.setattr(leisure_hub, "premieres_feed", lambda *_a: [("movie", item) for _day, item in films])
    edited = []

    class Query:
        async def edit_message_media(self, **kwargs):
            edited.append(kwargs)

    asyncio.run(leisure_hub.send_week_premieres(object(), "42", "3", q=Query()))

    assert edited[0]["media"].media == "b.jpg" and "Второй." in edited[0]["media"].caption  # 3 % 2 → вторая

def test_music_week_is_fixed_from_friday_to_thursday(monkeypatch):
    import leisure_hub
    from datetime import date, timedelta

    cid = "music-week"
    leisure_hub.store.set_profile(cid, {})
    chart = {"items": [{"title": f"Альбом {i}", "artist": f"A{i}"} for i in range(9)]}
    today = {"day": date(2026, 10, 16)}  # пятница
    styles = {"value": ["rock"]}
    monkeypatch.setattr(leisure_hub, "new_music", lambda *_a: list(chart["items"]))
    monkeypatch.setattr(leisure_hub, "_today_and_cc", lambda _cid: (today["day"], "NL"))
    monkeypatch.setattr(leisure_hub.leisure_music, "_music_styles", lambda _cid: styles["value"])

    friday = leisure_hub.weekly_music(cid, "NL", today["day"])
    chart["items"] = [{"title": "Другой", "artist": "B"}]  # чарт поменялся среди недели
    today["day"] = date(2026, 10, 22)  # четверг той же недели
    assert leisure_hub.weekly_music(cid, "NL", today["day"]) == friday
    # Прогрев «на завтра» в четверг не затирает текущий выпуск.
    assert leisure_hub.weekly_music(cid, "NL", date(2026, 10, 23))[0]["title"] == "Другой"
    assert leisure_hub.weekly_music(cid, "NL", today["day"]) == friday
    # Новая пятница — новый выпуск; чарт недоступен — остаётся прошлый.
    today["day"] = date(2026, 10, 23)
    assert leisure_hub.weekly_music(cid, "NL", today["day"])[0]["title"] == "Другой"
    chart["items"] = []
    styles["value"] = ["jazz"]
    assert leisure_hub.weekly_music(cid, "NL", today["day"])[0]["title"] == "Другой"

    # Все альбомы выпуска пятницы — все девять, в порядке выпуска.
    leisure_hub.store.set_profile(cid, {})
    chart["items"] = [{"title": f"Альбом {i}", "artist": f"A{i}", "date": "2026-10-16"} for i in range(9)]
    today["day"] = date(2026, 10, 18)  # воскресенье
    monkeypatch.setattr(leisure_hub.leisure_movies, "_movie_premieres_cache_get", lambda *_a, **_k: [])
    monkeypatch.setattr(leisure_hub, "_cached_series", lambda *_a, **_k: [])
    rows = leisure_hub.week_data(cid, "music")
    assert [day for day, _item in rows] == ["Пт"] * 9
    assert [item["title"] for _day, item in rows] == [f"Альбом {i}" for i in range(9)]


def test_concerts_screen_is_a_carousel_of_cards(monkeypatch):
    import leisure_events
    import leisure_hub
    shown = []
    cards = [{"kind": "concert", "name": "Placebo", "url": "https://t/1", "date": "2026-12-04", "end": "2026-12-04",
              "place": "Ziggo Dome, Amsterdam", "mine": True, "about": "Альт-рок с мрачным шармом."},
             {"kind": "concert", "name": "Muse", "url": "https://t/2", "date": "2026-12-10", "end": "2026-12-10",
              "place": "Ahoy, Rotterdam", "mine": False, "about": ""}]

    async def month(_cid):
        return list(cards)

    async def warm(_cid):
        return None

    async def show(_bot, _cid, msg, _image, _q=None):
        shown.append(msg)

    monkeypatch.setattr(leisure_hub.leisure_concerts, "month_concert_cards", month)
    monkeypatch.setattr(leisure_hub, "_warm_concerts", warm)
    monkeypatch.setattr(leisure_hub, "_show_card", show)
    monkeypatch.setattr(leisure_events, "image_for", lambda *_a, **_k: "")
    monkeypatch.setattr(leisure_hub.store, "get_settings", lambda _cid: {"city": "Alkmaar"})
    asyncio.run(leisure_hub.send_concerts(None, "42"))
    asyncio.run(leisure_hub.send_concerts(None, "42", "1"))

    assert "Placebo" in shown[0].text and "твой артист" in shown[0].text and "Muse" not in shown[0].text
    assert _callbacks(shown[0].reply_markup) == ["lz_cskip_0", "lz_conc_1", "noop", "lz_conc_1", "a_concerts_find",
                                               "lz_prem_music", "m_menu"]
    assert "Muse" in shown[1].text  # листание — следующая карточка
    for data in ("lz_concerts", "lz_conc_3"):
        assert routing.resolve_callback_handler(data)["handled"]


def test_hub_is_ready_only_with_fresh_caches_and_movie_card(monkeypatch):
    _memory_store(monkeypatch)
    assert home_cache.is_ready("leisure", "42") is False

    _seed_caches(monkeypatch)
    monkeypatch.setattr(leisure_movies, "_cached_movie", lambda _cid: ({"title": "A"}, {}))

    assert home_cache.is_ready("leisure", "42") is True


def test_warm_runs_every_step_and_reports_a_failed_one(monkeypatch):
    calls = []

    def step(name, fail=False):
        async def call(*_args, **_kwargs):
            calls.append(name)
            if fail:
                raise RuntimeError("down")
            return []
        return call

    monkeypatch.setattr(leisure_hub, "_warm_concerts", step("concerts", fail=True))
    monkeypatch.setattr(leisure_hub, "_warm_movie_premieres", step("movies"))
    async def current(_cid, kind="movie"):
        calls.append("movie_reco" if kind == "movie" else "tv_reco")

    monkeypatch.setattr(leisure_movies, "get_current_movie", current)
    monkeypatch.setattr(leisure_hub.leisure_music, "send_listen", step("artist_reco"))
    monkeypatch.setattr(leisure_hub.apple_music, "_feed", lambda _cc: calls.append("music") or [])
    monkeypatch.setattr(leisure_hub, "_warm_series", step("series"))
    monkeypatch.setattr(leisure_hub, "_warm_album_notes", step("album_notes"))
    monkeypatch.setattr(leisure_hub, "_warm_details", step("details"))
    monkeypatch.setattr(leisure_hub, "_warm_premiere_notes", step("premiere_notes"))
    monkeypatch.setattr(leisure_hub, "_event_images", lambda _cid: calls.append("event_images") or 0)

    assert asyncio.run(leisure_hub.warm_hub_cache("42")) is False
    assert leisure_hub.failed_steps["42"] == ["концерты"]
    assert calls == ["concerts", "movies", "music", "movie_reco", "tv_reco", "artist_reco",
                     "series", "album_notes", "details", "premiere_notes", "event_images"]


def test_premieres_and_library_submenus():
    library = leisure_ui.leisure_library_menu()

    assert _labels(library.reply_markup) == [
        ["🎬 Моя фильмотека"], ["🎧 Моя музыка"], ["📰 Темы статей"], ["⬅️ Назад", "#️⃣ Главная"],
    ]
    assert _callbacks(library.reply_markup) == ["movie_favorites", "artist_favorites", "lz_rt", "m_leisure", "m_menu"]
    assert library.text.startswith("🎚️ Настроить досуг\n\nМоя фильмотека: любимые фильмы и сериалы")
    # Настройки — в своих разделах: «Назад» из Моего кино и Моих артистов — в Кино и Музыку.
    assert cleanup.COLLECTIONS["cinema_favorites"]["back"] == "lz_prem_movie"
    assert cleanup.COLLECTIONS["music_favorite_artists"]["back"] == "lz_prem_music"
    assert _callbacks(leisure_ui.leisure_hub_kb())[-2:] == ["lz_settings", "m_menu"]  # «Настроить досуг» над «Главной»
    music = leisure_ui.premiere_card([("music", {"title": "SUIATSU", "artist": "Stray Kids"})], 0, "m")
    assert "artist_favorites" in _callbacks(music.reply_markup)


def test_every_hub_and_submenu_button_has_a_route():
    markups = (
        leisure_ui.leisure_hub_kb(),
        leisure_ui.premiere_card([("movie", {"title": "A"}), ("music", {"title": "B", "artist": "C"})]).reply_markup,
        leisure_ui.leisure_library_menu().reply_markup,
    )
    for data in {data for markup in markups for data in _callbacks(markup)}:
        assert len(data.encode()) <= 64
        assert routing.resolve_callback_handler(data)["handled"], data


def _dispatch(monkeypatch, data, module, name):
    calls = []

    async def handler(*args, **kwargs):
        calls.append((args, kwargs))
        status = kwargs.get("status")
        if status is not None:
            await status.replace("ok")

    class Status:
        async def replace(self, *_args, **_kwargs):
            return None

        async def stop(self, delete=True):
            return None

    async def start_inline(*_args, **_kwargs):
        return Status()

    monkeypatch.setattr(module, name, handler)
    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)
    monkeypatch.setattr(bot_callbacks.util.StatusManager, "start_inline", start_inline)
    query = type("Query", (), {
        "data": data, "message": type("Message", (), {"chat_id": "42", "message_id": 7})(),
    })()
    update = type("Update", (), {"callback_query": query})()
    asyncio.run(bot_callbacks.handle(update, type("Context", (), {"bot": object()})(), None))
    return calls


@pytest.mark.parametrize("data, module, name", [
    ("m_leisure", leisure_hub, "send_hub"),
    ("lz_prem", leisure_hub, "send_week_premieres"),
    ("tv_reco", leisure_movies, "send_current_movie"),
    ("tv_next", leisure_movies, "send_recos"),
    ("tv_g_10765", leisure_movies, "send_movie_by_genre"),
    ("tv_no_0", leisure_movies, "movie_dislike"),
    ("lz_prem_movie", leisure_hub, "send_week_premieres"),
    ("lz_lib", leisure_hub, "send_library_menu"),
    ("movie_reco", leisure_movies, "send_current_movie"),
    ("movie_next", leisure_movies, "send_recos"),
    ("music_reco", bot_callbacks.leisure_music, "send_listen"),
    ("music_next", bot_callbacks.leisure_music, "listen_next"),
    # Старые кнопки игр из истории чата открывают хаб.
    ("vg_reco", leisure_hub, "send_hub"),
    ("vg_premieres", leisure_hub, "send_hub"),
    ("nov_game", leisure_hub, "send_hub"),
])
def test_hub_buttons_route_to_existing_flows(monkeypatch, data, module, name):
    assert len(_dispatch(monkeypatch, data, module, name)) == 1


@pytest.mark.parametrize("data", [
    "m_movie", "m_music", "m_books", "m_games", "movie_now_playing", "a_watch", "a_read", "a_listen",
    "book_reco", "book_favorites", "bfg:tok:0:0",
])
def test_old_section_callbacks_open_the_hub(monkeypatch, data):
    assert len(_dispatch(monkeypatch, data, leisure_hub, "send_hub")) == 1


def test_what_to_watch_opens_cached_daily_card_without_new_pick(monkeypatch):
    sent = []

    async def card(_bot, _cid, it, _i, tm=None, status=None, **_kwargs):
        sent.append((it["title"], tm["name"]))

    monkeypatch.setattr(leisure_movies, "_cached_movie", lambda *_args: ({"title": "Дюна"}, {"name": "Dune"}))
    monkeypatch.setattr(leisure_movies, "send_recos", _boom)
    monkeypatch.setattr(leisure_movies, "_send_movie_card", card)
    monkeypatch.setattr(leisure_movies.movie_engine, "mark_shown", lambda *_args: None)

    asyncio.run(leisure_movies.send_current_movie(object(), "42"))

    assert sent == [("Дюна", "Dune")]


def test_new_music_follows_music_styles_with_one_album_per_artist(monkeypatch):
    import leisure_hub
    from datetime import date

    rows = [
        {"name": "A1", "artistName": "Alvvays", "releaseDate": "2026-10-05", "genres": [{"genreId": "20"}]},
        {"name": "A2", "artistName": "Alvvays", "releaseDate": "2026-10-01", "genres": [{"genreId": "20"}]},
        {"name": "P1", "artistName": "Pop Star", "releaseDate": "2026-10-07", "genres": [{"genreId": "14"}]},
        {"name": "R1", "artistName": "Rocker", "releaseDate": "2026-10-08", "genres": [{"genreId": "21"}]},
    ]
    monkeypatch.setattr(leisure_hub.apple_music, "_feed", lambda _cc: rows)
    monkeypatch.setattr(leisure_hub.leisure_music, "_music_styles", lambda _cid: ["indie", "pop"])

    music = leisure_hub.new_music("42", "NL", date(2026, 10, 9))

    assert [(item["title"], item["genre_label"]) for item in music] == [("P1", "Поп"), ("A1", "Инди")]


def test_album_descriptions_are_stored_once(monkeypatch):
    import leisure_hub
    saved, calls = {}, []
    monkeypatch.setattr(leisure_hub.store, "_load", lambda _key: dict(saved))

    def mutate(_key, change):
        data, _ = change(dict(saved))
        saved.clear()
        saved.update(data)

    async def ai_ok(prompt, *_a, **_k):
        calls.append(prompt)
        return {"items": [{"id": 0, "about": "Третий альбом канадцев записан вживую за пару дней"}]}

    import premiere_facts
    monkeypatch.setattr(premiere_facts, "facts", lambda kind, key, item: "Blue Rev is the third album by Alvvays.")
    monkeypatch.setattr(leisure_hub.store, "mutate_kv", mutate)
    monkeypatch.setattr(leisure_hub.ai, "allm_json", ai_ok)
    leisure_hub._NOTES_TRIED.clear()
    album = {"title": "Blue Rev", "artist": "Alvvays"}
    asyncio.run(leisure_hub.describe_albums([album]))
    asyncio.run(leisure_hub.describe_albums([album]))

    assert leisure_hub._album_notes()["alvvays|blue rev"] == "Третий альбом канадцев записан вживую за пару дней."
    assert len(calls) == 1 and "third album by Alvvays" in calls[0]  # факты — в запросе, описание — один раз
    assert saved["alvvays|blue rev"]["v"] == leisure_hub._NOTES_VERSION


def test_album_cliches_are_rejected_and_old_notes_ignored(monkeypatch):
    import leisure_hub
    assert leisure_hub._lively("Мечтательный инди-поп с шумными гитарами") == ""
    assert leisure_hub._lively("Электронный альбом с синтами", "Электроника") == ""  # не с жанра
    assert leisure_hub._lively("Классический рок с блюзовыми риффами и драйвом") == ""
    assert leisure_hub._lively("Первый за 22 года альбом Питера Гэбриела") == "Первый за 22 года альбом Питера Гэбриела."
    old = {"a|b": {"ts": leisure_hub.time.time(), "value": "Мечтательный инди-поп."}}  # без версии — пересобрать
    monkeypatch.setattr(leisure_hub.store, "_load", lambda _key: old)
    assert leisure_hub._album_notes() == {}


def test_hub_shows_most_popular_on_monday_then_next_each_day():
    import leisure_hub
    from datetime import date
    movies = [{"title": f"Фильм {i}", "popularity": i} for i in range(10)]
    monday = date(2026, 10, 12)
    picks = [leisure_hub._daily(movies, date.fromordinal(monday.toordinal() + d), 1, leisure_hub._popularity)[0]["title"]
             for d in range(7)]
    assert picks == [f"Фильм {i}" for i in (9, 8, 7, 6, 5, 4, 3)]  # топ-7 недели по популярности


def test_old_series_list_without_genres_is_rebuilt():
    import leisure_hub
    from datetime import date

    today = date(2026, 10, 13)
    old = {"date": today.isoformat(), "items": [{"name": "Суд"}]}
    leisure_hub.store.set_profile("series-v", {"hub_series": old})
    assert leisure_hub._cached_series("series-v", today) is None
    leisure_hub.store.set_profile("series-v", {"hub_series": {**old, "v": leisure_hub._SERIES_VERSION}})
    assert leisure_hub._cached_series("series-v", today) == [{"name": "Суд"}]


def test_series_card_and_genre_menu_stay_in_series():
    card = leisure_movies._movie_kb(3, kind="tv")
    assert _labels(card)[:2] == [["Отметить"], ["Выбрать жанр"]]
    assert _callbacks(card)[:2] == ["tv_skip_3", "tv_pick_3"]
    menu = leisure_movies._movie_genre_menu_kb(back="tv_card_3", kind="tv")
    assert _callbacks(menu) == ["tv_g_35", "tv_g_18", "tv_g_10765", "tv_g_9648", "tv_g_80", "tv_g_10759", "tv_g_16",
                                "tv_card_3", "m_menu"]
    for data in _callbacks(card) + _callbacks(menu):
        assert routing.resolve_callback_handler(data)["handled"], data


def test_premieres_open_waits_for_notes_and_fetches_country_in_background(monkeypatch):
    import leisure_hub
    calls, notes, shown = [], {}, []

    def feed(_cid, _day=None, fetch=False):
        calls.append(fetch)
        return [("music", {"title": "Blue Rev", "artist": "Alvvays", "note": notes.get("blue rev", "")})]

    async def describe(_feed):
        notes["blue rev"] = "Мечтательный инди-поп."

    async def show(_bot, _cid, msg, _image, _q=None):
        shown.append(msg.text)

    monkeypatch.setattr(leisure_hub, "premieres_feed", feed)
    monkeypatch.setattr(leisure_hub, "describe_premieres", describe)
    monkeypatch.setattr(leisure_hub, "_show_card", show)
    monkeypatch.setattr(leisure_hub, "_refresh_favorite_releases", lambda _cid: None)

    async def main():
        await leisure_hub.send_week_premieres(None, "notes-42", "music")
        for _ in range(5):
            await asyncio.sleep(0.01)

    asyncio.run(main())
    assert shown[0].endswith("Мечтательный инди-поп.")  # открытие дождалось описания
    assert calls == [False, False, True]  # открытие — из кэша, страна — догрузка в фоне


def test_empty_hub_refreshes_day_cards_in_background_without_waiting(monkeypatch):
    import leisure_hub
    refreshed, shown = [], []
    monkeypatch.setattr(leisure_hub, "today_data", lambda _cid: {"picks": [], "city": "", "library": {}})
    monkeypatch.setattr(leisure_hub, "refresh_cards", lambda cid: refreshed.append(cid))
    pick = {"kind": "movie", "name": "Дюна", "meta": ["фильм"], "about": "Пустыня и пряность."}
    monkeypatch.setattr(leisure_hub, "today_options", lambda _cid, _today: {
        "sections": {"movie": [pick], "series": [{**pick, "name": "Сёгун"}], "music": [{**pick, "name": "Alvvays"}]}})

    async def show(_bot, _cid, msg, _q=None):
        shown.append(msg.text)

    monkeypatch.setattr(leisure_hub, "_show", show)
    import vacation
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    asyncio.run(leisure_hub.send_hub(None, "cards-42"))
    # Карточки «Фильм / Сериал / Музыка» — фоном для их кнопок; экран не ждёт и показывает свежее.
    assert refreshed == ["cards-42"] and "Премьеры:\n• Дюна (фильм)" in shown[0]


def _today_picks(monkeypatch):
    import leisure_hub
    from datetime import date
    film = ({"title": "Восставший"}, {"id": 1, "kind": "movie", "name": "Восставший", "year": "2026", "countries": ["DE"],
                                     "genres": "история, драма",
                                     "runtime": 112, "overview": "Историческая драма о восстании. Второе. Третье.",
                                     "because": "Гладиатор", "trailer_url": "https://y.example/t"})
    series = ({"title": "Нили"}, {"id": 2, "kind": "tv", "name": "Нили", "release_date": "2025-09-12", "origin_country": ["US"],
                                 "genres": "драма", "network": "Prime Video",
                                 "episode_runtime": 45, "url": "https://tmdb.example/tv/2"})
    monkeypatch.setattr(leisure_hub.leisure_movies, "_cached_movie",
                        lambda _cid, kind="movie", stale=False: film if kind == "movie" else series)
    monkeypatch.setattr(leisure_hub.leisure_music, "_cached_artist",
                        lambda _cid, stale=False: {"artist": "Focus Group", "genre": "indie", "country_label": "🇬🇧 UK",
                                                   "why": ["Как Bonobo, но теплее"]})
    monkeypatch.setattr(leisure_hub.store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    monkeypatch.setattr(leisure_hub.store, "get_list", lambda key, _cid: ["a"] * {
        leisure_hub.config.FAVORITE_MOVIES_KEY: 55}.get(key, 42))
    monkeypatch.setattr(leisure_hub.movie_recommendation, "runtime_limit", lambda _kind, day=None: 130)
    import countries
    monkeypatch.setattr(countries, "_table", lambda: {"NL": ["Нидерланды", "europe"]})  # заголовок — страна дома
    return leisure_hub.today_data("42", day=date(2026, 10, 13))


def test_today_screen_has_fact_premieres_and_library(monkeypatch):
    data = _today_picks(monkeypatch)
    premiere = {"kind": "premiere", "name": "Билли и мир магии", "url": "https://y/t",
                "meta": ["фильм", "приключения", "анимация", "🇺🇸 USA", "25 ноября"],
                "about": "Билли открывает в себе магию и попадает в Хекс, мир ведьм. Второе предложение."}
    msg = leisure_ui.leisure_today_screen({"fact": "Tuschinski открылся в 1921 году.", "sections": {"movie": [premiere]}},
                                          place=data["country"], library=data["library"])
    assert msg.text == (
        "🍿 Досуг · Нидерланды\n\n"
        "Tuschinski открылся в 1921 году.\n\n"
        "Премьеры:\n"
        "• Билли и мир магии (фильм · приключения · анимация · 🇺🇸 USA · 25 ноября)\n\n"
        "Твоя библиотека · 55 фильмов · 42 артиста"
    )  # без «Выбора дня» и «Статей дня»
    assert [pick["name"] for pick in data["picks"]] == ["Восставший", "Нили", "Focus Group"]  # для кнопок разделов
    raw = msg.text.encode("utf-16-le")
    marked = [(e.type, raw[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le")) for e in msg.entities]
    assert ("text_link", "Билли и мир магии") in marked
    assert [e.type for e in msg.entities][-1] == "italic"


def test_without_film_series_is_main_and_premieres_button_is_first(monkeypatch):
    data = _today_picks(monkeypatch)

    assert data["picks"][1]["meta"][:2] == ["2025", "драма"]  # сериал — год и жанр, без канала

    kb = leisure_ui.leisure_hub_kb()
    assert _labels(kb)[:4] == [["🎬 Фильмы"], ["📺 Сериалы"], ["🎧 Музыка"], ["📰 Статьи"]]  # в один столбец
    assert [len(row) for row in leisure_ui.leisure_section_kb("kino").inline_keyboard][:3] == [1, 1, 1]
    assert _callbacks(leisure_ui.leisure_section_kb("kino"))[:3] == ["lz_prem_movie", "movie_reco", "tv_reco"]
    assert _callbacks(leisure_ui.leisure_section_kb("music"))[:3] == ["lz_prem_music", "music_reco", "lz_concerts"]
    for old in ("lz_kb", "lz_kb_kino", "lz_kb_music", "lz_prem", "lz_concerts", "lz_holidays", "lz_ev_3",
                "movie_reco", "tv_reco", "music_reco"):  # новые и старые кнопки — с обработчиком
        assert routing.resolve_callback_handler(old)["handled"]
    assert "✨ Другой вариант" not in sum(_labels(kb), [])
    assert routing.resolve_callback_handler("lz_today_2")["handled"]  # старая кнопка из истории — хаб


def test_hub_open_reads_caches_without_network_or_ai(monkeypatch):
    import leisure_hub
    _today_picks(monkeypatch)
    monkeypatch.setattr(leisure_hub.ai, "allm_json", _boom)
    import local_events
    monkeypatch.setattr(local_events, "events", lambda _cid, fetch=True: [])

    async def no_warm(_cid, _kinds):  # недостающий вид собирается отдельно (тест ниже); здесь — только кэши
        return None

    monkeypatch.setattr(leisure_hub, "_warm_today_sections", no_warm)
    monkeypatch.setattr(leisure_hub, "premieres_feed", lambda *_a, **_k: [])  # чарт альбомов — без сети в тесте
    bot = RecordingBot()

    asyncio.run(leisure_hub.send_hub(bot, "42"))

    text = bot.sent[0]["text"]
    assert text.startswith("🍿 Досуг · Нидерланды\n\n") and "Восставший" not in text  # фильм — кнопкой
    assert _callbacks(bot.sent[0]["reply_markup"])[0] == "lz_prem_movie"  # Кино — сразу премьеры


def test_runtime_label_and_weekday_limit():
    from datetime import date
    import movie_recommendation
    assert leisure_ui.runtime_label(112) == "1 ч 52 мин"
    assert leisure_ui.runtime_label(45, episode=True) == "серия 45 мин"
    assert leisure_ui.runtime_label(120) == "2 ч" and leisure_ui.runtime_label(0) == ""
    assert movie_recommendation.runtime_limit("movie", date(2026, 10, 15)) == 130  # четверг
    assert movie_recommendation.runtime_limit("tv", date(2026, 10, 16)) is None  # пятница — без ограничения
    assert movie_recommendation.fits_runtime({"runtime": 150}, 130) is False
    assert movie_recommendation.fits_runtime({}, 130) is True  # неизвестная длительность не отсекает


def test_day_cards_stay_a_week_as_reserve_when_refresh_fails(monkeypatch):
    memory = _memory_store(monkeypatch)
    today = datetime.now(config.TZ).date()
    monkeypatch.setattr(leisure_hub.leisure_music, "_music_styles", lambda _cid: ["indie"])
    for age, expected in ((3, "Wolf Alice"), (config.RECO_STALE_DAYS, None)):
        memory[config.MUSIC_RECO_CACHE_KEY] = {"42": {
            "date": (today - timedelta(days=age)).isoformat(), "styles": ["indie"], "item": {"artist": "Wolf Alice",
                                                                   "desc": "Британская альт-рок-группа."}}}
        assert leisure_hub.leisure_music._cached_artist("42") is None  # не сегодняшний — прогрев соберёт новый
        assert (leisure_hub.leisure_music._cached_artist("42", stale=True) or {}).get("artist") == expected


def test_music_line_shows_the_latest_album_and_its_date(monkeypatch):
    import countries
    from datetime import date
    albums = {"Focus Group": {"title": "Blue Rev", "date": "2022-10-07"}}
    monkeypatch.setattr(countries, "artist_latest_album", lambda name, fetch=True: albums.get(name, {}))
    data = _today_picks(monkeypatch)

    assert data["picks"][2]["meta"] == ["«Blue Rev»", "Инди", "2022"]  # без биографии: релиз, жанр, год
    this_year = date.today().replace(month=1, day=9).isoformat()
    albums["Focus Group"] = {"title": "Signal", "date": this_year}
    data = _today_picks(monkeypatch)
    assert data["picks"][2]["meta"][-1] == "9 января"  # в этом году — дата


def test_premiere_of_day_picks_one_todays_premiere_by_personal_priority(monkeypatch):
    import leisure_hub
    from datetime import date
    today = date(2026, 10, 16)
    movies = [{"title": "Дюна", "date": "2026-10-16", "overview": "x"}, {"title": "Вчера", "date": "2026-10-15"}]
    series = [{"name": "Медведь", "release_date": "2026-10-16", "season_number": 5, "favorite": True,
               "genres": "драма", "origin_country": ["US"]}]
    albums = [{"artist": "Alvvays", "title": "Blue Rev", "date": "2026-10-16"}]
    monkeypatch.setattr(leisure_hub, "_pools", lambda *_a, **_k: {
        "movies": (movies, None, 0), "series": (series, None, 0)})
    monkeypatch.setattr(leisure_hub.store, "get_profile", lambda _cid: {"hub_music": {"items": albums}})
    monkeypatch.setattr(leisure_hub.leisure_music, "_ensure_artists", lambda _cid: ["Alvvays"])

    # Новый сезон любимого сериала — важнее всего.
    assert leisure_hub.premiere_of_day("42", today)["name"] == "Медведь"
    series[0]["favorite"] = False
    pick = leisure_hub.premiere_of_day("42", today)
    assert (pick["kind"], pick["artist"]) == ("music", "Alvvays")  # затем альбом любимого артиста
    monkeypatch.setattr(leisure_hub.leisure_music, "_ensure_artists", lambda _cid: [])
    assert leisure_hub.premiere_of_day("42", today)["title"] == "Дюна"  # затем фильм в кино
    assert leisure_hub.premiere_of_day("42", date(2026, 10, 20)) is None  # не сегодня — строки нет

    # Релиз любимого артиста с Deezer (не из чарта) — тоже премьера дня.
    profile = {"hub_music": {"items": []}, "hub_music_fav": {"date": "2026-10-16", "items": [
        {"artist": "Tokio Hotel", "title": "ENCORE", "date": "2026-10-16", "favorite": True}]}}
    monkeypatch.setattr(leisure_hub.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(leisure_hub, "_pools", lambda *_a, **_k: {"movies": ([], None, 0), "series": ([], None, 0)})
    monkeypatch.setattr(leisure_hub.leisure_music, "_ensure_artists", lambda _cid: ["Tokio Hotel"])
    assert leisure_hub.premiere_of_day("42", today)["title"] == "ENCORE"


def test_premiere_line_in_my_day():
    from ui import myday as myday_ui
    movie = myday_ui.day_summary("Пт, 16 октября", "Alkmaar", premiere={
        "kind": "movie", "title": "Уличный боец", "genres": "боевик, триллер", "country_label": "🇺🇸 USA",
        "trailer_url": "https://www.youtube.com/watch?v=t"})
    season = myday_ui.day_summary("Пт", "Alkmaar", premiere={"kind": "series", "name": "Медведь", "season_number": 5})
    album = myday_ui.day_summary("Пт", "Alkmaar", premiere={"kind": "music", "artist": "Alvvays", "title": "Blue Rev",
                                                            "genre_label": "Инди", "country_label": "🇨🇦 CA"})

    assert movie.text.endswith("🎬 Премьера в кино · Уличный боец · боевик · триллер")  # USA — обычная страна, не пишем
    assert any(e.type == "text_link" and e.url == "https://www.youtube.com/watch?v=t" for e in movie.entities)
    assert season.text.endswith("📺 Премьера сериала · Медведь · 5-й сезон")
    assert album.text.endswith("🎧 Новый альбом · Alvvays — «Blue Rev» · Инди · CA")
    assert any(e.type == "text_link" and "music.youtube.com" in e.url for e in album.entities)
    assert "Премьера" not in myday_ui.day_summary("Пт", "Alkmaar").text


def test_today_screen_shows_country_without_flag_emoji(monkeypatch):
    data = _today_picks(monkeypatch)
    text = " · ".join(" · ".join(str(value) for value in pick["meta"]) for pick in data["picks"]) + " · "
    assert "🇩🇪" not in text and "🇺🇸" not in text and "🇬🇧" not in text  # страна есть, флагов нет
    assert "· DE ·" in text and "USA" not in text and "UK" not in text  # страна — только неожиданная


def test_artist_releases_keep_fresh_albums_eps_and_singles_of_the_week(monkeypatch):
    import apple_music
    from datetime import date
    answers = {
        "search/artist": {"data": [{"id": 9, "name": "Tokio Hotel Tribute"}, {"id": 7, "name": "Tokio Hotel"}]},
        "artist/7/albums": {"data": [
            {"title": "ENCORE", "release_date": "2026-10-16", "record_type": "album", "link": "u1"},
            {"title": "Run, Run, Run", "release_date": "2026-10-12", "record_type": "single"},
            {"title": "Best of Tokio Hotel", "release_date": "2026-10-14", "record_type": "compile"},
            {"title": "Live in Berlin (Live)", "release_date": "2026-10-14", "record_type": "album"},
            {"title": "2001", "release_date": "2022-11-18", "record_type": "album"},
            {"title": "Next Year", "release_date": "2027-01-22", "record_type": "album"},
        ]},
    }
    monkeypatch.setattr(apple_music, "_deezer_json", lambda path, _params: answers[path])

    releases = apple_music.artist_releases("tokio hotel", date(2026, 10, 10), date(2026, 10, 16))

    assert [(item["title"], item["genre_label"]) for item in releases] == [("ENCORE", ""), ("Run, Run, Run", "сингл")]
    assert releases[0]["artist"] == "Tokio Hotel" and releases[0]["favorite"] is True  # имя — как на Deezer


def test_week_music_puts_favorite_releases_first_and_chart_fills_the_rest(monkeypatch):
    import leisure_hub
    from datetime import date
    profile = {"hub_music_fav": {"date": "2026-10-16", "items": [
        {"artist": "Tokio Hotel", "title": "ENCORE", "date": "2026-10-16"},
        {"artist": "Elderbrook", "title": "Lost in the View", "date": "2026-10-13"},
        {"artist": "Old Friend", "title": "Old", "date": "2026-09-01"},  # старше недели — нет
    ]}}
    monkeypatch.setattr(leisure_hub.store, "get_profile", lambda _cid: profile)
    chart = [{"artist": f"Chart {i}", "title": f"A{i}"} for i in range(7)] + [{"artist": "Elderbrook", "title": "X"}]

    week = leisure_hub._with_favorites("42", chart, date(2026, 10, 16))

    assert [item["artist"] for item in week] == ["Tokio Hotel", "Elderbrook", *(f"Chart {i}" for i in range(7))]
    # любимые первыми, чарт без повторов артистов; всего до десяти
    pick = leisure_hub._with_favorites("42", [], date(2026, 10, 16))
    assert [item["title"] for item in pick] == ["ENCORE", "Lost in the View"]


def test_favorite_releases_warm_once_a_day_and_keeps_old_list_when_deezer_is_down(monkeypatch):
    import apple_music
    import leisure_hub
    from datetime import date
    profile = {"hub_music_fav": {"date": "2026-10-15", "items": [{"artist": "Old", "title": "Kept"}]}}
    monkeypatch.setattr(leisure_hub, "_today_and_cc", lambda _cid: (date(2026, 10, 16), "NL"))
    monkeypatch.setattr(leisure_hub.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(leisure_hub.store, "mutate_profile",
                        lambda _cid, change: profile.update(change(dict(profile))[0]))
    monkeypatch.setattr(leisure_hub.leisure_music, "_ensure_artists", lambda _cid: ["Elderbrook", "Tokio Hotel"])
    monkeypatch.setattr(leisure_hub, "_DEEZER_PAUSE", 0)

    def down(*_args):
        raise RuntimeError("deezer error")

    monkeypatch.setattr(apple_music, "artist_releases", down)
    asyncio.run(leisure_hub._warm_favorite_releases("42"))
    assert profile["hub_music_fav"]["items"] == [{"artist": "Old", "title": "Kept"}]  # сбой — прежний список

    releases = {"Elderbrook": [{"artist": "Elderbrook", "title": "Lost in the View", "date": "2026-10-13"}],
                "Tokio Hotel": [{"artist": "Tokio Hotel", "title": "ENCORE", "date": "2026-10-16"}]}
    monkeypatch.setattr(apple_music, "artist_releases", lambda artist, _since, _until: releases[artist])
    import countries
    monkeypatch.setattr(countries, "namesake_release", lambda _artist, title: title == "Záveje")
    releases["Elderbrook"].append({"artist": "Elderbrook", "title": "Záveje", "date": "2026-10-14"})  # тёзка
    asyncio.run(leisure_hub._warm_favorite_releases("42"))
    assert profile["hub_music_fav"] == {"date": "2026-10-16", "v": 2, "items": [
        releases["Tokio Hotel"][0], releases["Elderbrook"][0]]}  # свежие первыми, без релиза тёзки


def test_music_premieres_check_favorite_releases_in_background_once(monkeypatch):
    import leisure_hub
    from datetime import date
    started = []
    profile = {}
    monkeypatch.setattr(leisure_hub, "_today_and_cc", lambda _cid: (date(2026, 10, 16), "NL"))
    monkeypatch.setattr(leisure_hub.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(leisure_hub.util, "background", lambda coro, _name: started.append(coro.close()))

    leisure_hub._refresh_favorite_releases("42")
    leisure_hub._refresh_favorite_releases("42")  # листание, пока проверка идёт, — второй не запускаем
    assert len(started) == 1
    leisure_hub._FAVORITES_WARMING.clear()
    profile["hub_music_fav"] = {"date": "2026-10-16", "items": []}
    leisure_hub._refresh_favorite_releases("42")  # старый кэш без версии — собрать заново
    assert len(started) == 2
    leisure_hub._FAVORITES_WARMING.clear()
    profile["hub_music_fav"] = {"date": "2026-10-16", "v": 2, "items": []}
    leisure_hub._refresh_favorite_releases("42")  # сегодня уже проверено
    assert len(started) == 2


def test_premiere_without_russian_overview_is_described_from_english(monkeypatch):
    import leisure_hub
    import tmdb
    prompts, saved = [], {}

    async def fake_json(prompt, *_args, **_kwargs):
        prompts.append(prompt)
        return {"items": [{"id": 0, "about": "Шпионский триллер о двойном агенте."}]}

    monkeypatch.setattr(leisure_hub, "_notes", lambda _key: {})
    monkeypatch.setattr(tmdb, "english_overview", lambda tmdb_id, kind: "A double agent hunts a mole." if tmdb_id == 7 else "")
    monkeypatch.setattr(leisure_hub.ai, "allm_json", fake_json)
    monkeypatch.setattr(leisure_hub.store, "mutate_kv", lambda _key, change: saved.update(change({})[0]))

    asyncio.run(leisure_hub.describe_premieres([("movie", {"id": 7, "title": "Крот", "overview": ""})]))

    assert "A double agent hunts a mole." in prompts[0]  # без русского описания — по английскому
    assert saved["movie|7|"]["value"] == "Шпионский триллер о двойном агенте."



def test_not_interested_hides_the_premiere_for_good(monkeypatch):
    import leisure_hub
    hidden = []
    monkeypatch.setattr("recommendation_stoplist.add", lambda cid, kind, value, reason: hidden.append((kind, value)))
    leisure_hub.hide_premiere("42", "series", {"name": "Суд"})
    leisure_hub.hide_premiere("42", "music", {"title": "Blue Rev", "artist": "Alvvays"})
    assert hidden == [("movie", "Суд"), ("album", "Blue Rev")]

    day = datetime.now(config.TZ).date().isoformat()
    movies = [{"id": 1, "title": "Дюна", "overview": "О.", "date": day},
              {"id": 2, "title": "Майор Гром", "overview": "О.", "date": day}]
    monkeypatch.setattr(leisure_hub.leisure_movies, "_movie_premieres_cache_get", lambda *_a, **_k: movies)
    monkeypatch.setattr(leisure_hub, "_cached_series", lambda *_a, **_k: [])
    monkeypatch.setattr("recommendation_stoplist.values", lambda _cid, kind: ["дюна"] if kind == "movie" else [])
    pools = leisure_hub._pools("42", datetime.now(config.TZ).date())
    assert [item["title"] for item in pools["movies"][0]] == ["Майор Гром"]  # скрытая — ни в ленте, ни в хабе


def test_single_premiere_says_it_is_a_single():
    card = leisure_ui.premiere_card([("music", {"title": "Hit", "artist": "A", "genre_label": "сингл",
                                                "date": "2026-11-27"})])
    assert card.text.split("\n")[2] == "Сингл · 27 ноября 2026"


def test_holidays_tab_shows_month_of_holidays_and_events(monkeypatch):
    import leisure_hub
    import local_events
    import public_holidays
    from datetime import date
    monkeypatch.setattr(leisure_hub, "_today_and_cc", lambda _cid: (date(2026, 11, 3), "NL"))
    monkeypatch.setattr(leisure_hub.store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    monkeypatch.setattr(public_holidays, "week_holidays", lambda _cc, start, end: [
        {"date": "2026-11-11", "name": "Sint-Maarten", "about": "дети с фонариками"}])
    seen = []
    monkeypatch.setattr(local_events, "week_events", lambda _cid, start, end, fetch=True: [
        {"name": "Alkmaars Ontzet", "about": "", "start": "2026-11-20", "end": "2026-11-20", "url": ""}])

    def search(query, **_kwargs):
        seen.append(query)
        return [{"url": "https://alkmaar.nl/agenda", "title": "Agenda",
                 "content": "Winterfair op 28 november Rekerdijk, gratis. Vespers 27 november in de Grote Kerk. "
                            "IJsbaan Waagplein vanaf 27 november, vergunning aangevraagd."}]

    monkeypatch.setattr(local_events.research, "web_search", search)
    monkeypatch.setattr(local_events.ai, "llm_json", lambda *_a, **_k: {"events": [
        {"name": "Winterfair", "about": "зимняя ярмарка", "start": "2026-11-28", "end": "2026-11-28",
         "url": "https://alkmaar.nl/agenda", "evidence": "Winterfair op 28 november", "place": "Rekerdijk",
         "section": "season", "free": "yes", "status": "confirmed"},
        {"name": "Vespers van Rachmaninov", "about": "хоровой концерт", "start": "2026-11-27", "end": "2026-11-27",
         "url": "https://alkmaar.nl/agenda", "evidence": "Vespers 27 november", "place": "Grote Kerk",
         "section": "culture", "free": "no", "status": "confirmed"},
        {"name": "IJsbaan Waagplein", "about": "каток", "start": "2026-11-27", "end": "2026-12-02",
         "url": "https://alkmaar.nl/agenda", "evidence": "IJsbaan Waagplein vanaf 27 november",
         "place": "Waagplein", "section": "season", "free": "no", "status": "pending"},
    ]})
    bot = RecordingBot()
    asyncio.run(leisure_hub.send_holidays(bot, "42"))
    text = bot.sent[0]["text"]
    assert text.startswith("🎉 Праздники и мероприятия · Alkmaar · 3 ноября – 2 декабря")
    assert "• 11 ноября — Sint-Maarten: дети с фонариками." in text
    assert "Зима и праздники сезона:\n• 28 ноября · Rekerdijk — Winterfair — зимняя ярмарка · бесплатно" in text
    assert "Концерты и культура:\n• 27 ноября · Grote Kerk — Vespers van Rachmaninov — хоровой концерт" in text
    assert "Другие события:\n• 20 ноября — Alkmaars Ontzet" in text
    assert "IJsbaan" not in text  # только заявка на разрешение — не показываем как подтверждённое
    assert "Бесплатных событий · 1" in text and len(seen) == 3  # поиск на английском: афиша, зима, культура
    assert routing.resolve_callback_handler("lz_holidays")["handled"]


def test_premiere_card_always_has_a_date_in_users_country_or_month_and_year():
    film = {"title": "Wicked", "date": "2026-11-28", "genres": "мюзикл", "overview": "О."}
    assert leisure_ui.premiere_card([("movie", film)]).text.split("\n")[2] == "Фильм · в кино с 28 ноября 2026 · мюзикл"
    assert leisure_ui.premiere_date("series", {"release_date": "2026-12"}) == "с декабря 2026"  # дня нет — месяц и год
    assert leisure_ui.premiere_date("music", {"date": "2027"}) == "2027 год"
    assert leisure_ui.premiere_date("series", {}) == "дата пока неизвестна"


def test_movie_premiere_of_the_day_is_only_a_really_new_release():
    import leisure_hub
    # Новый фильм: мировая премьера за месяц до проката у нас — премьера.
    assert leisure_hub.is_new_release({"date": "2026-11-25", "first_release": "2026-10-30"})
    # Перевыпуск старого фильма или прокат через год после мира — не «Премьера в кино».
    assert not leisure_hub.is_new_release({"date": "2026-11-25", "first_release": "2019-12-04"})
    assert not leisure_hub.is_new_release({"date": "2026-11-25", "first_release": "2025-09-01"})
    assert leisure_hub.is_new_release({"date": "2026-11-25"})  # старый кэш без поля — по дате проката


def test_hub_lists_up_to_three_premieres_new_every_day():
    from datetime import date
    cards = [{"kind": "premiere", "premiere": kind, "name": f"{kind}{n}", "date": "2026-11-25", "meta": []}
             for kind in ("movie", "music", "series") for n in range(3)]
    today = date(2026, 11, 28)
    first = [card["name"] for card in leisure_hub.pick_premieres(cards, today)]
    second = [card["name"] for card in leisure_hub.pick_premieres(cards, date(2026, 11, 29))]
    assert len(first) == 3 and len({name[:-1] for name in first}) == 3  # три разных вида
    assert not set(first) & set(second)  # назавтра — другие
    album = leisure_ui.today_week_premiere("music", {"title": "SUIATSU", "artist": "Stray Kids", "genre_label": "Поп",
                                                     "date": "2026-11-25", "note": "Динамичный альбом с энергичными битами."})
    lineup = leisure_hub.today_lineup({}, {"sections": {"music": [album]}}, today)
    text = leisure_ui.leisure_today_screen(lineup).text
    assert text.endswith("Премьеры:\n• SUIATSU (Stray Kids · Поп · 25 ноября)")  # без описания
    assert lineup["fact"] and lineup["fact"] in text  # факт дня — под заголовком
    assert "Выбор дня" not in text and "Статьи дня" not in text

def test_movie_premieres_and_music_releases_are_separate_screens(monkeypatch):
    feed = [("movie", {"title": "Wicked", "date": "2026-11-25"}), ("music", {"title": "SUIATSU", "artist": "Stray Kids"}),
            ("series", {"name": "Нили", "release_date": "2026-11-26"})]
    shown = []
    monkeypatch.setattr(leisure_hub, "premieres_feed", lambda *_a, **_k: list(feed))
    monkeypatch.setattr(leisure_hub, "describe_premieres", lambda _feed: asyncio.sleep(0))
    monkeypatch.setattr(leisure_hub, "_refresh_favorite_releases", lambda _cid: None)

    async def show(_bot, _cid, msg, _image, _q=None):
        shown.append(msg)

    async def no_image(*_a):
        return ""

    monkeypatch.setattr(leisure_hub, "_show_card", show)
    monkeypatch.setattr(leisure_hub, "_premiere_image", no_image)
    for arg in ("movie", "series", "music"):
        asyncio.run(leisure_hub.send_week_premieres(None, "42", arg))
    films, series, music = (msg.text for msg in shown)
    assert "Wicked" in films and "Нили" not in films and "SUIATSU" not in films  # Фильмы — только фильмы
    assert "Нили" in series and "Wicked" not in series  # Сериалы — свой экран
    assert "SUIATSU" in music and "Wicked" not in music
    assert "lz_prem_x_m_0" not in _callbacks(shown[2].reply_markup)  # «Пропустить» под премьерой нет
    assert leisure_hub._premiere_section("3") == ("k", "3", "")  # старые кнопки из истории — Кино
    assert leisure_hub._premiere_section("x_m_2") == ("m", "2", "x")


def test_month_concert_cards_put_my_artists_first(monkeypatch):
    import leisure_concerts

    async def lists(*_a, **_k):
        return ([{"artist": "Placebo", "date": "2026-12-04", "venue": "Ziggo Dome", "city": "Amsterdam"}],
                [{"artist": "Muse", "date": "2026-12-01", "venue": "Ahoy", "city": "Rotterdam", "about": "Рок."}])

    monkeypatch.setattr(leisure_concerts, "_build_weekly_events_msg", lists)
    cards = asyncio.run(leisure_concerts.month_concert_cards("42"))
    assert [(card["name"], card["mine"], card["place"]) for card in cards] == [
        ("Placebo", True, "Ziggo Dome, Amsterdam"), ("Muse", False, "Ahoy, Rotterdam")]


def test_skip_hides_the_concert_and_shows_the_next(monkeypatch):
    import leisure_concerts
    import leisure_events
    import leisure_hub
    profile, shown = {}, []
    monkeypatch.setattr(leisure_concerts.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(leisure_concerts.store, "mutate_profile",
                        lambda _cid, change: profile.update(change(dict(profile))[0]))

    async def lists(*_a, **_k):
        return ([{"artist": "U2", "date": "2027-06-05", "venue": "Johan Cruijff ArenA", "city": "Amsterdam"}],
                [{"artist": "Muse", "date": "2026-12-10", "venue": "Ahoy", "city": "Rotterdam"}])

    async def show(_bot, _cid, msg, _image, _q=None):
        shown.append(msg)

    monkeypatch.setattr(leisure_concerts, "_build_weekly_events_msg", lists)
    monkeypatch.setattr(leisure_hub, "_show_card", show)
    monkeypatch.setattr(leisure_events, "image_for", lambda *_a, **_k: "")
    monkeypatch.setattr(leisure_hub.store, "get_settings", lambda _cid: {})
    asyncio.run(leisure_hub.send_concerts(None, "42", "x_0"))
    assert "Muse" in shown[0].text and "U2" not in shown[0].text
    assert [card["name"] for card in asyncio.run(leisure_concerts.month_concert_cards("42"))] == ["Muse"]


def test_old_concert_genre_buttons_still_filter_the_carousel(monkeypatch):
    import leisure_concerts
    import leisure_events
    import leisure_hub
    shown = []

    async def lists(*_a, **_k):
        return ([{"artist": "U2", "date": "2027-06-05", "venue": "ArenA", "city": "Amsterdam", "genre": "Рок"},
                 {"artist": "Muse", "date": "2026-12-10", "venue": "Ahoy", "city": "Rotterdam", "genre": "Рок"}],
                [{"artist": "Dua Lipa", "date": "2026-12-01", "venue": "Ziggo Dome", "city": "Amsterdam",
                  "genre": "Поп"}])

    async def warm(_cid):
        return None

    async def show(_bot, _cid, msg, _image, _q=None):
        shown.append(msg)

    monkeypatch.setattr(leisure_concerts, "_build_weekly_events_msg", lists)
    monkeypatch.setattr(leisure_concerts.store, "get_profile", lambda _cid: {})
    monkeypatch.setattr(leisure_hub, "_warm_concerts", warm)
    monkeypatch.setattr(leisure_hub, "_show_card", show)
    monkeypatch.setattr(leisure_events, "image_for", lambda *_a, **_k: "")
    monkeypatch.setattr(leisure_hub.store, "get_settings", lambda _cid: {})
    for arg in ("", "g", "g1_0"):
        asyncio.run(leisure_hub.send_concerts(None, "42", arg))
    first, picker, pop = shown
    assert ["По жанру"] not in _labels(first.reply_markup)  # кнопки «По жанру» нет; старые lz_conc_g — работают
    assert _callbacks(picker.reply_markup)[:3] == ["lz_conc_g0_0", "lz_conc_g1_0", "lz_conc_0"]
    assert _labels(picker.reply_markup)[:2] == [["Рок"], ["Поп"]]  # частые первыми
    assert "Dua Lipa" in pop.text and _callbacks(pop.reply_markup)[0] == "lz_cskip_g1_0"
    assert routing.resolve_callback_handler("lz_conc_g")["handled"]


def test_empty_series_list_is_not_kept_for_a_week_and_screen_fetches_it(monkeypatch):
    from datetime import date
    profile = {"hub_series": {"v": leisure_hub._SERIES_VERSION, "date": "2026-11-28", "items": []}}
    monkeypatch.setattr(leisure_hub.store, "get_profile", lambda _cid: profile)
    assert leisure_hub._cached_series("42", date(2026, 11, 29)) is None  # пустота — не кэш, собрать снова
    warmed, shown = [], []

    async def warm(cid):
        warmed.append(cid)

    async def show(_bot, _cid, msg, _image, _q=None):
        shown.append(msg)

    monkeypatch.setattr(leisure_hub, "_warm_series", warm)
    monkeypatch.setattr(leisure_hub, "premieres_feed", lambda *_a, **_k: [])
    monkeypatch.setattr(leisure_hub, "_show_card", show)
    monkeypatch.setattr(leisure_hub, "_refresh_favorite_releases", lambda _cid: None)
    asyncio.run(leisure_hub.send_week_premieres(None, "42", "series"))
    assert warmed == ["42"] and shown  # открытие пустых «Сериалов» само запускает сбор


def test_today_screen_has_three_sections_of_up_to_three_and_changes_daily():
    from datetime import date as _date
    feed = [*[("movie", {"title": f"Фильм {n}", "release_date": "2026-11-25", "genres": ["crime", "comedy"],
                         "country_label": "🇺🇸 США", "note": "Брэд Питт возвращается к роли."}) for n in range(5)],
            ("series", {"name": "The Hunting Wives", "season_number": 2, "release_date": "2026-11-26",
                        "genres": ["thriller"], "network": "Netflix", "note": "Тайны и интриги."}),
            ("music", {"title": "Foreign Tongues", "artist": "The Rolling Stones", "genre_label": "рок",
                       "date": "2026-11-27"})]
    today = _date(2026, 11, 29)
    feed[3][1]["popularity"] = 99  # самый интересный фильм недели — в понедельник
    monday = leisure_hub.pick_today_sections(feed, _date(2026, 11, 30))
    tuesday = leisure_hub.pick_today_sections(feed, _date(2026, 12, 1))
    assert [item["title"] for item in monday["movie"]] == ["Фильм 3"]  # по одной премьере вида в день
    assert monday["movie"] != tuesday["movie"] and len(monday["series"]) == len(monday["music"]) == 1
    week = {leisure_hub.pick_today_sections(feed, _date(2026, 11, 30 + n) if n < 1 else _date(2026, 12, n))["movie"][0]
            ["title"] for n in range(5)}
    assert len(week) == 5  # за неделю — все пять фильмов, без повторов подряд
    first = leisure_hub.pick_today_sections(feed, today, count=3)
    sections = {kind: [leisure_ui.today_week_premiere(kind, item) for item in items] for kind, items in first.items()}
    text = leisure_ui.leisure_today_screen({"fact": "Факт.", "sections": sections}).text
    assert "Премьеры:\n• Фильм" in text and "(фильм · криминал · комедия · 25 ноября)\n" in text  # без страны
    assert "\n• The Hunting Wives · 2 сезон (сериал · триллер · Netflix · 26 ноября)\n" in text
    assert "\n• Foreign Tongues (The Rolling Stones · рок · 27 ноября)" in text
    assert " — " not in text.split("Премьеры:", 1)[1] and text.count("Премьеры") == 1  # один список, без описаний
    assert "Премьеры" not in leisure_ui.leisure_today_screen({"fact": "Факт."}).text  # пустой блок скрыт


def test_hub_collects_a_missing_section_instead_of_showing_it_empty(monkeypatch):
    import vacation
    warmed, shown = [], []
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    monkeypatch.setattr(leisure_hub, "today_data", lambda _cid: {"picks": [1, 2, 3], "city": "", "library": {},
                                                                 "read": {"about": "x"}})
    pick = {"name": "Дюна", "meta": ["фильм"], "about": "Пустыня."}
    full = {"sections": {"movie": [pick], "series": [{**pick, "name": "Сёгун"}], "music": [{**pick, "name": "SWIM"}]}}
    monkeypatch.setattr(leisure_hub, "today_options",
                        lambda _cid, _today: full if warmed else {"sections": {"movie": [pick]}})

    async def warm(cid, kinds):
        warmed.append(kinds)

    async def show(_bot, _cid, msg, _q=None, **_k):
        shown.append(msg.text)
        return True  # хаб открыт правкой на месте

    monkeypatch.setattr(leisure_hub, "_warm_today_sections", warm)
    monkeypatch.setattr(leisure_hub, "_show", show)
    leisure_hub._TODAY_WARM_TRIED.clear()
    leisure_hub._HUB_WARM_TASKS.clear()
    message = type("M", (), {"chat_id": "42", "message_id": 5})()
    q = type("Q", (), {"message": message})()

    async def run():
        await leisure_hub.send_hub(None, "42", q=q)
        assert len(shown) == 1 and "Сёгун" not in shown[0]  # экран сразу — сбор премьер не ждём
        await leisure_hub._HUB_WARM_TASKS["42"]

    asyncio.run(run())
    assert warmed == [["series", "music"]]  # недостающие виды собраны фоном
    assert "Премьеры:\n• Дюна (фильм)\n• Сёгун (фильм)\n• SWIM (фильм)" in shown[1]  # тот же экран дописан


def test_hub_premieres_have_no_country_but_tomorrow_plan_keeps_it():
    item = {"title": "Жестокая ночь 2", "genres": "боевик, комедия", "country_label": "🇺🇸 USA",
            "release_date": "2026-12-03", "note": "Комедийный боевик о Санта-Клаусе."}
    pick = leisure_ui.today_week_premiere("movie", item)
    assert "🇺🇸 USA" in pick["meta"] and pick["about"]  # план на завтра видит страну и описание
    text = leisure_ui.leisure_today_screen({"sections": {"movie": [pick]}}).text
    assert "USA" not in text and "Санта" not in text and "Премьеры:\n• Жестокая ночь 2 (фильм ·" in text


def test_premieres_are_this_week_this_year_and_not_rereleases():
    from datetime import date
    today = date(2026, 11, 26)  # неделя 23–29 ноября
    items = [{"title": "Новый", "date": "2026-11-25", "first_release": "2026-11-20"},
             {"title": "Повторный прокат", "date": "2026-11-25", "first_release": "1999-03-31"},
             {"title": "Прошлый год", "date": "2025-11-25"},
             {"title": "Следующая неделя", "date": "2026-12-02"}]
    assert [item["title"] for item in leisure_hub.this_week(items, today, movie=True, minimum=1)] == ["Новый"]
    # Меньше семи — добираются ближайшие (следующая неделя), но не повторный прокат и не прошлый год.
    assert [item["title"] for item in leisure_hub.this_week(items, today, movie=True)] == ["Новый", "Следующая неделя"]
    # В неделе нет — ближайшие этого года, а не пустой блок.
    near = [{"title": "Неделю назад", "date": "2026-11-18"}, {"title": "Прошлый год", "date": "2025-11-18"}]
    assert [item["title"] for item in leisure_hub.this_week(near, today)] == ["Неделю назад"]


def test_series_list_is_rebuilt_on_monday_of_a_new_week(monkeypatch):
    from datetime import date
    profile = {"hub_series": {"v": leisure_hub._SERIES_VERSION, "date": "2026-11-26", "items": [{"name": "S"}]}}
    monkeypatch.setattr(leisure_hub.store, "get_profile", lambda _cid: profile)
    assert leisure_hub._cached_series("42", date(2026, 11, 29)) == [{"name": "S"}]  # воскресенье — та же неделя
    assert leisure_hub._cached_series("42", date(2026, 11, 30)) is None  # понедельник — ночной прогрев соберёт новую
    assert leisure_hub._cached_series("42", date(2026, 11, 30), stale=True) == [{"name": "S"}]  # запас


def test_failed_attempts_are_not_repeated_on_every_open(monkeypatch):
    import local_events
    import apple_music
    from datetime import date
    # Описания премьер: после попытки та же премьера ждёт паузу, а не новый запрос ИИ на каждом листании.
    asked = []

    async def fake_json(prompt, *_a, **_k):
        asked.append(prompt)
        raise RuntimeError("ai down")

    monkeypatch.setattr(leisure_hub.ai, "allm_json", fake_json)
    monkeypatch.setattr(leisure_hub, "_notes", lambda _key: {})
    import premiere_facts
    monkeypatch.setattr(premiere_facts, "facts", lambda *_a: "")
    leisure_hub._NOTES_TRIED.clear()
    feed = [("movie", {"title": "Film", "id": 1}), ("music", {"title": "Album", "artist": "A"})]
    asyncio.run(leisure_hub.describe_premieres(feed))
    asyncio.run(leisure_hub.describe_premieres(feed))
    assert len(asked) == 1 and "Album" not in asked[0]  # альбомы описывает describe_albums
    # Карточки дня: только недостающие виды, без стилей музыки — без артиста; неудача — раз в день.
    monkeypatch.setattr(leisure_hub.leisure_movies, "_cached_movie", lambda _cid, kind, stale=False: kind == "movie")
    monkeypatch.setattr(leisure_hub.leisure_music, "_music_styles", lambda _cid: [])
    leisure_hub._CARDS_TRIED.clear()
    today = date(2026, 11, 29)
    assert leisure_hub._missing_cards("42", today) == ["tv"]
    leisure_hub._CARDS_TRIED[("42", "tv")] = today
    assert leisure_hub._missing_cards("42", today) == []
    # Чарт Apple не ответил — 15 минут без новых запросов.
    calls = []
    monkeypatch.setattr(apple_music.requests, "get", lambda *_a, **_k: calls.append(1) or (_ for _ in ()).throw(OSError()))
    apple_music.util.ttl_set("apple_music_albums_failed", "zz", None)
    apple_music.util._TTL_CACHE.pop(("apple_music_albums_failed", "zz"), None)
    assert apple_music._feed("zz") == [] and apple_music._feed("zz") == [] and calls == [1]
    # Поиск событий не ответил — пауза, прежние события остаются.
    local_events._FAILED["k"] = local_events.time.time()
    assert local_events._paused("k") and not local_events._paused("other")


def test_premiere_countries_are_fetched_in_background_once_a_day_per_chat(monkeypatch):
    feed = [("movie", {"title": "Wicked", "date": "2026-11-25"})]
    started = []
    monkeypatch.setattr(leisure_hub, "_COUNTRIES_RUN", {})
    monkeypatch.setattr(leisure_hub, "premieres_feed", lambda *_a, **_k: list(feed))
    monkeypatch.setattr(leisure_hub, "describe_premieres", lambda _feed: asyncio.sleep(0))
    monkeypatch.setattr(leisure_hub, "_refresh_favorite_releases", lambda _cid: None)

    def background(coro, name):
        coro.close()
        started.append(name)

    async def show(*_a, **_k):
        return None

    async def no_image(*_a):
        return ""

    monkeypatch.setattr(leisure_hub.util, "background", background)
    monkeypatch.setattr(leisure_hub, "_show_card", show)
    monkeypatch.setattr(leisure_hub, "_premiere_image", no_image)
    for arg in ("movie", "k_1", "movie"):
        asyncio.run(leisure_hub.send_week_premieres(None, "42", arg))
    assert started.count("premiere countries") == 1



def test_premieres_keep_a_series_of_the_week_without_genre_or_country(monkeypatch):
    import leisure_hub
    from datetime import date
    series = [{"kind": "tv", "id": 7, "name": "Missie Verhulst", "release_date": "2026-11-25", "network": "Videoland",
               "popularity": 5}]
    monkeypatch.setattr(leisure_hub.leisure_movies, "_movie_premieres_cache_get", lambda *_a, **_k: [])
    monkeypatch.setattr(leisure_hub, "_cached_series", lambda *_a, **_k: series)
    monkeypatch.setattr(leisure_hub, "weekly_music", lambda *_a: [])
    feed = leisure_hub.premieres_feed("42", day=date(2026, 11, 29))
    assert [(kind, item["name"]) for kind, item in feed] == [("series", "Missie Verhulst")]


def test_back_from_a_photo_card_replaces_it_with_the_hub_menu():
    import leisure_hub
    import rich_delivery
    from ui.builder import MessageSpec
    deleted, sent = [], []

    class PhotoMessage:
        photo = ["poster"]
        caption = "📺 Сериал"

        async def edit_text(self, *_a, **_k):
            raise RuntimeError("There is no text in the message to edit")

        async def delete(self):
            deleted.append(1)

    class Query:
        message = PhotoMessage()

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs["text"])

    asyncio.run(leisure_hub._show(Bot(), "42", MessageSpec("🍿 Досуг"), Query()))
    assert sent == ["🍿 Досуг"] and deleted == [1]  # карточка с листанием убрана — в чате одно меню
    asyncio.run(rich_delivery.show(Bot(), "42", MessageSpec("🎚️ Моя фильмотека"), query=Query()))
    assert deleted == [1, 1]

    class TextMessage(PhotoMessage):
        photo, caption = None, None

    class TextQuery:
        message = TextMessage()

    asyncio.run(rich_delivery.show(Bot(), "42", MessageSpec("Экран"), query=TextQuery()))
    assert deleted == [1, 1]  # текстовое сообщение не трогаем


def test_premiere_notes_cover_the_whole_feed_in_batches_and_admin_skips_the_pause(monkeypatch):
    import re
    import leisure_hub
    feed = [("movie", {"id": i, "title": f"Фильм {i}", "overview": "Описание фильма."}) for i in range(25)]
    asked, saved = [], {}

    async def answer(prompt, *_a, **_k):
        ids = [int(value) for value in re.findall(r'"id": (\d+)', prompt)]
        asked.append(len(ids))
        return {"items": [{"id": index, "about": "Короткое описание."} for index in range(len(ids))]}

    monkeypatch.setattr(leisure_hub.ai, "allm_json", answer)
    monkeypatch.setattr(leisure_hub, "_notes", lambda _key: dict(saved))
    monkeypatch.setattr(leisure_hub.store, "mutate_kv",
                        lambda _key, change: saved.update(change(dict(saved))[0]))
    monkeypatch.setattr(leisure_hub, "_NOTES_TRIED", {})
    import tmdb
    monkeypatch.setattr(tmdb, "english_overview", lambda *_a: "")
    asyncio.run(leisure_hub.describe_premieres(feed))
    assert asked == [12, 12, 1] and len(saved) == 25  # вся лента, а не первые двенадцать

    saved.clear()
    asked.clear()

    async def down(*_a, **_k):
        raise RuntimeError("AI down")

    monkeypatch.setattr(leisure_hub.ai, "allm_json", down)
    asyncio.run(leisure_hub.describe_premieres(feed[:1]))
    monkeypatch.setattr(leisure_hub.ai, "allm_json", answer)
    asyncio.run(leisure_hub.describe_premieres(feed[:1]))
    assert asked == []  # пауза после неудачи
    asyncio.run(leisure_hub.describe_premieres(feed[:1], force=True))
    assert asked == [1]  # «Запустить сборку» — мимо паузы


def test_foreign_premiere_gets_russian_title_and_never_an_empty_description(monkeypatch):
    film = {"id": 9, "title": "Dolazi mali sivi vuk", "genres": ["documentary"], "country_label": "🇭🇷 HR",
            "date": "2026-12-03", "overview": ""}
    # Описания ещё нет — карточка не пустая: строка по жанру, название — оригинал.
    card = leisure_ui.premiere_card([("movie", film)], 0).text
    assert card.startswith("🎬 Dolazi mali sivi vuk") and card.endswith("Документальный фильм.")
    # ИИ дал описание и русское название — «Русское (оригинал)».
    saved = {}
    prompts = []

    async def fake_json(prompt, *_a, **_k):
        prompts.append(prompt)
        return {"items": [{"id": 0, "about": "Хорватский документальный фильм о детстве.",
                           "title_ru": "Идёт серенький волчок"}]}

    monkeypatch.setattr(leisure_hub.ai, "allm_json", fake_json)
    monkeypatch.setattr(leisure_hub.store, "_load", lambda _key: saved)
    monkeypatch.setattr(leisure_hub.store, "mutate_kv", lambda _key, change: saved.update(change(saved)[0]))
    import tmdb
    monkeypatch.setattr(tmdb, "english_overview", lambda *_a: "")
    leisure_hub._NOTES_TRIED.clear()
    asyncio.run(leisure_hub.describe_premieres([("movie", film)]))
    key = leisure_hub._premiere_key("movie", film)
    assert saved[key]["title"] == "Идёт серенький волчок" and "title_ru" in prompts[0]
    named = {**film, "title_ru": leisure_hub._premiere_titles()[key], "note": saved[key]["value"]}
    card = leisure_ui.premiere_card([("movie", named)], 0).text
    assert card.startswith("🎬 Идёт серенький волчок (Dolazi mali sivi vuk)") and "Хорватский документальный" in card
    # Старое описание без русского названия у фильма не по-русски — спросить снова.
    saved[key] = {"ts": leisure_hub.time.time(), "value": "Старое описание."}
    leisure_hub._NOTES_TRIED.clear()
    asyncio.run(leisure_hub.describe_premieres([("movie", film)]))
    assert len(prompts) == 2


def test_premiere_title_always_starts_with_a_capital():
    film = {"title": "поезд", "genres": ["action"], "date": "2026-12-04", "overview": "Боевик в поезде."}
    assert leisure_ui.premiere_card([("movie", film)], 0).text.startswith("🎬 Поезд\n")
    foreign = {"title": "dolazi mali sivi vuk", "title_ru": "идёт серенький волчок", "date": "2026-12-03"}
    assert leisure_ui.premiere_name(foreign, "movie") == "Идёт серенький волчок (Dolazi mali sivi vuk)"
    assert leisure_ui.today_week_premiere("movie", film)["name"] == "Поезд"


def test_series_category_always_has_at_least_seven():
    from datetime import date
    today = date(2026, 11, 30)  # неделя 30 ноября — 6 декабря
    items = [{"name": "Неделя", "release_date": "2026-12-02"},
             {"name": "Идёт на Netflix", "release_date": "2026-10-03", "airing": True},  # сезон идёт, серии сейчас
             *({"name": f"Раньше {n}", "release_date": f"2026-0{n}-10"} for n in range(3, 9)),
             {"name": "Прошлый год", "release_date": "2025-11-30"}]
    picked = [item["name"] for item in leisure_hub.this_week(items, today)]
    assert picked[:2] == ["Неделя", "Идёт на Netflix"] and len(picked) == 7  # добрано ближайшими этого года
    assert "Прошлый год" not in picked



def test_series_source_counts_seasons_airing_this_week(monkeypatch):
    import movie_discovery
    tmdb = movie_discovery.tmdb
    shows = [{"id": n, "name": f"Show {n}", "release_date": "2019-05-01", "rating": 7.5, "vote_count": 500,
              "poster": "p", "overview": "О."} for n in range(1, 9)]
    monkeypatch.setattr(movie_discovery.store, "get_list", lambda *_a: [])
    monkeypatch.setattr(movie_discovery.store, "get_settings", lambda _cid: {"cc": "NL"})
    monkeypatch.setattr(tmdb, "upcoming_tv_releases", lambda *_a: [])
    monkeypatch.setattr(tmdb, "trending", lambda _kind: [])
    monkeypatch.setattr(tmdb, "airing_tv", lambda *_a: shows)  # идут на стриминге, сезон начался осенью
    monkeypatch.setattr(tmdb, "upcoming_tv_seasons", lambda show_id, start, end: [
        {"id": show_id, "name": f"Show {show_id}", "release_date": "2026-10-10", "season_number": 2,
         "rating": 7.5, "vote_count": 500}] if str(start) <= "2026-10-10" <= str(end) else [])
    monkeypatch.setattr(tmdb, "watch_provider", lambda *_a: "Netflix")
    monkeypatch.setattr(tmdb, "english_poster", lambda *_a: "")
    monkeypatch.setattr(tmdb, "trailer_url", lambda *_a: "")
    items = asyncio.run(movie_discovery.get_series_premieres("42"))
    assert len(items) >= 7 and all(item["airing"] for item in items)  # раньше — только стартующие в неделе


def test_hub_does_not_wait_again_right_after_a_failed_collect(monkeypatch):
    import vacation
    calls = []
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    monkeypatch.setattr(leisure_hub, "today_data", lambda _cid: {"picks": [1, 2, 3], "city": "", "library": {},
                                                                 "read": {"about": "x"}})
    monkeypatch.setattr(leisure_hub, "today_options", lambda _cid, _today: {"sections": {}})

    async def warm(cid, kinds):
        calls.append(kinds)  # источник не ответил — видов так и нет

    async def show(*_a, **_k):
        return None

    monkeypatch.setattr(leisure_hub, "_warm_today_sections", warm)
    monkeypatch.setattr(leisure_hub, "_show", show)
    leisure_hub._TODAY_WARM_TRIED.clear()
    leisure_hub._HUB_WARM_TASKS.clear()

    async def run():
        await leisure_hub.send_hub(None, "43")
        await leisure_hub._HUB_WARM_TASKS["43"]
        await leisure_hub.send_hub(None, "43")

    asyncio.run(run())
    assert len(calls) == 1  # второе открытие — без нового сбора: пауза после неудачи


def test_album_note_is_the_same_everywhere(monkeypatch):
    import leisure_hub
    from datetime import date
    album = {"title": "o\\i", "artist": "Peter Gabriel", "date": "2026-11-27"}
    monkeypatch.setattr(leisure_hub, "week_data", lambda _cid, kind, _day, _fetch: kind)
    monkeypatch.setattr(leisure_hub.leisure_ui, "week_items", lambda kind, _data: [album] if kind == "music" else [])
    monkeypatch.setattr(leisure_hub, "_notes", lambda key: (
        {"peter gabriel|o\\i": "Первый за 22 года альбом Питера Гэбриела."} if key == leisure_hub.config.ALBUM_NOTES_KEY
        else {"music|peter gabriel|o\\i": "Экспериментальный рок с атмосферными синтами."}))
    monkeypatch.setattr(leisure_hub, "_premiere_titles", lambda: {})
    feed = leisure_hub.premieres_feed("42", day=date(2026, 11, 30))
    assert feed[0][1]["note"] == "Первый за 22 года альбом Питера Гэбриела."  # не прежнее описание премьер


def test_hub_always_replaces_the_menu_even_when_the_screen_fails(monkeypatch):
    import vacation
    shown = []
    monkeypatch.setattr(vacation, "active", lambda _cid: False)

    def broken(_cid):
        raise RuntimeError("cache broken")

    async def show(_bot, _cid, msg, _q=None):
        shown.append(msg)
        return True

    monkeypatch.setattr(leisure_hub, "today_data", broken)
    monkeypatch.setattr(leisure_hub, "_show", show)
    asyncio.run(leisure_hub.send_hub(None, "44"))
    assert shown and shown[0].text.startswith("🍿 Досуг")  # главное меню не остаётся
    assert shown[0].reply_markup is not None


def test_namesake_release_is_dropped(monkeypatch):
    import countries
    ru = {"id": "ru", "name": "VLNY", "country": "RU"}
    sk = {"id": "sk", "name": "VLNY", "country": "SK"}
    monkeypatch.setattr(countries, "_musicbrainz_artists", lambda _name: [sk, ru])
    monkeypatch.setattr(countries, "_person_cache", lambda *_a, **_k: "RU")
    groups = {}
    calls = []

    def mb(path, params):
        calls.append(params)
        return {"release-groups": groups.get(params["query"].split('"')[1], [])}
    monkeypatch.setattr(countries, "_mb_get", mb)
    groups["Záveje"] = [{"title": "Záveje", "artist-credit": [{"artist": sk}]}]
    groups["Волны"] = [{"title": "Волны", "artist-credit": [{"artist": ru}]}]
    assert countries.namesake_release("VLNY", "Záveje") is True  # в MusicBrainz — у словацкой тёзки
    assert countries.namesake_release("VLNY", "Волны") is False  # у своей
    assert countries.namesake_release("VLNY", "Новый сингл") is False  # нет в MusicBrainz, по-русски — свой
    assert countries.namesake_release("VLNY", "Hory") is False  # латиница без диакритики — не угадываем
    groups.clear()
    assert countries.namesake_release("VLNY", "Záveje") is True  # нет в MusicBrainz, чужая диакритика у RU
    monkeypatch.setattr(countries, "_musicbrainz_artists", lambda _name: [ru])
    calls.clear()
    assert countries.namesake_release("VLNY", "Záveje") is False and calls == []  # тёзок нет — без запроса

    def down(*_a):
        raise RuntimeError("musicbrainz down")
    monkeypatch.setattr(countries, "_musicbrainz_artists", down)
    assert countries.namesake_release("VLNY", "Záveje") is False  # сбой — свой релиз не теряем
