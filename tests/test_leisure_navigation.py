"""Досуг: каждая кнопка ведёт в живой обработчик, «Назад» — в свой раздел, подписи — по контракту кнопок."""
import os
import re

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key")

import cleanup  # noqa: E402
import leisure_movies  # noqa: E402
import leisure_music  # noqa: E402
import routing  # noqa: E402
from ui import leisure as leisure_ui  # noqa: E402


def _buttons(markup):
    return [button for row in markup.inline_keyboard for button in row]


def _back(markup):
    return next(b.callback_data for b in _buttons(markup) if b.text.endswith("Назад"))


def _screens():
    return {
        "hub": leisure_ui.leisure_hub_kb(),
        "movie_card": leisure_movies._movie_kb(0),
        "tv_card": leisure_movies._movie_kb(0, kind="tv"),
        "artists_added": leisure_music._favorite_artist_added_kb(),
        "concerts": leisure_ui.event_card([{"kind": "concert", "name": "U2", "date": "2027-06-05"}] * 2, 0,
                                          prefix="lz_conc_", skip=True, back="m_leisure",
                                          extra=[("🎚️ Настроить афишу", "a_concerts_find")]).reply_markup,
        "reads": leisure_ui.reads_card([{"title": "T", "link": "https://x"}] * 2, 0).reply_markup,
    }


def test_every_leisure_button_has_a_handler_and_no_stale_screens():
    for name, markup in _screens().items():
        for button in _buttons(markup):
            data = button.callback_data
            assert routing.resolve_callback_handler(data)["handled"], (name, data)
            assert data != "lz_lib" and not data.startswith("lz_kb"), (name, data)  # старые экраны — только из истории


def test_back_returns_to_the_section_the_screen_was_opened_from():
    screens = _screens()
    # Фильмы и Сериалы открывают сразу карточку подбора, Музыка — концерты: «Назад» с них — в Досуг.
    expected = {"reads": "m_leisure", "movie_card": "m_leisure", "tv_card": "m_leisure",
                "concerts": "m_leisure", "artists_added": "lz_concerts"}
    for name, back in expected.items():
        assert _back(screens[name]) == back, name
    # «Назад» из фильмотеки и моей музыки — в свой раздел, не в «Мою библиотеку».
    assert cleanup.COLLECTIONS["cinema_favorites"]["back"] == "movie_reco"
    assert cleanup.COLLECTIONS["music_favorite_artists"]["back"] == "lz_concerts"


def test_labels_follow_the_button_contract():
    for name, markup in _screens().items():
        for button in _buttons(markup):
            text = re.sub(r"^\W+\s*", "", button.text)
            assert text not in ("Настроить", "Добавить", "Меню"), (name, button.text)
            assert not text.startswith("Мои ") and not text.startswith("Моё "), (name, button.text)
    hub = [b.callback_data for b in _buttons(_screens()["hub"])]
    assert hub[:4] == ["lz_article", "movie_reco", "tv_reco", "lz_concerts"]
    assert cleanup.COLLECTIONS["cinema_favorites"]["title"] == "🎚️ Моя фильмотека"
    assert cleanup.COLLECTIONS["cinema_favorites"]["add_button"][0] == "✅ Добавить в фильмотеку"
    assert cleanup.COLLECTIONS["music_favorite_artists"]["title"] == "🎚️ Моя музыка"


def test_movie_added_from_chat_has_only_delete_settings_and_home(monkeypatch):
    import asyncio
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs["reply_markup"])

    item = {"id": "abcdef1234", "title": "Тихое место", "tm": {}}
    monkeypatch.setattr(leisure_movies, "_favorite_movie_from_view", lambda *_a: item)
    asyncio.run(leisure_movies.send_favorite_movie_card(Bot(), "42", "tok", "abcdef12", 0, 0, from_chat=True))
    labels = [[b.text for b in row] for row in sent[0].inline_keyboard]
    assert labels == [["❌ Удалить"], ["🎚️ Настроить досуг"], ["#️⃣ Главная"]]  # без листания и «Назад»


