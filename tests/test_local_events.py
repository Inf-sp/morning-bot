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


def test_extract_keeps_place_and_time_only_when_the_page_says_them(monkeypatch):
    page = {"url": "https://sidequest.example/alkmaar", "title": "SideQuest Festival",
            "content": "SideQuest Festival on 22 July 2026 from 19:00 at Grote Kerk, Kerkplein 1 — winter festival "
                       "for young people with games, music and workshops."}
    about = "Зимний фестиваль для молодёжи: игры, музыка и мастер-классы в старой церкви — вход по регистрации."
    _ai(monkeypatch, [
        {"name": "SideQuest Festival", "about": about, "start": "2026-07-22", "end": "2026-07-22",
         "url": page["url"], "evidence": "SideQuest Festival on 22 July 2026", "place": "Grote Kerk, Kerkplein 1",
         "time": "19:00"},
        {"name": "Kermis", "about": "Ярмарка.", "start": "2026-07-22", "end": "2026-07-22", "url": page["url"],
         "evidence": "on 22 July 2026", "place": "Waagplein", "time": "21:00"},  # места и времени нет на странице
    ])
    found = {event["name"]: event for event in local_events._extract("Alkmaar", [page], TODAY)}
    assert found["SideQuest Festival"]["place"] == "Grote Kerk, Kerkplein 1"
    assert found["SideQuest Festival"]["time"] == "19:00" and found["SideQuest Festival"]["about"] == about
    assert "place" not in found["Kermis"] and "time" not in found["Kermis"]


def test_event_page_json_ld_gives_address_and_time(monkeypatch):
    page = ('<script type="application/ld+json">{"@context": "https://schema.org", "@graph": [{"@type": "Event", '
            '"name": "SideQuest", "startDate": "2026-12-12T19:30:00+01:00", "location": {"@type": "Place", '
            '"name": "Grote Kerk", "address": {"streetAddress": "Kerkplein 1"}}}]}</script>')
    assert local_events._page_event(page) == {"place": "Grote Kerk, Kerkplein 1", "time": "19:30"}
    assert local_events._page_event("<html></html>") == {"place": "", "time": ""}
    monkeypatch.setattr(local_events, "_page_html", lambda _url: page)
    event = {"name": "SideQuest", "url": "https://sidequest.example", "start": "2026-12-12", "end": "2026-12-12"}
    detailed = local_events._with_details([event])[0]
    assert detailed["place"] == "Grote Kerk, Kerkplein 1" and detailed["time"] == "19:30"
    # Место из текста страницы не перезаписывается.
    kept = local_events._with_details([{**event, "place": "Waagplein"}])[0]
    assert kept["place"] == "Waagplein" and kept["time"] == "19:30"


def test_city_event_card_keeps_its_time(monkeypatch):
    import leisure_events
    monkeypatch.setattr(local_events, "agenda", lambda *_a, **_k: [
        {"name": "SideQuest Festival", "start": "2026-12-12", "end": "2026-12-12", "place": "Grote Kerk",
         "time": "19:00", "about": "Зимний фестиваль."}])
    card = leisure_events._city("42", date(2026, 12, 11))[0]
    assert card["time"] == "19:00" and card["place"] == "Grote Kerk"


def test_same_event_under_two_names_is_one_occasion(monkeypatch):
    english = "Magical Maastricht 2026 – Vrijthof Christmas Market"
    dutch = "Magisch Maastricht Vrijthof"
    assert local_events.same_event(english, dutch, "Maastricht")
    assert not local_events.same_event("Amsterdam Dance Event", "Amsterdam Light Festival", "Amsterdam")
    assert not local_events.same_event("Maastricht Jazz", "Maastricht Marathon", "Maastricht")

    monkeypatch.setattr(local_events, "_place", lambda _cid: ("Maastricht", "NL", "maastricht|NL"))
    monkeypatch.setattr(local_events, "events", lambda _cid, _fetch=False: [
        {"name": english, "about": "рождественский рынок", "start": "2026-11-27", "end": "2026-12-27"}])
    monkeypatch.setattr(local_events, "trip_afisha", lambda _cid, _fetch=False: [
        {"name": dutch + " fair", "about": "зимняя ярмарка", "start": "2026-11-27", "end": "2026-12-27"}])
    from datetime import date
    assert local_events.today_lines("42", date(2026, 12, 11)) == [f"Сегодня: {english} — рождественский рынок"]


