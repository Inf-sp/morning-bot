import asyncio
import os

import pytest
from datetime import date, datetime
from types import SimpleNamespace

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import bot_callbacks
import config
import day_menu
import menu
import recipe_generation
import routing
from ui import menu as menu_ui

NOW = datetime(2026, 10, 9, 9, 0, tzinfo=config.TZ)
_REAL_BASE = day_menu._dish_of_day_base


@pytest.fixture(autouse=True)
def _no_base(monkeypatch):
    """Старые тесты проверяют запасной путь через ИИ: база блюд дня в них пустая."""
    monkeypatch.setattr(day_menu, "_dish_of_day_base", lambda: {})


def _profile(monkeypatch, profile=None, fridge=("яйца", "мука")):
    profile = {} if profile is None else profile

    def mutate(_cid, fn):
        fn(profile)

    monkeypatch.setattr(day_menu.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(day_menu.store, "mutate_profile", mutate)
    monkeypatch.setattr(recipe_generation, "_home_idea_context",
                        lambda _cid, now=None, cuisine=None: {"available": list(fridge)})
    return profile


def _ai(monkeypatch, answer):
    prompts = []

    def fake(prompt, *_a, **_k):
        prompts.append(prompt)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(day_menu.ai, "llm_json", fake)
    return prompts


def test_cuisine_of_the_day_rotates_through_preferences(monkeypatch):
    monkeypatch.setattr(day_menu._settings(), "cuisines", lambda _cid: ["italian", "georgian"])
    first = day_menu.day_cuisine("42", date(2026, 10, 9))
    second = day_menu.day_cuisine("42", date(2026, 10, 10))
    assert {first, second} == {"italian", "georgian"}

    monkeypatch.setattr(day_menu._settings(), "cuisines", lambda _cid: [])
    assert day_menu.day_cuisine("42", date(2026, 10, 9)) in day_menu.CUISINE_INTRO


def test_ai_menu_is_validated_and_saved_with_history(monkeypatch):
    monkeypatch.setattr(day_menu, "home_meals", lambda meals: list(meals))  # правила каждого приёма пищи
    profile = _profile(monkeypatch)
    prompts = _ai(monkeypatch, {
        "breakfast": {"name": "Yogurt con frutta", "note": "йогурт с фруктами."},
        "lunch": {"name": "Pasta al pomodoro", "note": "паста с томатами"},
        "dinner": {"name": "Yogurt con frutta", "note": "дубль — должен замениться"},
    })

    menu_data = day_menu.get_day_menu("42", now=NOW, cuisine="italian")

    dishes = menu_data["dishes"]
    assert {key: dishes["breakfast"][key] for key in ("name", "note")} == {"name": "Yogurt con frutta",
                                                                          "note": "йогурт с фруктами"}
    assert dishes["breakfast"]["minutes"] == 5  # без ответа ИИ — из проверенного словаря
    assert dishes["dinner"]["name"] != "Yogurt con frutta"  # повтор в одном меню заменён типичным блюдом
    assert dishes["dinner"]["name"] in {name for name, _ in recipe_generation.TYPICAL_DISHES["italian"]["dinner"]}
    assert "Итальянская" in prompts[0] and "яйца" not in prompts[0]  # меню дня — из любых продуктов
    assert profile["cooking_day_menu"]["date"] == "2026-10-09"
    assert "Yogurt con frutta" in profile["cooking_day_menu_history"]["names"]
    assert day_menu.get_cached_day_menu("42", now=NOW) == menu_data


def test_menu_without_ai_uses_typical_dishes(monkeypatch):
    monkeypatch.setattr(day_menu, "home_meals", lambda meals: list(meals))  # правила каждого приёма пищи
    _profile(monkeypatch)
    _ai(monkeypatch, RuntimeError("AI down"))

    dishes = day_menu.get_day_menu("42", now=NOW, cuisine="georgian")["dishes"]

    for meal in day_menu.MEALS:
        typical = dict(recipe_generation.TYPICAL_DISHES["georgian"][meal])
        assert dishes[meal]["name"] in typical and dishes[meal]["note"] == typical[dishes[meal]["name"]]


def test_other_menu_does_not_repeat_current_dishes(monkeypatch):
    _profile(monkeypatch)
    _ai(monkeypatch, RuntimeError("AI down"))
    first = day_menu.get_day_menu("42", now=NOW, cuisine="russian")
    second = day_menu.get_day_menu("42", now=NOW, refresh=True, cuisine="russian")

    first_names = {dish["name"] for dish in first["dishes"].values()}
    assert not first_names & {dish["name"] for dish in second["dishes"].values()}


def test_day_menu_screen_shows_dishes_with_short_cooking_and_no_meal_buttons():
    msg = menu_ui.day_menu({"cuisine": "italian", "dishes": {
        "breakfast": {"name": "Crostata", "note": "Песочный пирог с джемом",
                      "how": "Раскатай тесто, выложи джем и запеки 25 минут при 180 °C.", "minutes": 40, "kcal": 380},
        "lunch": {"name": "Pasta al pomodoro", "note": "паста с томатами"},
        "dinner": {"name": "Lasagna", "note": "", "minutes": 90, "kcal": 700,
                   "how": "Сложи слоями листы пасты, рагу и бешамель. Запекай 40 минут при 180 °C."},
    }}, cuisine_label="Итальянская", intro="Свежие продукты и простые сочетания.",
        stats={"tomorrow": "Японская", "favorites": 6})

    assert msg.text == (
        "🇮🇹 Кухня · Итальянская\n\n"
        "Lasagna\n\n"  # одно блюдо дня — ужин; факт под названием
        "Свежие продукты и простые сочетания.\n\n"
        "• Сложи слоями листы пасты, рагу и бешамель.\n• Запекай 40 минут при 180 °C.\n\n"  # шаги — пунктами
        "Завтра — японская кухня · Кулинарное путешествие по 6 кухням мира"
    )
    rows = [[(b.text, b.callback_data) for b in row] for row in msg.reply_markup.inline_keyboard]
    assert rows == [
        [("🥕 Из моих продуктов", "food_mine")],
        [("🍽 Лучшие рестораны", "food_rest")],
        [("🎚️ Настроить продукты", "as_fridge_home"), ("#️⃣ Главная", "m_menu")],
    ]
    # В отпуске дома не готовишь — кнопки «Из моих продуктов» нет.
    away = menu_ui.food_card_kb(show_mine=False).inline_keyboard
    assert "food_mine" not in [b.callback_data for row in away for b in row]


def test_other_menu_picker_lists_cuisines_and_starts_new_day_menu(monkeypatch):
    kb = menu_ui.food_cuisine_kb([("italian", "🍕 Итальянская")]).inline_keyboard
    assert [(row[0].text, row[0].callback_data) for row in kb[:-1]] == [("🍕 Итальянская", "food_go_day_italian")]
    assert kb[-1][0].callback_data == "food_card"

    calls = []

    async def send_food_menu(_bot, cid, **kwargs):
        calls.append((kwargs.get("meal"), kwargs["cuisine"], kwargs["refresh"]))

    async def status_call(call, **_kw):
        return await call(None)

    monkeypatch.setattr(bot_callbacks.menu, "send_food_menu", send_food_menu)
    for data in ("food_go_day_georgian", "food_go_lunch_any"):  # новая кнопка и кнопка старого сообщения
        asyncio.run(bot_callbacks._food_recipe(SimpleNamespace(bot=None, cid="42", data=data, status=status_call)))

    assert calls == [(None, "georgian", True), (None, None, True)]


def test_old_meal_button_builds_recipe_of_that_menu_dish(monkeypatch):
    _profile(monkeypatch, {"cooking_day_menu": {
        "date": datetime.now(config.TZ).date().isoformat(), "cuisine": "italian", "v": day_menu._HOME_MENU_VERSION,
        "dishes": {"breakfast": {"name": "Ricotta e miele", "note": "рикотта"},
                   "lunch": {"name": "Pasta al pomodoro", "note": ""},
                   "dinner": {"name": "Lasagna", "note": ""}},
    }})
    requested, shown = [], []

    def recipe(cid, now=None, refresh=False, cuisine=None, dish=None):
        requested.append((now.hour, cuisine, dish["name"]))
        return {"name": dish["name"], "cuisine": cuisine, "ingredients": ["паста", "томаты"],
                "steps": [{"text": "Свари пасту", "minutes": 10}]}

    class Status:
        async def replace(self, text, **kwargs):
            shown.append((text, kwargs["reply_markup"]))

    monkeypatch.setattr(recipe_generation, "get_cooking_home_idea", recipe)

    asyncio.run(menu.send_food_menu(object(), "42", meal="lunch", status=Status()))

    assert requested == [(13, "italian", "Pasta al pomodoro")]
    text, markup = shown[0]
    assert text.startswith("🇮🇹 Обед · Итальянская кухня\n\nPasta al pomodoro")
    assert [[b.callback_data for b in row] for row in markup.inline_keyboard] == [["as_fridge_home"], ["m_food", "m_menu"]]


def test_recipe_cache_is_reused_only_for_the_same_menu_dish(monkeypatch):
    ready = {"name": "Crostata", "dish": "Crostata", "cuisine": "italian"}
    monkeypatch.setattr(recipe_generation, "_home_idea_context",
                        lambda _cid, now=None, cuisine=None: {"meal": "breakfast", "signature": "s"})
    monkeypatch.setattr(recipe_generation.store, "get_profile", lambda _cid: {})
    monkeypatch.setattr(recipe_generation, "get_cached_cooking_home_idea", lambda *_a, **_k: ready)

    assert recipe_generation.get_cooking_home_idea("42", dish={"name": "Crostata"}) is ready


def test_menu_has_only_chosen_meals_and_matching_buttons(monkeypatch):
    import settings
    _profile(monkeypatch)
    _ai(monkeypatch, RuntimeError("AI down"))
    monkeypatch.setattr(settings, "food_meals", lambda _cid: ["dinner"])
    monkeypatch.setattr(settings, "food_restrictions", lambda _cid: [])

    menu_data = day_menu.get_day_menu("42", now=NOW, cuisine="italian")
    msg = menu_ui.day_menu(menu_data, cuisine_label="Итальянская")

    assert list(menu_data["dishes"]) == ["dinner"]
    assert "Завтрак" not in msg.text and msg.text.startswith("🇮🇹 Кухня · Итальянская")
    assert not any(b.callback_data.startswith("a_recipe_") for row in msg.reply_markup.inline_keyboard for b in row)


def test_ai_how_is_saved_with_a_period_and_old_menu_is_rebuilt(monkeypatch):
    import settings
    _profile(monkeypatch)
    _ai(monkeypatch, {"dinner": {"name": "Shkmeruli", "note": "курица в чесночно-сливочном соусе",
                                 "how": "Обжарь курицу до готовности. Залей чесночными сливками и прогрей 5 минут"}})
    monkeypatch.setattr(settings, "food_meals", lambda _cid: ["dinner"])
    monkeypatch.setattr(settings, "food_restrictions", lambda _cid: [])
    dish = day_menu.build_day_menu("42", now=NOW, cuisine="georgian")["dishes"]["dinner"]
    assert dish["how"].endswith("прогрей 5 минут.")


def test_vegetarian_menu_replaces_meat_dishes(monkeypatch):
    monkeypatch.setattr(day_menu, "home_meals", lambda meals: list(meals))  # правила каждого приёма пищи
    import settings
    _profile(monkeypatch)
    prompts = _ai(monkeypatch, {
        "breakfast": {"name": "Омлет", "note": "пышный омлет на молоке"},
        "lunch": {"name": "Борщ", "note": "свекольный суп на говядине"},
        "dinner": {"name": "Котлеты с пюре", "note": "домашние котлеты"},
    })
    monkeypatch.setattr(settings, "food_meals", lambda _cid: ["breakfast", "lunch", "dinner"])
    monkeypatch.setattr(settings, "food_restrictions", lambda _cid: ["vegetarian"])
    monkeypatch.setattr(settings, "food_restrictions_prompt", lambda _cid: "вегетарианское: без мяса, птицы и рыбы")

    dishes = day_menu.get_day_menu("42", now=NOW, cuisine="russian")["dishes"]

    assert "вегетарианское" in prompts[0]
    assert dishes["breakfast"]["name"] == "Омлет"
    for meal in ("lunch", "dinner"):  # мясо от AI заменено подходящим типичным блюдом
        assert day_menu.fits_restrictions(dishes[meal], ["vegetarian"]), dishes[meal]
    # «Борщ на говядине» от AI отклонён; вегетарианский борщ из списка допустим, котлеты — нет.
    assert dishes["lunch"]["note"] != "свекольный суп на говядине"
    assert dishes["dinner"]["name"] == "Гречка с грибами"


def test_restrictions_are_detected_in_typical_dishes():
    assert not day_menu.fits_restrictions({"name": "Pasta carbonara", "note": "паста с яйцом и гуанчале"}, ["no_pork"])
    assert not day_menu.fits_restrictions({"name": "Хачапури по-аджарски", "note": ""}, ["no_lactose"])
    assert day_menu.fits_restrictions({"name": "Pasta al pomodoro", "note": "паста с томатами"},
                                      ["vegetarian", "no_pork"])


def test_meal_buttons_are_gone_and_all_meals_count(monkeypatch):
    import settings
    saved = {"food_meals": ["dinner"]}  # прежний выбор не учитывается
    resets = []
    monkeypatch.setattr(settings, "get", lambda _cid, key, default=None: saved.get(key, default))
    monkeypatch.setattr(settings, "set_", lambda _cid, key, value: saved.__setitem__(key, value))
    monkeypatch.setattr(settings, "_reset_day_menu", resets.append)
    monkeypatch.setattr(settings, "cuisines", lambda _cid: [])

    async def no_screen(*_a, **_k):
        return None

    monkeypatch.setattr(settings, "send_cuisines", no_screen)
    assert settings.food_meals("42") == ["breakfast", "lunch", "dinner"]
    callbacks = [b.callback_data for row in settings._cuisines_kb("42").inline_keyboard for b in row]
    assert not any(data.startswith("set_foodmeal_") for data in callbacks)
    asyncio.run(settings.handle_callback(None, "42", "set_foodmeal_dinner"))  # старая кнопка — без изменений
    asyncio.run(settings.handle_callback(None, "42", "set_foodrestr_no_lactose"))
    assert settings.food_restrictions_prompt("42") == "без молока, сливок, сыра и других молочных продуктов"
    assert resets == ["42"]


def test_recipe_context_includes_restrictions(monkeypatch):
    import settings
    monkeypatch.setattr(recipe_generation.store, "get_list", lambda *_a: [{"name": "яйца", "on": True}])
    monkeypatch.setattr(recipe_generation.store, "get_profile", lambda _cid: {"diet_prefs": "без острого"})
    monkeypatch.setattr(recipe_generation, "_cuisine_context", lambda _cid: "")
    monkeypatch.setattr(settings, "food_restrictions_prompt", lambda _cid: "без свинины, бекона и ветчины")

    context = recipe_generation._home_idea_context("42")

    assert context["diet_prefs"] == "без острого; без свинины, бекона и ветчины"


def test_menu_dish_recipe_with_original_latin_name_is_accepted():
    idea = {"name": "Ciambellone", "minutes": 50, "ingredients": ["мука", "яйца", "сахар"],
            "steps": [{"text": "Смешай муку с яйцами и сахаром"}], "reason": "к кофе", "tip": "Проверь шпажкой"}

    assert recipe_generation._home_idea_complete(idea)
    assert not recipe_generation._home_idea_complete({**idea, "ingredients": ["flour", "eggs"],
                                                      "steps": [{"text": "Mix"}]})  # ответ не по-русски


def test_menu_dish_never_falls_back_to_an_unrelated_recipe(monkeypatch):
    import pytest
    monkeypatch.setattr(recipe_generation, "_home_idea_context", lambda *_a, **_k: {
        "meal": "breakfast", "signature": "s", "available": ["яйца"], "month": "2026-10", "pool_signature": "p"})
    monkeypatch.setattr(recipe_generation.store, "get_profile", lambda _cid: {})
    monkeypatch.setattr(recipe_generation, "get_cached_cooking_home_idea", lambda *_a, **_k: None)
    monkeypatch.setattr(recipe_generation, "_home_month_pool", lambda *_a: [])
    monkeypatch.setattr(recipe_generation, "_home_idea_prompt", lambda *_a, **_k: "prompt")
    monkeypatch.setattr(recipe_generation.ai, "llm_json", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("AI down")))
    monkeypatch.setattr(recipe_generation, "_home_local_idea", lambda *_a, **_k: pytest.fail("омлет вместо блюда меню"))

    # ИИ не ответил — простой рецепт этого же блюда по его типу (кекс), не чужой омлет и не ошибка.
    idea = recipe_generation.get_cooking_home_idea(
        "42", cuisine="italian", dish={"name": "Ciambellone", "note": "домашний кекс к кофе"})
    assert idea["name"] == "Ciambellone" and any("мука" in item for item in idea["ingredients"])
    omelette = recipe_generation._dish_local_idea({"name": "Кай джиао", "note": "тайский омлет"}, {}, "thai")
    assert omelette["name"] == "Кай джиао" and "яйца 3 шт." in omelette["ingredients"]


