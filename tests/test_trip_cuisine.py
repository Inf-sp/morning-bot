import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import day_menu
import vacation

REAL_TRIP_FACTS = vacation.trip_facts  # conftest подменяет факты дня; здесь нужен настоящий сбор
REAL_TRIP_DISHES = vacation.trip_dishes
REAL_EATING_OUT = vacation.eating_out_line
REAL_FOOD_TIPS = vacation.food_tips
REAL_TRAVEL_PHRASES = vacation.travel_phrases
REAL_LOCAL_TZ = vacation.local_tz
REAL_COUNTRY_BRIEF = vacation.country_brief
REAL_TRIP_ACTIVITIES = vacation.trip_activities
REAL_ACTIVITY_OF_DAY = vacation.activity_of_day
REAL_USEFUL_OF_DAY = vacation.useful_of_day


def _setup(monkeypatch, ai_data, history=()):
    profile = {"cooking_day_menu_history": {"month": day_menu._today(None).strftime("%Y-%m"),
                                            "names": list(history), "by_cuisine": {"local_za": list(history)}}}
    monkeypatch.setattr(day_menu.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(day_menu, "_settings", lambda: type("S", (), {
        "food_meals": staticmethod(lambda _cid: ["breakfast", "lunch", "dinner"]),
        "food_restrictions": staticmethod(lambda _cid: []),
        "food_restrictions_prompt": staticmethod(lambda _cid: ""),
        "cuisines": staticmethod(lambda _cid: ["korean"]),
        "CUISINE_OPTIONS": [("korean", "Корейская")],
    })())
    monkeypatch.setattr(vacation, "active", lambda _cid: True)
    monkeypatch.setattr(vacation, "local_cuisine_label", lambda _cid: "Южноафриканская")
    monkeypatch.setattr(day_menu, "_ai_dishes", lambda *_a, **_k: ai_data)


def test_trip_dish_is_kept_even_if_shown_before(monkeypatch):
    _setup(monkeypatch, {"dinner": {"name": "Брай", "note": "мясо на углях"}, "top": "dinner"}, history=["Брай"])

    menu = day_menu.build_day_menu("42", cuisine="local_za")

    assert menu["cuisine"] == "local_za"
    assert day_menu.trip_dish(menu)["name"] == "Брай"  # повтор лучше пустого экрана
    assert set(menu["dishes"]) == {"dinner"}  # приёмы пищи без блюда пропущены, а не пустые


def test_cached_trip_menu_without_dish_is_rebuilt(monkeypatch):
    menu = {"date": day_menu._today(None).isoformat(), "cuisine": "local_za", "top": "dinner",
            "trip_v": day_menu._TRIP_MENU_VERSION, "dishes": {"dinner": {"name": ""}}}
    monkeypatch.setattr(day_menu.store, "get_profile", lambda _cid: {"cooking_day_menu": menu})
    monkeypatch.setattr(vacation, "active", lambda _cid: True)
    monkeypatch.setattr(vacation, "cuisine", lambda _cid: "local_za")
    assert day_menu.get_cached_day_menu("42") is None
    menu["dishes"] = {"lunch": {"name": "Боботи"}}
    assert day_menu.get_cached_day_menu("42") is menu


def test_cuisine_fact_about_another_country_is_dropped():
    assert vacation._about_other_country("Традиционно корейцы едят рис, суп и панчханы.", "южноафриканская")
    assert not vacation._about_other_country("В ЮАР брай — почти национальный праздник.", "южноафриканская")
    assert not vacation._about_other_country("Корейцы едят кимчи почти каждый день.", "корейская")
    assert not vacation._about_other_country("Немцы любят колбаски.", "немецкая")


def test_country_fact_of_day_in_my_day_summary():
    from ui import myday as myday_ui

    msg = myday_ui.day_summary("Ср, 22 окт", "Cape Town", vacation={
        "country_fact": "В ЮАР 11 официальных языков"})

    assert "💡 Факт дня: В ЮАР 11 официальных языков." in msg.text


def test_country_facts_keep_mentions_of_other_countries(monkeypatch):
    monkeypatch.setattr(vacation, "trip_facts", REAL_TRIP_FACTS)
    saved = {"cc": "ZA", "since": "2026-10-20", "until": "2026-10-30", "guide": {"cuisine_ru": "Южноафриканская"}}
    monkeypatch.setattr(vacation, "state", lambda _cid: saved)
    monkeypatch.setattr(vacation, "country_name_en", lambda _cid: "South Africa")
    monkeypatch.setattr(vacation, "_save", lambda _cid, value: saved.update(value))
    monkeypatch.setattr(vacation.util, "on_event_loop", lambda: False)
    prompts = []
    monkeypatch.setattr(vacation.ai, "llm_json", lambda prompt, *_a, **_k: prompts.append(prompt) or {
        "facts": ["Кейптаун основали голландцы в 1652 году"]})

    assert vacation.trip_facts("42", "country") == ["Кейптаун основали голландцы в 1652 году"]
    assert "South Africa (ZA)" in prompts[0] and "о самой стране" in prompts[0]


def test_cached_menu_of_another_cuisine_is_not_shown_on_trip(monkeypatch):
    home = {"date": day_menu._today(None).isoformat(), "cuisine": "korean", "v": day_menu._HOME_MENU_VERSION,
            "dishes": {meal: {"name": f"Блюдо {meal}"} for meal in ("breakfast", "lunch", "dinner")}}
    monkeypatch.setattr(day_menu.store, "get_profile", lambda _cid: {"cooking_day_menu": home})
    monkeypatch.setattr(day_menu, "_settings", lambda: type("S", (), {
        "food_meals": staticmethod(lambda _cid: ["breakfast", "lunch", "dinner"])})())
    monkeypatch.setattr(vacation, "active", lambda _cid: True)
    monkeypatch.setattr(vacation, "cuisine", lambda _cid: "local_za")
    assert day_menu.get_cached_day_menu("42") is None  # домашнее меню до отпуска — собрать кухню страны
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    assert day_menu.get_cached_day_menu("42") is home


def test_trip_screen_without_dish_says_unavailable():
    from ui import menu as menu_ui

    msg = menu_ui.day_menu({"cuisine": "local_za", "dishes": {}}, cuisine_label="Южноафриканская",
                           flag="🇿🇦", trip=True, trip_dish={})
    assert "Блюдо дня сейчас недоступно" in msg.text and "Южноафриканская" in msg.text


def test_trip_dish_from_trip_set_when_ai_fails(monkeypatch):
    _setup(monkeypatch, {}, history=["Брай"])
    monkeypatch.setattr(vacation, "trip_dishes", lambda _cid: [
        {"name": "Брай", "original": "Braai", "emoji": "🔥", "note": "Мясо на углях."},
        {"name": "Боботи", "original": "Bobotie", "emoji": "🥘", "note": "Запеканка с фаршем и карри."},
    ])

    menu = day_menu.build_day_menu("42", cuisine="local_za")

    assert menu["cuisine"] == "local_za"
    assert day_menu.trip_dish(menu)["name"] == "Боботи"  # сначала не показанное
    assert day_menu.trip_dish(menu)["original"] == "Bobotie"


def test_trip_dishes_are_built_once_per_trip(monkeypatch):
    fresh = vacation
    monkeypatch.setattr(vacation, "trip_dishes", REAL_TRIP_DISHES)
    saved = {"cc": "ZA"}
    monkeypatch.setattr(fresh, "state", lambda _cid: saved)
    monkeypatch.setattr(fresh, "country_name_en", lambda _cid: "South Africa")
    monkeypatch.setattr(fresh, "_save", lambda _cid, value: saved.update(value))
    monkeypatch.setattr(fresh.util, "on_event_loop", lambda: False)
    calls = []
    monkeypatch.setattr(fresh.ai, "llm_json", lambda prompt, *_a, **_k: calls.append(prompt) or {"dishes": [
        {"name": "Билтонг", "original": "Biltong", "emoji": "🥩", "note": "Вяленое мясо."},
        {"name": "Biltong", "original": "", "emoji": "", "note": "латиница — не берём"},
    ]})

    assert [dish["name"] for dish in fresh.trip_dishes("42")] == ["Билтонг"]
    assert fresh.trip_dishes("42")[0]["original"] == "Biltong" and len(calls) == 1
    assert "South Africa (ZA)" in calls[0]


def test_country_card_in_my_day_only_on_first_day(monkeypatch):
    from datetime import date
    saved = {"cc": "ZA", "since": "2026-10-20"}
    monkeypatch.setattr(vacation, "state", lambda _cid: dict(saved))
    monkeypatch.setattr(vacation, "_save", lambda _cid, value: (saved.clear(), saved.update(value)))

    assert vacation.country_card_first_time("42", date(2026, 10, 20))
    assert vacation.country_card_first_time("42", date(2026, 10, 20))  # та же сводка, открыта снова
    assert not vacation.country_card_first_time("42", date(2026, 10, 21))

    saved.clear()
    saved.update({"cc": "ZA", "since": "2026-10-18"})  # поездка до появления отметки — справку уже видели
    assert not vacation.country_card_first_time("42", date(2026, 10, 23))


def test_trip_brief_lines_for_my_day_useful():
    from ui import leisure as leisure_ui
    from ui import vacation as vacation_ui

    facts = {"country": {"capital": "Pretoria", "area": 1221037, "currency": "ZAR", "symbol": "R",
                         "calling": "+27"},
             "population": {"value": 64_700_000, "year": 2025}, "rate": 18.58, "hours": 1}
    guide = {"tips": {"plugs": "тип M, 230 В", "emergency": "112"}}
    brief = {"capital_ru": "Претория", "currency_ru": "ранд", "emergency": "112", "police": "10111",
             "ambulance": "10177"}
    about, useful = vacation_ui.trip_brief(facts, guide, brief)
    footer = vacation_ui.holiday_line({"name": "День свободы", "date": "27 апреля",
                                       "about": "В этот день в 1994 году прошли первые всеобщие выборы."})
    assert about == ["Столица - Претория", "Население 64,7 млн (2025)", "Площадь 1 221 037 км²",
                     "Валюта - ранд (ZAR) · 1 € ≈ 18,58 R", "Время на 1 час больше, чем в Амстердаме",
                     "Телефонный код +27"]
    assert useful == ["Экстренный номер: 112", "Полиция: 10111", "Скорая помощь: 10177", "Розетки: тип M · 230 В"]
    assert footer.startswith("День свободы · 27 апреля")


def test_trip_leisure_screen_is_one_activity_and_tip():
    from ui import leisure as leisure_ui

    msg = leisure_ui.trip_leisure_screen("ЮАР", {}, flag="🇿🇦", activity={
        "category": "Природа", "name": "Сад Уолтера Сисулу", "name_en": "Walter Sisulu National Botanical Garden",
        "city": "Йоханнесбург",
        "about": "Сад Уолтера Сисулу известен своим водопадом и тропами."},
        footer="Планируй всё до 17:00 — в ЮАР темнеет рано")
    assert msg.text == (
        "🇿🇦 Досуг в отпуске · ЮАР\n\nЙоханнесбург:\n"  # как в погодном предупреждении: город, ниже пункт «•»
        "• Сад Уолтера Сисулу — известен своим водопадом и тропами.\n\n"  # без повтора названия и категории
        "Планируй всё до 17:00 — в ЮАР темнеет рано.")
    link = next(e for e in msg.entities if e.type == "text_link")
    assert link.url == ("https://www.google.com/maps/search/?api=1&query="
                        "Walter+Sisulu+National+Botanical+Garden%2C+%D0%99%D0%BE%D1%85%D0%B0%D0%BD%D0%BD%D0%B5%D1%81"
                        "%D0%B1%D1%83%D1%80%D0%B3%2C+%D0%AE%D0%90%D0%A0")
    assert "Коротко о стране" not in msg.text


def test_activity_and_useful_rotate_by_trip_day(monkeypatch):
    from datetime import date
    monkeypatch.setattr(vacation, "activity_of_day", REAL_ACTIVITY_OF_DAY)
    monkeypatch.setattr(vacation, "useful_of_day", REAL_USEFUL_OF_DAY)
    monkeypatch.setattr(vacation, "trip_start", lambda _cid: date(2026, 10, 19))
    monkeypatch.setattr(vacation, "current_leg", lambda _cid, _today=None: {"city": "Кейптаун"})
    monkeypatch.setattr(vacation, "trip_activities", lambda _cid, fetch=True: {"items": [
        {"name": f"Место {i}", "about": "…", "city": "Кейптаун"} for i in range(4)]})
    assert vacation.activity_of_day("42", date(2026, 10, 19))["name"] == "Место 0"
    assert vacation.activity_of_day("42", date(2026, 10, 20))["name"] == "Место 1"
    from ui import vacation as vacation_ui
    monkeypatch.setattr(vacation_ui, "trip_brief", lambda *_a: (["Столица - Претория"], ["Полиция: 10111"]))
    monkeypatch.setattr(vacation, "country_facts", lambda _cid: {})
    monkeypatch.setattr(vacation, "guide", lambda _cid: {})
    assert [vacation.useful_of_day("42", date(2026, 10, 19 + i)) for i in range(3)] == [
        "Полиция: 10111", "Столица - Претория", "Полиция: 10111"]


def test_my_data_screen_opens_own_data_and_library_on_trip(monkeypatch):
    import asyncio
    import settings
    shown = []

    async def show(_bot, _cid, msg, reply_markup=None, query=None):
        shown.append((msg, reply_markup))

    monkeypatch.setattr(settings.rich_delivery, "show", show)
    monkeypatch.setattr(settings.store, "get_learning_language", lambda _cid: "nl")
    asyncio.run(settings.handle_callback(None, "42", "set_mydata"))
    msg, markup = shown[-1]
    assert msg.text.startswith("🗂 Мои данные")
    assert [row[0].callback_data for row in markup.inline_keyboard] == [
        "w_closet", "as_fridge_home", "a_dictlang_nl", "set_mylib", "set_home"]

    import leisure_hub
    sent = []

    async def hub_show(_bot, _cid, msg, _q=None):
        sent.append(msg)

    monkeypatch.setattr(leisure_hub, "_show", hub_show)
    asyncio.run(settings.handle_callback(None, "42", "set_mylib"))
    rows = sent[-1].reply_markup.inline_keyboard
    assert sent[-1].text.startswith("🎚️ Моя библиотека") and rows[-1][0].callback_data == "set_mydata"


def test_trip_food_screen_footer_is_tipping_and_rate():
    from ui import menu as menu_ui

    msg = menu_ui.day_menu({"cuisine": "local_za", "dishes": {}}, cuisine_label="Южноафриканская", flag="🇿🇦",
                           trip=True, trip_dish={"name": "Банни чоу", "note": "хлеб с карри"},
                           fact="Бильтонг — вяленое мясо", trip_stats={"day": 4, "days": 14},
                           eating_out="Чаевые: 10–15 % в кафе · 1 € = 18,51 R")
    assert msg.text.endswith("Чаевые: 10–15 % в кафе · 1 € = 18,51 R") and "Бильтонг" not in msg.text
    assert menu_ui.trip_food_stats({"day": 2}) == "День 2"


def test_eating_out_line_rotates_tips_by_trip_day(monkeypatch):
    from datetime import date
    monkeypatch.setattr(vacation, "eating_out_line", REAL_EATING_OUT)
    monkeypatch.setattr(vacation, "state", lambda _cid: {"cc": "ZA", "since": "2026-10-20"})
    monkeypatch.setattr(vacation, "guide", lambda _cid: {"tips": {"tipping": "10–15 % в кафе.",
                                                                  "water": "Обычно можно пить."}})
    monkeypatch.setattr(vacation, "_cached", lambda *_a, **_k: {"currency": "ZAR", "symbol": "R"})
    monkeypatch.setattr(vacation, "_eur_rate", lambda _currency: 18.514)
    monkeypatch.setattr(vacation, "food_tips", lambda _cid: {"check": "150–250 R, около 8–14 €",
                                                             "hours": "обед с 12 до 14, ужин после 19"})
    days = [vacation.eating_out_line("42", date(2026, 10, 20 + index)) for index in range(5)]
    assert days == [
        "Чаевые: 10–15 % в кафе · 1 € = 18,51 R",
        "Средний чек в кафе: 150–250 R, около 8–14 €",
        "Вода из-под крана: обычно можно пить",
        "Едят местные: обед с 12 до 14, ужин после 19",
        "Чаевые: 10–15 % в кафе · 1 € = 18,51 R",
    ]


def test_food_tips_without_digits_are_dropped(monkeypatch):
    real = REAL_FOOD_TIPS
    monkeypatch.setattr(vacation, "food_tips", real)
    saved = {"cc": "ZA"}
    monkeypatch.setattr(vacation, "state", lambda _cid: saved)
    monkeypatch.setattr(vacation, "country_name_en", lambda _cid: "South Africa")
    monkeypatch.setattr(vacation, "_save", lambda _cid, value: saved.update(value))
    monkeypatch.setattr(vacation.util, "on_event_loop", lambda: False)
    monkeypatch.setattr(vacation.ai, "llm_json", lambda *_a, **_k: {"check": "недорого", "hours": "ужин после 19"})
    assert vacation.food_tips("42") == {"hours": "ужин после 19"}

def test_travel_phrases_built_for_whole_trip_in_batches_and_three_per_day(monkeypatch):
    from datetime import date
    monkeypatch.setattr(vacation, "travel_phrases", REAL_TRAVEL_PHRASES)
    saved = {"cc": "ZA", "since": "2026-10-20", "until": "2026-10-29"}  # 10 дней — 30 фраз: запросы на 25 и на 5
    monkeypatch.setattr(vacation, "state", lambda _cid: saved)
    monkeypatch.setattr(vacation, "_save", lambda _cid, value: saved.update(value))
    monkeypatch.setattr(vacation, "guide", lambda _cid: {"language_ru": "Африкаанс"})
    monkeypatch.setattr(vacation, "country_name_en", lambda _cid: "South Africa")
    monkeypatch.setattr(vacation.util, "on_event_loop", lambda: False)
    prompts = []

    def fake(prompt, *_a, **_k):
        start = len(prompts) * 25
        prompts.append(prompt)
        return {"phrases": [{"text": f"Frase {start + i}", "ru": f"Фраза {start + i}", "say": "ф"} for i in range(25)]}

    monkeypatch.setattr(vacation.ai, "llm_json", fake)
    items = vacation.travel_phrases("42")
    assert len(items) == 30 and len(prompts) == 2 and "Напиши 5 разных" in prompts[1]
    assert "Не базовые приветствия" in prompts[0] and "Не повторяй" in prompts[1] and "Frase 0" in prompts[1]
    assert vacation.travel_phrases("42") == items and len(prompts) == 2  # запас уже на весь отпуск — без запросов
    day1 = vacation.phrases_today("42", date(2026, 10, 20))
    day2 = vacation.phrases_today("42", date(2026, 10, 21))
    assert [p["text"] for p in day1] == [f"Frase {i}" for i in range(3)]  # на экране — три фразы дня
    assert [p["text"] for p in day2] == [f"Frase {i}" for i in range(3, 6)]


def test_trip_learning_screen_has_no_situation_line():
    from ui import menu as menu_ui

    msg = menu_ui._trip_learning({"flag": "🇿🇦", "language": "Африкаанс", "phrases": [
        {"text": "Hoeveel kos dit?", "ru": "Сколько это стоит?", "say": "хуфеел кос дит"}]})
    assert msg.text == ("🇿🇦 Обучение в отпуске · Африкаанс\n\nФразы дня:\n"
                        "• Hoeveel kos dit? → Сколько это стоит? (хуфеел кос дит)")
    utf16 = msg.text.encode("utf-16-le")
    italic = [utf16[2 * e.offset:2 * (e.offset + e.length)].decode("utf-16-le") for e in msg.entities if e.type == "italic"]
    assert italic == ["(хуфеел кос дит)"]
    quoted = menu_ui._trip_learning({"language": "Африкаанс", "phrases": [{"text": "Ja", "ru": "Да"}],
                                     "language_fact": "«Слово «апартеид» — из африкаанс»."})
    assert quoted.text.endswith("\n\nСлово «апартеид» — из африкаанс.")  # внешние кавычки сняты


def test_languages_fact_is_last_in_language_facts_rotation(monkeypatch):
    from datetime import date
    monkeypatch.setattr(vacation, "state", lambda _cid: {"cc": "ZA", "since": "2026-10-20"})
    monkeypatch.setattr(vacation, "_cached", lambda *_a, **_k: {"languages": ["Afrikaans", "English", "Zulu"]})
    monkeypatch.setattr(vacation, "guide", lambda _cid: {"languages_ru": {"Afrikaans": "африкаанс",
                                                                          "English": "английский", "Zulu": "зулу"}})
    monkeypatch.setattr(vacation, "trip_facts", lambda _cid, _topic: ["Факт 1", "Факт 2"])
    days = [vacation.language_fact_today("42", date(2026, 10, 20 + index)) for index in range(4)]
    assert days == ["Факт 1", "Факт 2", "ЮАР: 3 официальных языка — африкаанс, английский, зулу", "Факт 1"]


def test_country_brief_keeps_only_digit_numbers_and_holidays(monkeypatch):
    monkeypatch.setattr(vacation, "country_brief", REAL_COUNTRY_BRIEF)
    saved = {"cc": "ZA", "since": "2026-10-20"}
    monkeypatch.setattr(vacation, "state", lambda _cid: saved)
    monkeypatch.setattr(vacation, "country_name_en", lambda _cid: "South Africa")
    monkeypatch.setattr(vacation, "_save", lambda _cid, value: saved.update(value))
    monkeypatch.setattr(vacation.util, "on_event_loop", lambda: False)
    monkeypatch.setattr(vacation.util, "build_off_loop", lambda *_a: None)
    monkeypatch.setattr(vacation.ai, "llm_json", lambda *_a, **_k: {
        "capital_ru": "Претория", "currency_ru": "ранд", "emergency": "112", "police": "10111",
        "ambulance": "скорая", "holidays": [{"name": "День свободы", "date": "27 апреля", "about": "Выборы 1994."},
                                            {"name": "День наследия", "date": "24 сентября", "about": ""}]})
    brief = vacation.country_brief("42")
    assert brief["police"] == "10111" and brief["ambulance"] == ""  # не цифры — пусто
    from datetime import date
    assert vacation.holiday_of_day("42", date(2026, 10, 21))["name"] == "День наследия"  # по кругу дней


def test_my_day_trip_lines_are_short():
    from ui import myday as myday_ui

    long_fact = ("Столовая гора в Кейптауне — одна из старейших гор мира, ей около 260 миллионов лет, "
                 "и она входит в число новых семи чудес природы")
    msg = myday_ui.day_summary("Сб, 24 окт", "Cape Town", vacation={
        "try_dish": {"name": "Банни чоу", "note": "хлеб с карри"}, "country_fact": long_fact})
    assert "🍽 Попробовать: Банни чоу — хлеб с карри.\n" in msg.text
    assert myday_ui._short_note("Хлеб в виде лодочки, наполненный ароматным карри (обычно говядина или курица), "
                                "популярно в Дурбане.") == "хлеб в виде лодочки"
    assert "💡 Факт дня: Столовая гора в Кейптауне — одна из старейших гор мира, ей около 260 миллионов лет." in msg.text


def test_sunset_and_golden_hour_use_trip_timezone(monkeypatch):
    from datetime import date
    from zoneinfo import ZoneInfo
    import sun
    import weather

    cape = ZoneInfo("Africa/Johannesburg")
    # Прогноз — во времени Амстердама (после перевода часов UTC+1); в Кейптауне UTC+2 — на час больше.
    assert weather._clock("2026-10-25T18:12", cape) == "19:12"
    assert weather._clock("2026-10-25T18:12") == "18:12"
    golden_cape = sun.evening_golden_range(-33.92, 18.42, date(2026, 10, 25), cape)
    golden_ams = sun.evening_golden_range(-33.92, 18.42, date(2026, 10, 25), weather.TZ)
    assert golden_cape and golden_ams and golden_cape != golden_ams


def test_local_tz_is_home_timezone_when_not_on_trip(monkeypatch):
    monkeypatch.setattr(vacation, "local_tz", REAL_LOCAL_TZ)
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    assert vacation.local_tz("42") is vacation.config.TZ
    monkeypatch.setattr(vacation, "active", lambda _cid: True)
    monkeypatch.setattr(vacation.store, "get_settings", lambda _cid: {"lat": -33.92, "lon": 18.42})
    monkeypatch.setattr(vacation, "_cached", lambda *_a, **_k: "Africa/Johannesburg")
    assert str(vacation.local_tz("42")) == "Africa/Johannesburg"


def test_my_day_title_says_which_trip_day():
    from datetime import date
    import myday
    from ui import myday as myday_ui

    assert myday._trip_day({"since": "2026-10-19"}, date(2026, 10, 26)) == 8
    assert myday._trip_day({}, date(2026, 10, 26)) == 0
    msg = myday_ui.day_summary("Пн, 26 октября", "Кейптаун", country="ZA", flag="🇿🇦", vacation={"day": 8})
    assert msg.text.startswith("Мой 8 день в отпуске · Пн, 26 октября · Кейптаун")
    msg = myday_ui.day_summary("Пн, 26 октября", "Кейптаун", country="ZA", flag="🇿🇦", vacation={"day": 8, "days": 16})
    assert msg.text.startswith("Мой 8 день в отпуске из 16 · Пн, 26 октября")
    assert myday._trip_days(date(2026, 10, 19), "2026-11-04") == 16 and myday._trip_days(date(2026, 10, 19), "") == 0


def test_trip_start_is_earliest_of_route_suitcase_and_mode(monkeypatch):
    import wardrobe_suitcase
    from datetime import date
    monkeypatch.setattr(vacation, "state", lambda _cid: {
        "cc": "ZA", "since": "2026-10-22",  # режим включили заново после смены маршрута
        "legs": [{"city": "Кейптаун", "start": "2026-10-19"}, {"city": "Йоханнесбург", "start": "2026-10-27"}]})
    monkeypatch.setattr(wardrobe_suitcase, "saved_suitcase", lambda _cid: {"trip": {"start": "2026-10-20", "cc": "ZA"}})
    assert vacation.trip_start("42") == date(2026, 10, 19)


def test_restarting_trip_keeps_its_start(monkeypatch):
    import asyncio
    saved = {"home": {"city": "Alkmaar"}, "cc": "ZA", "since": "2026-10-19"}
    monkeypatch.setattr(vacation, "state", lambda _cid: dict(saved))
    monkeypatch.setattr(vacation, "_save", lambda _cid, value: (saved.clear(), saved.update(value)))
    monkeypatch.setattr(vacation.store, "get_settings", lambda _cid: {"cc": "ZA"})
    monkeypatch.setattr(vacation, "_reset_day_caches", lambda _cid: None)

    async def finish(*_a, **_k):
        return None

    monkeypatch.setattr(vacation, "_finish", finish)
    asyncio.run(vacation._start(None, "42", {"city": "Alkmaar"}, "2026-11-03", legs=[{"city": "Йоханнесбург"}]))
    assert saved["since"] == "2026-10-19"


def test_my_day_on_trip_has_no_premiere(monkeypatch):
    import myday
    calls = []
    monkeypatch.setattr(myday, "_premiere_of_day", lambda _cid: calls.append(1) or {"kind": "music", "title": "X"})
    monkeypatch.setattr(myday, "_vacation_blocks", lambda _cid: {"day": 8})
    monkeypatch.setattr(myday.store, "get_settings", lambda _cid: {"city": "Йоханнесбург", "lat": 1, "lon": 1})
    monkeypatch.setattr(myday.weather, "fetch_weather", lambda *_a, **_k: None)
    monkeypatch.setattr(myday.store, "learning_is_enabled", lambda _cid: False)
    monkeypatch.setattr(myday, "_daily_literary_quote", lambda _cid: {})
    import wardrobe
    monkeypatch.setattr(wardrobe, "get_cached_outfit_summary", lambda _cid: {"items": [], "emoji": ""})
    text, _entities = myday._build_day_text("42")
    assert calls == [] and "Новый альбом" not in text


def test_trip_festivals_reach_my_day_and_eve_but_not_concerts(monkeypatch):
    from datetime import date
    import local_events
    monkeypatch.setattr(local_events, "events", lambda _cid, fetch=True: [])
    monkeypatch.setattr(local_events, "trip_afisha", lambda _cid, fetch=True: [
        {"name": "Johannesburg Pride 2026", "about": "прайд-парад", "start": "2026-10-31", "end": "2026-10-31"},
        {"name": "Tyla Live", "about": "концерт", "start": "2026-10-31", "end": "2026-10-31"}])
    assert local_events.starting_on("42", date(2026, 10, 31)) == ["Johannesburg Pride 2026 — прайд-парад"]
    assert local_events.today_lines("42", date(2026, 10, 31)) == ["Сегодня: Johannesburg Pride 2026 — прайд-парад"]


def test_trip_leisure_has_about_country_button_and_screen(monkeypatch):
    import asyncio
    import leisure_hub
    from ui import leisure as leisure_ui
    from ui import vacation as vacation_ui

    msg = leisure_ui.trip_leisure_screen("ЮАР", {}, flag="🇿🇦")
    assert [[b.callback_data for b in row] for row in msg.reply_markup.inline_keyboard] == [["lz_country"], ["m_menu"]]
    monkeypatch.setattr(vacation, "active", lambda _cid: True)
    monkeypatch.setattr(vacation, "country_facts", lambda _cid: {})
    monkeypatch.setattr(vacation, "guide", lambda _cid: {})
    monkeypatch.setattr(vacation, "trip_countries", lambda _cid: ["ZA"])
    monkeypatch.setattr(vacation_ui, "trip_brief", lambda *_a: (["Столица - Претория"], ["Полиция: 10111"]))
    monkeypatch.setattr(leisure_hub.store, "get_settings", lambda _cid: {"cc": "ZA"})
    monkeypatch.setattr(vacation, "_trip_day_index", lambda _cid, today=None: 0)
    shown = []

    async def show(_bot, _cid, screen, _q=None):
        shown.append(screen)

    monkeypatch.setattr(leisure_hub, "_show", show)
    asyncio.run(leisure_hub.send_trip_country(None, "42"))
    assert shown[0].text == "🇿🇦 О стране · ЮАР\n\n• Столица - Претория\n\nПолиция: 10111"
    utf16 = shown[0].text.encode("utf-16-le")
    assert [utf16[2 * e.offset:2 * (e.offset + e.length)].decode("utf-16-le")
            for e in shown[0].entities if e.type == "italic"] == ["Полиция: 10111"]
    assert [b.callback_data for b in shown[0].reply_markup.inline_keyboard[-1]] == ["m_leisure", "m_menu"]


def test_trip_quiz_asks_a_word_with_three_options(monkeypatch):
    import asyncio
    monkeypatch.setattr(vacation, "replaces_learning", lambda _cid: True)
    monkeypatch.setattr(vacation, "travel_words", lambda _cid: [
        {"text": "die rekening", "ru": "счёт"}, {"text": "die apteek", "ru": "аптека"},
        {"text": "die stasie", "ru": "вокзал"}, {"text": "kleingeld", "ru": "сдача"}])
    polls = []

    class Bot:
        async def send_poll(self, **kwargs):
            polls.append(kwargs)

    asyncio.run(vacation.send_quiz(Bot(), "42"))
    poll = polls[0]
    word = poll["question"].split("\n\n", 1)[1]
    assert word in {"die rekening", "die apteek", "die stasie", "kleingeld"}  # слово, а не фраза
    assert len(poll["options"]) == 3 and len(set(poll["options"])) == 3


def test_weather_warning_has_bold_labels_city_and_local_when(monkeypatch):
    from zoneinfo import ZoneInfo
    import weather_warn
    monkeypatch.setattr(vacation, "local_tz", lambda _cid: ZoneInfo("Africa/Johannesburg"))
    monkeypatch.setattr(weather_warn.weather, "TZ", ZoneInfo("Europe/Amsterdam"))
    # 31 октября: Амстердам UTC+1, Йоханнесбург UTC+2 — «11:00–18:00» по Амстердаму = «12:00–19:00» на месте.
    assert weather_warn._local_when("11:00–18:00", "42") in ("12:00–19:00", "11:00–18:00")
    from ui import weather as weather_ui
    msg = weather_ui.weather_warning(["Жарко, до +32°C.", "Высокий UV-индекс — 14."], "12:00–19:00", "🌡️",
                                     country="ЮАР", city="Йоханнесбург")
    assert msg.text == ("🌡️ Погодное предупреждение\n\nГород: Йоханнесбург\n\nПричины:\n• Жарко, до +32°C.\n"
                        "• Высокий UV-индекс — 14.\n\nКогда: 12:00–19:00")  # без страны; подписи жирным
    utf16 = msg.text.encode("utf-16-le")
    styled = {(e.type, utf16[2 * e.offset:2 * (e.offset + e.length)].decode("utf-16-le")) for e in msg.entities}
    assert {("bold", "Город:"), ("bold", "Причины:"), ("bold", "Когда:")} <= styled
    assert not any(kind == "italic" for kind, _ in styled)
    rain = weather_ui.weather_warning(["Ожидается дождь с вероятностью 88%."],
                                      "08:00–09:00 · дождь 100%\n10:00–15:00 · дождь 70–100%", "🌧️", city="Alkmaar",
                                      tomorrow=True)
    assert rain.text == ("🌧️ Завтра · Погодное предупреждение\n\nГород: Alkmaar\n\nПричина: Ожидается дождь с "
                         "вероятностью 88%.\n\nКогда:\n🌧️ 08:00–09:00 · дождь 100%\n🌧️ 10:00–15:00 · дождь 70–100%")
    assert weather_ui._period_icon("12:00–18:00 · порывы до 22 м/с") == "💨"
    assert weather_ui._period_icon("в течение дня", "❄️") == "❄️"  # не узнали — значок заголовка
    one = weather_ui.weather_warning(["Возможен гололёд."], "в течение дня", "❄️", city="Alkmaar")
    assert one.text == "❄️ Погодное предупреждение\n\nГород: Alkmaar\n\nПричина: Возможен гололёд.\n\nКогда: в течение дня"


def test_trip_menu_has_second_dessert_drink_or_snack(monkeypatch):
    _setup(monkeypatch, {"dinner": {"name": "Банни чоу", "note": "хлеб с карри"}, "top": "dinner",
                         "extra": {"kind": "Десерт", "name": "Мальва-пудинг", "original": "Malva Pudding",
                                   "note": "тёплый пудинг с джемом"}})
    menu = day_menu.build_day_menu("42", cuisine="local_za")
    assert menu["extra"] == {"kind": "десерт", "name": "Мальва-пудинг", "original": "Malva Pudding",
                             "note": "тёплый пудинг с джемом"}

    _setup(monkeypatch, {"dinner": {"name": "Банни чоу", "note": "хлеб с карри"}, "top": "dinner"})
    monkeypatch.setattr(vacation, "trip_dishes", lambda _cid: [{"name": "Банни чоу"}, {"name": "Билтонг",
                                                                                        "note": "вяленое мясо"}])
    menu = day_menu.build_day_menu("42", cuisine="local_za")
    assert menu["extra"]["name"] == "Билтонг"  # AI не дал — из запаса поездки, не то же блюдо

    from ui import menu as menu_ui
    text = menu_ui.day_menu({"cuisine": "local_za", "dishes": {}}, cuisine_label="Южноафриканская", flag="🇿🇦",
                            trip=True, trip_dish={"name": "Банни чоу", "note": "Хлеб с карри."},
                            trip_extra={"kind": "десерт", "name": "Мальва-пудинг", "note": "Тёплый пудинг."}).text
    assert "Банни чоу:\n• Хлеб с карри.\n\nДесерт · Мальва-пудинг:\n• Тёплый пудинг." in text


def test_trip_leisure_footer_is_the_tip_of_todays_place(monkeypatch):
    import leisure_hub
    captured = {}
    monkeypatch.setattr(leisure_hub.leisure_ui, "trip_leisure_screen", lambda *a, **k: captured.update(k))
    monkeypatch.setattr(leisure_hub.store, "get_settings", lambda _cid: {"cc": "ZA"})
    monkeypatch.setattr(vacation, "state", lambda _cid: {"cc": "ZA"})
    monkeypatch.setattr(leisure_hub, "_trip_footer", lambda *_a: "старая строка")
    monkeypatch.setattr(leisure_hub.leisure_concerts, "cached_favorite_concerts", lambda *_a: [])
    monkeypatch.setattr(vacation, "trip_activities", lambda _cid, fetch=True: {"tip": "Общий совет"})
    monkeypatch.setattr(vacation, "activity_of_day", lambda _cid, today=None: {
        "name": "Соуэто", "tip": "Бери тур с местным гидом — так безопаснее и интереснее"})
    leisure_hub._trip_screen("42", {})
    assert captured["footer"] == "Бери тур с местным гидом — так безопаснее и интереснее"
    monkeypatch.setattr(vacation, "activity_of_day", lambda _cid, today=None: {"name": "Соуэто"})
    leisure_hub._trip_screen("42", {})
    assert captured["footer"] == "Общий совет"


def test_trip_activities_are_built_in_batches_without_repeats(monkeypatch):
    monkeypatch.setattr(vacation, "trip_activities", REAL_TRIP_ACTIVITIES)
    saved = {"cc": "ZA", "since": "2026-10-20", "until": "2026-10-29"}  # 10 дней — две части по 8 и 2
    monkeypatch.setattr(vacation, "state", lambda _cid: saved)
    monkeypatch.setattr(vacation, "_save", lambda _cid, value: saved.update(value))
    monkeypatch.setattr(vacation, "country_name_en", lambda _cid: "South Africa")
    monkeypatch.setattr(vacation.util, "on_event_loop", lambda: False)
    prompts = []

    def fake(prompt, *_a, **_k):
        start = len(prompts) * 8
        prompts.append(prompt)
        return {"items": [{"name": f"Место {start + i}", "about": "что делать", "city": "Кейптаун", "tip": f"совет {i}"}
                          for i in range(8)], "rule": "Планируй всё до 17:00"}

    monkeypatch.setattr(vacation.ai, "llm_json", fake)
    value = vacation.trip_activities("42")
    assert len(value["items"]) == 10 and len(prompts) == 2 and value["tip"] == "Планируй всё до 17:00"
    assert "Не повторяй" in prompts[1] and "Место 0" in prompts[1]
    assert vacation.trip_activities("42") == value and len(prompts) == 2  # собрано — без запросов


def test_parallel_trip_builds_do_not_erase_each_other(monkeypatch):
    import threading
    import time
    stored = {"value": {"cc": "ZA", "since": "2026-10-20"}}

    def slow_state(_cid):
        snapshot = dict(stored["value"])
        time.sleep(0.01)  # чтение и запись разнесены — как при записи в базу
        return snapshot

    monkeypatch.setattr(vacation, "state", slow_state)
    monkeypatch.setattr(vacation, "_save", lambda _cid, value: stored.update(value=value))
    threads = [threading.Thread(target=vacation._save_merge, args=("42", {}, {key: [key]}))
               for key in ("activities", "leisure", "brief")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert {"activities", "leisure", "brief"} <= set(stored["value"])  # ни одна сборка не затёрла другую


def test_week_icon_ignores_night_rain_with_local_hourly():
    import weather
    day = "2026-11-03"
    hours = [f"{day}T{h:02d}:00" for h in range(24)]
    hourly = {"time": hours, "temperature_2m": [24 if 8 <= h < 20 else 18 for h in range(24)],
              "precipitation_probability": [80 if h >= 21 or h < 5 else 5 for h in range(24)],
              "precipitation": [3.0 if h >= 21 or h < 5 else 0.0 for h in range(24)],
              "windspeed_10m": [4] * 24, "cloudcover": [30] * 24}
    data = {"daily": {"time": [day], "weathercode": [95], "temperature_2m_min": [16], "temperature_2m_max": [29],
                      "precipitation_probability_max": [80], "precipitation_sum": [12], "windspeed_10m_max": [6]},
            "hourly": hourly}
    found = weather.day_conditions(data, 0)
    assert not found["rain_real"]  # ночная гроза — не дождь дня
    assert weather._week_icon(found["code"], found["tmax"], found["rain"], found["wind"], found["rain_mm"],
                              found["clouds"]) not in ("🌧️", "🌩️")


def test_home_menu_drops_notes_that_repeat_the_name_and_fixes_typos(monkeypatch):
    # Путь ИИ (описания блюд): дома блюдо дня берётся из выверенной базы — здесь она пустая.
    monkeypatch.setattr(day_menu, "_dish_of_day_base", lambda: {})
    monkeypatch.setattr(day_menu, "home_meals", lambda meals: list(meals))  # правила каждого приёма пищи
    import language_tool
    _setup(monkeypatch, {
        "breakfast": {"name": "Омлет с сыром", "note": "омлет с сыром внутри"},
        "lunch": {"name": "Щи", "note": "суп из квашенной капусты"},
        "dinner": {"name": "Голубцы", "note": "капустные листья с фаршем и рисом"},
    })
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    text = "суп из квашенной капусты\nкапустные листья с фаршем и рисом"

    def check(value, language):
        assert value == text and language == "ru-RU"  # только оставшиеся описания, одним запросом
        offset = value.index("квашенной")
        return {"available": True, "issues": [
            {"offset": offset, "length": 9, "original": "квашенной", "replacements": ["квашеной"],
             "issue_type": "misspelling", "rule_id": "MORFOLOGIK_RULE_RU_RU", "category": "Typos"}]}

    monkeypatch.setattr(language_tool, "check_text", check)
    dishes = day_menu.build_day_menu("42", cuisine="russian")["dishes"]
    assert dishes["breakfast"] == {"name": "Омлет с сыром", "note": ""}  # пересказ названия — только название
    assert dishes["lunch"]["note"] == "суп из квашеной капусты"  # очевидная опечатка исправлена
    assert dishes["dinner"]["note"] == "капустные листья с фаршем и рисом"


def test_home_menu_drops_a_note_with_an_unclear_mistake(monkeypatch):
    # Путь ИИ (описания блюд): дома блюдо дня берётся из выверенной базы — здесь она пустая.
    monkeypatch.setattr(day_menu, "_dish_of_day_base", lambda: {})
    monkeypatch.setattr(day_menu, "home_meals", lambda meals: list(meals))  # правила каждого приёма пищи
    import language_tool
    _setup(monkeypatch, {"lunch": {"name": "Уха", "note": "суп из сважей рыбы"}})
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    monkeypatch.setattr(language_tool, "check_text", lambda value, _lang: {"available": True, "issues": [
        {"offset": value.index("сважей"), "length": 6, "original": "сважей", "replacements": ["свежей", "важней"],
         "issue_type": "misspelling", "rule_id": "MORFOLOGIK_RULE_RU_RU", "category": "Typos"}]})
    dishes = day_menu.build_day_menu("42", cuisine="russian")["dishes"]
    assert (dishes["lunch"]["name"], dishes["lunch"]["note"]) == ("Уха", "")  # не уверены в исправлении — без описания


def test_my_day_weather_shows_fog_now_instead_of_clear(monkeypatch):
    import myday
    today = myday.datetime.now(myday.config.TZ).date().isoformat()
    data = {"daily": {"time": [today], "weathercode": [0], "temperature_2m_min": [1], "temperature_2m_max": [4],
                      "precipitation_probability_max": [0], "precipitation_sum": [0], "windspeed_10m_max": [4]},
            "current": {"weathercode": 0}}  # в прогнозе (до 3 ч) — ясно, свежий запрос — туман
    monkeypatch.setattr(myday, "_vacation_blocks", lambda _cid: {})
    monkeypatch.setattr(myday.store, "get_settings", lambda _cid: {"city": "Alkmaar", "lat": 1, "lon": 1, "cc": "NL"})
    monkeypatch.setattr(myday.weather, "fetch_weather", lambda *_a, **_k: data)
    monkeypatch.setattr(myday.weather, "fetch_current_conditions", lambda *_a: {"weathercode": 45})
    monkeypatch.setattr(myday.store, "learning_is_enabled", lambda _cid: False)
    monkeypatch.setattr(myday, "_daily_literary_quote", lambda _cid: {})
    monkeypatch.setattr(myday, "_rail_works", lambda _cid: [])
    monkeypatch.setattr(myday, "_holidays", lambda _s, _cid=None: [])
    monkeypatch.setattr(myday, "_premiere_of_day", lambda _cid: None)
    text, _entities = myday._build_day_text("42")
    line = next(row for row in text.split("\n") if "Погода" in row)
    assert line.startswith("☁️") and "туман сейчас" in line and "ясно" not in line



def test_my_day_open_rebuilds_weather_older_than_half_an_hour(monkeypatch):
    import asyncio
    import myday
    builds = []
    monkeypatch.setattr(myday, "_build_day_text", lambda _cid, **_k: builds.append(1) or ("Сводка", []))
    monkeypatch.setattr(myday, "_day_menu_kb", lambda _cid=None: None)

    class Bot:
        async def send_chat_action(self, **_k):
            return None

        async def send_message(self, **_k):
            return None

    myday.reset_day_cache("fresh-1")
    asyncio.run(myday.send_plany(Bot(), "fresh-1"))
    asyncio.run(myday.send_plany(Bot(), "fresh-1"))
    assert len(builds) == 1  # свежая сводка — из кэша
    import time
    now = time.time() + 31 * 60
    monkeypatch.setattr(time, "time", lambda: now)
    asyncio.run(myday.send_plany(Bot(), "fresh-1"))
    assert len(builds) == 2  # старше получаса — погода заново


def test_my_day_sees_fog_from_knmi_warning_and_low_visibility(monkeypatch):
    from datetime import timedelta
    import myday
    import meteoalarm
    today = myday.datetime.now(myday.config.TZ)
    data = {"daily": {"time": [today.date().isoformat()], "weathercode": [0], "temperature_2m_min": [1],
                      "temperature_2m_max": [4], "precipitation_probability_max": [0], "precipitation_sum": [0],
                      "windspeed_10m_max": [4]}, "current": {"weathercode": 0}}
    monkeypatch.setattr(myday, "_vacation_blocks", lambda _cid: {})
    monkeypatch.setattr(myday.store, "get_settings", lambda _cid: {"city": "Alkmaar", "lat": 52.6, "lon": 4.7, "cc": "NL"})
    monkeypatch.setattr(myday.weather, "fetch_weather", lambda *_a, **_k: data)
    monkeypatch.setattr(myday.store, "learning_is_enabled", lambda _cid: False)
    monkeypatch.setattr(myday, "_daily_literary_quote", lambda _cid: {})
    monkeypatch.setattr(myday, "_rail_works", lambda _cid: [])
    monkeypatch.setattr(myday, "_holidays", lambda _s, _cid=None: [])
    monkeypatch.setattr(myday, "_premiere_of_day", lambda _cid: None)

    def weather_line():
        text, _entities = myday._build_day_text("42")
        return next(row for row in text.split("\n") if "Погода" in row)

    # Модель видит «ясно», но видимость 300 м — туман.
    monkeypatch.setattr(myday.weather, "fetch_current_conditions", lambda *_a: {"weathercode": 0, "visibility": 300})
    monkeypatch.setattr(meteoalarm, "warnings_for", lambda *_a, **_k: [])
    assert weather_line().startswith("☁️") and "туман сейчас" in weather_line()
    # Код и видимость — «ясно», но действует жёлтый код KNMI о тумане.
    monkeypatch.setattr(myday.weather, "fetch_current_conditions", lambda *_a: {"weathercode": 0, "visibility": 20000})
    monkeypatch.setattr(meteoalarm, "warnings_for", lambda *_a, **_k: [
        {"level": 2, "kind": 4, "level_ru": "жёлтый", "onset": today - timedelta(hours=1), "expires": None}])
    line = weather_line()
    assert line.startswith("☁️") and "туман сейчас" in line and "жёлтый код KNMI" in line
