from datetime import date

import plan
from ui import myday as myday_ui


def test_plan_has_weather_and_everything_for_tomorrow():
    msg = myday_ui.tomorrow_plan({
        "day": date(2026, 11, 25), "city": "Alkmaar", "cc": "NL", "flag": "🇳🇱",
        "weather": {"icon": "❄️", "line": "облачно, от -1° до +3° · ветер до 5 м/с · наледь утром"},
        "official": ["Код жёлтый KNMI — ветер, завтра с 10:00 до 18:00"],
        "holidays": [{"date": "2026-11-25", "name": "Sinterklaasavond", "about": "вечер подарков"}],
        "events": [{"kind": "city", "name": "Ice rink on Waagplein", "date": "2026-11-20", "end": "2027-01-03",
                    "place": "Waagplein", "free": True}],
        "premieres": [{"kind": "premiere", "premiere": "movie", "name": "Дюна", "date": "2026-11-25",
                       "meta": ["фантастика"]}],
        "works": []})
    assert msg.text == (
        "План на завтра · Ср, 25 ноября · Alkmaar, NL 🇳🇱\n\n"  # шапка одной строкой
        "❄️ Облачно, от -1° до +3° · ветер до 5 м/с · наледь утром\n\n"  # значок вместо «Погода:»
        "⚠️ Код жёлтый KNMI — ветер, завтра с 10:00 до 18:00.\n\n"
        "🎉 Sinterklaasavond · Вечер подарков\n\n"  # одной строкой
        "🏙️ Ice rink on Waagplein · Waagplein · до 3 января · бесплатно\n\n"  # каждый пункт — с пустой строкой
        "🎬 Премьера · Дюна · фантастика")


def test_empty_tomorrow_is_honest():
    text = myday_ui.tomorrow_plan({"day": date(2026, 11, 25), "city": "Alkmaar",
                                   "weather": {"line": "Облачно, +5°", "icon": "☁️"}}).text
    assert text.endswith("Завтра без особых событий — день можно планировать свободно.")
    # Прогноз не получен — честная строка, а не «день свободен» без погоды.
    text = myday_ui.tomorrow_plan({"day": date(2026, 11, 25), "city": "Alkmaar", "weather": []}).text
    assert "🌦️ Погода на завтра сейчас недоступна" in text and "день можно планировать" not in text


def test_collect_takes_tomorrows_events_and_premieres(monkeypatch):
    import leisure_events
    from datetime import datetime
    import config
    monkeypatch.setattr(plan.store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "DE"})
    monkeypatch.setattr(plan, "_weather_periods", lambda *_a: [])
    monkeypatch.setattr(leisure_events, "feed", lambda _cid, parts=None: [
        {"kind": "city", "name": "Rink", "date": "2026-11-20", "end": "2027-01-03"},
        {"kind": "concert", "name": "Today", "date": "2026-11-24", "end": "2026-11-24"},
        {"kind": "premiere", "name": "Дюна", "date": "2026-11-25", "end": "2026-11-25"}])
    found = plan.collect("42", now=datetime(2026, 11, 24, 20, tzinfo=config.TZ))
    assert [card["name"] for card in found["events"]] == ["Rink"]  # сегодняшний концерт — не в плане на завтра
    assert [card["name"] for card in found["premieres"]] == ["Дюна"]


def _period(label, tmin, tmax, rain=0, rain_mm=0.0, icon="☁️"):
    return {"label": label, "tmin": tmin, "tmax": tmax, "rain": rain, "rain_mm": rain_mm, "winds": [3, 6],
            "clouds": 90, "code": 3, "icon": icon}


def test_tomorrow_weather_is_one_line_without_minus_zero():
    day = plan.weather_day([_period("Утром", -0.4, 1), _period("Днём", 1, 2), _period("Вечером", -0.3, -0.2)])
    # В плюс днём без снега — не снежинка, а знак неба; наледь — словами.
    assert day == {"icon": "☁️", "line": "облачно, от 0° до +2° · ветер до 6 м/с · наледь утром и вечером"}
    rainy = plan.weather_day([_period("Утром", 6, 8), _period("Днём", 8, 11, rain=80, rain_mm=3, icon="🌧️"),
                              _period("Вечером", 7, 9, rain=70, rain_mm=1, icon="🌧️")])
    assert rainy == {"icon": "🌧️", "line": "дождь днём и вечером, от +6° до +11° · ветер до 6 м/с"}
    assert plan.weather_day([]) == {}


def _hourly(day, rain_from=None, windy_from=None):
    hours = [f"{day}T{hour:02d}:00" for hour in range(24)]
    return {"time": hours,
            "precipitation_probability": [80 if rain_from is not None and hour >= rain_from else 0 for hour in range(24)],
            "precipitation": [1.0 if rain_from is not None and hour >= rain_from else 0 for hour in range(24)],
            "windspeed_10m": [12 if windy_from is not None and hour >= windy_from else 4 for hour in range(24)]}


