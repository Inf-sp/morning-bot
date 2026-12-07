"""Один раздел — одно сообщение: из главного меню раздел приходит новым сообщением, дальше экраны заменяют прежний."""
import asyncio

import bot_callbacks
import store
import telegram_runtime
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import menu


def _run(monkeypatch, data, handler, markup=None):
    deleted, seen = [], {}
    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)
    monkeypatch.setattr(bot_callbacks, "ROUTES", (bot_callbacks.R(data, handler),))

    class Message:
        chat_id, message_id, reply_markup = "77", 5, markup

        async def delete(self):
            deleted.append(self.message_id)

    class Query:
        message = Message()

    Query.data = data

    class Update:
        callback_query = Query()

    class Context:
        bot = object()

    async def run():
        await bot_callbacks.handle(Update(), Context(), None)
    asyncio.run(run())
    return deleted, seen


def _send(with_buttons):
    async def handler(c):
        seen = getattr(handler, "fresh", None)
        handler.fresh = c.fresh if seen is None else seen
        telegram_runtime._count_edit("sendMessage", {"chat_id": "77"})
        if with_buttons:
            store.last_inline_message["77"] = 999
    return handler


def test_new_screen_with_buttons_replaces_previous(monkeypatch):
    store.last_inline_message.pop("77", None)
    deleted, _ = _run(monkeypatch, "a_w_full", _send(True))
    assert deleted == [5]  # «Полный прогноз» заменил «Мой день» — в чате одна карточка


def test_plain_text_reply_keeps_screen(monkeypatch):
    store.last_inline_message.pop("77", None)
    deleted, _ = _run(monkeypatch, "a_setcity", _send(False))
    assert deleted == []  # подсказка ввода без кнопок — экран остаётся


def test_recipe_stays_in_history(monkeypatch):
    store.last_inline_message.pop("77", None)
    deleted, _ = _run(monkeypatch, "a_recipe_1", _send(True))
    assert deleted == []


def test_section_from_main_menu_comes_as_new_message(monkeypatch):
    store.last_inline_message.pop("77", None)
    handler = _send(True)
    main = InlineKeyboardMarkup([[InlineKeyboardButton("x", callback_data=key)] for key in menu._MAIN_MENU_CALLBACKS])
    deleted, _ = _run(monkeypatch, "m_wardrobe", handler, markup=main)
    assert deleted == [] and handler.fresh is True  # главное меню остаётся, раздел — новым сообщением
    store.last_inline_message.pop("77", None)
    handler = _send(True)
    deleted, _ = _run(monkeypatch, "m_wardrobe", handler)  # «Назад» в раздел изнутри — на месте
    assert handler.fresh is False and deleted == [5]


class _Msg:
    chat_id, message_id, text, reply_markup = "77", 5, "Мой день", None

    def __init__(self, text="Мой день"):
        self.text = text
        self.deleted = False

    async def delete(self):
        self.deleted = True


class _Bot:
    def __init__(self, fail=False):
        self.edits, self.sent, self.fail = [], [], fail

    async def edit_message_text(self, **kwargs):
        if self.fail:
            raise RuntimeError("no text to edit")
        telegram_runtime._count_edit("editMessageText", {"chat_id": kwargs["chat_id"], "message_id": kwargs["message_id"]})
        self.edits.append(kwargs)
        return kwargs

    async def send_message(self, **kwargs):
        telegram_runtime._count_edit("sendMessage", {"chat_id": kwargs["chat_id"]})
        store.last_inline_message["77"] = 1000 + len(self.sent)
        self.sent.append(kwargs)


def _press(monkeypatch, bot, message, data="a_w_full"):
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("Назад", callback_data="m_myday")]])

    async def full_forecast(c):  # как weather.send_weather("full"): экран отдельным send_message
        await c.bot.send_message(chat_id="77", text="Полный прогноз", reply_markup=kb)
    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)
    monkeypatch.setattr(bot_callbacks, "ROUTES", (bot_callbacks.R(data, full_forecast),))

    class Query:
        pass
    Query.data, Query.message = data, message

    class Update:
        callback_query = Query()

    class Context:
        pass
    Context.bot = bot
    asyncio.run(bot_callbacks.handle(Update(), Context(), None))


def test_full_forecast_replaces_my_day_in_the_same_message(monkeypatch):
    bot, message = _Bot(), _Msg()
    _press(monkeypatch, bot, message)
    assert [e["message_id"] for e in bot.edits] == [5] and bot.sent == [] and not message.deleted


def test_photo_card_falls_back_to_new_message(monkeypatch):
    bot, message = _Bot(fail=True), _Msg()
    _press(monkeypatch, bot, message)
    assert len(bot.sent) == 1 and message.deleted  # смена вида: новое сообщение, прежнее убрано


def test_status_does_not_delete_message_whose_content_was_replaced():
    import util

    class Message:
        chat_id, message_id, reply_markup = "78", 6, None
        deleted = False

        async def edit_reply_markup(self, reply_markup=None):
            pass

        async def delete(self):
            Message.deleted = True

    async def run():
        status = util.StatusManager(None, cid="78", message=Message(), mode="inline", preserve_message=False)
        status._inline_replaced = True
        telegram_runtime._count_edit("editMessageText", {"chat_id": "78", "message_id": 6})
        await status.stop(delete=True)
    asyncio.run(run())
    assert Message.deleted is False


def test_start_training_replaces_learning_screen(monkeypatch):
    """«Запустить тренировку»: задание-опрос приходит новым сообщением, экран Обучения убирается."""
    import trainer

    class PollBot(_Bot):
        async def send_poll(self, **kwargs):
            telegram_runtime._count_edit("sendPoll", {"chat_id": kwargs["chat_id"]})
            store.last_inline_message["77"] = 2000
            self.sent.append(kwargs)

    async def start(bot, cid, language, mode=None):
        await bot.send_poll(chat_id="77", question="Что значит huis?", reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("Главная", callback_data="m_menu")]]))
    monkeypatch.setattr(trainer, "start", start)
    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)
    store.last_inline_message.pop("77", None)
    bot, message = PollBot(), _Msg("🧠 Обучение")

    class Query:
        data = "a_train_nl"
    Query.message = message

    class Update:
        callback_query = Query()

    class Context:
        pass
    Context.bot = bot
    asyncio.run(bot_callbacks.handle(Update(), Context(), None))
    assert len(bot.sent) == 1 and message.deleted
