from datetime import date

import local_events

TODAY = date(2026, 7, 20)
PAGE = {"url": "https://pride.amsterdam/program", "title": "Pride Amsterdam 2026",
        "content": "Pride Amsterdam takes place from 25 July to 2 August 2026 with the Canal Parade on 1 August."}


def _ai(monkeypatch, events):
    monkeypatch.setattr(local_events.ai, "llm_json", lambda *_a, **_k: {"events": events})


def test_only_events_with_date_quoted_from_the_page_are_kept(monkeypatch):
    _ai(monkeypatch, [
        {"name": "Pride Amsterdam", "about": "прайд-фестиваль на каналах", "start": "2026-07-25",
         "end": "2026-08-02", "url": PAGE["url"], "evidence": "from 25 July to 2 August 2026"},
        # Дата придумана: цитаты нет на странице.
        {"name": "Kermis", "about": "ярмарка", "start": "2026-07-22", "end": "2026-07-22",
         "url": PAGE["url"], "evidence": "Kermis on 22 July"},
        # Страницы нет среди найденных.
        {"name": "Jazz Fest", "start": "2026-07-23", "end": "2026-07-23", "url": "https://x.example",
         "evidence": "23 July"},
        # За горизонтом двух недель.
        {"name": "Uitmarkt", "start": "2026-08-28", "end": "2026-08-30", "url": PAGE["url"],
         "evidence": "Canal Parade on 1 August"},
    ])

    found = local_events._extract("Amsterdam", [PAGE], TODAY)

    assert found == [{"name": "Pride Amsterdam", "about": "прайд-фестиваль на каналах",
                      "start": "2026-07-25", "end": "2026-08-02", "url": PAGE["url"]}]


def test_trip_check_options_name_on_page_long_events_and_time(monkeypatch):
    page = {"url": "https://x.example/gigs", "title": "Gigs",
            "content": "Kehlani live on 25 July 20:00. Van Gogh exhibition runs 1 March to 30 September 2026."}
    _ai(monkeypatch, [
        {"name": "Kehlani", "about": "поп", "start": "2026-07-25", "time": "20:00", "url": page["url"],
         "evidence": "Kehlani live on 25 July 20:00"},
        # Имя переведено — его нет на странице.
        {"name": "Кехлани", "start": "2026-07-25", "url": page["url"], "evidence": "Kehlani live on 25 July"},
        # Выставка на полгода, время — не в формате HH:MM.
        {"name": "Van Gogh exhibition", "start": "2026-03-01", "end": "2026-09-30", "time": "вечером",
         "url": page["url"], "evidence": "runs 1 March to 30 September 2026"},
    ])
    found = local_events._extract("Amsterdam", [page], TODAY, 120, name_on_page=True, max_days=None)
    assert [(event["name"], event.get("time")) for event in found] == [("Van Gogh exhibition", None),
                                                                       ("Kehlani", "20:00")]
    # По умолчанию — как раньше: событие длиннее 31 дня отбрасывается, имя на странице не сверяется.
    assert "Van Gogh exhibition" not in [event["name"] for event in local_events._extract("Amsterdam", [page], TODAY, 120)]


def test_my_day_and_eve_lines_from_cache(monkeypatch):
    event = {"name": "Pride Amsterdam", "about": "прайд-фестиваль", "start": "2026-07-25",
             "end": "2026-08-02", "url": PAGE["url"]}
    monkeypatch.setattr(local_events, "events", lambda _cid, fetch=True: [event])

    assert local_events.today_lines("42", date(2026, 7, 28)) == ["Сегодня: Pride Amsterdam — прайд-фестиваль"]
    assert local_events.today_lines("42", date(2026, 8, 3)) == []


def test_weekly_search_also_asks_for_city_holidays(monkeypatch):
    queries, saved = [], {}
    monkeypatch.setattr(local_events, "_place", lambda _cid: ("Alkmaar", "NL", "alkmaar|nl"))
    monkeypatch.setattr(local_events.store, "_load", lambda _key: saved)
    monkeypatch.setattr(local_events.store, "get_settings", lambda _cid: {"country": "Netherlands"})
    monkeypatch.setattr(local_events.store, "mutate_kv", lambda _key, fn: saved.update(fn(saved)[0]))
    monkeypatch.setattr(local_events, "_horizon", lambda _cid: 14)
    monkeypatch.setattr(local_events, "_search", lambda *_a, words=local_events._CITY_WORDS: queries.append(words) or [])
    monkeypatch.setattr(local_events, "_extract", lambda _city, rows, *_a: [])
    local_events.events("42")
    assert len(queries) == 2 and "city holiday" in queries[1]
    assert saved["alkmaar|nl"]["v"] == local_events._EVENTS_VERSION
    local_events.events("42")
    assert len(queries) == 2  # кэш нового вида — без повторного поиска
