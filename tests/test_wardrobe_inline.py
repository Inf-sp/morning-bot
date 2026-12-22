import asyncio
import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import ai
import wardrobe
import wardrobe_router
import bot_callbacks
import util
from fakes import RecordingBot


def _labels(markup):
    return [[button.text for button in row] for row in markup.inline_keyboard]


def test_empty_wardrobe_explains_how_to_fill_it():
    bot = RecordingBot()

    asyncio.run(wardrobe.send_home(bot, "pytest-wardrobe-inline"))

    assert bot.message["text"] == (
        "🧶 Гардероб\n\n"
        "Добавь вещи один раз — дальше я буду собирать образ за тебя.\n\n"
        "Пришли список всей своей одежды одним сообщением. Я сам разложу всё по шкафу."
    )
    assert bot.message["reply_markup"] is not None
    assert _labels(bot.message["reply_markup"]) == [
        ["✅ Добавить вещи"],
        ["#️⃣ Главная"],
    ]


def test_loading_indicator_is_one_vertical_inline_button(monkeypatch):
    class Query:
        markup = None

        async def edit_message_reply_markup(self, **kwargs):
            self.markup = kwargs["reply_markup"]

    monkeypatch.setattr(util, "loading_phrase", lambda: "🔍 Ищу нужную информацию…")
    query = Query()

    asyncio.run(util.ack_loading(query))

    assert len(query.markup.inline_keyboard) == 1
    assert len(query.markup.inline_keyboard[0]) == 1
    assert query.markup.inline_keyboard[0][0].text == "🔍 Ищу нужную информацию…"


def test_preserved_inline_status_changes_only_loading_button():
    class Message:
        def __init__(self):
            self.text_edits = []
            self.markup_edits = []

        async def edit_text(self, text, **kwargs):
            self.text_edits.append((text, kwargs))

        async def edit_reply_markup(self, **kwargs):
            self.markup_edits.append(kwargs["reply_markup"])

    class Query:
        message = Message()

    status = asyncio.run(util.StatusManager.start_inline(
        Query(), stages=((0, "⏳ Ищу..."),), preserve_message=True))
    assert Query.message.text_edits == []
    assert len(Query.message.markup_edits) == 1
    assert len(Query.message.markup_edits[0].inline_keyboard) == 1
    assert len(Query.message.markup_edits[0].inline_keyboard[0]) == 1

    asyncio.run(status.replace("Готовая карточка", reply_markup="final-kb"))

    assert Query.message.text_edits == [("Готовая карточка", {"reply_markup": "final-kb"})]
    assert len(Query.message.markup_edits) == 1


def test_inline_status_does_not_duplicate_loading_text_and_button():
    class Message:
        def __init__(self):
            self.text_edits = []
            self.markup_edits = []

        async def edit_text(self, text, **kwargs):
            self.text_edits.append((text, kwargs))

        async def edit_reply_markup(self, **kwargs):
            self.markup_edits.append(kwargs["reply_markup"])

    class Query:
        message = Message()

    status = asyncio.run(util.StatusManager.start_inline(
        Query(), stages=((0, "🔍 Подбираю разбор..."),), preserve_message=False))

    assert Query.message.text_edits == []
    assert _labels(Query.message.markup_edits[0]) == [["🔍 Подбираю разбор..."]]

    asyncio.run(status.replace("Готовая карточка", reply_markup="final-kb"))

    assert Query.message.text_edits == [("Готовая карточка", {"reply_markup": "final-kb"})]


def test_inline_status_progresses_through_all_waiting_stages():
    class Message:
        def __init__(self):
            self.markup_edits = []

        async def edit_reply_markup(self, **kwargs):
            self.markup_edits.append(kwargs["reply_markup"])

    class Query:
        message = Message()

    async def run_status():
        status = await util.StatusManager.start_inline(
            Query(),
            stages=(
                (0, "🕵️ Ищу загадку..."),
                (0, "📖 Проверяю текст..."),
                (0, "🧩 Собираю загадку..."),
            ),
            preserve_message=True,
        )
        await asyncio.sleep(0.01)
        await status.stop(delete=False)

    asyncio.run(run_status())

    assert [
        markup.inline_keyboard[0][0].text if markup is not None else None
        for markup in Query.message.markup_edits
    ] == [
        "🕵️ Ищу загадку...",
        "📖 Проверяю текст...",
        "🧩 Собираю загадку...",
        None,
    ]