def test_mine_recipe_uses_fridge_and_time_of_day(monkeypatch):
    calls, shown = [], []
    monkeypatch.setattr(menu.store, "get_list", lambda *_a: [{"name": "яйца", "on": True}])
    monkeypatch.setattr(day_menu, "get_cached_day_menu", lambda _cid: {"cuisine": "french"})
    monkeypatch.setattr(recipe_generation, "get_cooking_home_idea", lambda cid, now=None, refresh=False, cuisine=None,
                        dish=None: calls.append((refresh, cuisine)) or {"name": "Омлет с сыром", "cuisine": "french", "ingredients": ["яйца", "сыр"],
                     "missing_ingredients": ["зелень"], "steps": [{"text": "Взбей яйца"}]})
    monkeypatch.setattr(recipe_generation, "_home_meal_for_hour", lambda _hour: "dinner")

    class Status:
        async def replace(self, text, **kwargs):
            shown.append((text, kwargs["reply_markup"]))

    asyncio.run(menu.send_mine_recipe(object(), "42", status=Status(), refresh=True))

    text, markup = shown[0]
    # Без выбора кухни — любая (в приоритете своя кулинарная книга); заголовок — по кухне рецепта.
    assert calls == [(True, None)] and text.startswith("🇫🇷 Горячее · Французская кухня")
    assert "Не хватает: зелень" in text
    assert [[b.callback_data for b in row] for row in markup.inline_keyboard] == [
        ["as_fridge_home"], ["food_mine_k_dinner", "m_menu"]]  # «Настроить продукты» и «Назад | Главная»

    # «Другой рецепт» → кухня → новый рецепт из тех же продуктов в этой кухне; чужой код — кухня меню дня.
    kb = menu_ui.food_cuisine_kb([("italian", "🍕 Итальянская")], prefix="food_mine_go_", back="food_mine_card")
    assert [row[0].callback_data for row in kb.inline_keyboard] == ["food_mine_go_italian", "food_mine_card"]
    for data in ("food_mine_pick", "food_mine_card", "food_mine_go_italian", "food_mine_k_soup",
                 "food_mine_pick_soup", "food_mine_card_soup", "food_mine_m_soup_italian"):
        assert routing.resolve_callback_handler(data)["handled"]
    calls.clear()
    asyncio.run(menu.send_mine_recipe(object(), "42", status=Status(), refresh=True, cuisine="italian"))
    asyncio.run(menu.send_mine_recipe(object(), "42", status=Status(), refresh=True, cuisine="<bad>"))
    assert calls == [(True, "italian"), (True, None)]