def test_bike_window_is_the_longest_dry_and_calm_stretch():
    day = date(2026, 11, 26)
    assert plan.bike_window(_hourly("2026-11-26", rain_from=13), day) == "сухо 07:00–13:00, потом дождь"
    assert plan.bike_window(_hourly("2026-11-26", windy_from=16), day) == "тихо 07:00–16:00, потом сильный ветер"
    assert plan.bike_window(_hourly("2026-11-26"), day) == ""  # весь день хорошо — и так видно по погоде
    assert plan.bike_window(_hourly("2026-11-26", rain_from=0), day) == ""  # весь день дождь — окна нет


def test_plan_shows_bike_concert_soon_release_and_works_end():
    text = myday_ui.tomorrow_plan({
        "day": date(2026, 11, 26), "city": "Alkmaar", "cc": "NL", "flag": "🇳🇱",
        "weather": {"icon": "🌧️", "line": "дождь днём, от +6° до +9° · ветер до 7 м/с"},
        "bike": "сухо 07:00–12:00, потом дождь",
        "concerts_soon": [{"artist": "Muse", "date": "2026-11-28", "venue": "Ziggo Dome", "city": "Amsterdam"}],
        "releases": [{"artist": "Muse", "title": "Unravelling", "genre_label": "сингл"}],
        "works_end": [{"title": "Haarlem – Alkmaar"}]}).text
    assert "🚲 Сухо 07:00–12:00, потом дождь\n" in text and "Возьми" not in text and "Светло" not in text
    assert "🎫 Через 3 дня · Muse · Ziggo Dome, Amsterdam" in text
    assert "🎧 Новая музыка · Muse — «Unravelling» · сингл" in text
    assert "🚆 Поезда как обычно · Haarlem – Alkmaar — работы закончились" in text


def test_plan_release_label_is_always_new_music():
    text = myday_ui.tomorrow_plan({
        "day": date(2026, 11, 26), "city": "Alkmaar", "weather": {"icon": "🌧️", "line": "дождь"},
        "releases": [{"artist": "Muse", "title": "Drones", "genre_label": ""}]}).text
    assert "🎧 Новая музыка · Muse — «Drones» · альбом" in text and "Новый" not in text


def test_events_go_last_with_time_place_and_a_short_description():
    text = myday_ui.tomorrow_plan({
        "day": date(2026, 11, 27), "city": "Alkmaar", "weather": {"icon": "☀️", "line": "малооблачно"},
        "events": [{"kind": "concert", "name": "Muse", "date": "2026-11-27", "end": "2026-11-27",
                    "place": "Ziggo Dome, Amsterdam", "time": "20:00", "mine": True,
                    "about": "Стадионный рок с оркестром."}],
        "works": [{"title": "Haarlem – Alkmaar", "start": date(2026, 11, 25), "end": date(2026, 11, 30)}]}).text
    # Концерт одной строкой: имя, время, площадка, описание — без переносов.
    assert text.endswith("🎫 Muse · 20:00 · Ziggo Dome, Amsterdam · твой артист · Стадионный рок с оркестром")
    assert "🚧 Haarlem – Alkmaar · до 30 ноября" in text
    assert text.index("🚧") < text.index("🎫")


def test_tomorrow_plan_lists_each_item_apart_and_tomorrows_premieres():
    msg = myday_ui.tomorrow_plan({
        "day": date(2026, 12, 1), "city": "Alkmaar", "cc": "NL", "flag": "🇳🇱",
        "weather": {"icon": "🌧️", "line": "дождь вечером, от +4° до +6° · ветер до 8 м/с"},
        "bike": "сухо 07:00–19:00, потом дождь",
        "week_premieres": [("movie", {"title": "Paper Tiger", "title_ru": "Бумажный тигр", "genres": ["crime"],
                                      "release_date": "2026-12-01", "note": "Два брата втянуты в криминал."}),
                           ("series", {"name": "Blade Runner 2099", "network": "Prime Video",
                                       "release_date": "2026-12-01"})],
        "works": [], "official": [], "holidays": [], "events": [], "premieres": []})
    assert ("🌧️ Дождь вечером, от +4° до +6° · ветер до 8 м/с\n\n"
            "🚲 Сухо 07:00–19:00, потом дождь\n\n") in msg.text  # пустая строка между пунктами
    # Описание премьеры — в той же строке, без переноса.
    assert "🎬 Премьера фильма · Бумажный тигр · криминал · Два брата втянуты в криминал.\n" in msg.text
    assert msg.text.endswith("\n\n📺 Новый сериал · Blade Runner 2099 · Prime Video")  # без пустого «· Сериал.»


