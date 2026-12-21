"""Отложенное из аудита кнопок: выпуск музыки без сети в экранах, Gemini без lock на POST, повтор занятого SQLite."""
import os
import sqlite3
import threading
import time
from datetime import date

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import ai
import leisure_hub
import storage_driver


def test_screens_get_saved_music_week_and_rebuild_in_background(monkeypatch):
    cid = "music-offline"
    day = date(2026, 10, 16)
    leisure_hub.store.set_profile(cid, {"hub_music": {"week": "2026-10-09", "cc": "NL", "styles": ["rock"],
                                                      "v": leisure_hub._MUSIC_VERSION,
                                                      "items": [{"title": "Старый", "artist": "A"}]}})
    monkeypatch.setattr(leisure_hub.leisure_music, "_music_styles", lambda _cid: ["rock"])
    monkeypatch.setattr(leisure_hub.apple_music, "is_fresh_album", lambda _item: True)
    monkeypatch.setattr(leisure_hub, "_with_favorites", lambda _cid, items, _day: items)
    fetched, queued = [], []
    monkeypatch.setattr(leisure_hub, "new_music", lambda *_a: fetched.append(1) or [])
    monkeypatch.setattr(leisure_hub.util, "build_off_loop", lambda key, func, *args: queued.append(args))

    assert leisure_hub.weekly_music(cid, "NL", day, fetch=False)[0]["title"] == "Старый"
    assert fetched == [] and queued == [(cid, "NL", day, True)]  # сеть — только фоном
    leisure_hub.store.set_profile(cid, {})
    assert leisure_hub.weekly_music(cid, "NL", day, fetch=False) == []
    assert fetched == [] and len(queued) == 2  # выпуска нет совсем — тоже фоном: экран не ждёт Deezer и Apple
    leisure_hub.weekly_music(cid, "NL", day, fetch=True)
    assert fetched == [1]  # прогрев и фон — из сети сразу


def test_gemini_posts_run_in_parallel_within_rate_limit(monkeypatch):
    monkeypatch.setattr(ai, "_gemini_cooldown_error", lambda: None)
    monkeypatch.setattr(ai.api_usage, "seconds_until_gemini_slot", lambda **_k: 0)
    monkeypatch.setattr(ai.api_usage, "record_request", lambda *_a, **_k: None)
    monkeypatch.setattr(ai, "_provider_model_name", lambda _p: "m")
    monkeypatch.setattr(ai, "_gemini_thinking", lambda _m: {})
    active, peak = [0], [0]
    guard = threading.Lock()

    class Response:
        headers = {}

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}

    def post(*_a, **_k):
        with guard:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.2)
        with guard:
            active[0] -= 1
        return Response()

    monkeypatch.setattr(ai, "_post", post)
    threads = [threading.Thread(target=ai._gen_gemini, args=("p", 10, 0.1)) for _ in range(3)]
    started = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert peak[0] == 3 and time.monotonic() - started < 0.5  # раньше — по очереди, 0,6 с
    assert ai._GEMINI_RESERVED == []


def test_gemini_fifth_call_waits_for_reserved_slot(monkeypatch):
    now = time.time()
    monkeypatch.setattr(ai, "_GEMINI_RESERVED", [now - 10, now - 5, now - 1, now])
    monkeypatch.setattr(ai, "_gemini_cooldown_error", lambda: None)
    monkeypatch.setattr(ai, "_remaining_seconds", lambda: 2.0)  # живой запрос: ждать 50 с не может
    monkeypatch.setattr(ai, "_provider_model_name", lambda _p: "m")
    monkeypatch.setattr(ai, "_gemini_thinking", lambda _m: {})
    monkeypatch.setattr(ai, "_post", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no slot")))
    try:
        ai._gen_gemini("p", 10, 0.1)
    except Exception as error:
        assert "no slot" not in str(error)
    else:
        raise AssertionError("expected deadline")


def test_sqlite_busy_is_retried_before_giving_up(monkeypatch):
    calls = []
    monkeypatch.setattr(storage_driver, "db", lambda: None)
    monkeypatch.setattr(storage_driver, "_LOCKED_RETRY_PAUSES", (0, 0))

    def busy_then_ok(_connection):
        calls.append(1)
        if len(calls) < 3:
            raise sqlite3.OperationalError("database is locked")
        return "ok"

    assert storage_driver._run(busy_then_ok, "test") == "ok" and len(calls) == 3

    def always_busy(_connection):
        raise sqlite3.OperationalError("database is locked")

    try:
        storage_driver._run(always_busy, "test")
    except storage_driver.StorageUnavailableError:
        pass
    else:
        raise AssertionError("expected StorageUnavailableError")


def test_week_concerts_screen_never_searches(monkeypatch):
    from datetime import date
    import leisure_concerts
    import research

    started = []
    monkeypatch.setattr(research, "web_search", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    monkeypatch.setattr(leisure_concerts.util, "build_off_loop", lambda key, func, *args: started.append(key))
    monkeypatch.setattr(leisure_concerts.store, "_load", lambda key: {} if key == leisure_concerts.config.WEB_CONCERTS_KEY
                        else None)
    assert leisure_concerts.web_week_concerts("NL", date(2026, 12, 10), fetch=False) == []
    assert started and started[0].startswith("web_concerts|NL|")


def test_current_weather_skips_paused_openweather(monkeypatch):
    import time as _time
    import weather_provider as wp

    monkeypatch.setattr(wp.config, "WEATHER_API_KEY", "k")
    monkeypatch.setattr(wp, "_owm_down_until", [_time.time() + 60])
    monkeypatch.setattr(wp, "_CURRENT_CACHE", {})
    monkeypatch.setattr(wp, "_onecall_get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("owm")))
    monkeypatch.setattr(wp, "fetch_weather", lambda lat, lon: {"current": {"temperature_2m": 4, "weathercode": 3}})
    assert wp.fetch_current_conditions(52.6, 4.7)["temperature_2m"] == 4


def test_ns_failure_pauses_and_works_cache_is_shared(monkeypatch):
    from datetime import date
    import ns_api

    calls = []

    def get(url, **_k):
        calls.append(url)
        raise ns_api.requests.ConnectionError("down")

    monkeypatch.setattr(ns_api.config, "NS_API_KEY", "k")
    monkeypatch.setattr(ns_api.requests, "get", get)
    monkeypatch.setattr(ns_api.util, "_TTL_CACHE", {})
    assert ns_api.active_disruptions("XYZ") is None
    assert ns_api.active_disruptions("XYZ") is None
    assert len(calls) == 1  # NS только что не ответил — второй экран не ждёт таймаут
    ns_api.util.ttl_set("ns_works", "ABC", [])
    assert ns_api.planned_works("ABC", date(2026, 12, 10)) == []
    assert ns_api.planned_works("ABC", date(2026, 12, 11)) == []
    assert len(calls) == 1


def test_search_country_is_english():
    import countries
    assert countries.name_en("nl", "Нидерланды") == "Netherlands"
    assert countries.name_en("ZA", "ЮАР") == "ZA"  # справочник пуст (conftest) — код, а не русское название
    assert countries.name_en("", "твоя страна") == ""
