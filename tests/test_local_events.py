from datetime import date

import config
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

    monkeypatch.setattr(local_events, "trip_afisha", lambda _cid, fetch=True: [])
    monkeypatch.setattr(local_events, "_place", lambda _cid: ("Amsterdam", "NL", "amsterdam|NL"))
    assert [e["name"] for e in local_events.today_events("42", date(2026, 7, 28))] == ["Pride Amsterdam"]
    assert local_events.today_events("42", date(2026, 8, 3)) == []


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
    found = local_events.today_events("42", date(2026, 12, 11))
    assert [(e["name"], e["about"]) for e in found] == [(english, "рождественский рынок")]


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
    from ui import leisure as leisure_ui
    event = {"name": "Magical Maastricht", "about": "рождественский рынок", "start": "2026-11-27",
             "end": "2026-12-27", "url": PAGE["url"], "time": "11:00", "place": "Vrijthof, Vrijthof 1"}
    monkeypatch.setattr(local_events, "events", lambda _cid, fetch=True: [event])
    monkeypatch.setattr(local_events, "trip_afisha", lambda _cid, fetch=True: [])
    monkeypatch.setattr(local_events, "_place", lambda _cid: ("Maastricht", "NL", "maastricht|NL"))
    found = local_events.today_events("42", date(2026, 12, 12))
    assert [(e["time"], e["place"]) for e in found] == [("11:00", "Vrijthof, Vrijthof 1")]
    card = {"kind": "city", "name": "SideQuest", "date": "2026-12-12", "end": "2026-12-12", "time": "19:00",
            "place": "Grote Kerk"}
    assert leisure_ui._event_meta(card)[2][:3] == ["12 декабря", "19:00", "Grote Kerk"]


AACHEN = {"name": "Aachener Weihnachtsmarkt", "start": "2026-11-20", "end": "2026-12-23",
          "url": "https://www.aachenerweihnachtsmarkt.de/", "time": "11:00–21:00",
          "about": "Праздничное зимнее волшебство вокруг Аахенского собора.",
          "place": "Rund um den Aachener Dom und das Rathaus, Katschhof, 52062 Aachen"}


def test_same_event_with_one_word_and_in_another_language():
    assert local_events.same_event("Aachener Weihnachtsmarkt", "Aachener Weihnachtsmarkt", "Aachen")
    assert local_events.same_event("Aachener Weihnachtsmarkt", "Aachen Christmas Market", "Aachen")
    assert local_events.same_event("Kerstmarkt Valkenburg", "Valkenburg Christmas Market", "Valkenburg")
    assert not local_events.same_event("Aachener Weihnachtsmarkt", "Aachen Marathon", "Aachen")


def test_duplicates_merge_into_one_event_of_the_day(monkeypatch):
    monkeypatch.setattr(local_events, "_place", lambda _cid: ("Aachen", "DE", "aachen|DE"))
    monkeypatch.setattr(local_events, "events", lambda _cid, _fetch=False: [
        AACHEN, {"name": "Aachen Christmas Market", "start": "2026-11-20", "end": "2026-12-23",
                 "about": "Более 120 торговцев, ремесленников и гастрономических стендов."}])
    monkeypatch.setattr(local_events, "trip_afisha", lambda _cid, _fetch=False: [])
    assert local_events.today_events("42", date(2026, 12, 12)) == [{
        "name": "Aachener Weihnachtsmarkt", "url": AACHEN["url"], "start": "2026-11-20", "end": "2026-12-23",
        "time": "11:00–21:00", "about": "Более 120 торговцев, ремесленников и гастрономических стендов.",
        "place": "Rund um den Aachener Dom und das Rathaus, Katschhof"}]


def test_place_without_postcode_and_opening_hours():
    assert (local_events._short_place("Rund um den Aachener Dom und das Rathaus, Katschhof, 52062 Aachen")
            == "Rund um den Aachener Dom und das Rathaus, Katschhof")
    assert local_events._short_place("Grote Kerk, Kerkplein 1, 1811 AB Alkmaar") == "Grote Kerk, Kerkplein 1"
    assert local_events._page_time("11:00–21:00", "geöffnet täglich 11.00 - 21.00 Uhr") == "11:00–21:00"
    assert local_events._page_time("11:00–22:00", "geöffnet täglich 11.00 - 21.00 Uhr") == ""
    page = ('<script type="application/ld+json">{"@type": "Event", "startDate": "2026-11-20T11:00",'
            ' "endDate": "2026-12-23T21:00", "location": {"name": "Katschhof"}}</script>')
    assert local_events._page_event(page) == {"place": "Katschhof", "time": "11:00–21:00"}


