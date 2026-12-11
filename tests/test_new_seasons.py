from datetime import date

import config
import leisure_movies
from ui import leisure as leisure_ui

TODAY = date(2026, 12, 6)


def _fake(monkeypatch, profile):
    monkeypatch.setattr(config, "TMDB_API_KEY", "x")
    monkeypatch.setattr(leisure_movies.store, "ensure_list_ids", lambda *_a: [
        {"id": "1", "value": "Severance"}, {"id": "2", "value": "Dune"}, {"id": "3", "value": "The Bear"}])
    meta = {"Severance": {"id": 10, "kind": "tv", "name": "Severance"}, "Dune": {"id": 20, "kind": "movie"},
            "The Bear": {"id": 30, "kind": "tv", "name": "The Bear"}}
    monkeypatch.setattr(leisure_movies.tmdb, "lookup_title", lambda title, *a, **k: meta.get(title))
    seasons = {10: [{"name": "Severance", "season_number": 3, "release_date": "2026-12-13"}],
               30: [{"name": "The Bear", "season_number": 5, "release_date": "2026-12-08"}]}
    monkeypatch.setattr(leisure_movies.tmdb, "upcoming_tv_seasons", lambda tid, *_a: seasons.get(tid, []))
    monkeypatch.setattr(leisure_movies.tmdb, "detail", lambda tid, kind: {"network": "Apple TV+"})
    monkeypatch.setattr(leisure_movies.store, "get_profile", lambda _cid: profile)

    def mutate(_cid, fn):
        new, _ = fn(dict(profile))
        profile.clear()
        profile.update(new)
    monkeypatch.setattr(leisure_movies.store, "mutate_profile", mutate)


def test_new_seasons_only_series_sorted_by_date(monkeypatch):
    profile = {}
    _fake(monkeypatch, profile)
    items = leisure_movies.favorite_new_seasons("42", today=TODAY)
    assert [(item["name"], item["season_number"]) for item in items] == [("The Bear", 5), ("Severance", 3)]
    assert leisure_movies.favorite_new_seasons("42", fetch=False, today=TODAY) == items  # кэш, без сети


def test_season_alert_a_week_before_only_once(monkeypatch):
    profile = {}
    _fake(monkeypatch, profile)
    alerts = leisure_movies.season_alerts("42", today=TODAY)
    assert [item["name"] for item in alerts] == ["Severance"]  # 13 декабря — ровно через неделю
    assert leisure_movies.season_alerts("42", today=TODAY) == []  # повтора нет
    card = leisure_ui.season_alert_card(alerts, today=TODAY)
    assert card.text == "📺 Новый сезон через неделю\n\nSeverance — 3-й сезон · 13 декабря, Apple TV+"


