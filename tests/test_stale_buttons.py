"""Устаревшие кнопки (рестарт бота, старое сообщение, другое задание) отвечают подсказкой или актуальным экраном,
а не тишиной и не действием над чужими данными."""
import asyncio
import time

import pytest

import ack


@pytest.fixture
def notices(monkeypatch):
    said = []

    async def notice(_bot, _cid, text, **_kwargs):
        said.append(text)
    monkeypatch.setattr(ack, "notice", notice)
    return said


def test_forgotten_list_after_restart_offers_main_menu(monkeypatch):
    import cleanup
    shown = []

    async def show(_bot, _cid, text, reply_markup=None, query=None):
        shown.append((text, reply_markup))
    monkeypatch.setattr(cleanup.rich_delivery, "show", show)
    asyncio.run(cleanup.handle_view_callback(None, "51", "clp:gone:1"))
    text, kb = shown[0]
    assert "устарел" in text and [b.callback_data for row in kb.inline_keyboard for b in row] == ["m_menu"]


def test_changed_list_is_reopened_instead_of_deleting_blindly(monkeypatch, notices):
    import cleanup
    opened = []

    async def open_view(_bot, _cid, ctx, back=None):
        opened.append((ctx, back))
    monkeypatch.setattr(cleanup, "open_view", open_view)
    monkeypatch.setattr(cleanup.store, "get_list_revision", lambda *_a: 2)
    cleanup._views["v1"] = {"ctx": "fridge_items", "revision": 1, "selected_ids": {"a"}, "page": 0,
                            "back": "as_fridge", "created_at": time.time()}
    asyncio.run(cleanup.handle_view_callback(None, "51", "cld:v1"))
    assert opened == [("fridge_items", "as_fridge")] and notices == ["Список изменился — вот актуальный."]
    cleanup._views["v2"] = {"ctx": "fridge_items", "revision": 2, "selected_ids": set(), "page": 0,
                            "back": "as_fridge", "created_at": time.time() - cleanup.VIEW_TTL_SECONDS - 1}
    asyncio.run(cleanup.handle_view_callback(None, "51", "clp:v2:1"))  # просрочен, но известен — актуальный
    assert opened[-1] == ("fridge_items", "as_fridge") and "v2" not in cleanup._views


def test_finished_vacation_buttons_say_so(monkeypatch, notices):
    import settings
    import vacation
    monkeypatch.setattr(vacation, "state", lambda _cid: None)
    for data in ("set_vacx_3", "set_vacd_7", "set_vachome"):
        asyncio.run(settings.handle_callback(None, "52", data))
    assert notices == ["Отпуск уже закончился."] * 3


def test_trainer_buttons_of_another_task_say_it_is_stale(monkeypatch, notices):
    import trainer
    state = {"current": {"_task_id": "new", "exercise_type": "choose_translation"}}
    monkeypatch.setattr(trainer.trainer_session, "get", lambda _cid: state)
    for call in (trainer.pick_option(None, "53", 0, task_id="old"),
                 trainer.request_text_answer(None, "53", task_id="old"),
                 trainer.give_up(None, "53", task_id="old"),
                 trainer.pick_token(None, "53", 0, task_id="old"),
                 trainer.reset_tokens(None, "53", task_id="old"),
                 trainer.next_exercise(None, "53", task_id="old")):
        asyncio.run(call)
    assert notices == ["Задание устарело, подбери новое."] * 6


def test_old_starter_word_set_does_not_change_the_new_one(monkeypatch, notices):
    import dictionary_seed
    state = {"sid": "new1", "items": [{"word": "de kat"}], "selected": [], "page": 0}
    monkeypatch.setattr(dictionary_seed, "_seed_state_get", lambda _cid: state)
    monkeypatch.setattr(dictionary_seed, "_seed_state_set", lambda *_a: pytest.fail("старая подборка изменила новую"))
    asyncio.run(dictionary_seed.seed_toggle(None, "54", "old9_0"))
    asyncio.run(dictionary_seed.seed_page(None, "54", "1"))
    assert notices == ["Подборка устарела. Открой словарь заново."] * 2 and state["selected"] == []


def test_unknown_kitchen_and_settings_buttons_open_their_section(monkeypatch):
    import bot_callbacks
    import menu
    import settings
    opened = []

    async def food(_bot, _cid, **_k):
        opened.append("food")

    async def home(_bot, _cid, _q=None):
        opened.append("settings")
    monkeypatch.setattr(menu, "send_food_menu", food)
    monkeypatch.setattr(settings, "send_home", home)
    route = bot_callbacks._first(bot_callbacks.ROUTES, "as_recipe_old")
    asyncio.run(route.handler(bot_callbacks.Ctx(None, "55", None, "as_recipe_old", None)))
    asyncio.run(settings.handle_callback(None, "55", "setadd_old"))
    assert opened == ["food", "settings"]


def test_dictionary_batch_answer_keeps_its_buttons(monkeypatch):
    import learning_router
    import util
    order = []

    async def clear(_q):
        order.append("clear")

    async def confirm(_bot, _cid):
        order.append("card")
    monkeypatch.setattr(util, "clear_loading", clear)
    monkeypatch.setattr(learning_router.dictionary_import, "confirm_dict_batch", confirm)
    asyncio.run(learning_router.handle_action(None, "56", object(), "dictbatch_add", None))
    assert order == ["clear", "card"]  # кнопки снимаются до ответа, а не с него


def test_same_occasion_again_shows_next_look():
    import wardrobe
    cid = "studio-next"
    wardrobe.store.set_profile(cid, {wardrobe._STUDIO_KEY: {"work": {"date": "x", "looks": [{}, {}]}}})
    assert [wardrobe._studio_next(cid, "work") for _ in range(3)] == [0, 1, 2]  # _studio_page берёт по модулю
    assert wardrobe.store.get_profile(cid)[wardrobe._STUDIO_KEY]["work"]["looks"] == [{}, {}]
