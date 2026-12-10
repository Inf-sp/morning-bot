import asyncio
import os
from types import SimpleNamespace

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import menu
import recipe_generation
import util
import bot_callbacks


def test_home_meal_time_windows():
    assert recipe_generation._home_meal_for_hour(5) == "dinner"
    assert recipe_generation._home_meal_for_hour(6) == "breakfast"
    assert recipe_generation._home_meal_for_hour(10) == "breakfast"
    assert recipe_generation._home_meal_for_hour(11) == "lunch"
    assert recipe_generation._home_meal_for_hour(15) == "lunch"
    assert recipe_generation._home_meal_for_hour(16) == "dinner"
    assert recipe_generation._home_meal_for_hour(21) == "dinner"


def test_month_recipe_pool_only_uses_current_profile_and_month():
    context = {
        "meal": "breakfast",
        "month": "2026-08",
        "pool_signature": "current-profile",
    }
    profile = {
        "cooking_home_month_pools": {
            "breakfast": {
                "month": "2026-08",
                "signature": "current-profile",
                "ideas": [{"name": "Сырники"}, {"name": "Омлет"}],
            },
        },
    }

    assert [item["name"] for item in recipe_generation._home_month_pool(profile, context)] == [
        "Сырники", "Омлет",
    ]
    assert recipe_generation._home_month_pool(
        profile, {**context, "month": "2026-09"},
    ) == []
    assert recipe_generation._home_month_pool(
        profile, {**context, "pool_signature": "changed-fridge"},
    ) == []


def test_recipe_header_follows_time_of_day():
    for meal, words in (("breakfast", "Завтрак"), ("lunch", "Обед"), ("dinner", "Ужин")):
        text = menu.menu_ui.food_menu({"name": "Шакшука", "cuisine": "mediterranean", "ingredients": ["яйца", "томаты"],
            "steps": [{"text": "Обжарь томаты", "minutes": 5}], "tip": "Посоли в конце."}, meal=meal).text
        assert text.startswith(f"🍳 {words} · ")


def test_old_what_to_cook_button_opens_the_recipe_home():
    assert bot_callbacks._legacy_alias("m_food_gen") == "m_food"


def test_opening_food_serves_the_day_restaurant_card(monkeypatch):
    """Обычное открытие «Готовки» показывает рецепт дня без принудительной пересборки."""
    calls = []

    class Status:
        async def stop(self, delete=True):
            return None

    async def start_inline(*_args, **_kwargs):
        return Status()

    async def send_food_menu(_bot, _cid, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)
    monkeypatch.setattr(bot_callbacks.util.StatusManager, "start_inline", start_inline)
    monkeypatch.setattr(bot_callbacks.menu, "send_food_menu", send_food_menu)
    query = SimpleNamespace(
        data="m_food", message=SimpleNamespace(chat_id="42", message_id=1),
    )
    update = SimpleNamespace(callback_query=query)
    context = SimpleNamespace(bot=object())

    asyncio.run(bot_callbacks.handle(update, context, lambda *_args: None))

    assert calls[0].get("refresh", False) is False


def test_dinner_button_uses_dinner_cache_without_forced_refresh(monkeypatch):
    calls = []

    class Status:
        async def stop(self, delete=True):
            return None

    async def start_inline(*_args, **_kwargs):
        return Status()

    async def send_food_menu(_bot, _cid, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)
    monkeypatch.setattr(bot_callbacks.util.StatusManager, "start_inline", start_inline)
    monkeypatch.setattr(bot_callbacks.menu, "send_food_menu", send_food_menu)
    query = SimpleNamespace(
        data="a_recipe_dinner",
        message=SimpleNamespace(chat_id="42", message_id=1),
    )
    update = SimpleNamespace(callback_query=query)
    context = SimpleNamespace(bot=object())

    asyncio.run(bot_callbacks.handle(update, context, lambda *_args: None))

    assert calls[0]["meal"] == "dinner"
    assert calls[0]["refresh"] is False


def _recipe(name):
    return {"name": name, "minutes": 10, "ingredients": ["яйца"],
            "steps": [{"text": "Взбей яйца", "minutes": 10}], "reason": "Быстро.", "tip": "Посоли."}