def test_mine_recipe_with_empty_fridge_offers_to_add_products(monkeypatch):
    sent = []
    monkeypatch.setattr(menu.store, "get_list", lambda *_a: [])

    class Status:
        async def replace(self, text, **kwargs):
            sent.append((text, kwargs["reply_markup"]))

    asyncio.run(menu.send_mine_recipe(object(), "42", status=Status()))
    assert sent[0][0].startswith("🥕 Из моих продуктов")  # любимых нет — отметить их в базовом наборе
    assert sent[0][1].inline_keyboard[0][0].callback_data == "as_fridge_home"


def test_other_menu_keeps_screen_cuisine_and_skips_near_repeats(monkeypatch):
    profile = _profile(monkeypatch)
    prompts = _ai(monkeypatch, {
        "breakfast": {"name": "Crostata", "note": "пирог"},
        "lunch": {"name": "Pasta Carbonara!", "note": "почти тот же обед"},
        "dinner": {"name": "Ossobuco", "note": "тушёная телячья голень"},
    })
    profile["cooking_day_menu"] = {"date": "2026-10-09", "cuisine": "italian", "dishes": {
        "breakfast": {"name": "Crostata"}, "lunch": {"name": "Pasta carbonara"}, "dinner": {"name": "Lasagna"}}}

    menu_data = day_menu.get_day_menu("42", now=NOW, refresh=True)  # кухню не выбирали

    assert menu_data["cuisine"] == "italian"  # та же кухня, что на экране
    names = [dish["name"] for dish in menu_data["dishes"].values()]
    assert "Crostata" not in names and "Pasta Carbonara!" not in names and "Ossobuco" in names
    # Уже показанные блюда не подсказываются примерами, модель просят выйти за список.
    assert "Crostata (" not in prompts[0] and "не из примеров" in prompts[0]
    assert day_menu.is_repeat("Омлет с сыром", ["Омлет"]) and not day_menu.is_repeat("Куриный суп", ["Куриный шашлык"])