def test_movie_is_shown_in_every_folder_of_its_genres_and_deleted_from_all(monkeypatch):
    import asyncio
    genres = leisure_movies._favorite_movie_genres({"genres": "фантастика, ужасы, драма"})
    assert genres == ["Фантастика", "Ужасы"]  # драма — только без других жанров
    assert leisure_movies._favorite_movie_genres({"genres": "драма, история"}) == ["Драма"]
    record = {"id": "abc12345xx", "value": "Тихое место", "title": "Тихое место", "genre": genres[0],
              "genres": genres, "tm": {}}
    token, view = leisure_movies._new_favorite_movie_view("42", [record])
    assert {genre for genre, items in view["genres"] if items} == {"Фантастика", "Ужасы"}

    async def nothing(*_a, **_k):
        return None

    monkeypatch.setattr(leisure_movies.store, "remove_from_list_by_ids", lambda *_a: None)
    monkeypatch.setattr(leisure_movies, "send_favorite_movies", nothing)
    asyncio.run(leisure_movies.delete_favorite_movie(None, "42", token, "abc12345", 0, 0))
    assert all(not items for _genre, items in view["genres"])  # удалён из всех папок


def test_favorite_artist_card_is_full_without_ai(monkeypatch):
    import asyncio
    import apple_music
    import countries
    monkeypatch.setattr(countries, "artist_summary", lambda _a, fetch=True: "Американская певица и автор песен.")
    monkeypatch.setattr(apple_music, "top_tracks", lambda _a, limit=3: ["bad guy", "Birds of a Feather"])
    monkeypatch.setattr(countries, "artist_latest_album", lambda _a, fetch=True: {"title": "Hit Me Hard and Soft",
                                                                                   "date": "2024-05-17"})
    monkeypatch.setattr(countries, "artist_label", lambda _a, fetch=True: "🇺🇸 USA")
    monkeypatch.setattr(countries, "artist_years", lambda _a, fetch=True: "")
    monkeypatch.setattr(countries, "artist_photo", lambda _a, fetch=True: "")
    monkeypatch.setattr(leisure_music, "favorite_artist_genre", lambda _cid, _a: "Поп")
    monkeypatch.setattr(countries, "artist_genre", lambda _a, fetch=True: "K-pop")  # без сети; свой стиль важнее
    card, _photo = asyncio.run(leisure_music.favorite_artist_card("42", "Billie Eilish"))
    assert "Поп · USA" in card.text and "Американская певица" in card.text
    assert "Последний альбом: «Hit Me Hard and Soft» · 2024" in card.text
    assert "Хиты:" in card.text and "С чего начать" not in card.text and "bad guy" in card.text


def test_deezer_takes_the_most_famous_namesake(monkeypatch):
    import apple_music
    monkeypatch.setattr(apple_music, "_deezer_json", lambda *_a, **_k: {"data": [
        {"id": 1, "name": "BTS", "nb_fan": 40}, {"id": 2, "name": "BTS", "nb_fan": 25_000_000}]})
    assert apple_music._deezer_artist("BTS")["id"] == 2


def test_ai_reserve_pacing_and_timeouts(monkeypatch):
    import ai
    import config
    assert config.CF_MODEL.endswith("llama-3.1-8b-instruct-fast") or "CLOUDFLARE_MODEL" in os.environ
    clock, slept = [1000.0], []
    monkeypatch.setattr(ai.time, "time", lambda: clock[0])

    def sleep(seconds):
        slept.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(ai.time, "sleep", sleep)
    monkeypatch.setattr(ai, "_GROQ_WINDOW", [])
    monkeypatch.setattr(ai, "_GROQ_LAST_REQUEST", [clock[0]])
    monkeypatch.setattr(ai, "_is_background", lambda: False)
    ai._groq_pace(100)
    assert not slept  # живой запрос не ждёт
    monkeypatch.setattr(ai, "_is_background", lambda: True)
    ai._groq_pace(100)
    assert slept and 0 < slept[0] <= ai._GROQ_BACKGROUND_GAP  # фоновый — с паузой


def test_groq_background_waits_for_room_in_the_token_window(monkeypatch):
    import ai
    clock, slept = [1000.0], []
    monkeypatch.setattr(ai.time, "time", lambda: clock[0])

    def sleep(seconds):
        slept.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(ai.time, "sleep", sleep)
    monkeypatch.setattr(ai, "_GROQ_WINDOW", [])
    monkeypatch.setattr(ai, "_GROQ_LAST_REQUEST", [0.0])
    monkeypatch.setattr(ai, "_is_background", lambda: True)
    tokens = ai._groq_tokens("x" * 7500, 1000)
    assert tokens == 3500
    ai._groq_pace(tokens)
    assert not slept
    ai._groq_pace(tokens)  # 3500 + 3500 > 6000 — ждёт, пока первый выйдет из минутного окна
    assert sum(slept) == ai._GROQ_WINDOW_SECONDS
    slept.clear()
    monkeypatch.setattr(ai, "_is_background", lambda: False)
    ai._groq_pace(tokens)  # живой не ждёт, даже если окно занято
    assert not slept
    monkeypatch.setattr(ai, "_is_background", lambda: True)
    ai._groq_pace(tokens)  # окно занято и дольше минуты — идёт, ждав не больше минуты
    assert 0 < sum(slept) <= ai._GROQ_WINDOW_SECONDS


