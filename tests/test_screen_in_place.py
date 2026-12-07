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