def test_same_cuisine_again_and_again_rotates_dishes_without_ai(monkeypatch):
    monkeypatch.setattr(day_menu, "home_meals", lambda meals: list(meals))  # правила каждого приёма пищи
    _profile(monkeypatch)
    _ai(monkeypatch, RuntimeError("AI down"))
    seen = []
    for _ in range(6):  # «Другое меню на сегодня → Русская» шесть раз подряд
        menu_data = day_menu.get_day_menu("42", now=NOW, refresh=True, cuisine="russian")
        seen.append(tuple(dish["name"] for dish in menu_data["dishes"].values()))

    assert all(a != b for a, b in zip(seen, seen[1:]))  # соседние меню не совпадают
    lunches = [menu[1] for menu in seen]
    assert len(set(lunches)) == len(lunches)  # обеды не повторяются, пока список не пройден


def test_fallback_after_full_list_returns_least_recently_shown():
    options = recipe_generation.TYPICAL_DISHES["thai"]["lunch"]
    names = [name for name, _ in options]
    shown = names[::-1]  # первым показан последний в списке — он «самый давний»
    dish = day_menu._fallback_dish("thai", "lunch", NOW.date(), {n.casefold() for n in names}, (), shown)
    assert dish["name"] == names[-1]


def test_fridge_recipe_cache_is_separate_and_follows_menu_cuisine(monkeypatch):
    assert recipe_generation._idea_slot("lunch", None) == "fridge_lunch"
    assert recipe_generation._idea_slot("lunch", {"name": "Борщ"}) == "lunch"

    class Rebuild(Exception):
        pass

    monkeypatch.setattr(recipe_generation, "_home_idea_context", lambda *_a, **_k: {"meal": "lunch", "signature": "s"})
    monkeypatch.setattr(recipe_generation.store, "get_profile", lambda _cid: {})
    monkeypatch.setattr(recipe_generation, "_home_month_pool", lambda *_a: (_ for _ in ()).throw(Rebuild()))
    ready = {"name": "Паста", "cuisine": "italian"}
    asked = []
    monkeypatch.setattr(recipe_generation, "get_cached_cooking_home_idea",
                        lambda _cid, now=None, fridge=False: asked.append(fridge) or ready)

    assert recipe_generation.get_cooking_home_idea("42", cuisine="italian") == ready  # та же кухня — актуальный
    import pytest
    with pytest.raises(Rebuild):  # меню сменилось на русскую — собираем новый рецепт
        recipe_generation.get_cooking_home_idea("42", cuisine="russian")
    assert asked == [True, True]  # «Из моих продуктов» читает только свою ячейку


def test_footer_tells_tomorrows_cuisine():
    assert menu_ui.tomorrow_line("Японская", 2) == "Завтра — японская кухня · Кулинарное путешествие по 2 кухням мира"
    assert menu_ui.tomorrow_line("Японская", 0) == "Завтра — японская кухня · Кулинарное путешествие по всем кухням мира"
    assert menu_ui.tomorrow_line("Французская", 1) == (
        "Любимая кухня одна — французская: добавь ещё в Настройках, и меню будет меняться.")


def test_menu_dish_recipe_survives_other_cuisine_and_missing_tip(monkeypatch):
    import config
    import store
    cid = "dish-relaxed"
    store.set_settings(cid, 52.6, 4.75, "Alkmaar", "Нидерланды", "NL")
    monkeypatch.setattr(recipe_generation, "_recipe_sources", lambda *_a, **_k: [])
    monkeypatch.setattr(recipe_generation.ai, "llm_json", lambda *_a, **_k: {
        "name": "Сыр с зеленью", "cuisine": "european", "minutes": 10, "reason": "", "tip": "",
        "ingredients": ["сулугуни 150 г", "зелень"], "steps": [{"text": "Нарежь сыр", "minutes": 5},
                                                             {"text": "Подай с зеленью", "minutes": 5}]})
    dish = {"name": "Сыр сулугуни с зеленью", "note": ""}
    idea = recipe_generation.get_cooking_home_idea(cid, cuisine="georgian", dish=dish)
    assert idea["name"] == "Сыр сулугуни с зеленью" and idea["cuisine"] == "georgian"



def test_menu_dish_recipe_failure_is_an_honest_message(monkeypatch):
    sent = []
    monkeypatch.setattr(day_menu, "dish_recipe", lambda *_a: (_ for _ in ()).throw(ValueError("not ready")))
    monkeypatch.setattr(day_menu, "get_cached_day_menu", lambda _cid: {"dishes": {"breakfast": {"name": "Менемен"}}})

    class Status:
        async def replace(self, text, **kwargs):
            sent.append((text, kwargs["reply_markup"]))

    asyncio.run(menu.send_food_menu(object(), "42", status=Status(), meal="breakfast"))
    text, markup = sent[0]
    assert "Рецепт «Менемен» сейчас не собрать" in text and "пошло не так" not in text
    assert [[b.callback_data for b in row] for row in markup.inline_keyboard] == [["a_recipe_breakfast"], ["as_fridge_home"], ["m_food", "m_menu"]]


def test_mine_recipe_prefers_own_cookbook_and_works_without_ai(monkeypatch):
    import config
    import store
    cid = "cookbook-1"
    store.set_settings(cid, 52.6, 4.75, "Alkmaar", "Нидерланды", "NL")
    store.set_list(config.FRIDGE_KEY, cid, [
        {"name": "говядина", "cat": "мясо и птица", "on": True, "group": "beef"},
        {"name": "картофель и батат", "cat": "овощи и зелень", "on": True, "group": "potato"}])
    monkeypatch.setattr(recipe_generation, "_recipe_sources", lambda *_a, **_k: [])
    prompts = []

    def no_ai(prompt, *_a, **_k):
        prompts.append(prompt)
        raise RuntimeError("all providers down")

    monkeypatch.setattr(recipe_generation.ai, "llm_json", no_ai)
    monkeypatch.setattr(recipe_generation, "_home_meal_for_hour", lambda _hour: "dinner")
    idea = recipe_generation.get_cooking_home_idea(cid, refresh=True)
    # Кулинарная книга из Notion — в запросе, с говядиной первой; без ИИ — простой рецепт из своих продуктов.
    assert "Тушёная говядина (говядина, картофель" in prompts[0] and "кулинарная книга" in prompts[0]
    assert idea["name"] and idea["ingredients"]
    assert [item["name"] for item in recipe_generation.cookbook_matches(["Курица"], "breakfast")] == []


def test_breakfast_is_light_and_quick(monkeypatch):
    import recipe_generation
    # Завтраки в запасном списке — до 10 минут: без выпечки и теста.
    for cuisine, by_meal in recipe_generation.TYPICAL_DISHES.items():
        for name, _note in by_meal["breakfast"]:
            assert recipe_generation.fits_meal({"name": name}, "breakfast"), (cuisine, name)
    assert not recipe_generation.fits_meal({"name": "Crostata"}, "breakfast")
    assert not recipe_generation.fits_meal({"name": "Хачапури по-аджарски"}, "breakfast")
    assert recipe_generation.fits_meal({"name": "Хачапури по-аджарски"}, "dinner")
    assert recipe_generation._breakfast_minutes(20, "breakfast") == 10
    assert recipe_generation._breakfast_minutes(20, "dinner") == 20
    assert "не дольше 10 минут" in day_menu._prompt("italian", [], [], ("breakfast", "lunch"))