def test_christmas_market_lasting_five_weeks_is_kept_and_german_dates_are_read(monkeypatch):
    today = date(2026, 12, 12)
    page = {"url": "https://aachen.example/weihnachtsmarkt", "title": "Aachener Weihnachtsmarkt",
            "content": "Der Aachener Weihnachtsmarkt findet vom 20. November bis 23. Dezember 2026 rund um den Dom statt."}
    pattern = local_events._date_pattern(today, date(2026, 12, 26))
    assert local_events._focus(page["content"], pattern)  # «Dezember» — немецкая страница доходит до AI
    _ai(monkeypatch, [
        {"name": "Aachener Weihnachtsmarkt", "about": "рождественская ярмарка у собора", "start": "2026-11-20",
         "end": "2026-12-23", "url": page["url"], "evidence": "vom 20. November bis 23. Dezember 2026"},
        {"name": "Winterzeit", "start": "2026-10-01", "end": "2026-12-31", "url": page["url"],
         "evidence": "vom 20. November bis 23. Dezember 2026"},  # три месяца — сезон, не событие
    ])
    found = local_events._extract("Aachen", [page], today)
    assert [event["name"] for event in found] == ["Aachener Weihnachtsmarkt"]  # 33 дня — не отбрасывается


def test_december_search_asks_for_christmas_market():
    assert local_events._season_words(date(2026, 12, 12)) == "Christmas market"
    assert local_events._season_words(date(2027, 1, 5)) == "Christmas market"
    assert local_events._season_words(date(2026, 6, 12)) == ""


def test_google_events_rows_join_the_weekly_search(monkeypatch):
    import research

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {"events_results": [{
                "title": "Aachener Weihnachtsmarkt", "link": "https://g.example/market",
                "date": {"when": "Fri, Nov 20 – Wed, Dec 23"}, "address": ["Katschhof", "Aachen, Germany"],
                "venue": {"name": "Katschhof"}, "description": "Christmas market around the cathedral"}]}

    monkeypatch.setattr(research.config, "SERP_API_KEY", "key")
    monkeypatch.setattr(research.api_usage, "has_budget", lambda _name: True)
    monkeypatch.setattr(research.api_usage, "record_request", lambda *_a, **_k: None)
    monkeypatch.setattr(research.requests, "get", lambda *_a, **_k: Response())
    rows = research.serpapi_events("events in Aachen Germany")
    assert rows == [{"title": "Aachener Weihnachtsmarkt", "url": "https://g.example/market",
                     "content": "Fri, Nov 20 – Wed, Dec 23 · Katschhof, Aachen, Germany · "
                                "Christmas market around the cathedral"}]
    monkeypatch.setattr(research.config, "SERP_API_KEY", "")
    assert research.serpapi_events("events in Aachen Germany") == []

    seen, saved = [], {}
    monkeypatch.setattr(local_events, "_place", lambda _cid: ("Aachen", "DE", "aachen|DE"))
    monkeypatch.setattr(local_events.store, "_load", lambda _key: saved)
    monkeypatch.setattr(local_events.store, "get_settings", lambda _cid: {"country": "Germany"})
    monkeypatch.setattr(local_events.store, "mutate_kv", lambda _key, fn: saved.update(fn(saved)[0]))
    monkeypatch.setattr(local_events, "_horizon", lambda _cid: 14)
    monkeypatch.setattr(local_events, "_search", lambda *_a, **_k: [PAGE])
    monkeypatch.setattr(local_events.research, "serpapi_events", lambda _query: rows)
    monkeypatch.setattr(local_events, "_extract", lambda _city, found_rows, *_a: seen.extend(found_rows) or [])
    local_events.events("42")
    assert rows[0] in seen and PAGE in seen  # AI получает и веб-поиск, и афишу Google


def test_my_day_city_event_has_time_and_place(monkeypatch):
    from ui import myday as myday_ui
    from ui import leisure as leisure_ui
    event = {"name": "Magical Maastricht", "about": "рождественский рынок", "start": "2026-11-27",
             "end": "2026-12-27", "url": PAGE["url"], "time": "11:00", "place": "Vrijthof, Vrijthof 1"}
    monkeypatch.setattr(local_events, "events", lambda _cid, fetch=True: [event])
    monkeypatch.setattr(local_events, "trip_afisha", lambda _cid, fetch=True: [])
    monkeypatch.setattr(local_events, "_place", lambda _cid: ("Maastricht", "NL", "maastricht|NL"))
    lines = local_events.today_lines("42", date(2026, 12, 12))
    assert lines == ["Сегодня: Magical Maastricht · 11:00 · Vrijthof, Vrijthof 1 — рождественский рынок"]
    text = myday_ui.day_summary("Сб, 12 декабря", "Maastricht", holidays=lines).text
    assert "🎉 Magical Maastricht · 11:00 · Vrijthof, Vrijthof 1 — рождественский рынок" in text
    card = {"kind": "city", "name": "SideQuest", "date": "2026-12-12", "end": "2026-12-12", "time": "19:00",
            "place": "Grote Kerk"}
    assert leisure_ui._event_meta(card)[2][:3] == ["12 декабря", "19:00", "Grote Kerk"]