def _refresh_with(monkeypatch, llm_name, local_name):
    context = {"meal": "breakfast", "month": "2026-10", "pool_signature": "p", "signature": "s"}
    profile = {
        "cooking_home_ideas": {"breakfast": {"signature": "s", "idea": _recipe("Омлет")}},
        "cooking_home_month_pools": {"breakfast": {
            "month": "2026-10", "signature": "p", "ideas": [_recipe("Сырники"), _recipe("Омлет")],
        }},
    }
    monkeypatch.setattr(recipe_generation, "_home_idea_context", lambda _cid, now=None, cuisine=None: context)
    monkeypatch.setattr(recipe_generation.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(recipe_generation.store, "mutate_profile", lambda *_args: None)
    monkeypatch.setattr(recipe_generation, "_recipe_sources", lambda *_args, **_kw: [])
    monkeypatch.setattr(recipe_generation, "_normalize_home_idea", lambda data, _ctx: dict(data))
    monkeypatch.setattr(recipe_generation.ai, "llm_json", lambda *_args, **_kw: _recipe(llm_name))
    monkeypatch.setattr(recipe_generation, "_home_local_idea", lambda _ctx, avoid=(): _recipe(local_name))
    return recipe_generation.get_cooking_home_idea("42", refresh=True)["name"]


def test_other_recipe_skips_recipes_already_shown_this_month(monkeypatch):
    assert _refresh_with(monkeypatch, llm_name="Сырники", local_name="Гренки") == "Гренки"


def test_other_recipe_never_repeats_current_when_nothing_new(monkeypatch):
    assert _refresh_with(monkeypatch, llm_name="Омлет", local_name="Омлет") == "Сырники"


def test_chosen_cuisine_rejects_recipe_of_another_cuisine(monkeypatch):
    context = {"meal": "breakfast", "month": "2026-10", "pool_signature": "p", "signature": "s"}
    answers = iter([
        {**_recipe("Уэвос ранчерос"), "cuisine": "mexican"},
        {**_recipe("Фриттата"), "cuisine": "italian"},
    ])
    sources_seen = []
    monkeypatch.setattr(recipe_generation, "_home_idea_context", lambda _cid, now=None, cuisine=None: context)
    monkeypatch.setattr(recipe_generation.store, "get_profile", lambda _cid: {})
    monkeypatch.setattr(recipe_generation.store, "mutate_profile", lambda *_args: None)
    monkeypatch.setattr(recipe_generation.config, "SPOONACULAR_API_KEY", "")
    monkeypatch.setattr(recipe_generation, "_recipe_sources", lambda *_a, **_k: [
        {"name": "Breakfast Burrito", "area": "Mexican"}, {"name": "Frittata", "area": "Italian"},
    ])
    monkeypatch.setattr(recipe_generation, "_home_idea_prompt",
                        lambda _ctx, sources=None: sources_seen.append(sources) or "prompt")
    monkeypatch.setattr(recipe_generation, "_normalize_home_idea", lambda data, _ctx: dict(data))
    monkeypatch.setattr(recipe_generation, "_with_recipe_source", lambda idea, _sources: idea)
    monkeypatch.setattr(recipe_generation.ai, "llm_json", lambda *_a, **_k: next(answers))

    idea = recipe_generation.get_cooking_home_idea("42", refresh=True, cuisine="italian")

    assert idea["name"] == "Фриттата" and idea["cuisine"] == "italian"
    assert sources_seen == [[{"name": "Frittata", "area": "Italian"}]]  # мексиканский образец не передан


def test_cuisine_match_is_strict_except_russian_group():
    assert recipe_generation.cuisine_matches("eastern_european", "russian")
    assert not recipe_generation.cuisine_matches("chinese", "japanese")
    assert recipe_generation.cuisine_matches("mexican", "")
    assert not recipe_generation.cuisine_matches("mexican", "italian")


def test_local_fallback_skips_shown_recipes_when_ai_is_down():
    fridge = "яйца, помидоры, сыр, хлеб, рис, курица, лук"
    first = recipe_generation._fallback_leftovers_recipe(fridge, meal="lunch")["name"]
    second = recipe_generation._fallback_leftovers_recipe(fridge, meal="lunch", avoid=[first])["name"]

    assert second != first
    assert recipe_generation._fallback_leftovers_recipe(
        "яйца", meal="lunch", avoid=["Яичная сковорода с овощами", "Омлет"],
    )["name"] == "Яичная сковорода с овощами"


def test_chosen_cuisine_changes_prompt_but_not_day_cache_signature(monkeypatch):
    monkeypatch.setattr(recipe_generation.store, "get_list", lambda *_a: [{"name": "яйца", "on": True}])
    monkeypatch.setattr(recipe_generation.store, "get_profile", lambda _cid: {})
    monkeypatch.setattr(recipe_generation, "_cuisine_context", lambda _cid: "любые")

    base = recipe_generation._home_idea_context("42")
    chosen = recipe_generation._home_idea_context("42", cuisine="italian")

    assert chosen["signature"] == base["signature"]
    assert chosen["cuisine_codes"] == ["italian"] and "Итальянская" in chosen["cuisines"]


def test_source_quantities_are_human_and_servings_dropped():
    norm = recipe_generation._home_natural_ingredient
    assert norm("8.0 яйца") == "8 яйца"
    assert norm("молоко 0.5 стакана") == "молоко ½ стакана"
    assert norm("петрушка 2.0 ст. л.") == "петрушка 2 ст. л."
    assert recipe_generation._tidy_numbers("масло 12.5 г") == "масло 12.5 г"
    idea = recipe_generation._normalize_home_idea(
        {"name": "Crostata", "ingredients": ["мука 200 г", "2.0 порции"]}, {"available": []})
    assert all("порци" not in item for item in idea.get("ingredients") or [])


def test_chosen_cuisine_prompt_asks_for_a_typical_dish():
    rule = recipe_generation._typical_dish_rule("italian", "breakfast")
    assert "типичного блюда" in rule and "Fette biscottate" in rule and "Crostata" not in rule and "завтрак" in rule
    assert "Борщ" in recipe_generation._typical_dish_rule("russian", "lunch")
    assert set(recipe_generation.TYPICAL_DISHES) == {key for key, _ in recipe_generation._cuisine_options()}


def test_recipe_prompt_sends_only_three_short_sources():
    sources = [{"id": str(index), "name": f"Dish {index}", "instructions": "x" * 2000,
                "ingredients": [{"name": "egg", "measure": "2"}]} for index in range(10)]

    block = recipe_generation._recipe_source_prompt_block(sources)

    assert block.count('"source_recipe_id"') == recipe_generation.PROMPT_SOURCES == 3
    assert "x" * (recipe_generation.PROMPT_INSTRUCTIONS_CHARS + 1) not in block
    assert recipe_generation._recipe_source_prompt_block(sources, limit=5).count('"source_recipe_id"') == 5


def _soup_env(monkeypatch, answer, pool=()):
    context = {"meal": "soup", "month": "2026-12", "pool_signature": "p", "signature": "s"}
    profile = {"cooking_home_month_pools": {"soup": {"month": "2026-12", "signature": "p", "ideas": list(pool)}}}
    monkeypatch.setattr(recipe_generation, "_home_idea_context", lambda _cid, now=None, cuisine=None, meal=None: context)
    monkeypatch.setattr(recipe_generation.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(recipe_generation.store, "mutate_profile", lambda *_args: None)
    monkeypatch.setattr(recipe_generation, "get_cached_cooking_home_idea", lambda *_a, **_k: None)
    monkeypatch.setattr(recipe_generation, "_recipe_sources_for_cuisine", lambda *_a, **_k: [])
    monkeypatch.setattr(recipe_generation, "_recipe_sources", lambda *_a, **_k: [])
    monkeypatch.setattr(recipe_generation, "_home_idea_prompt", lambda _ctx, sources=None: "prompt")
    monkeypatch.setattr(recipe_generation, "_normalize_home_idea", lambda data, _ctx: dict(data))
    monkeypatch.setattr(recipe_generation, "_with_recipe_source", lambda idea, _sources: idea)
    monkeypatch.setattr(recipe_generation, "_home_local_idea",
                        lambda _ctx, avoid=(): {**_recipe("Овощной суп"), "cuisine": "international"})

    def llm(*_a, **_k):
        if answer is None:
            raise RuntimeError("down")
        return answer

    monkeypatch.setattr(recipe_generation.ai, "llm_json", llm)


def test_chosen_cuisine_never_falls_back_to_international_template(monkeypatch):
    import pytest
    _soup_env(monkeypatch, answer=None)
    with pytest.raises(recipe_generation.CuisineUnavailable):
        recipe_generation.get_cooking_home_idea("42", cuisine="french", meal="soup")
    _soup_env(monkeypatch, answer={**_recipe("Суп с лапшой"), "cuisine": "international"})
    with pytest.raises(recipe_generation.CuisineUnavailable):
        recipe_generation.get_cooking_home_idea("42", cuisine="french", meal="soup")


def test_chosen_cuisine_falls_back_to_month_recipe_of_that_cuisine(monkeypatch):
    onion = {**_recipe("Луковый суп"), "cuisine": "french"}
    _soup_env(monkeypatch, answer=None, pool=[{**_recipe("Борщ"), "cuisine": "russian"}, onion])
    assert recipe_generation.get_cooking_home_idea("42", cuisine="french", meal="soup")["name"] == "Луковый суп"


def test_without_cuisine_template_still_works(monkeypatch):
    _soup_env(monkeypatch, answer=None)
    assert recipe_generation.get_cooking_home_idea("42", meal="soup")["name"] == "Овощной суп"


def test_french_soup_examples_reach_the_prompt():
    assert "Soupe à l'oignon" in recipe_generation._typical_dish_rule("french", "soup")


def test_mine_unavailable_screen_offers_retry_and_back():
    from ui import menu as menu_ui
    msg = menu_ui.mine_cuisine_unavailable("soup", "french")
    assert "французская кухня" in msg.text and "Международная" not in msg.text
    data = [b.callback_data for row in msg.reply_markup.inline_keyboard for b in row]
    assert data[0] == "food_mine_c_soup_french" and "food_mine_k_soup" in data


def test_local_fallback_respects_chosen_meal(monkeypatch):
    monkeypatch.setattr(recipe_generation, "_normalize_home_idea", lambda data, _ctx: dict(data))
    monkeypatch.setattr(recipe_generation, "_leftovers_candidates", lambda _ing, meal=None: [
        {"name": "Паста с овощами", "time": 20, "ingredients": "паста", "steps": ["Свари"], "chef_tip": "x"}])
    breakfast = recipe_generation._home_local_idea({"meal": "breakfast", "available": ["паста"]})
    assert breakfast["name"] != "Паста с овощами"  # паста на завтрак не проходит
    monkeypatch.setattr(recipe_generation, "_leftovers_candidates", lambda _ing, meal=None: [])
    assert "омлет" not in recipe_generation._home_local_idea({"meal": "dinner", "available": []})["name"].lower()