def test_text_status_updates_its_message_without_an_inline_loading_button():
    class Message:
        def __init__(self):
            self.text_edits = []
            self.markup_edits = []

        async def edit_text(self, text, **kwargs):
            self.text_edits.append((text, kwargs))

        async def edit_reply_markup(self, **kwargs):
            self.markup_edits.append(kwargs["reply_markup"])

    class Bot:
        def __init__(self):
            self.message = Message()

        async def send_message(self, **_kwargs):
            return self.message

    async def run_status():
        bot = Bot()
        status = await util.StatusManager.start(
            bot, "42", stages=((0, "⏳ Подбираю перевод..."), (0, "🔍 Подбираю разбор...")),
        )
        await asyncio.sleep(0.01)
        await status.stop(delete=False)
        return bot.message

    message = asyncio.run(run_status())

    assert message.text_edits == [("🔍 Подбираю разбор...", {})]
    assert message.markup_edits == []


def test_preserved_inline_status_sends_ready_result_as_new_message():
    sent = []

    class Message:
        reply_markup = "old-kb"
        text_edits = []
        markup_edits = []

        async def edit_text(self, text, **kwargs):
            self.text_edits.append((text, kwargs))

        async def edit_reply_markup(self, **kwargs):
            self.markup_edits.append(kwargs["reply_markup"])

    class Query:
        message = Message()

    status = asyncio.run(util.StatusManager.start_inline(
        Query(), bot=RecordingBot(sent), cid="42", stages=((0, "⏳ Ищу..."),), preserve_message=True))
    asyncio.run(status.replace("Готовая карточка", reply_markup="final-kb"))

    assert sent == [{"chat_id": "42", "text": "Готовая карточка", "reply_markup": "final-kb"}]
    assert Query.message.text_edits == []
    assert Query.message.markup_edits[-1] == "old-kb"


def test_inline_status_does_not_send_duplicate_after_uncertain_edit():
    sent = []

    class Message:
        reply_markup = "old-kb"

        def __init__(self):
            self.text_edits = []

        async def edit_text(self, text, **kwargs):
            self.text_edits.append((text, kwargs))
            if len(self.text_edits) == 2:
                raise TimeoutError("Telegram response was lost after the edit")

        async def edit_reply_markup(self, **kwargs):
            pass

    class Query:
        message = Message()

    status = asyncio.run(util.StatusManager.start_inline(
        Query(), bot=RecordingBot(sent), cid="42", stages=((0, "⏳ Ищу..."),), preserve_message=False))
    asyncio.run(status.replace("Готовая карточка", reply_markup="final-kb"))

    assert sent == []
    assert status._finalized is True


def test_cached_home_edits_once_without_loading_message(monkeypatch):
    cached = {
        "date": wardrobe._day_key(),
        "text": "cached",
        "look_data": {
            "items": [{"name": "Белая футболка"}, {"name": "Синие брюки"}, {"name": "Белые кеды"}],
            "reasons": ["Светлый верх поддерживает обувь"],
            "style_tip": "Заправь футболку только спереди",
            "final_text": "ничего добавлять не нужно",
        },
    }
    monkeypatch.setattr(wardrobe, "_get_cached_look", lambda _cid: cached)

    class Message:
        edits = []

        async def edit_text(self, *args, **kwargs):
            self.edits.append((args, kwargs))

    class Query:
        message = Message()

    class Bot:
        sends = []

        async def send_message(self, **kwargs):
            self.sends.append(kwargs)

    q = Query()
    bot = Bot()
    asyncio.run(wardrobe.send_home(bot, "cached-fast", q=q))

    assert len(q.message.edits) == 1
    assert "Модный ребус" not in q.message.edits[0][0][0]
    assert bot.sends == []


