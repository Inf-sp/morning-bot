from datetime import date

import plan
from ui import myday as myday_ui


def test_plan_has_weather_and_everything_for_tomorrow():
    msg = myday_ui.tomorrow_plan({
        "day": date(2026, 11, 25), "city": "Alkmaar", "cc": "NL", "flag": "🇳🇱",
        "weather": {"icon": "❄️", "line": "облачно, от -1° до +3° · ветер до 5 м/с · наледь утром",
                    "take": ["шапку", "перчатки"]},
        "light": "08:21–16:35",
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
    text = myday_ui.tomorrow_plan({"day": date(2026, 11, 25), "city": "Alkmaar", "weather": []}).text
    assert text.endswith("Завтра без особых событий — день можно планировать свободно.")


def test_collect_takes_tomorrows_events_and_premieres(monkeypatch):
    import leisure_events
    from datetime import datetime
    import config
    monkeypatch.setattr(plan.store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "DE"})
    monkeypatch.setattr(plan, "_weather_periods", lambda *_a: [])
    monkeypatch.setattr(plan, "daylight", lambda *_a: "")
    monkeypatch.setattr(leisure_events, "feed", lambda _cid: [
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
    assert day == {"icon": "☁️", "line": "облачно, от 0° до +2° · ветер до 6 м/с · наледь утром и вечером",
                   "take": ["шапку", "перчатки"]}
    rainy = plan.weather_day([_period("Утром", 6, 8), _period("Днём", 8, 11, rain=80, rain_mm=3, icon="🌧️"),
                              _period("Вечером", 7, 9, rain=70, rain_mm=1, icon="🌧️")])
    assert rainy == {"icon": "🌧️", "line": "дождь днём и вечером, от +6° до +11° · ветер до 6 м/с",
                     "take": ["шарф", "зонт"]}
    assert plan.weather_day([]) == {}


def test_daylight_from_coordinates_without_network():
    light = plan.daylight({"lat": 52.63, "lon": 4.75, "_cid": "42"}, date(2026, 11, 26))
    assert light.startswith("08:") and "–16:" in light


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


def test_waste_address_and_tomorrows_collection(monkeypatch):
    import waste
    assert waste.parse_address("1811 ab, 12a") == {"postcode": "1811AB", "number": "12", "suffix": "a"}
    assert waste.parse_address("Laat 12") is None
    assert waste.label({"postcode": "1811AB", "number": "12", "suffix": ""}) == "1811 AB 12"
    monkeypatch.setattr(waste, "_get", lambda path: [
        {"title": "Papier en karton", "ophaaldatum": "2026-11-26"}, {"title": "GFT", "ophaaldatum": "2026-11-26"},
        {"title": "Restafval", "ophaaldatum": "2026-12-01"}, {"title": "Glas", "ophaaldatum": None}])
    monkeypatch.setattr(waste.util, "ttl_get", lambda *_a: None)
    monkeypatch.setattr(waste.util, "ttl_set", lambda _ns, _key, value: value)
    assert waste.on_day({"bagid": "b1"}, date(2026, 11, 26)) == ["бумага", "органика (GFT)"]
    assert waste.on_day({}, date(2026, 11, 26)) == []  # адреса нет — строки нет


def test_plan_shows_bike_waste_concert_soon_release_and_works_end():
    text = myday_ui.tomorrow_plan({
        "day": date(2026, 11, 26), "city": "Alkmaar", "cc": "NL", "flag": "🇳🇱",
        "weather": {"icon": "🌧️", "line": "дождь днём, от +6° до +9° · ветер до 7 м/с", "take": ["зонт"]},
        "light": "08:21–16:35", "bike": "сухо 07:00–12:00, потом дождь",
        "waste": ["бумага", "органика (GFT)"],
        "concerts_soon": [{"artist": "Muse", "date": "2026-11-28", "venue": "Ziggo Dome", "city": "Amsterdam"}],
        "releases": [{"artist": "Muse", "title": "Unravelling", "genre_label": "сингл"}],
        "works_end": [{"title": "Haarlem – Alkmaar"}]}).text
    assert "🚲 Сухо 07:00–12:00, потом дождь\n" in text and "Возьми" not in text and "Светло" not in text
    assert "♻️ Вывоз мусора · бумага и органика (GFT)" in text
    assert "🎫 Через 3 дня · Muse · Ziggo Dome, Amsterdam" in text
    assert "🎧 Новый сингл · Muse — «Unravelling»" in text
    assert "🚆 Поезда как обычно · Haarlem - Alkmaar — работы закончились" in text


def test_events_go_last_with_time_place_and_a_short_description():
    text = myday_ui.tomorrow_plan({
        "day": date(2026, 11, 27), "city": "Alkmaar", "weather": {"icon": "☀️", "line": "малооблачно", "take": []},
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
                                                          " · ветер до 2 м/с", "take": []})
    monkeypatch.setattr(plan, "daylight", lambda *_a: "")
    day = lambda hour: datetime(2026, 12, 7, hour, tzinfo=config.TZ)  # noqa: E731
    monkeypatch.setattr(weather_warn, "_official", lambda *_a, **_k: [
        {"level_ru": "жёлтый", "type_ru": "туман", "onset": day(0), "expires": day(10)},
        {"level_ru": "оранжевый", "type_ru": "гроза", "onset": day(14), "expires": day(21)}])
    found = plan.collect("42", now=datetime(2026, 12, 6, 19, tzinfo=config.TZ))
    assert found["weather"]["line"] == ("туман утром и днём, от +5° до +7° · ветер до 2 м/с · жёлтый код KNMI "
                                        "с 00:00 до 10:00")  # туман — один раз
    assert found["official"] == ["Код оранжевый KNMI — гроза, с 14:00 до 21:00"]  # гроза в погоде не названа