def test_kitchen_fact_is_about_the_dish_of_the_day(monkeypatch):
    saved = {}
    monkeypatch.setattr(day_menu.store, "_load", lambda key: saved if key == day_menu.config.DISH_FACT_KEY else {})
    blini = day_menu.dish_fact("russian", {"name": "Блины"})
    assert blini.startswith("Блины на Масленицу")  # проверенный факт кухни про это блюдо
    roast = day_menu.dish_fact("russian", {"name": "Жаркое в горшочках"})
    assert roast.startswith("Жаркое в горшочках — наследие русской печи")  # проверенный факт о блюде, не про блины
    assert day_menu.dish_fact("japanese", {"name": "Курица терияки"}).startswith("«Терияки» значит")
    assert day_menu.dish_fact("russian", {"name": "Курник"}) == ""  # нет нигде — строки нет
    saved["курник"] = "Курник на Руси пекли на свадьбы."
    assert day_menu.dish_fact("russian", {"name": "Курник"}) == "Курник на Руси пекли на свадьбы."  # факт ИИ


def test_every_dish_of_the_day_has_a_verified_fact():
    for cuisine, dishes in day_menu._dish_of_day_base().items():
        for dish in dishes:
            fact = day_menu._verified_dish_fact(cuisine, dish["name"])
            assert fact and len(fact) <= 160 and fact.endswith("."), dish["name"]


def test_extend_dish_facts_keeps_only_good_facts(monkeypatch):
    stored, tried = {}, []
    monkeypatch.setattr(day_menu.store, "_load", lambda _key: {})
    monkeypatch.setattr(day_menu.store, "mutate_kv", lambda _key, change: stored.update(change({})[0]))
    monkeypatch.setattr(day_menu, "_mark_tried", lambda _key, keys: tried.extend(keys))
    monkeypatch.setattr(day_menu.ai, "llm_json", lambda *_a, **_k: {"dishes": [
        {"name": "Курник", "fact": "Курник на Руси пекли на свадьбы"},
        {"name": "Кулебяка", "fact": "Kulebyaka is a very old Russian pie with fish and rice"}]})
    added = day_menu.extend_dish_facts(dishes=[("Курник", ""), ("Кулебяка", ""), ("Блины", ""), ("Борщ", "")])
    assert added == 1 and stored == {"курник": "Курник на Руси пекли на свадьбы."}
    assert tried == ["кулебяка"]  # латиница — отклонено; «Блины» и «Борщ» не спрашивали: проверенный факт есть


def test_old_skip_in_kitchen_goes_to_the_next_favourite_cuisine(monkeypatch):
    import settings
    monkeypatch.setattr(settings, "cuisines", lambda _cid: ["french", "japanese", "thai"])
    assert day_menu.next_cuisine("42", "french") == "japanese"
    assert day_menu.next_cuisine("42", "thai") == "french"  # по кругу
    assert day_menu.next_cuisine("42", "italian") == "french"  # не из любимых — первая любимая
    for show_mine in (True, False):  # кнопки «Пропустить» нет; старая из истории чата — работает
        assert not any(b.callback_data == "food_skip" for row in menu_ui.food_card_kb(show_mine).inline_keyboard
                       for b in row)
    assert routing.resolve_callback_handler("food_skip")["handled"]


def test_fallback_dishes_get_short_cooking_from_dictionary(monkeypatch):
    saved = {}
    monkeypatch.setattr(day_menu.store, "_load", lambda _key: saved)
    monkeypatch.setattr(day_menu.store, "mutate_kv", lambda _key, fn: saved.update(fn(dict(saved))[0]))
    # Запасное блюдо без ИИ — из проверенного словаря: время, калорийность и приготовление.
    phali = day_menu._with_how({"name": "Пхали", "note": "овощи, грецкие орехи, чеснок"})
    assert (phali["minutes"], phali["kcal"]) == (40, 250) and phali["how"].startswith("Отвари свёклу")
    assert "how" not in day_menu._with_how({"name": "Неизвестное блюдо"})
    _ai(monkeypatch, {"dishes": [{"name": "Блюдо X", "how": "Обжарь лук. Добавь рис", "minutes": 20, "kcal": 400},
                                 {"name": "Чужое", "how": "Не из списка."}]})
    assert day_menu.extend_dish_how(dishes=[("Блюдо X", "")]) == 1  # не из словаря — спрашиваем ИИ
    assert day_menu._with_how({"name": "Блюдо X"})["how"] == "Обжарь лук. Добавь рис."


def test_every_fallback_dish_has_verified_cooking_time_and_kcal():
    names = {name for meals in recipe_generation.TYPICAL_DISHES.values() for items in meals.values()
             for name, _note in items}
    base = day_menu._base_how()
    assert all(day_menu._dish_key(name) in base for name in names)
    assert all(day_menu.short_how(entry["how"]) and day_menu.dish_numbers(entry) == {
        "minutes": entry["minutes"], "kcal": entry["kcal"]} for entry in base.values())


def test_menu_asks_short_cooking_for_dishes_left_without_it(monkeypatch):
    import settings
    saved = {}
    _profile(monkeypatch)
    monkeypatch.setattr(day_menu.store, "_load", lambda _key: saved)
    monkeypatch.setattr(day_menu.store, "mutate_kv", lambda _key, fn: saved.update(fn(dict(saved))[0]))
    monkeypatch.setattr(settings, "food_meals", lambda _cid: ["dinner"])
    monkeypatch.setattr(settings, "food_restrictions", lambda _cid: [])
    answers = iter([{"dinner": {"name": "Kuchmachi"}},  # ИИ меню без how
                    {"dishes": [{"name": "Kuchmachi", "how": "Отвари потроха 40 минут. Обжарь с луком и орехами"}]}])
    monkeypatch.setattr(day_menu.ai, "llm_json", lambda *_a, **_k: next(answers))
    dish = day_menu.build_day_menu("42", now=NOW, cuisine="georgian")["dishes"]["dinner"]
    assert dish["how"] == "Отвари потроха 40 минут. Обжарь с луком и орехами."


def test_short_cooking_is_up_to_four_sentences():
    assert day_menu.short_how("Обжарь лук 5 минут. Добавь рис и залей водой. Вари 15 минут. Посыпь зеленью. "
                              "Подавай горячим") == (
        "Обжарь лук 5 минут. Добавь рис и залей водой. Вари 15 минут. Посыпь зеленью.")  # до четырёх предложений
    assert day_menu.short_how("Запеки 20 минут") == "Запеки 20 минут."
    assert day_menu.short_how("Очень " * 100) == ""


def test_tomorrow_never_repeats_todays_cuisine_after_skip(monkeypatch):
    from datetime import date
    monkeypatch.setattr(day_menu._settings(), "cuisines", lambda _cid: ["italian", "georgian", "japanese"])
    today = date(2026, 11, 28)
    tomorrow = date(2026, 11, 29)
    planned = day_menu.home_cuisine("42", tomorrow)
    skipped_to = day_menu.next_cuisine("42", day_menu.home_cuisine("42", today))
    assert skipped_to == planned  # «Пропустить» сегодня дал завтрашнюю кухню
    assert day_menu.planned_cuisine("42", tomorrow, skipped_to) == day_menu.next_cuisine("42", planned)
    _profile(monkeypatch, {"cooking_day_menu": {"date": today.isoformat(), "cuisine": skipped_to}})
    import vacation
    monkeypatch.setattr(vacation, "cuisine", lambda _cid: "")
    assert day_menu.day_cuisine("42", tomorrow) != skipped_to


