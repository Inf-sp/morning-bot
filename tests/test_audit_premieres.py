"""Премьеры недели через Новый год и релизы любимых артистов в готовом выпуске музыки."""
from datetime import date

import pytest

import leisure_hub
import leisure_music


@pytest.mark.parametrize("today", [date(2026, 12, 30), date(2027, 1, 1)])
def test_week_across_new_year_keeps_both_years(today):
    days = ("2026-12-29", "2027-01-02")
    items = [{"title": day, "date": day} for day in (*days, "2025-12-30", "2026-01-02")]
    assert [item["title"] for item in leisure_hub.this_week(items, today, movie=True)] == list(days)


def test_saved_music_release_starts_with_favorites(monkeypatch):
    day = date(2026, 12, 22)

    def album(artist, when):
        return {"artist": artist, "title": artist, "date": when}
    profile = {
        "hub_music": {"week": "2026-12-18", "cc": "NL", "styles": [], "v": leisure_hub._MUSIC_VERSION,
                      "items": [album("Chart", "2026-12-18"), album("Muse", "2026-12-18")]},
        "hub_music_fav": {"items": [album("Muse", "2026-12-21")]}}
    monkeypatch.setattr(leisure_hub.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(leisure_hub.apple_music, "is_fresh_album", lambda _item: True)
    monkeypatch.setattr(leisure_music, "_music_styles", lambda _cid: [])
    for fetch in (False, True):
        found = leisure_hub.weekly_music("42", "NL", day, fetch=fetch)
        assert [(item["artist"], item["date"]) for item in found] == [("Muse", "2026-12-21"), ("Chart", "2026-12-18")]