def test_wardrobe_home_actions_use_one_column():
    assert _labels(wardrobe.build_wardrobe_keyboard()) == [
        ["Пересобрать"],
        ["📰 Мода и магазины"],  # повод: в магазин, на работу…; «Пропустить» нет
        ["🎚️ Настроить шкаф", "#️⃣ Главная"],
    ]
    assert "📝 Выбрать предпочтения" not in sum(_labels(wardrobe.build_wardrobe_keyboard()), [])


def test_other_outfit_keeps_result_card_instead_of_deleting_it(monkeypatch):
    calls = []

    class Status:
        async def stop(self, delete=True):
            calls.append(("stop", delete))

    status = Status()

    async def start_inline(q, bot=None, cid=None, stages=None, preserve_message=False):
        calls.append(("start_inline", q, bot, cid, stages, preserve_message))
        return status

    async def unexpected_start(*_args, **_kwargs):
        raise AssertionError("inline wardrobe refresh must not use message-mode status")

    async def fake_send_looks(bot, cid, **kwargs):
        calls.append(("send_looks", bot, cid, kwargs))
        assert kwargs["status"] is status

    monkeypatch.setattr(wardrobe.util.StatusManager, "start_inline", start_inline)
    monkeypatch.setattr(wardrobe.util.StatusManager, "start", unexpected_start)
    monkeypatch.setattr(wardrobe, "_get_cached_look", lambda _cid: {
        "item_ids": ["old-item"],
        "look_data": {"primary_style": "Городской"},
    })
    monkeypatch.setattr(wardrobe, "send_looks", fake_send_looks)

    class Query:
        message = object()

    asyncio.run(wardrobe.handle_callback(object(), "42", Query(), "w_look"))

    assert calls[0][0] == "start_inline"
    assert calls[0][-1] is True
    send_kwargs = next(call[3] for call in calls if call[0] == "send_looks")
    assert send_kwargs["previous_style"] == "Городской"
    assert calls[-1] == ("stop", True)


def test_wardrobe_callback_reuses_shared_inline_status(monkeypatch):
    calls = []

    class Status:
        mode = "inline"

        async def stop(self, delete=True):
            calls.append(("stop", delete))

    async def handle_callback(bot, cid, q, data, status=None):
        calls.append(("wardrobe", bot, cid, q, data, status))
        assert status.mode == "inline"

    async def start_inline(q, bot=None, cid=None, stages=None, preserve_message=False):
        calls.append(("start_inline", q, bot, cid, stages, preserve_message))
        return Status()

    async def ack_loading(q):
        calls.append(("ack_loading", q))

    monkeypatch.setattr(bot_callbacks.wardrobe, "handle_callback", handle_callback)
    monkeypatch.setattr(bot_callbacks.util.StatusManager, "start_inline", start_inline)
    monkeypatch.setattr(bot_callbacks, "_ack", ack_loading)
    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)

    class Query:
        data = "w_look"
        message = type("Message", (), {"chat_id": "42", "message_id": 7})()

    class Update:
        callback_query = Query()

    class Context:
        bot = object()

    asyncio.run(bot_callbacks.handle(Update(), Context(), None))

    assert calls[0][0] == "start_inline"
    assert calls[0][-1] is False  # внутри раздела — на месте
    assert calls[1][0] == "wardrobe"
    assert calls[1][-1].mode == "inline"
    assert calls[-1] == ("stop", True)


def test_week_forecast_uses_preserved_inline_status(monkeypatch):
    calls = []

    class Status:
        mode = "inline"

        async def stop(self, delete=True):
            calls.append(("stop", delete))

    async def start_inline(q, bot=None, cid=None, stages=None, preserve_message=False):
        calls.append(("start_inline", preserve_message))
        return Status()

    async def send_weather(bot, cid, mode, status=None):
        calls.append(("weather", bot, cid, mode, status.mode))

    monkeypatch.setattr(bot_callbacks.util.StatusManager, "start_inline", start_inline)
    monkeypatch.setattr(bot_callbacks.weather, "send_weather", send_weather)
    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)

    class Query:
        data = "a_w_week"
        message = type("Message", (), {"chat_id": "42", "message_id": 7})()

    class Update:
        callback_query = Query()

    class Context:
        bot = object()

    asyncio.run(bot_callbacks.handle(Update(), Context(), None))

    assert calls[0] == ("start_inline", False)  # прогноз на неделю — на месте полного прогноза
    assert calls[1][-2:] == ("week", "inline")
    assert calls[-1] == ("stop", True)