def test_my_day_shows_city_event_in_one_line_with_link(monkeypatch):
    from ui import myday as myday_ui
    from ui import leisure as leisure_ui
    monkeypatch.setattr(leisure_ui, "local_today", lambda: date(2026, 12, 12))
    event = {**AACHEN, "about": "Более 120 торговцев, ремесленников и гастрономических стендов.",
             "place": "Rund um den Aachener Dom und das Rathaus, Katschhof"}
    msg = myday_ui.day_summary("Сб, 12 декабря", "Aachen", holidays=[event])
    line = ("🎉 Сегодня в городе: 11:00–21:00 · Rund um den Aachener Dom und das Rathaus, Katschhof · Aachener "
            "Weihnachtsmarkt — более 120 торговцев, ремесленников и гастрономических стендов.\n")
    assert line in msg.text + "\n" and msg.text.count("Weihnachtsmarkt") == 1
    links = [e for e in msg.entities if e.type == "text_link"]
    assert links and links[0].url == AACHEN["url"]


def test_city_card_of_the_same_event_is_not_shown_twice(monkeypatch):
    import leisure_events
    import myday
    monkeypatch.setattr(myday.store, "get_settings", lambda _cid: {"city": "Aachen"})
    monkeypatch.setattr(leisure_events, "feed", lambda *_a, **_k: [
        {"kind": "city", "name": "Aachener Weihnachtsmarkt", "date": "2026-11-20", "end": "2026-12-23"}])
    assert myday._event_of_day("42", date(2026, 12, 12), [AACHEN]) is None


_MARKET_ABOUT = ("Рождественский рынок Мастрихта, Magisch Maastricht Vrijthof, привносит в главную площадь каток, "
                 "кёрлинг, 45-метровую карусель и шатры с угощениями и подарками для всей семьи на всё время праздников")
_MARKET = {"name": "Maastricht Christmas Market", "about": _MARKET_ABOUT, "start": "2026-11-27",
           "end": "2026-12-27", "place": "Vrijthof, Maastricht"}
_MAGISCH = {"name": "Magisch Maastricht", "start": "2026-11-27", "end": "2026-12-27", "place": "Vrijthof, Maastricht",
            "about": "Событие остается открытым до полуночи в воскресенье и четверг, а также до 1 утра в пятницу"}


def test_same_market_under_english_and_own_name_is_one_line_with_own_name(monkeypatch):
    monkeypatch.setattr(local_events, "_place", lambda _cid: ("Maastricht", "NL", "maastricht|NL"))
    monkeypatch.setattr(local_events, "events", lambda _cid, _fetch=False: [_MARKET, _MAGISCH])
    monkeypatch.setattr(local_events, "trip_afisha", lambda _cid, _fetch=False: [])
    found = local_events.today_events("42", date(2026, 12, 12))
    assert len(found) == 1 and found[0]["name"] == "Magisch Maastricht"  # собственное имя из описания
    assert found[0]["about"].endswith("каток, кёрлинг") and len(found[0]["about"]) <= 120  # описание с цифрой


def test_same_dates_but_other_place_and_name_are_two_events():
    light = {"name": "Amsterdam Light Festival", "start": "2026-11-27", "end": "2026-12-27", "place": "Amstel"}
    ade = {"name": "Royal Winter Fair", "start": "2026-11-27", "end": "2026-12-27", "place": "Museumplein"}
    assert not local_events.same_occasion(light, ade, "Amsterdam")
    assert local_events.same_occasion(_MARKET, {**_MAGISCH, "place": "", "about": ""}, "Maastricht")  # имя в описании


def test_about_is_cut_at_a_phrase_not_mid_word():
    clipped = local_events._clip_about(_MARKET_ABOUT)
    assert len(_MARKET_ABOUT) > 120 and len(clipped) <= 120
    assert clipped.endswith("каток, кёрлинг")  # по запятой в конце, не посреди слова
    assert local_events._clip_about("Каток, кёрлинг и шатеры с") == "Каток, кёрлинг и шатеры"  # старый кэш
    assert local_events._clip_about("коротко") == "коротко"