def test_dish_name_has_no_description_in_brackets():
    assert day_menu.dish_name("Чакапули (баранина с тархуном и ткемали)") == "Чакапули"
    msg = menu_ui.day_menu({"cuisine": "georgian", "dishes": {
        "breakfast": {"name": "Лаваш с сыром (горячий лаваш с сулугуни)", "note": "горячий лаваш с сулугуни"}}},
        cuisine_label="Грузинская")
    assert "\n\nЛаваш с сыром" in msg.text and "(" not in msg.text  # одно блюдо — завтрак, если другого нет


def test_dish_numbers_keep_only_plausible_minutes_and_kcal():
    assert day_menu.dish_numbers({"minutes": "15", "kcal": 320.4}) == {"minutes": 15, "kcal": 320}
    assert day_menu.dish_numbers({"minutes": 0, "kcal": 99999}) == {}


def test_mine_offers_what_to_cook_and_passes_the_choice(monkeypatch):
    kb = menu_ui.mine_kinds_kb()
    assert [row[0].text for row in kb.inline_keyboard[:-2]] == ["Завтрак", "Горячее", "Суп", "Салат или закуска", "Выпечка", "Десерт"]
    assert kb.inline_keyboard[-2][0].callback_data == "as_fridge_home"
    assert kb.inline_keyboard[-1][0].callback_data == "food_card"
    calls, shown = [], []
    monkeypatch.setattr(menu.store, "get_list", lambda *_a: [{"name": "яйца", "on": True}])
    monkeypatch.setattr(recipe_generation, "get_cooking_home_idea",
                        lambda cid, now=None, refresh=False, cuisine=None, dish=None, meal=None: calls.append(meal) or {
                            "name": "Шарлотка", "cuisine": "russian", "ingredients": ["мука", "яблоки"],
                            "steps": [{"text": "Испеки пирог"}]})

    class Status:
        async def replace(self, text, **kwargs):
            shown.append((text, kwargs["reply_markup"]))

    asyncio.run(menu.send_mine_recipe(object(), "42", status=Status(), meal="baking"))
    text, markup = shown[0]
    assert calls == ["baking"] and text.startswith("🇷🇺 Выпечка · Русская кухня")
    assert markup.inline_keyboard[-1][0].callback_data == "food_mine_k_baking"  # «Назад» — выбор кухни для выпечки
    assert "выпечку" in recipe_generation._HOME_MEAL_LABELS["baking"]


def test_dish_of_day_cooking_is_never_longer_than_four_sentences():
    long_how = ("Очисти рыбу и посоли. Обжарь по 4 минуты с каждой стороны. Влей соус терияки и туши 2 минуты. "
                "Сбрызни лимонным соком. Подавай с рисом.")
    msg = menu_ui.day_menu({"cuisine": "japanese", "dishes": {
        "dinner": {"name": "Кабаяки", "how": long_how, "minutes": 12, "kcal": 400}}}, cuisine_label="Японская")
    assert "Сбрызни лимонным соком." in msg.text and "Подавай с рисом" not in msg.text  # до четырёх предложений


def test_baking_and_soup_must_really_be_baking_and_soup():
    assert not recipe_generation.fits_meal({"name": "Роллы с лососем и тунцом"}, "baking")
    assert recipe_generation.fits_meal({"name": "Шарлотка с яблоками"}, "baking")
    assert recipe_generation.fits_meal({"name": "Крем-суп из тыквы"}, "soup")
    assert not recipe_generation.fits_meal({"name": "Салат с тунцом"}, "soup")
    local = recipe_generation._home_local_idea({"meal": "baking", "available": ["рис", "лосось"]})
    assert recipe_generation.fits_meal(local, "baking")
    prompt = recipe_generation._home_idea_prompt({"meal": "baking", "available": ["мука"], "has_fridge": True,
                                                  "cuisines": "японская"})
    assert prompt.startswith("Сейчас нужна ВЫПЕЧКА.") and "Кухня — любая" in prompt and "японская" not in prompt


def test_snack_is_a_light_dish_not_a_main_course():
    for name in ("Брускетты с томатами", "Хумус с паприкой", "Рулетики из баклажанов", "Гёдза"):
        assert recipe_generation.fits_meal({"name": name}, "snack"), name
    for name in ("Плов с бараниной", "Борщ", "Шарлотка", "Паста карбонара"):
        assert not recipe_generation.fits_meal({"name": name}, "snack"), name
    local = recipe_generation._home_local_idea({"meal": "snack", "available": ["рис"]})
    assert recipe_generation.fits_meal(local, "snack")


def test_dish_name_is_russian_with_latin_original_in_brackets(monkeypatch):
    monkeypatch.setattr(day_menu, "home_meals", lambda meals: list(meals))  # правила каждого приёма пищи
    import settings
    _profile(monkeypatch)
    monkeypatch.setattr(settings, "food_meals", lambda _cid: ["lunch", "dinner"])
    monkeypatch.setattr(settings, "food_restrictions", lambda _cid: [])
    _ai(monkeypatch, {"dinner": {"name": "Курица терияки", "original": "Tori no teriyaki", "how": "Обжарь курицу",
                                 "minutes": 25, "kcal": 440},
                      "lunch": {"name": "鶏の照り焼き", "original": "", "how": "Обжарь"}})
    menu_data = day_menu.build_day_menu("42", now=NOW, cuisine="japanese")
    assert menu_data["dishes"]["dinner"]["original"] == "Tori no teriyaki"
    assert menu_data["dishes"]["lunch"]["name"] != "鶏の照り焼き"  # без русского названия — запасное блюдо
    msg = menu_ui.day_menu(menu_data, cuisine_label="Японская")
    assert "Курица терияки (Tori no teriyaki):" in msg.text


def test_saved_recipe_of_wrong_kind_is_not_shown_again(monkeypatch):
    context = {"meal": "baking", "signature": "s"}
    rolls = {"name": "Роллы с лососем и тунцом", "minutes": 25, "ingredients": ["рис 200 г"],
             "steps": [{"text": "Свари рис"}], "reason": "x", "tip": "y"}
    monkeypatch.setattr(recipe_generation, "_home_idea_context", lambda _cid, now=None, cuisine=None, meal=None: context)
    monkeypatch.setattr(recipe_generation.store, "get_profile", lambda _cid: {"cooking_home_ideas": {
        recipe_generation._idea_slot("baking", False): {"signature": "s", "idea": rolls}}})
    monkeypatch.setattr(recipe_generation, "_normalize_home_idea", lambda idea, _context: idea)
    assert recipe_generation.get_cached_cooking_home_idea("42", fridge=True, meal="baking") is None


def test_home_menu_asks_ai_for_the_dish_of_day_only(monkeypatch):
    import settings
    _profile(monkeypatch)
    prompts = []
    monkeypatch.setattr(day_menu.ai, "llm_json", lambda prompt, *_a, **_k: prompts.append(prompt) or {
        "dinner": {"name": "Курица терияки", "how": "Обжарь курицу", "minutes": 25, "kcal": 440}})
    monkeypatch.setattr(settings, "food_meals", lambda _cid: ["breakfast", "lunch", "dinner"])
    monkeypatch.setattr(settings, "food_restrictions", lambda _cid: [])
    menu_data = day_menu.build_day_menu("42", now=NOW, cuisine="japanese")
    assert list(menu_data["dishes"]) == ["dinner"] and '"breakfast"' not in prompts[0]
    assert day_menu.home_meals(["breakfast", "lunch"]) == ["lunch"] and day_menu.home_meals(["breakfast"]) == ["breakfast"]