def test_main_menu_static_sections_replace_the_welcome(monkeypatch):
    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)

    class Message:
        chat_id = "42"
        message_id = 7

        def __init__(self):
            self.edits = []

        async def edit_text(self, text, **kwargs):
            self.edits.append((text, kwargs))

    class Bot:
        async def send_message(self, **_kwargs):
            raise AssertionError("first-level menu must edit the current welcome")

    for callback_data, title in (
        ("m_learn", "Обучение"),
        ("m_settings", "Настройки"),
    ):
        message = Message()
        query = type("Query", (), {"data": callback_data, "message": message})()
        update = type("Update", (), {"callback_query": query})()
        asyncio.run(bot_callbacks.handle(update, type("Context", (), {"bot": Bot()})(), None))

        assert len(message.edits) == 1
        assert title in message.edits[0][0]


def test_main_menu_personal_sections_replace_welcome_with_prepared_card(monkeypatch):
    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)

    class Message:
        chat_id = "42"
        message_id = 7

        def __init__(self):
            self.edits = []

        async def edit_reply_markup(self, **_kwargs):
            return None

        async def edit_text(self, text, **kwargs):
            self.edits.append((text, kwargs))

    class Bot:
        async def send_message(self, **_kwargs):
            raise AssertionError("the prepared home card must replace the welcome")

    async def prepared_card(_bot, _cid, *args, status=None, **kwargs):
        assert status is not None
        await status.replace("✨ Готовая карточка")

    handlers = (
        ("m_myday", bot_callbacks.myday, "send_plany"),
        ("m_wardrobe", bot_callbacks.wardrobe, "send_home"),
        ("m_food", bot_callbacks.menu, "send_food_menu"),
    )
    for callback_data, module, name in handlers:
        monkeypatch.setattr(module, name, prepared_card)
        message = Message()
        query = type("Query", (), {"data": callback_data, "message": message})()
        update = type("Update", (), {"callback_query": query})()

        asyncio.run(bot_callbacks.handle(update, type("Context", (), {"bot": Bot()})(), None))

        assert message.edits == [("✨ Готовая карточка", {})]


def test_closet_screen_uses_one_column_without_edit_button(monkeypatch):
    monkeypatch.setattr(wardrobe.store, "load_wardrobe", lambda _cid: {
        "zones": {"Верх": {"Футболки": [{"id": "top-1", "name": "Футболка"}]}}
    })

    bot = RecordingBot()
    asyncio.run(wardrobe.send_wardrobe_zones(bot, "closet-test"))

    labels = _labels(bot.message["reply_markup"])
    assert bot.message["text"] == "🎚️ Мой шкаф · 1 вещь\n\nНажми на категорию, чтобы посмотреть вещи или удалить лишнее."
    assert ["Футболки и рубашки · 1"] in labels and not any("· 0" in row[0] for row in labels)  # пустых нет
    assert "Выбери категорию" not in bot.message["text"]
    assert labels[0] == ["✅ Добавить вещь"]
    assert labels[1] == ["📝 Выбрать предпочтения"]
    import telegram_runtime
    shown = telegram_runtime._enhance_markup(bot.message["reply_markup"])["inline_keyboard"]
    assert [(row[0]["text"], row[0].get("style")) for row in shown[:2]] == [
        ("Добавить вещь", "success"), ("Надо ли оно мне?", "success")]
    assert (shown[-2][0]["text"], shown[-2][0].get("style")) == ("Выбрать предпочтения", "primary")  # над «Назад»
    assert ["💳 Что докупить"] not in labels
    assert labels[-1] == ["⬅️ Назад", "#️⃣ Главная"]
    assert all(len(row) == 1 for row in labels[:-1])
    assert all("✏️ Изменить" not in row for row in labels)


