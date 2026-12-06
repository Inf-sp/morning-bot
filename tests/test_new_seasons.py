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
    text = leisure_ui.new_seasons_screen(items, today=TODAY).text
    assert "• The Bear — 5-й сезон · 8 декабря\n• Severance — 3-й сезон · 13 декабря" in text
    assert "новых сезонов пока не объявлено" in leisure_ui.new_seasons_screen([], today=TODAY).text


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