def test_dish_of_day_base_is_clean_for_every_cuisine():
    import re as _re
    import settings
    base = _REAL_BASE()
    names = set()
    for cuisine, _label in settings.CUISINE_OPTIONS:
        dishes = base[cuisine]
        assert sum("dinner" in d["meals"] for d in dishes) >= 14 and sum("breakfast" in d["meals"] for d in dishes) >= 5
        for dish in dishes:
            name = dish["name"]
            assert _re.fullmatch(r"[А-ЯЁа-яё][А-ЯЁа-яё\s-]*", name), name  # только русские буквы: без «Бурі»
            assert not dish["original"] or _re.fullmatch(r"[A-Za-zÀ-ÿĀ-ž\s'’-]+", dish["original"]), name
            assert day_menu.short_how(dish["how"]) == dish["how"], name  # до 4 предложений и 480 символов
            assert day_menu.dish_numbers(dish) == {"minutes": dish["minutes"], "kcal": dish["kcal"]}, name
            assert "breakfast" not in dish["meals"] or (dish["minutes"] <= 10
                                                         and recipe_generation.fits_meal(dish, "breakfast")), name
            assert (cuisine, name.casefold()) not in names, name
            names.add((cuisine, name.casefold()))


def test_home_dish_of_day_comes_from_base_without_ai(monkeypatch):
    import settings
    monkeypatch.setattr(day_menu, "_dish_of_day_base", _REAL_BASE)
    from datetime import timedelta
    _profile(monkeypatch)
    monkeypatch.setattr(day_menu.ai, "llm_json", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("ИИ не нужен")))
    monkeypatch.setattr(settings, "food_meals", lambda _cid: ["dinner"])
    monkeypatch.setattr(settings, "food_restrictions", lambda _cid: [])
    first = day_menu.build_day_menu("42", now=NOW, cuisine="japanese")["dishes"]["dinner"]
    second = day_menu.build_day_menu("42", now=NOW + timedelta(days=1), cuisine="japanese")["dishes"]["dinner"]
    assert first["original"] and first["how"] and first["minutes"] and first["name"] != second["name"]
    monkeypatch.setattr(settings, "food_restrictions", lambda _cid: ["vegetarian"])
    veg = day_menu.build_day_menu("42", now=NOW, cuisine="georgian")["dishes"]["dinner"]
    assert day_menu.fits_restrictions({"name": veg["name"], "note": veg["how"]}, ["vegetarian"])


def test_ai_dish_name_with_foreign_letters_is_rejected():
    assert day_menu._ai_name_ok("Курица терияки") and day_menu._ai_name_ok("Pasta carbonara")
    assert not day_menu._ai_name_ok("Бурі в соусе терияки") and not day_menu._ai_name_ok("Бурi в соусе")
    assert not day_menu._ai_name_ok("鶏の照り焼き")


def test_mine_recipe_buttons_say_what_they_do():
    rows = [[(b.text, b.callback_data) for b in row] for row in menu_ui.mine_recipe_kb("baking", "").inline_keyboard]
    # Финальный экран — «Настроить продукты» и «Назад | Главная»: другой рецепт и кухня — через «Назад».
    assert [[data for _text, data in row] for row in rows] == [["as_fridge_home"], ["food_mine_k_baking", "m_menu"]]
    assert menu_ui.mine_recipe_kb().inline_keyboard[-1][0].callback_data == "food_mine"
    for row in (*menu_ui.mine_recipe_kb("soup", "georgian").inline_keyboard, *menu_ui.mine_recipe_kb().inline_keyboard):
        for button in row:
            assert routing.resolve_callback_handler(button.callback_data)["handled"], button.callback_data
    for data in ("food_mine_pick_soup_georgian", "food_mine_card_soup_georgian", "food_mine_card_soup",
                 "food_mine_m_soup_any"):
        assert routing.resolve_callback_handler(data)["handled"], data


def test_mine_kinds_are_dish_types_and_dessert_is_really_dessert():
    labels = [row[0].text for row in menu_ui.mine_kinds_kb().inline_keyboard[:-2]]
    assert labels == ["Завтрак", "Горячее", "Суп", "Салат или закуска", "Выпечка", "Десерт"]
    fits = recipe_generation.fits_meal
    assert fits({"name": "Печёные яблоки с мёдом"}, "dessert") and fits({"name": "Панна-котта"}, "dessert")
    assert not fits({"name": "Свинина с яблоками"}, "dessert") and not fits({"name": "Плов"}, "dessert")
    assert not fits({"name": "Куриная печень"}, "dessert")
    assert recipe_generation.fits_meal(recipe_generation._KIND_LOCAL["dessert"], "dessert")
    for data in ("food_mine_k_dessert", "food_mine_k_lunch", "food_mine_m_dessert_any"):
        assert routing.resolve_callback_handler(data)["handled"], data
    fridge = menu_ui.food_menu({"name": "Плов", "cuisine": "russian"}, meal="dinner", from_fridge=True)
    day = menu_ui.food_menu({"name": "Плов", "cuisine": "russian"}, meal="dinner")
    assert fridge.text.startswith("🇷🇺 Горячее") and day.text.startswith("🇷🇺 Ужин")


def test_rejected_dish_how_and_cuisine_facts_are_not_asked_again_for_a_week(monkeypatch):
    saved = {}
    monkeypatch.setattr(day_menu.store, "_load", lambda key: saved.get(key))
    monkeypatch.setattr(day_menu.store, "mutate_kv",
                        lambda key, fn: saved.__setitem__(key, fn(saved.get(key))[0]))
    prompts = _ai(monkeypatch, {"dishes": [{"name": "Блюдо Y", "how": "Cook it well."}]})  # не по-русски — отклонено
    assert day_menu.extend_dish_how(dishes=[("Блюдо Y", "")]) == 0 and len(prompts) == 1
    assert day_menu.extend_dish_how(dishes=[("Блюдо Y", "")]) == 0 and len(prompts) == 1  # неделю не спрашиваем
    week_later = day_menu.time.time() + 8 * 86400
    monkeypatch.setattr(day_menu.time, "time", lambda: week_later)
    day_menu.extend_dish_how(dishes=[("Блюдо Y", "")])
    assert len(prompts) == 2  # через неделю — снова
    assert day_menu._with_how({"name": "Блюдо Y"}).get("how") is None

    cuisine = next(iter(day_menu._base_facts()))
    prompts = _ai(monkeypatch, {"facts": ["Only English here."]})
    assert day_menu.extend_cuisine_facts(cuisine) == 0 and len(prompts) == 1
    assert day_menu.extend_cuisine_facts(cuisine) == 0 and len(prompts) == 1