def test_closet_has_no_accessories_tab_and_old_accessories_are_removed():
    cid = "closet-no-accessories"
    wardrobe.store.save_wardrobe({"_v": 3, "zones": {
        "Верх": {"Футболки": [{"id": "t1", "zone": "Верх", "name": "Футболка"}]},
        "Аксессуары": {"Часы": [{"id": "a1", "zone": "Аксессуары", "name": "Часы"}]},
        "Другое": {"Другое": [{"id": "o1", "zone": "Другое", "name": "Старинная брошь"}]},
    }}, cid)

    w = wardrobe.store.load_wardrobe(cid)

    assert set(w["zones"]) == {"Верх"} and w["_v"] == 4
    assert set(wardrobe.store.load_wardrobe(cid)["zones"]) == {"Верх"}  # удаление сохранено
    assert "Аксессуары" not in wardrobe.CLOSET_ZONE_ORDER


def test_closet_screen_shows_only_the_title_line(monkeypatch):
    monkeypatch.setattr(wardrobe.store, "load_wardrobe", lambda _cid: {
        "zones": {
            "Верх": {"Футболки": [
                {"id": "top-1", "name": "Белая футболка"},
                {"id": "top-2", "name": "Синяя рубашка"},
            ]},
            "Низ": {"Брюки": [{"id": "bottom-1", "name": "Чёрные брюки"}]},
        },
    })

    bot = RecordingBot()
    asyncio.run(wardrobe.send_wardrobe_zones(bot, "closet-test"))

    assert bot.message["text"] == "🎚️ Мой шкаф · 3 вещи\n\nНажми на категорию, чтобы посмотреть вещи или удалить лишнее."


def test_closet_category_has_add_item_button_above_navigation(monkeypatch):
    monkeypatch.setattr(wardrobe.store, "load_wardrobe", lambda _cid: {
        "zones": {"Верх": {"Футболки": [{"id": "top-1", "name": "Футболка"}]}},
    })

    bot = RecordingBot()
    asyncio.run(wardrobe.send_category(bot, "closet-test", "top"))

    labels = _labels(bot.message["reply_markup"])
    assert labels[0] == ["✅ Добавить вещь"]
    assert labels[-1] == ["⬅️ Назад", "#️⃣ Главная"]


def test_closet_category_uses_movie_style_pagination(monkeypatch):
    items = [
        {"id": f"top-{index}", "name": f"Вещь {index}"}
        for index in range(1, 11)
    ]
    monkeypatch.setattr(wardrobe.store, "load_wardrobe", lambda _cid: {
        "zones": {"Верх": {"Футболки": items}},
    })

    bot = RecordingBot()
    asyncio.run(wardrobe.send_category(bot, "closet-test", "top", page=1))

    labels = _labels(bot.message["reply_markup"])
    assert labels[1:3] == [["Вещь 9"], ["Вещь 10"]]
    assert labels[-2] == ["◀️", "2/2", "▶️"]
    assert labels[0] == ["✅ Добавить вещь"]
    assert bot.message["text"].startswith("Футболки и рубашки · 10 вещей")


def test_delete_removes_item_at_once_without_confirmation(monkeypatch):
    removed, shown = [], []
    monkeypatch.setattr(wardrobe_router.store, "remove_wardrobe_items", lambda cid, ids: removed.append((cid, ids)))

    async def zones(_bot, cid, q=None):
        shown.append(cid)

    monkeypatch.setattr(wardrobe, "send_wardrobe_zones", zones)
    for data in ("w_delete_it_1", "w_searchdel_it_2", "w_deleteok_it_3"):
        asyncio.run(wardrobe.handle_callback(RecordingBot(), "42", None, data))

    assert removed == [("42", ["it_1"]), ("42", ["it_2"]), ("42", ["it_3"])]
    assert shown == ["42", "42", "42"]


