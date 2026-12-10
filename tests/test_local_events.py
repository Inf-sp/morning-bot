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


def test_agenda_time_is_kept_only_when_the_page_says_it():
    text = "Cheese Christmas Tree Lighting op 11 december om 19.00 uur op de Waagplein"
    assert local_events._page_time("19:00", text) == "19:00"  # 19.00 на странице — то же время
    assert local_events._page_time("9:30", "start 09:30") == "09:30"
    assert local_events._page_time("20:00", text) == ""  # на странице его нет — не выдумываем
    assert local_events._page_time("вечером", text) == "" and local_events._page_time("25:00", "25:00") == ""


def test_agenda_line_puts_date_time_and_place_together():
    from ui import myday as myday_ui
    msg = myday_ui.holidays_agenda("Alkmaar", "6–12 декабря", [], [
        {"name": "Cheese Christmas Tree Lighting", "about": "освещение сырного рождественского дерева",
         "start": "2026-12-11", "end": "2026-12-11", "time": "19:00", "place": "Waagplein", "section": "other"}])
    assert "• 11 декабря · 19:00 · Waagplein · Cheese Christmas Tree Lighting — освещение сырного рождественского " \
           "дерева" in msg.text
