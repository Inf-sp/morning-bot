import asyncio
import os
from types import SimpleNamespace

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import util
from ui.text import add_choice


class _Bot:
    def __init__(self, edit_ok=True):
        self.sent, self.edits, self.deleted, self.edit_ok = [], [], [], edit_ok

    async def send_message(self, chat_id=None, text=None, **kwargs):
        message = SimpleNamespace(message_id=len(self.sent) + 1, chat_id=chat_id, text=text)

        async def edit_text(new_text, **_kw):
            message.text = new_text

        async def delete():
            self.deleted.append(message.message_id)

        message.edit_text, message.delete = edit_text, delete
        self.sent.append({"chat_id": chat_id, "text": text, **kwargs})
        return message

    async def edit_message_text(self, **kwargs):
        if not self.edit_ok:
            raise RuntimeError("cannot edit")
        self.edits.append(kwargs)
        return True


def _kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("Назад", callback_data="m_menu")]])


def test_waiting_message_becomes_the_result_in_place():
    bot = _Bot()

    async def run():
        async with util.waiting(bot, "42", ((0, "📖 Ищу «drew»..."), (5, "✨ Почти готово..."))) as screen:
            await screen.send_message(chat_id="42", text="Drew → рисовать", reply_markup=_kb())

    asyncio.run(run())

    assert [m["text"] for m in bot.sent] == ["📖 Ищу «drew»..."]  # одно сообщение в чате
    assert bot.edits[0]["text"] == "Drew → рисовать" and bot.edits[0]["message_id"] == 1
    assert bot.deleted == []  # результат не удаляется


def test_waiting_falls_back_to_new_message_and_removes_status():
    bot = _Bot(edit_ok=False)

    async def run():
        async with util.waiting(bot, "42", ((0, "⏳ Ищу..."),)) as screen:
            await screen.send_message(chat_id="42", text="Готово", reply_markup=_kb())

    asyncio.run(run())

    assert [m["text"] for m in bot.sent] == ["⏳ Ищу...", "Готово"]
    assert bot.deleted == [1]


def test_add_choice_is_two_lines_bold_subject_and_italic_hint():
    msg = add_choice("drew", "несколько значений", "Выбери перевод или напиши свой — соберу карточку.")

    assert msg.text == "Drew · несколько значений\n\nВыбери перевод или напиши свой — соберу карточку."
    assert [e.type for e in msg.entities] == ["bold", "italic"]