def test_other_look_asks_style_direction_for_this_look_only(monkeypatch):
    import wardrobe_router

    kb = wardrobe.style_picker_kb().inline_keyboard  # старая «Новый образ» из истории — те же две группы
    assert kb[-1][0].callback_data == "w_card"
    assert [b.text for b in kb[0]] == ["Повседневный", "Классический"]
    assert all(not b.api_kwargs for b in kb[0])

    styles = []

    async def send_looks(_bot, _cid, **kwargs):
        styles.append(kwargs.get("style"))

    monkeypatch.setattr(wardrobe, "send_looks", send_looks)
    monkeypatch.setattr(wardrobe, "_get_cached_look", lambda _cid: None)
    monkeypatch.setattr(wardrobe_router.store, "clear_wardrobe_daylook", lambda _cid: None)

    class Status:
        async def stop(self, delete=True):
            return None

    for data in ("w_lookst_casual", "w_lookst_classic", "w_lookst_2", "w_lookst_any"):
        asyncio.run(wardrobe_router.handle_callback(object(), "42", None, data, status=Status()))

    assert styles == [
        ["Повседневный", "Городской", "Скандинавский", "Спортивный", "Минимализм"],
        ["Классический", "Минимализм"],
        wardrobe._settings.STYLES[2],  # старая кнопка одного стиля из истории чата
        None,
    ]


def test_listen_button_has_standard_color():
    import dictionary_views

    row = dictionary_views._dict_tts_row({"id": "w1", "term": "wazig", "lang": "nl"})
    assert row and not row[0][0].api_kwargs


def test_old_purchase_buttons_open_wardrobe_home(monkeypatch):
    opened = []

    async def home(_bot, cid, q=None):
        opened.append(cid)

    monkeypatch.setattr(wardrobe, "send_home", home)
    for data in ("w_buy", "w_buy_more", "w_buy_i:abc", "w_buy_got:abc", "w_buy_no:abc", "w_check"):
        asyncio.run(wardrobe.handle_callback(object(), "42", None, data))

    assert opened == ["42"] * 6


def test_old_item_buttons_still_swap_one_item(monkeypatch):
    import wardrobe_outfit
    from ui import wardrobe as wardrobe_ui
    look = {"items": [{"name": "Чёрная футболка", "zone": "Верх"}, {"name": "Черные строгие брюки", "zone": "Низ"},
                      {"name": "Чёрные Timberland кроссовки", "zone": "Обувь"},
                      {"name": "Бежевая ветровка", "zone": "Верхняя одежда"}, {"name": "Носки", "zone": "Аксессуары"}]}
    monkeypatch.setattr(wardrobe, "_get_cached_look", lambda _cid: {"look_data": look})
    import vacation
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    kb = wardrobe.build_wardrobe_keyboard("42")
    assert _labels(kb)[0] == ["Пересобрать"]  # кнопок вещей под образом нет; старые w_sw_<n> работают

    tee, shirt, polo = ({"id": n, "zone": "Верх", "name": n} for n in ("tee", "shirt", "polo"))
    pants = {"id": "pants", "zone": "Низ", "name": "pants"}
    monkeypatch.setattr(wardrobe_outfit, "select_outfit_candidates", lambda _w, _ctx: {"Верх": [tee, shirt, polo]})
    monkeypatch.setattr(wardrobe_outfit, "outfit_conflicts", lambda items: ["x"] if polo in items else [])
    monkeypatch.setattr(wardrobe_outfit, "score_outfit", lambda items, *_a: 1 if shirt in items else 0)
    # Та же зона, не текущая, без конфликта с остальными; уже показанные — после остальных.
    assert wardrobe.swap_choice({}, [tee, pants], 0, {}, [], "", []) is shirt
    assert wardrobe.swap_choice({}, [shirt, pants], 0, {}, [], "", [], tried=["tee"]) is tee
    monkeypatch.setattr(wardrobe_outfit, "select_outfit_candidates", lambda _w, _ctx: {"Верх": [tee]})
    assert wardrobe.swap_choice({}, [tee, pants], 0, {}, [], "", []) is None


def test_loved_shirt_over_tee_wins_in_wider_weather():
    import settings
    import wardrobe_outfit
    tee = {"id": "tee", "zone": "Верх", "name": "Белая футболка", "subcategory": "Футболки"}
    shirt = {"id": "shirt", "zone": "Верх", "name": "Голубая льняная рубашка", "subcategory": "Рубашки"}
    pants = {"id": "pants", "zone": "Низ", "name": "Джинсы"}
    shoes = {"id": "shoes", "zone": "Обувь", "name": "Кеды"}
    assert wardrobe_outfit._has_light_shirt_layer([tee, shirt])
    loved = f"{settings.SHIRT_LAYER_NOTE} — предлагай эту связку."
    weather = {"tmax": 23}  # раньше связка предлагалась только до +22
    single, layered = [tee, pants, shoes], [tee, shirt, pants, shoes]
    assert wardrobe_outfit._with_light_shirt_layers([single], {"Верх": [tee, shirt]}, weather) == [single]
    built = wardrobe_outfit._with_light_shirt_layers([single], {"Верх": [tee, shirt]}, weather, loved=True)
    assert any({item["id"] for item in combo} == {"tee", "shirt", "pants", "shoes"} for combo in built)
    gain = (wardrobe_outfit.score_outfit(layered, weather, [], loved)
            - wardrobe_outfit.score_outfit(layered, weather, [], ""))
    assert gain == 6


