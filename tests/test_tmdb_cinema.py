from datetime import date, timedelta

import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import tmdb


def _movie(movie_id, title, release_date, popularity=10, vote_count=100):
    return tmdb.CinemaMovie(
        id=movie_id,
        title=title,
        original_title=title,
        overview=None,
        poster_url=None,
        release_date=release_date,
        genres=["драма"],
        rating=7.5,
        popularity=popularity,
        country_code="NL",
        is_theatrical=False,
        vote_count=vote_count,
    )


def test_get_calls_tmdb_and_returns_json(monkeypatch):
    seen = {}

    class Response:
        status_code = 200
        headers = {}

        def json(self):
            return {"results": [{"id": 7}]}

    def fake_get(url, *, params, timeout, headers=None):
        seen.update(url=url, params=params, timeout=timeout, headers=headers)
        return Response()

    monkeypatch.setattr(tmdb.config, "TMDB_API_KEY", "test-key")
    monkeypatch.setattr(tmdb.requests, "get", fake_get)
    monkeypatch.setattr(tmdb.api_usage, "record_request", lambda *_args, **_kwargs: None)

    result = tmdb._get("/search/multi", {"query": "Arrival"}, timeout=3)

    assert result == {"results": [{"id": 7}]}
    assert seen["url"].endswith("/search/multi")
    assert seen["params"]["api_key"] == "test-key"
    assert seen["params"]["query"] == "Arrival"
    assert seen["timeout"] == 3
    assert seen["headers"] is None

    monkeypatch.setattr(tmdb.config, "TMDB_API_KEY", "eyJv4-token")
    tmdb._get("/search/multi", {"query": "Arrival"}, timeout=3)

    assert "api_key" not in seen["params"]
    assert seen["headers"] == {"Authorization": "Bearer eyJv4-token"}


def test_english_poster_ignores_localized_and_language_neutral_images(monkeypatch):
    monkeypatch.setattr(tmdb.util, "ttl_get", lambda *_args: None)
    monkeypatch.setattr(tmdb.util, "ttl_set", lambda *_args: None)
    monkeypatch.setattr(tmdb, "_get", lambda *_args, **_kwargs: {
        "posters": [
            {"file_path": "/ru.jpg", "iso_639_1": "ru", "vote_average": 10},
            {"file_path": "/neutral.jpg", "iso_639_1": None, "vote_average": 10},
            {"file_path": "/en.jpg", "iso_639_1": "en", "vote_average": 8},
        ],
    })

    assert tmdb.english_poster(42, "movie") == f"{tmdb._IMG}/en.jpg"


def test_card_image_prefers_landscape_with_title_then_clean_then_poster(monkeypatch):
    monkeypatch.setattr(tmdb.util, "ttl_get", lambda *_args: None)
    monkeypatch.setattr(tmdb.util, "ttl_set", lambda *_args: None)
    images = {"backdrops": [
        {"file_path": "/clean.jpg", "iso_639_1": None, "vote_average": 9},
        {"file_path": "/ru.jpg", "iso_639_1": "ru", "vote_average": 10},
        {"file_path": "/titled.jpg", "iso_639_1": "en", "vote_average": 6},
    ], "posters": [{"file_path": "/en.jpg", "iso_639_1": "en"}]}
    monkeypatch.setattr(tmdb, "_get", lambda *_args, **_kwargs: images)
    assert tmdb.card_image(42, "movie") == f"{tmdb._BACKDROP}/titled.jpg"  # с названием — первым
    images["backdrops"] = images["backdrops"][:2]
    assert tmdb.card_image(42, "movie") == f"{tmdb._BACKDROP}/clean.jpg"  # затем чистый кадр, не русский
    images["backdrops"] = []
    assert tmdb.card_image(42, "movie") == f"{tmdb._IMG}/en.jpg"  # горизонтальных нет — вертикальный постер


def test_now_playing_requires_current_nl_theatrical_release(monkeypatch):
    today = date.today()
    candidates = [
        _movie(1, "Official NL title", today - timedelta(days=5), 50),
        _movie(2, "Digital only", today - timedelta(days=2), 100),
        _movie(3, "Future theatrical", today + timedelta(days=2), 90),
        _movie(4, "Old theatrical", today - timedelta(days=100), 80),
    ]
    releases = {
        1: today - timedelta(days=5),
        2: None,
        3: today + timedelta(days=2),
        4: today - timedelta(days=100),
    }
    monkeypatch.setattr(tmdb.config, "TMDB_API_KEY", "test")
    monkeypatch.setattr(tmdb, "_regional_movies", lambda *a, **k: candidates)
    monkeypatch.setattr(tmdb, "_regional_theatrical_release_date", lambda mid, cc: releases[mid])

    result = tmdb.get_now_playing("NL", "nl-NL", max_results=8)

    assert [movie.id for movie in result] == [1]
    assert result[0].is_theatrical is True