def test_refused_flight_feed_is_paused_instead_of_hit_every_10_minutes(monkeypatch):
    import requests
    import flight_deals
    calls = []

    class Response:
        status_code = 403

        def raise_for_status(self):
            raise requests.HTTPError(response=self)

    monkeypatch.setattr(flight_deals.requests, "get", lambda url, **_k: calls.append(url) or Response())
    flight_deals._refused_until.clear()
    assert flight_deals.fetch_feed("Secret Flying", "https://x/feed") is None
    assert flight_deals.fetch_feed("Secret Flying", "https://x/feed") is None
    assert calls == ["https://x/feed"]  # второй раз — пауза, без запроса
    flight_deals._refused_until.clear()


def test_api_check_does_not_show_green_while_real_requests_are_paused(monkeypatch):
    import time as _time
    import service_monitor
    monkeypatch.setattr(service_monitor, "_configured", lambda _s: True)
    monkeypatch.setattr(service_monitor, "probe", lambda _s: True)
    monkeypatch.setattr(service_monitor.provider_runtime, "get_state", lambda _s: {
        "cooldown_until": _time.time() + 600, "error_type": "rate_limit", "last_error": "слишком много запросов"})
    row = service_monitor.live_check("groq")
    assert row["status"] == "limit" and "реальные запросы: слишком много запросов" in row["detail"]
    monkeypatch.setattr(service_monitor.provider_runtime, "get_state", lambda _s: {})
    assert service_monitor.live_check("groq")["status"] == "ok"


def test_cloudflare_light_model_has_its_own_neuron_rate():
    import api_usage
    light = api_usage.estimate_cloudflare_neurons("x" * 4000, "y" * 400, "@cf/meta/llama-3.1-8b-instruct-fast")
    heavy = api_usage.estimate_cloudflare_neurons("x" * 4000, "y" * 400, "@cf/meta/llama-3.3-70b-instruct-fp8-fast")
    assert 0 < light < heavy


def test_artist_genre_from_musicbrainz_tags(monkeypatch):
    import countries
    monkeypatch.setattr(countries, "_known_name", lambda name: name)
    monkeypatch.setattr(countries, "_musicbrainz_artists", lambda _n: [{"tags": [
        {"name": "pop", "count": 3}, {"name": "k-pop", "count": 9}, {"name": "korean", "count": 5}]}])
    assert countries._artist_genre("BTS") == "K-pop"  # самый частый тег — первым
    monkeypatch.setattr(countries, "_musicbrainz_artists", lambda _n: [])
    assert countries._artist_genre("Неизвестный") == ""


def test_fresh_discover_pick_has_no_template_reason_line(monkeypatch):
    import asyncio

    import leisure_movies
    import movie_engine
    import movie_recommendation
    from ui import leisure as leisure_ui
    film = {"id": 24428, "name": "Мстители", "kind": "movie", "rating": 8.1, "vote_count": 30000,
            "genres": "фантастика, боевик", "overview": "Локи и Тессеракт.", "release_date": "2012-04-25"}
    monkeypatch.setattr(leisure_movies.tmdb, "discover", lambda *_a, **_k: [dict(film)])
    monkeypatch.setattr(movie_engine, "_excluded_norms", lambda *_a, **_k: set())
    monkeypatch.setattr(movie_recommendation, "regions_off", lambda _cid: set())

    async def details(tm):
        return tm

    monkeypatch.setattr(leisure_movies, "_with_details", details)
    item, tm = asyncio.run(leisure_movies._discover_movie_pick("42", {"type_pref": "movie"}))
    assert tm["name"] == "Мстители" and item["hook"] == ""
    _title, msg = leisure_ui.movie_card(item, tm)
    assert "можно начать" not in msg.text and "Свежий фильм" not in msg.text