def test_city_card_with_other_name_same_dates_and_place_is_not_shown_again(monkeypatch):
    import leisure_events
    import myday
    monkeypatch.setattr(myday.store, "get_settings", lambda _cid: {"city": "Maastricht"})
    monkeypatch.setattr(leisure_events, "feed", lambda *_a, **_k: [
        {"kind": "city", "name": "Magisch Maastricht", "date": "2026-11-27", "end": "2026-12-27",
         "place": "Vrijthof"}])
    assert myday._event_of_day("42", date(2026, 12, 12), [_MARKET]) is None


def _agenda_cache(monkeypatch, found):
    import time as _time
    key = "agenda|maastricht|NL"
    data = {config.LOCAL_EVENTS_KEY: {key: {"v": local_events._AGENDA_VERSION, "ts": _time.time(), "events": found}}}
    monkeypatch.setattr(local_events.store, "_load", lambda name: data.get(name))
    monkeypatch.setattr(local_events, "_place", lambda _cid: ("Maastricht", "NL", "maastricht|NL"))
    monkeypatch.setattr(local_events, "week_events", lambda *_a, **_k: [])


def test_city_agenda_glues_the_same_market_for_tomorrow_plan(monkeypatch):
    old_cut = {**_MARKET, "about": _MARKET_ABOUT[:160], "section": "season", "kind": "city"}  # старый кэш: «шатры с»
    _agenda_cache(monkeypatch, [old_cut, {**_MAGISCH, "section": "season", "kind": "city"}])
    found = local_events.agenda("42", date(2026, 12, 13), date(2026, 12, 19), fetch=False)
    assert [event["name"] for event in found] == ["Magisch Maastricht"]
    assert found[0]["about"].endswith("кёрлинг")  # старый обрезанный кэш — без «шатры с»

    import leisure_events  # путь «Плана на завтра»: лента событий → одна карточка
    cards = leisure_events._city("42", date(2026, 12, 13))
    assert [card["name"] for card in cards] == ["Magisch Maastricht"]


def test_today_in_city_takes_the_agenda_and_city_holidays_once(monkeypatch):
    knus = {"name": "Knus", "start": "2026-12-13", "end": "2026-12-13", "time": "11:00–16:00", "url": "https://k",
            "place": "Grote Kerk, Kerkplein 1, 1811 AB Alkmaar", "about": "Тёплый рынок с 40 лавками мастеров",
            "section": "season", "kind": "city"}
    later = {**knus, "name": "Winterfair", "start": "2026-12-19", "end": "2026-12-19", "url": "https://w"}
    _agenda_cache(monkeypatch, [{**_MAGISCH, "section": "season", "kind": "city"}, knus, later])
    monkeypatch.setattr(local_events, "_occasions", lambda *_a: [_MARKET])  # то же событие из недельного кэша
    found = local_events.city_today("42", date(2026, 12, 13))
    assert [event["name"] for event in found] == ["Knus", "Magisch Maastricht"]  # событие дня раньше фона сезона
    assert found[0]["place"] == "Grote Kerk, Kerkplein 1" and set(found[0]) == {
        "name", "url", "start", "end", "time", "place", "about"}


def test_event_description_is_short_lively_and_by_the_smarter_model(monkeypatch):
    calls = []

    def llm_json(prompt, *_a, **kwargs):
        calls.append((prompt, kwargs.get("tier")))
        return {"events": []}
    monkeypatch.setattr(local_events.ai, "llm_json", llm_json)
    page = {"url": "https://m.example/x", "title": "Magisch Maastricht", "content": "27 November - 27 December 2026"}
    local_events._extract("Maastricht", [page], date(2026, 12, 13))
    local_events._agenda_extract("Maastricht", [page], date(2026, 12, 13), date(2026, 12, 27))
    assert len(calls) == 2
    for prompt, tier in calls:
        assert tier == "smart" and "без названия события и города" in prompt and "до 90 символов" in prompt


