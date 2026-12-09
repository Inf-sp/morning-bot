import asyncio
import os
import threading

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import requests

import air_quality
import meteoalarm
import util

_REAL_FEED = meteoalarm._feed  # до фикстур conftest, которые подменяют _feed


def _boom(calls):
    def get(*_args, **_kwargs):
        calls.append(1)
        raise requests.ConnectionError("down")
    return get


def test_failed_service_is_not_waited_for_again_within_the_pause(monkeypatch):
    util._TTL_CACHE.clear()
    calls = []
    monkeypatch.setattr(meteoalarm.requests, "get", _boom(calls))
    monkeypatch.setattr(air_quality.requests, "get", _boom(calls))
    assert _REAL_FEED("NL") is None
    assert _REAL_FEED("NL") is None  # второй экран — сразу резерв, без таймаута
    assert air_quality.fetch(52.6, 4.7) is None
    assert air_quality.fetch(52.6, 4.7) is None
    assert len(calls) == 2
    util._TTL_CACHE.clear()  # пауза прошла — снова пробуем
    assert _REAL_FEED("NL") is None and len(calls) == 3


def test_scheduled_weather_warning_is_built_off_the_event_loop(monkeypatch):
    import settings
    import store
    import weather
    import weather_warn
    loop_thread = threading.get_ident()
    seen = []
    monkeypatch.setattr(store, "get_settings", lambda cid: {"lat": 52.6, "lon": 4.7})
    monkeypatch.setattr(weather, "fetch_weather", lambda *a: {})
    monkeypatch.setattr(weather_warn, "build_warning", lambda *a, **k: seen.append(threading.get_ident()))

    asyncio.run(settings.send_weather_warn_tomorrow(object(), 1))
    assert seen and seen[0] != loop_thread
