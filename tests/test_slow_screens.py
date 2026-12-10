"""Долгие экраны по кнопке: сборка дольше лимита — честное «ещё собирается» (или сохранённое), а не вечная плашка;
сборка доделывается фоном и пишет кэш к следующему открытию."""
import asyncio
import os
import time

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import leisure_concerts
import leisure_hub
import myday
import plan
import util
from fakes import RecordingBot


def _drain():
    return asyncio.gather(*list(util._BACKGROUND_TASKS), return_exceptions=True)


def test_myday_without_any_summary_says_still_building_instead_of_waiting(monkeypatch):
    cid = "slow-day"
    myday._day_cache.pop(cid, None)
    monkeypatch.setattr(myday, "_load_day_cache", lambda *_a, **_k: None)
    monkeypatch.setattr(myday, "_BUILD_WAIT", 0.05)
    done = []

    async def rebuild(*_a):
        await asyncio.sleep(0.3)
        done.append(1)
        return {"text": "Сводка.", "entities": []}

    monkeypatch.setattr(myday, "_rebuild_day_cache", rebuild)

    class Status:
        async def replace(self, text, **kwargs):
            self.text, self.kwargs = text, kwargs

    status = Status()

    async def run():
        started = time.monotonic()
        await myday.send_plany(object(), cid, status=status)
        assert time.monotonic() - started < 0.25
        await asyncio.gather(*myday._PENDING_REBUILDS)

    asyncio.run(run())
    assert "ещё собирается" in status.text
    assert [b.callback_data for row in status.kwargs["reply_markup"].inline_keyboard for b in row] == ["m_menu"]
    assert done == [1]  # сборка не отменена — доделана фоном


def test_tomorrow_plan_button_does_not_wait_forever(monkeypatch):
    monkeypatch.setattr(plan, "_BUTTON_WAIT", 0.05)
    done = []

    async def slow_build(_cid, reply_markup=None, live=True):
        await asyncio.sleep(0.3)
        done.append(1)

    monkeypatch.setattr(plan, "build", slow_build)
    edited = []

    class Message:
        async def edit_text(self, text, **kwargs):
            edited.append((text, kwargs))

    class Query:
        message = Message()

    async def run():
        started = time.monotonic()
        await plan.send(RecordingBot(), "42", reply_markup="kb", q=Query())
        assert time.monotonic() - started < 0.25
        await _drain()

    asyncio.run(run())
    assert "ещё собирается" in edited[0][0] and edited[0][1]["reply_markup"] == "kb"
    assert done == [1]


def test_trip_country_slow_directory_shows_honest_wait(monkeypatch):
    import vacation
    monkeypatch.setattr(vacation, "active", lambda _cid: True)
    monkeypatch.setattr(leisure_hub, "_TRIP_WAIT", 0.05)
    monkeypatch.setattr(leisure_hub.store, "get_settings", lambda _cid: {"cc": "ZA"})
    monkeypatch.setattr(vacation, "country_facts", lambda _cid: time.sleep(0.3) or {})
    shown = []

    async def show(_bot, _cid, screen, _q=None):
        shown.append(screen)

    monkeypatch.setattr(leisure_hub, "_show", show)
    started = time.monotonic()
    asyncio.run(leisure_hub.send_trip_country(None, "42"))
    assert time.monotonic() - started < 0.4
    assert "ещё собирается" in shown[0].text
    assert [b.callback_data for b in shown[0].reply_markup.inline_keyboard[-1]] == ["m_leisure", "m_menu"]


def _concerts_env(monkeypatch, stored):
    monkeypatch.setattr(leisure_concerts, "_ensure_artists", lambda _cid: ["Romy"])
    monkeypatch.setattr(leisure_concerts.store, "get_settings", lambda _cid: {"cc": "NL", "country": "NL"})
    monkeypatch.setattr(leisure_concerts.config, "TICKETMASTER_API_KEY", "test-key")
    monkeypatch.setattr(leisure_concerts, "_CONCERTS_WAIT", 0.05)
    cache = {}
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_get", lambda _cid, cc: cache.get(cc))
    monkeypatch.setattr(leisure_concerts, "_concerts_cache_set", lambda _cid, cc, events: cache.__setitem__(cc, events))
    monkeypatch.setattr(leisure_concerts, "_stored_artist_events", lambda *_a: stored)
    monkeypatch.setattr(leisure_concerts, "filter_concert_events", lambda events, _cc: list(events))

    async def slow_fetch(*_a, **_k):
        await asyncio.sleep(0.3)
        return [{"id": "fresh"}]

    monkeypatch.setattr(leisure_concerts, "_fetch_concerts", slow_fetch)
    return cache


def test_concerts_slow_check_says_still_building_and_fills_cache_in_background(monkeypatch):
    cache = _concerts_env(monkeypatch, stored=[])
    bot = RecordingBot()

    async def run():
        started = time.monotonic()
        await leisure_concerts.find_concerts(bot, "42")
        assert time.monotonic() - started < 0.25
        await _drain()

    asyncio.run(run())
    assert "Афиша ещё собирается" in bot.sent[-1]["text"]
    assert cache["NL"] == [{"id": "fresh"}]  # к следующему открытию — готово


def test_concerts_slow_check_shows_saved_artist_events(monkeypatch):
    saved = [{
        "id": "romy-1", "_artist": "Romy", "dates": {"start": {"localDate": "2099-08-22"}},
        "_embedded": {"venues": [{"city": {"name": "Amsterdam"}, "country": {"countryCode": "NL"}}]},
        "url": "https://example.com/romy",
    }]
    _concerts_env(monkeypatch, stored=saved)
    bot = RecordingBot()

    async def run():
        await leisure_concerts.find_concerts(bot, "42")
        await _drain()

    asyncio.run(run())
    assert "Romy" in bot.sent[-1]["text"] and "ещё собирается" not in bot.sent[-1]["text"]