def test_release_dates_accept_only_nl_theatrical_types(monkeypatch):
    today = date.today().isoformat() + "T00:00:00.000Z"
    monkeypatch.setattr(tmdb.util, "ttl_get", lambda *a, **k: None)
    monkeypatch.setattr(tmdb.util, "ttl_set", lambda *a, **k: None)
    monkeypatch.setattr(tmdb, "_get", lambda *a, **k: {
        "results": [
            {"iso_3166_1": "US", "release_dates": [{"type": 3, "release_date": today}]},
            {"iso_3166_1": "NL", "release_dates": [
                {"type": 4, "release_date": today},
                {"type": 3, "release_date": today},
            ]},
        ]
    })

    assert tmdb._regional_theatrical_release_date(10, "NL") == date.today()


def test_trailer_url_prefers_the_official_youtube_trailer(monkeypatch):
    monkeypatch.setattr(tmdb.config, "TMDB_API_KEY", "test")
    monkeypatch.setattr(tmdb.util, "ttl_get", lambda *_args: None)
    monkeypatch.setattr(tmdb.util, "ttl_set", lambda *_args: None)
    monkeypatch.setattr(tmdb, "_get", lambda *_args, **_kwargs: {
        "results": [
            {"site": "YouTube", "key": "teaser123", "type": "Teaser", "official": True},
            {"site": "YouTube", "key": "trailer456", "type": "Trailer", "official": True},
        ],
    })

    assert tmdb.trailer_url(42) == "https://www.youtube.com/watch?v=trailer456"


def test_trailer_prefers_newest_official_video():
    videos = [
        {"site": "YouTube", "key": "old", "type": "Trailer", "official": True, "published_at": "2016-01-01"},
        {"site": "YouTube", "key": "new", "type": "Teaser", "official": True, "published_at": "2025-05-01"},
        {"site": "YouTube", "key": "fan", "type": "Trailer", "official": False, "published_at": "2026-01-01"},
    ]

    assert tmdb._pick_trailer(videos) == "new"


def test_trailer_url_asks_original_language_videos_and_falls_back_to_youtube_search(monkeypatch):
    import youtube_tracks
    monkeypatch.setattr(tmdb.config, "TMDB_API_KEY", "test")
    monkeypatch.setattr(tmdb.util, "ttl_get", lambda *_args: None)
    saved, requests, searched = {}, [], []
    monkeypatch.setattr(tmdb.util, "ttl_set", lambda _ns, key, value: saved.__setitem__(key, value))
    monkeypatch.setattr(tmdb, "detail", lambda *_args: {"original_language": "nl", "name_en": "De Tatta's 2", "year": "2026",
                                                         "companies": ["BosBros"]})

    def get(path, params, timeout=12, language=None):
        requests.append((path, params.get("include_video_language"), language))
        return {"title": "The Tattas 2"} if path == "/movie/7" else {"results": []}

    def find(titles, year, season=0, channels=()):
        searched.append((tuple(titles), year, season, tuple(channels)))
        return "https://www.youtube.com/watch?v=official77"

    monkeypatch.setattr(tmdb, "_get", get)
    monkeypatch.setattr(youtube_tracks, "find_trailer_url", find)

    # У местного фильма ролики ищутся и на языке оригинала; нет в TMDb — официальный трейлер из поиска YouTube.
    assert tmdb.trailer_url(7) == "https://www.youtube.com/watch?v=official77"
    assert requests[0] == ("/movie/7/videos", "en,null,nl", "en-US")
    assert searched == [(("The Tattas 2", "De Tatta's 2"), "2026", 0, ("BosBros",))]  # студия — доверенный канал
    assert saved["trailer-v3|movie|7"] == "https://www.youtube.com/watch?v=official77"


def test_trailer_url_failure_is_not_remembered_as_missing(monkeypatch):
    import youtube_tracks
    monkeypatch.setattr(tmdb.config, "TMDB_API_KEY", "test")
    monkeypatch.setattr(tmdb.util, "ttl_get", lambda *_args: None)
    saved = {}
    monkeypatch.setattr(tmdb.util, "ttl_set", lambda _ns, key, value: saved.__setitem__(key, value))
    monkeypatch.setattr(tmdb, "detail", lambda *_args: {})
    monkeypatch.setattr(tmdb, "_get", lambda *_args, **_kwargs: None)  # сеть TMDb недоступна
    monkeypatch.setattr(youtube_tracks, "find_trailer_url", lambda *_args, **_kwargs: "")

    assert tmdb.trailer_url(8) == ""
    assert "trailer-v3|movie|8" not in saved  # следующий запрос попробует снова