def test_tomorrow_plan_premiere_name_links_to_the_trailer():
    from ui.builder import u16_len
    msg = myday_ui.tomorrow_plan({
        "day": date(2026, 12, 18), "city": "Alkmaar", "cc": "NL", "flag": "🇳🇱",
        "weather": {"icon": "☁️", "line": "облачно, от +8° до +10°"},
        "week_premieres": [("movie", {"title": "Ray Gunn", "title_ru": "Рэй Ганн", "genres": ["animation"],
                                      "release_date": "2026-12-18", "trailer_url": "https://youtu.be/rg",
                                      "note": "Частный детектив расследует загадочное убийство."})],
        "works": [], "official": [], "holidays": [], "events": [], "premieres": []})
    assert "🎬 Премьера фильма · Рэй Ганн · анимация · Частный детектив расследует загадочное убийство." in msg.text
    links = [e for e in msg.entities if e.type == "text_link"]
    assert [e.url for e in links] == ["https://youtu.be/rg"]
    start = msg.text.index("Рэй Ганн")
    assert (links[0].offset, links[0].length) == (u16_len(msg.text[:start]), u16_len("Рэй Ганн"))


def test_tomorrow_premieres_come_from_the_leisure_feed(monkeypatch):
    import leisure_hub
    feed = [("movie", {"title": "A", "release_date": "2026-12-01"}), ("movie", {"title": "B", "release_date": "2026-12-01"}),
            ("series", {"name": "S", "release_date": "2026-12-02"}), ("music", {"title": "X", "date": "2026-12-01"})]
    monkeypatch.setattr(leisure_hub, "premieres_feed", lambda *_a, **_k: feed)
    found = plan._tomorrow_premieres("42", date(2026, 12, 1))
    assert [(kind, item.get("title") or item.get("name")) for kind, item in found] == [("movie", "A"), ("music", "X")]


def test_knmi_phenomenon_already_in_the_weather_goes_to_its_tail(monkeypatch):
    from datetime import datetime
    import config
    import weather_warn
    monkeypatch.setattr(plan.store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    monkeypatch.setattr(plan, "_weather_periods", lambda *_a: [_period("Утром", 5, 6)])
    monkeypatch.setattr(plan, "weather_day", lambda *_a: {"icon": "☁️", "line": "туман утром и днём, от +5° до +7°"
                                                          " · ветер до 2 м/с"})
    day = lambda hour: datetime(2026, 12, 7, hour, tzinfo=config.TZ)  # noqa: E731
    monkeypatch.setattr(weather_warn, "_official", lambda *_a, **_k: [
        {"level_ru": "жёлтый", "type_ru": "туман", "onset": day(0), "expires": day(10)},
        {"level_ru": "оранжевый", "type_ru": "гроза", "onset": day(14), "expires": day(21)}])
    found = plan.collect("42", now=datetime(2026, 12, 6, 19, tzinfo=config.TZ))
    assert found["weather"]["line"] == ("туман утром и днём, от +5° до +7° · ветер до 2 м/с · жёлтый код KNMI "
                                        "с 00:00 до 10:00")  # туман — один раз
    assert found["official"] == ["Код оранжевый KNMI — гроза, с 14:00 до 21:00"]  # гроза в погоде не названа


def test_tomorrow_premieres_link_to_the_trailer_itself_not_a_search(monkeypatch):
    import plan
    import tmdb
    import util
    asked, queued = [], []
    monkeypatch.setattr(tmdb, "trailer_url", lambda tmdb_id, kind: asked.append((tmdb_id, kind)) or
                        f"https://www.youtube.com/watch?v={kind}{tmdb_id}")
    monkeypatch.setattr(tmdb, "cached_trailer_url", lambda *_a: "")
    monkeypatch.setattr(util, "build_off_loop", lambda key, *_a: queued.append(key))
    premieres = [("movie", {"id": 7, "title": "Ray Gunn"}), ("series", {"id": 9, "name": "Show"}),
                 ("music", {"artist": "Muse", "title": "X"})]
    live = plan._with_trailers(premieres, live=True)  # уведомление — трейлер сразу
    assert [item.get("trailer_url") for _kind, item in live] == [
        "https://www.youtube.com/watch?v=movie7", "https://www.youtube.com/watch?v=tv9", None]
    assert asked == [(7, "movie"), (9, "tv")]
    button = plan._with_trailers(premieres, live=False)  # кнопка сеть не ждёт: кэш, поиск — фоном
    assert all("trailer_url" not in item for _kind, item in button)
    assert queued == [("plan_trailer", "movie", 7), ("plan_trailer", "tv", 9)] and len(asked) == 2


def test_tomorrow_plan_marks_its_premieres_as_shown(monkeypatch):
    from datetime import datetime
    import config
    import leisure_events
    import leisure_hub
    monkeypatch.setattr(plan.store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    monkeypatch.setattr(plan, "_weather_periods", lambda *_a: [])
    monkeypatch.setattr(leisure_events, "feed", lambda _cid, parts=None: [])
    week = [("movie", {"id": 7, "title": "Ray Gunn"})]
    monkeypatch.setattr(plan, "_tomorrow_premieres", lambda *_a: week)
    monkeypatch.setattr(plan, "_with_trailers", lambda premieres, _live: premieres)
    marked = []
    monkeypatch.setattr(leisure_hub, "mark_premieres_shown", lambda cid, entries, day: marked.append((cid, entries, day)))
    plan.collect("42", now=datetime(2026, 12, 17, 20, tzinfo=config.TZ))
    assert marked == [("42", week, date(2026, 12, 17))]  # статья следующих недель их не повторит