def test_my_day_shows_own_series_season_on_release_day(monkeypatch):
    import leisure_hub
    profile = {leisure_movies.NEW_SEASONS_KEY: {"ts": 0, "items": [
        {"name": "The Bear", "season_number": 5, "release_date": "2026-12-08", "kind": "series", "favorite": True}]}}
    monkeypatch.setattr(leisure_movies.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(leisure_hub.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(leisure_hub, "_pools", lambda *_a: {"movies": ([], 0), "series": ([], 0)})
    monkeypatch.setattr(leisure_hub.leisure_music, "_ensure_artists", lambda _cid: [])
    monkeypatch.setattr(leisure_hub, "_with_favorites", lambda _cid, items, _day: items)
    monkeypatch.setattr(leisure_hub, "_title_labels", lambda item: item)
    item = leisure_hub.premiere_of_day("42", day=date(2026, 12, 8))
    assert item["name"] == "The Bear" and item["kind"] == "series" and item["season_number"] == 5
    assert leisure_hub.premiere_of_day("42", day=date(2026, 12, 9)) is None


def test_every_library_series_is_checked_by_its_type(monkeypatch):
    profile, calls = {}, []
    monkeypatch.setattr(config, "TMDB_API_KEY", "x")
    records = [{"id": "1", "value": "Dark (сериал, 2017)"}, {"id": "2", "value": "Dune (фильм, 2021)"},
               {"id": "3", "value": "Shogun"}, {"id": "4", "value": "Lupin (сериал)"}]
    monkeypatch.setattr(leisure_movies.store, "ensure_list_ids", lambda *_a: list(records))

    def lookup(title, *a, kind="", year="", strict=False, **k):
        calls.append((title, kind))
        if title == "Shogun":
            return {"id": 3, "kind": "tv", "name": "Shōgun"} if kind == "tv" else {"id": 99, "kind": "movie"}
        return {"Dark": {"id": 1, "kind": "tv", "name": "Dark"},
                "Lupin": {"id": 4, "kind": "tv", "name": "Lupin"}}.get(title)
    monkeypatch.setattr(leisure_movies.tmdb, "lookup_title", lookup)
    monkeypatch.setattr(leisure_movies.tmdb, "upcoming_tv_seasons", lambda tid, *_a: [])
    details = {1: {"status": "Ended"}, 3: {"status": "Returning Series"},
               4: {"status": "Returning Series", "network": "Netflix",
                   "next_episode": {"air_date": "2027-01-15", "season_number": 4, "episode_number": 1}}}
    monkeypatch.setattr(leisure_movies.tmdb, "detail", lambda tid, kind: details.get(tid, {}))
    monkeypatch.setattr(leisure_movies.store, "get_profile", lambda _cid: profile)

    def mutate(_cid, fn):
        new, _ = fn(dict(profile))
        profile.clear()
        profile.update(new)
    monkeypatch.setattr(leisure_movies.store, "mutate_profile", mutate)

    items, pending, checked = leisure_movies.favorite_new_seasons_report("42", today=TODAY)
    assert ("Dark", "tv") in calls and not any(title == "Dune" for title, _k in calls)  # фильм — без сети
    assert ("Shogun", "tv") in calls  # одноимённый фильм — ищем именно сериал
    assert checked == 3
    assert [(item["name"], item["season_number"], item["release_date"]) for item in items] == [
        ("Lupin", 4, "2027-01-15")]  # сезон из следующей серии
    assert [item["name"] for item in pending] == ["Shōgun"]  # продлён, даты нет

    calls.clear()
    leisure_movies.favorite_new_seasons_report("42", today=TODAY)
    assert calls == []  # кэш
    records.append({"id": "5", "value": "Severance (сериал)"})
    leisure_movies.favorite_new_seasons_report("42", today=TODAY)
    assert ("Severance", "tv") in calls  # список изменился — проверка сразу


def test_new_series_checked_at_once_rest_weekly(monkeypatch):
    profile = {}
    _fake(monkeypatch, profile)
    calls = []
    real = leisure_movies.tmdb.lookup_title
    monkeypatch.setattr(leisure_movies.tmdb, "lookup_title", lambda title, *a, **k: calls.append(title) or real(title))
    leisure_movies.favorite_new_seasons_report("42", today=TODAY)
    calls.clear()
    records = [{"id": "1", "value": "Severance"}, {"id": "3", "value": "The Bear"}, {"id": "4", "value": "Dark"}]
    monkeypatch.setattr(leisure_movies.store, "ensure_list_ids", lambda *_a: records)
    leisure_movies.favorite_new_seasons_report("42", today=TODAY)
    assert calls == ["Dark"]  # только недавно добавленный; удалённый «Dune» выпал без сети
    assert set(profile["new_seasons"]["by"]) == {"1", "3", "4"}
    calls.clear()
    leisure_movies.favorite_new_seasons_report("42", today=TODAY)
    assert calls == []  # без изменений — кэш
    leisure_movies.favorite_new_seasons_report("42", today=TODAY, force=True)
    assert sorted(set(calls)) == ["Dark", "Severance", "The Bear"]  # плановая проверка — все заново


def test_hub_premieres_are_personal(monkeypatch):
    import leisure_hub
    profile = {
        "hub_movie_pick": {"date": "2026-12-06", "item": {"title": "Dune: Part Three", "date": "2027-01-20"}},
        "hub_music_fav": {"items": [
            {"artist": "Muse", "title": "Old", "date": "2026-10-01"},  # больше месяца назад — нет
            {"artist": "Muse", "title": "November", "date": "2026-11-28"},  # прошлый месяц — нет
            {"artist": "Muse", "title": "Fresh", "date": "2026-12-02"},
            {"artist": "Tokio Hotel", "title": "Soon", "date": "2026-12-20"},
            {"artist": "Muse", "title": "Far", "date": "2027-02-20"}]}}
    monkeypatch.setattr(leisure_hub.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(leisure_hub, "_hidden", lambda *_a: set())
    monkeypatch.setattr(leisure_movies, "favorite_new_seasons", lambda *_a, **_k: [
        {"name": "Dark", "season_number": 4, "release_date": "2026-11-20"},  # прошлый месяц — нет
        {"name": "3 Body Problem", "season_number": 2, "release_date": "2027-01-13"},  # дальше Severance
        {"name": "Severance", "season_number": 3, "release_date": "2026-12-13"},
        {"name": "Silo", "season_number": 4, "release_date": "2027-07-08"}])  # дальше следующего месяца — нет
    out = leisure_hub.hub_premieres("42", TODAY)
    assert [item["title"] for item in out["movie"]] == ["Dune: Part Three"]
    # По одной премьере вида — ближайшей к сегодня.
    assert [item["name"] for item in out["series"]] == ["Severance"]  # только сезоны фильмотеки
    assert [item["title"] for item in out["music"]] == ["Fresh"]


def test_best_movie_fits_taste_and_is_nearest():
    import leisure_hub
    favorites = [{"genres": ["Фантастика"]}, {"genres": ["Фантастика"]}, {"genres": ["Комедия"]}]
    candidates = [
        {"title": "Funny", "genres": "комедия", "date": "2026-12-10", "popularity": 50},
        {"title": "Space", "genres": "фантастика", "date": "2027-01-25", "popularity": 50},
        {"title": "Later", "genres": "фантастика", "date": "2027-02-10", "popularity": 90},  # после следующего месяца
        {"title": "Seen", "genres": "фантастика", "date": "2026-12-12", "popularity": 50}]
    pick = leisure_hub.best_movie(candidates, favorites, TODAY, leisure_hub._end_of_next_month(TODAY), skip={"seen"})
    assert leisure_hub._end_of_next_month(TODAY) == date(2027, 1, 31)
    assert pick["title"] == "Funny"  # жанр из фильмотеки, из трёх лучших — ближайший
    horror = [{"title": "Scary", "genres": "ужасы", "date": "2026-12-08", "popularity": 99}, candidates[1]]
    assert leisure_hub.best_movie(horror, favorites, TODAY, date(2027, 1, 31))["title"] == "Space"  # не по вкусу — нет


def test_failed_recheck_keeps_known_series():
    old = {"id": 7, "items": [{"name": "3 Body Problem", "season_number": 2, "release_date": "2027-01-13"}],
           "pending": ""}
    assert leisure_movies._kept_series(old, {"id": None}, TODAY) == old  # не нашёлся — сбой, не удаление
    kept = leisure_movies._kept_series(old, {"id": 7, "items": [], "pending": ""}, TODAY)
    assert kept["items"] == old["items"]  # сезоны пропали — скорее сбой TMDb
    renewed = {"id": 7, "items": [], "pending": "3 Body Problem"}
    assert leisure_movies._kept_series(old, renewed, TODAY) == renewed
    assert leisure_movies._kept_series(None, {"id": None}, TODAY) == {"id": None}


def test_old_cache_with_failed_lookups_is_rechecked(monkeypatch):
    profile = {"new_seasons": {"ts": 9e12, "by": {"1": {"id": None}, "2": {"id": None}, "3": {"id": None}}}}
    _fake(monkeypatch, profile)
    items = leisure_movies.favorite_new_seasons("42", today=TODAY)  # прежняя версия кэша — проверить всё
    assert [item["name"] for item in items] == ["The Bear", "Severance"]
    assert profile["new_seasons"]["v"] == leisure_movies._NEW_SEASONS_VERSION


def test_hub_shows_one_premiere_per_kind_nearest_to_today(monkeypatch):
    import countries
    import leisure_hub
    profile = {"hub_music_fav": {"items": [{"artist": "Tokio Hotel", "title": "ENCORE", "date": "2026-12-04"},
                                           {"artist": "VLNY", "title": "Полночь", "date": "2026-12-11"}]}}
    monkeypatch.setattr(leisure_hub.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(leisure_hub, "_hidden", lambda *_a: set())
    monkeypatch.setattr(countries, "foreign_title", lambda *_a: False)
    monkeypatch.setattr(leisure_movies, "favorite_new_seasons", lambda *_a, **_k: [
        {"name": "3 Body Problem", "season_number": 2, "release_date": "2027-01-13"},
        {"name": "Common Side Effects", "season_number": 2, "release_date": "2027-01-24"}])
    out = leisure_hub.hub_premieres("42", date(2026, 12, 11))
    assert [item["name"] for item in out["series"]] == ["3 Body Problem"]
    assert [item["title"] for item in out["music"]] == ["Полночь"]