def test_trailer_prefers_english_official_video():
    videos = [
        {"site": "YouTube", "key": "dutch", "type": "Trailer", "official": True, "published_at": "2026-05-02",
         "iso_639_1": "nl"},
        {"site": "YouTube", "key": "english", "type": "Trailer", "official": True, "published_at": "2026-05-01",
         "iso_639_1": "en"},
    ]

    assert tmdb._pick_trailer(videos) == "english"


def test_trailer_takes_only_official_videos_in_good_quality():
    videos = [
        {"site": "YouTube", "key": "fan", "type": "Trailer", "official": False, "published_at": "2026-06-01",
         "iso_639_1": "en", "size": 1080},
        {"site": "YouTube", "key": "low", "type": "Trailer", "official": True, "published_at": "2026-05-02",
         "iso_639_1": "en", "size": 480},
        {"site": "YouTube", "key": "hd", "type": "Trailer", "official": True, "published_at": "2026-05-01",
         "iso_639_1": "en", "size": 1080},
    ]

    assert tmdb._pick_trailer(videos) == "hd"  # не фанатский, 720p+ раньше более свежего 480p
    assert tmdb._pick_trailer(videos[:1]) == ""  # только неофициальный — нет трейлера (дальше поиск с проверкой)


def test_recommendations_take_the_strictest_quality_step_that_has_titles():
    import movie_engine
    titles = [
        {"name": "Нишевый", "kind": "movie", "rating": 8.4, "vote_count": 120},
        {"name": "Хит", "kind": "movie", "rating": 7.8, "vote_count": 25000},
        {"name": "Сериал-хит", "kind": "tv", "rating": 8.1, "vote_count": 450},  # у сериалов голосов меньше
        {"name": "Середнячок", "kind": "movie", "rating": 7.2, "vote_count": 5000},
    ]

    assert [c["name"] for c in movie_engine.top_quality(titles)] == ["Хит", "Сериал-хит"]
    # Строгой ступени никто не прошёл — мягче, но карточка не пустая.
    assert [c["name"] for c in movie_engine.top_quality(titles[3:])] == ["Середнячок"]
    assert [c["name"] for c in movie_engine.top_quality(titles[:1])] == ["Нишевый"]  # последняя — 7.0 и 50 голосов
    assert movie_engine.top_quality(titles, min_rating=8.0) == [titles[2]]  # порог из настроек выше ступени
    assert movie_engine.top_quality([{"name": "Слабый", "rating": 6.5, "vote_count": 9000}]) == []


def test_title_recommended_by_several_favorites_ranks_higher():
    import movie_engine
    taste = {"genres": {}, "countries": {}, "kind_pref": None}
    once = {"name": "A", "rating": 8.0, "vote_count": 5000, "popularity": 90, "freq": 1}
    twice = {"name": "B", "rating": 7.6, "vote_count": 2000, "popularity": 40, "freq": 3}

    assert [c["name"] for c in movie_engine.rank([once, twice], taste)] == ["B", "A"]


def test_streaming_premiere_is_found_before_release(monkeypatch):
    """Netflix-фильм завтра: провайдера у TMDb ещё нет — находит запрос без фильтра подписки; старый фильм в цифровом
    прокате — нет. Платформа — по студии Netflix."""
    tomorrow = date(2026, 12, 12)
    monkeypatch.setattr(tmdb.config, "TMDB_API_KEY", "test")
    monkeypatch.setattr(tmdb.util, "ttl_get", lambda *a, **k: None)
    monkeypatch.setattr(tmdb.util, "ttl_set", lambda *a, **k: None)

    def get(path, params, **_k):
        if path == "/discover/movie":
            if params.get("with_watch_monetization_types"):
                return {"results": []}  # до выхода провайдера нет
            return {"results": [{"id": 1, "title": "Bad Day", "release_date": "2026-12-12", "popularity": 90},
                                {"id": 2, "title": "Old Film", "release_date": "2024-03-01", "popularity": 80}]}
        if path == "/movie/1/watch/providers":
            return {"results": {}}
        if path == "/movie/1":
            return {"production_companies": [{"name": "Netflix"}]}
        raise AssertionError(path)

    monkeypatch.setattr(tmdb, "_get", get)
    monkeypatch.setattr(tmdb, "_regional_digital_release_date", lambda mid, cc: tomorrow)
    found = tmdb.digital_releases("NL", date(2026, 12, 4), date(2026, 12, 24))
    assert [movie.title for movie in found] == ["Bad Day"] and found[0].release_date == tomorrow
    assert tmdb.watch_provider(1, "movie", "NL") == "Netflix"