def test_event_line_without_place_and_event_card_end_with_a_dot(monkeypatch):
    from ui import leisure as leisure_ui
    from ui import myday as myday_ui
    monkeypatch.setattr(leisure_ui, "local_today", lambda: date(2026, 12, 13))
    event = {"name": "Magisch Maastricht Vrijthof", "url": "https://m.example", "start": "2026-12-12",
             "end": "2026-12-13", "about": "Зимняя ярмарка на главной площади с аттракционами и бесплатным входом"}
    msg = myday_ui.day_summary("Вс, 13 декабря", "Maastricht", holidays=[event],
                               event={"kind": "city", "name": "Ice rink", "date": "2026-12-13", "end": "2026-12-13",
                                      "place": "Waagplein"})
    assert "и бесплатным входом.\n" in msg.text + "\n"
    assert "Waagplein.\n" in msg.text + "\n"


def test_one_link_one_event_and_about_does_not_repeat_the_name(monkeypatch):
    roundup = "https://alkmaar.example/kerst-in-alkmaar"  # общая статья-подборка
    found = [
        {"name": "De Levende Adventskalender", "start": "2026-12-01", "end": "2026-12-24", "url": roundup,
         "about": "Каждый вечер в 19:00 открывается новое окно с сюрпризом"},
        {"name": "Alkmaarse Kersthuisjes", "start": "2026-12-11", "end": "2026-12-26", "url": roundup,
         "about": "Деревянные домики с глинтвейном и подарками у Waag"},
        {"name": "Knus", "start": "2026-12-19", "end": "2026-12-19", "url": roundup, "time": "11:00–16:00",
         "about": "Тёплый рождественский рынок с 40 лавками"},
        {"name": "Volkskerstzang Alkmaar", "start": "2026-12-19", "end": "2026-12-19",
         "url": "https://grotekerk.example/volkskerstzang", "place": "Grote Kerk", "about": "Volkskerstzang 2026"},
    ]
    _agenda_cache(monkeypatch, [{**event, "section": "other", "kind": "city"} for event in found])
    monkeypatch.setattr(local_events, "_place", lambda _cid: ("Alkmaar", "NL", "maastricht|NL"))
    agenda = local_events.agenda("42", date(2026, 12, 13), date(2026, 12, 19), fetch=False)
    links = {event["name"]: event["url"] for event in agenda}
    assert links["Knus"] == roundup  # ссылка — только у первого в афише: событие дня раньше фона сезона
    assert links["Alkmaarse Kersthuisjes"] == "" and links["De Levende Adventskalender"] == ""
    assert links["Volkskerstzang Alkmaar"] == "https://grotekerk.example/volkskerstzang"  # своя страница
    about = {event["name"]: event["about"] for event in agenda}
    assert about["Volkskerstzang Alkmaar"] == ""  # «Volkskerstzang 2026» лишь повторяет название
    assert about["Knus"] == "Тёплый рождественский рынок с 40 лавками"

    from ui import myday as myday_ui
    msg = myday_ui.holidays_agenda("Alkmaar", "13–19 декабря", [], agenda)
    assert [e.url for e in msg.entities if e.type == "text_link"].count(roundup) == 1


def test_todays_short_events_are_not_pushed_out_by_season_background(monkeypatch):
    background = [{"name": f"Lichtroute {i}", "start": "2026-12-01", "end": "2027-01-15", "section": "season",
                   "kind": "city", "about": "световая инсталляция", "url": f"https://l/{i}"} for i in range(6)]
    today = [{"name": "Museum Market", "start": "2026-12-13", "end": "2026-12-13", "section": "season",
              "kind": "city", "about": "рынок дизайна и handmade", "url": "https://mm"},
             {"name": "IJ-Hallen", "start": "2026-12-13", "end": "2026-12-14", "section": "season", "kind": "city",
              "about": "большой блошиный рынок на NDSM", "url": "https://ij"}]
    _agenda_cache(monkeypatch, [*background, *today])
    agenda = local_events.agenda("42", date(2026, 12, 13), date(2027, 1, 11), fetch=False)
    assert {event["name"] for event in agenda[:2]} == {"Museum Market", "IJ-Hallen"}  # события дня — первыми

    from ui import myday as myday_ui
    text = myday_ui.holidays_agenda("Amsterdam", "13 декабря – 11 января", [], agenda).text
    assert "Museum Market" in text and "IJ-Hallen" in text  # в разделе до 5 — фон не вытесняет сегодняшнее
    assert "Lichtroute 5" not in text