def test_oversized_tee_is_worn_alone_and_toggles_in_item_card(monkeypatch):
    import wardrobe_outfit
    tee = {"id": "tee", "zone": "Верх", "name": "Бежевая футболка с оранжевым принтом", "subcategory": "Футболки"}
    big = {**tee, "fit": "оверсайз"}
    shirt = {"id": "shirt", "zone": "Верх", "name": "Голубая льняная рубашка", "subcategory": "Рубашки"}
    shorts = {"id": "shorts", "zone": "Низ", "name": "Шорты"}
    shoes = {"id": "shoes", "zone": "Обувь", "name": "Кеды"}
    assert wardrobe_outfit._has_light_shirt_layer([tee, shirt])
    assert not wardrobe_outfit._has_light_shirt_layer([big, shirt])
    assert "рубашка с оверсайз-футболкой" in wardrobe_outfit.outfit_conflicts([big, shirt, shorts, shoes])
    assert wardrobe_outfit.outfit_conflicts([big, shorts, shoes]) == []
    built = wardrobe_outfit._with_light_shirt_layers([[big, shorts, shoes]], {"Верх": [big, shirt]}, {"tmax": 18})
    assert built == [[big, shorts, shoes]]  # рубашку поверх не добавляет

    saved = {"zones": {"Верх": {"Футболки": [dict(tee)], "Рубашки": [dict(shirt)]}}}
    monkeypatch.setattr(wardrobe.store, "load_wardrobe", lambda _cid: saved)
    monkeypatch.setattr(wardrobe.store, "mutate_wardrobe", lambda _cid, fn: fn(saved))
    monkeypatch.setattr(wardrobe.store, "clear_wardrobe_daylook", lambda _cid: None)
    bot = RecordingBot()
    asyncio.run(wardrobe_router.handle_callback(bot, "42", None, "w_ovs_tee"))
    assert saved["zones"]["Верх"]["Футболки"][0]["fit"] == "оверсайз"  # на своём месте в категории
    labels = _labels(bot.message["reply_markup"])
    assert ["✅ Оверсайз"] in labels and "• оверсайз" in bot.message["text"]
    asyncio.run(wardrobe_router.handle_callback(bot, "42", None, "w_ovs_tee"))
    assert saved["zones"]["Верх"]["Футболки"][0]["fit"] == ""
    assert ["□ Оверсайз"] in _labels(bot.message["reply_markup"])
    asyncio.run(wardrobe.send_item_card(bot, "42", "shirt"))
    assert not any("Оверсайз" in label for row in _labels(bot.message["reply_markup"]) for label in row)


def test_closet_category_shows_items_long_absent_from_looks_first(monkeypatch):
    import wardrobe
    monkeypatch.setattr(wardrobe.store, "load_wardrobe", lambda _cid: {"zones": {"Верх": {"Футболки": [
        {"id": "a", "name": "Белая футболка"}, {"id": "b", "name": "Серая футболка"},
        {"id": "c", "name": "Чёрная футболка"}]}}})
    monkeypatch.setattr(wardrobe.store, "get_wardrobe_history", lambda _cid: [
        {"date": "2026-11-01", "item_ids": ["a"]}, {"date": "2026-11-05", "item_ids": ["b"]},
        {"date": "2026-11-03", "item_ids": ["a"]}])
    shown = {}

    async def show(_bot, _cid, _msg, reply_markup=None, query=None):
        shown["rows"] = _labels(reply_markup)

    monkeypatch.setattr(wardrobe.rich_delivery, "show", show)
    asyncio.run(wardrobe.send_category(None, "42", wardrobe.ZONE_SLUG["Верх"]))
    # Чёрной не было в образах — первой; белая была 3 ноября — раньше серой (5 ноября).
    assert shown["rows"][1:4] == [["Чёрная футболка"], ["Белая футболка"], ["Серая футболка"]]


