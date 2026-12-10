"""Служебные фразы на нажатие — эфемерным ответом (ack.notice): устаревшая вещь, отмена добавления слов."""
import asyncio

import ack
import dictionary_import
import wardrobe


class Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)


def _run(coro):
    async def main():
        ack.set_callback("42", "q7")
        await coro()
    asyncio.run(main())


def _ephemeral(sent):
    return sent.get("api_kwargs") == {"ephemeral_message_parameters": {"callback_query_id": "q7"}}


def test_missing_wardrobe_item_is_ephemeral(monkeypatch):
    monkeypatch.setattr(wardrobe, "_find_item", lambda cid, item_id: (None, None, None))
    bot = Bot()
    _run(lambda: wardrobe.send_item_card(bot, "42", "gone"))
    (sent,) = bot.sent
    assert sent["text"] == "Этой вещи уже нет в шкафу." and _ephemeral(sent) and sent["reply_markup"]


def test_cancel_dictionary_add_is_ephemeral(monkeypatch):
    monkeypatch.setattr(dictionary_import, "_dictionary_nav", lambda cid: None)
    bot = Bot()
    _run(lambda: dictionary_import.cancel_dict_batch(bot, "42"))
    _run(lambda: dictionary_import.cancel_pending_dict_add(bot, "42"))
    assert [s["text"] for s in bot.sent] == ["Хорошо, не добавляю.", "Отменено."]
    assert all(_ephemeral(s) for s in bot.sent)
