"""Сводка, собранная до сброса кэша (сменили город), не возвращается в кэш."""
import asyncio
import time
from datetime import datetime

import myday


def _run(monkeypatch, cid, build):
    profile = {}
    monkeypatch.setattr(myday.store, "get_profile", lambda _cid: dict(profile))

    def mutate(_cid, change):
        updated, result = change(dict(profile))
        profile.clear()
        profile.update(updated)
        return result
    monkeypatch.setattr(myday.store, "mutate_profile", mutate)
    monkeypatch.setattr(myday, "_build_day_text", build)
    myday._day_cache.pop(cid, None)
    return profile


def test_city_change_during_build_drops_old_summary(monkeypatch):
    cid, city = "day-race", {"name": "Alkmaar"}

    def build(_cid):
        name = city["name"]
        time.sleep(0.1)
        return f"Сводка {name}", []
    profile = _run(monkeypatch, cid, build)
    today = datetime.now(myday.TZ).strftime("%Y-%m-%d")

    async def scenario():
        task = asyncio.ensure_future(myday._rebuild_day_cache(cid, today))
        await asyncio.sleep(0.03)
        city["name"] = "Haarlem"
        myday.reset_day_cache(cid)
        return await task
    assert asyncio.run(scenario())["text"] == "Сводка Haarlem"
    assert profile["myday_home_cache"]["text"] == "Сводка Haarlem"
    myday._day_cache.pop(cid, None)


def test_summary_reset_on_every_build_is_shown_but_not_saved(monkeypatch):
    cid, builds = "day-race-2", []

    def build(_cid):
        builds.append(1)
        myday.reset_day_cache(cid)
        return "Сводка", []
    profile = _run(monkeypatch, cid, build)
    shown = asyncio.run(myday._rebuild_day_cache(cid, "2026-12-22"))
    assert shown["text"] == "Сводка" and len(builds) == 2  # не крутится бесконечно
    assert "myday_home_cache" not in profile and cid not in myday._day_cache