def test_shared_dish_builds_run_once_per_night_not_per_user(monkeypatch):
    import settings
    calls = []
    monkeypatch.setattr(day_menu, "_SHARED_DONE", {})
    monkeypatch.setattr(day_menu, "get_day_menu", lambda _cid, now=None: {"cuisine": "georgian", "dishes": {}})
    monkeypatch.setattr(settings, "cuisines", lambda _cid: [])
    monkeypatch.setattr(day_menu, "extend_cuisine_facts", lambda cuisine: calls.append(("facts", cuisine)) or 0)
    monkeypatch.setattr(day_menu, "extend_dish_how", lambda *_a, **_k: calls.append("how") or 0)
    for cid in ("1", "2", "3"):
        day_menu.warm_day_menu(cid)
    assert calls.count("how") == 1 and len([call for call in calls if call != "how"]) <= 1


def test_menu_dish_template_recipe_is_kept_for_two_hours(monkeypatch):
    import store
    cid = "dish-template"
    store.set_settings(cid, 52.6, 4.75, "Alkmaar", "Нидерланды", "NL")
    asked = []
    monkeypatch.setattr(recipe_generation, "_recipe_sources", lambda *_a, **_k: [])

    def down(*_a, **_k):
        asked.append(1)
        raise RuntimeError("all providers down")

    monkeypatch.setattr(recipe_generation.ai, "llm_json", down)
    dish = {"name": "Омлет с сыром", "note": "яйца, сыр"}
    idea = recipe_generation.get_cooking_home_idea(cid, cuisine="french", dish=dish)
    assert idea.get("code_fallback") and len(asked) == 1
    assert recipe_generation.get_cooking_home_idea(cid, cuisine="french", dish=dish)["name"] == "Омлет с сыром"
    assert len(asked) == 1  # шаблон из кэша — цепочка ИИ не гоняется на каждое нажатие
    later = recipe_generation.time.time() + 2 * 3600 + 1
    monkeypatch.setattr(recipe_generation.time, "time", lambda: later)
    recipe_generation.get_cooking_home_idea(cid, cuisine="french", dish=dish)
    assert len(asked) == 2  # через 2 часа — снова ИИ


def test_mine_button_replaces_screen_with_explanation_and_kinds(monkeypatch):
    import asyncio
    import menu
    import fridge_model

    class Message:
        def __init__(self):
            self.edits = []

        async def edit_text(self, text, **kwargs):
            self.edits.append((text, kwargs))

    class Bot:
        async def send_message(self, **_kwargs):
            raise AssertionError("«Из моих продуктов» меняет экран на месте")

    monkeypatch.setattr(fridge_model, "_fridge_available", lambda _items: True)
    message = Message()
    asyncio.run(menu.send_mine_intro(Bot(), "42", q=type("Q", (), {"message": message})()))
    text, kwargs = message.edits[0]
    assert text.startswith("🥕 Из моих продуктов\n\n") and "Выбери, что хочешь приготовить, затем кухню." in text
    rows = kwargs["reply_markup"].inline_keyboard
    assert rows[0][0].callback_data.startswith("food_mine_k_")
    assert rows[-1][0].callback_data == "food_card"



def test_ingredients_are_one_comma_line_and_to_taste_is_kept():
    import recipe_generation
    text = menu_ui.food_menu({"cuisine": "thai", "name": "Том-ям", "ingredients": ["курица 200 г", "лайм 1 шт."],
                              "steps": ["Свари суп."]}, meal="soup", from_fridge=True).text
    assert "Ингредиенты: курица 200 г, лайм 1 шт.\n" in text and "• курица" not in text
    assert recipe_generation._home_natural_ingredient("соль по вкусу") == "соль по вкусу"
    assert recipe_generation._home_natural_ingredient("соль и перец по вкусу") == "соль и перец по вкусу"



def test_mine_kind_opens_cuisine_choice_before_recipe(monkeypatch):
    import asyncio
    import menu
    import fridge_model
    import routing

    class Message:
        def __init__(self):
            self.edits = []

        async def edit_text(self, text, **kwargs):
            self.edits.append((text, kwargs))

    monkeypatch.setattr(fridge_model, "_fridge_available", lambda _items: True)
    message = Message()
    asyncio.run(menu.send_mine_cuisines(None, "42", "soup", q=type("Q", (), {"message": message})()))
    text, kwargs = message.edits[0]
    assert text.startswith("🥕 Из моих продуктов · Суп\n\nКакой страны кухню хочешь?")
    rows = kwargs["reply_markup"].inline_keyboard
    assert (rows[0][0].text, rows[0][0].callback_data) == ("Любая кухня", "food_mine_c_soup_any")
    assert rows[1][0].callback_data == "food_mine_c_soup_italian"
    assert rows[-1][0].callback_data == "food_mine"  # «Назад» — снова выбор вида блюда
    assert routing.resolve_callback_handler("food_mine_c_soup_thai")["handled"]


def test_seasonings_collapse_to_salt_and_pepper_to_taste():
    from ui.food import ingredient_items
    assert ingredient_items(["курица 200 г", "соль 1 ч. л.", "перец черный", "паприка", "перец чили 1 шт.",
                             "болгарский перец", "хмели-сунели", "лавровый лист"]) == [
        "курица 200 г", "перец чили 1 шт.", "болгарский перец", "соль и перец по вкусу"]
    assert ingredient_items(["рикотта", "мёд"]) == ["рикотта", "мёд"]  # приправ нет — строки «по вкусу» нет


def test_dish_of_the_day_shows_ingredients_then_steps():
    import menu
    for cuisine, dishes in day_menu._dish_of_day_base().items():
        for dish in dishes:
            assert day_menu.dish_ingredients(cuisine, dish), dish["name"]
    text = menu._day_menu_message({"cuisine": "russian", "dishes": {"dinner": {
        "name": "Жаркое в горшочках", "how": "Обжарь говядину. Запекай 1 час."}}}).text
    assert text.index("Жаркое в горшочках\n\n") < text.index("\n\nИнгредиенты:")
    assert ("\n\nИнгредиенты: говядина, картофель, лук, морковь, бульон, сметана, "
            "соль и перец по вкусу\n\nПриготовление:\n• Обжарь говядину.\n• Запекай 1 час.") in text


def test_dish_fact_goes_under_the_name_without_repeating_it_or_a_colon():
    msg = menu_ui.day_menu({"cuisine": "russian", "dishes": {"dinner": {
        "name": "Жаркое в горшочках", "how": "Обжарь говядину.", "ingredients": ["говядина", "картофель"]}}},
        cuisine_label="Русская",
        intro="Жаркое в горшочках — наследие русской печи: в глиняной посуде мясо часами томилось в её жару.")
    assert msg.text.startswith(
        "🇷🇺 Кухня · Русская\n\nЖаркое в горшочках\n\n"
        "Это наследие русской печи. В глиняной посуде мясо часами томилось в её жару.\n\nИнгредиенты:")
    assert msg.text.count("Жаркое в горшочках") == 1
    assert menu_ui._fact_without_name("Блины пекли на Масленицу.", "Блины") == "Блины пекли на Масленицу."


def test_fallback_dish_never_breaks_restriction(monkeypatch):
    monkeypatch.setattr(day_menu, "TYPICAL_DISHES", {
        "x": {"dinner": (("Свинина гриль", "свинина"),)},
        "y": {"dinner": (("Овощное рагу", "овощи"),)},
    })
    monkeypatch.setattr(day_menu, "_with_how", lambda dish: dish)
    monkeypatch.setattr(day_menu, "_RESTRICTION_MARKERS", {"no_pork": ("свинин",)})
    dish = day_menu._fallback_dish("x", "dinner", NOW.date(), set(), ("no_pork",))
    assert dish["name"] == "Овощное рагу"