def test_create_look_offers_occasions_and_each_picks_styles():
    import routing
    import wardrobe_router
    kb = wardrobe.occasion_kb()
    labels = [row[0].text for row in kb.inline_keyboard[:-2]]
    assert labels == ["Каждый день", "Работа", "Прогулка", "Встреча", "Особый случай"]
    assert kb.inline_keyboard[-2][0].callback_data == "w_closet"  # «Настроить шкаф» над «Назад | Главная»
    assert kb.inline_keyboard[-1][0].callback_data == "w_card"  # «Назад» — к кнопкам образа
    assert wardrobe_router._settings_style("occ_work") == ["Классический", "Минимализм"]
    assert wardrobe_router._settings_style("occ_daily") is None  # «Каждый день» — стили из предпочтений
    assert wardrobe_router._settings_style("occ_dinner") == ["Классический"]  # старая кнопка → «Особый случай»
    for data in ("w_create", "w_lookst_occ_shop", "w_lookst_occ_meet", "w_warm"):
        assert routing.resolve_callback_handler(data)["handled"]


def test_old_wardrobe_buttons_of_this_week_open_the_wardrobe():
    import bot_callbacks
    for data in ("w_warm", "w_cool", "w_occ_more_meet", "w_occ_go_work", "w_occ_list_meet", "w_occ_card_meet"):
        assert bot_callbacks._legacy_alias(data) == "m_wardrobe"
    assert bot_callbacks._legacy_alias("w_occ_p_work_1") == "w_occ_p_work_1"  # «Другой образ» — как есть


def test_create_look_is_standard_color():
    import telegram_runtime
    rows = telegram_runtime._enhance_markup(wardrobe.build_wardrobe_keyboard())["inline_keyboard"]
    assert (rows[0][0]["text"], rows[0][0].get("style")) == ("Пересобрать", None)


def wardrobe_ui_screen(title, variants):
    from ui import wardrobe as wardrobe_ui
    return wardrobe_ui.outfit_studio_screen(title, {"name": "Minimal", "items": [
        {"name": name, "zone": "Верх"} for name in variants[0]]})


def test_created_look_title_shows_the_occasion():
    assert wardrobe.occasion_title("walk") == {"occasion": "Прогулка", "occasion_emoji": "🌳", "occasion_key": "walk"}
    assert wardrobe.occasion_title("work")["occasion_emoji"] == "💼" and wardrobe.occasion_title("x") == {}
    assert wardrobe.occasion_title("date")["occasion"] == "Встреча"  # старый повод из истории чата
    text = wardrobe_ui_screen(wardrobe.occasion_title("walk"), [["Белая футболка"]]).text
    assert text == "🌳 Гардероб · Прогулка\n\nОдежда:\n• Белая футболка"  # без номера
    # Образ дня — свой заголовок стиля, повода в нём нет.
    day = wardrobe._build_look_message({"items": [], "primary_style": "Повседневный"})[0]
    assert "Прогулка" not in day


def test_rebuild_replaces_screen_with_explanation_and_occasions():
    import asyncio

    class Message:
        def __init__(self):
            self.edits = []

        async def edit_text(self, text, **kwargs):
            self.edits.append((text, kwargs))

    class Bot:
        async def send_message(self, **_kwargs):
            raise AssertionError("«Пересобрать» меняет экран на месте")

    message = Message()
    asyncio.run(wardrobe.send_occasion_intro(Bot(), "42", q=type("Q", (), {"message": message})()))
    text, kwargs = message.edits[0]
    assert text.startswith("🔁 Пересобрать образ\n\n")
    assert "Выбери повод" in text
    rows = kwargs["reply_markup"].inline_keyboard
    assert rows[0][0].callback_data == "w_lookst_occ_daily"
    assert rows[-1][0].callback_data == "w_card"
