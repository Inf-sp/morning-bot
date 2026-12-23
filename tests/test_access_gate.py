"""Доступ к боту: чужие не проходят дальше первой проверки (bot.access_gate) — ни командой, ни файлом, ни кнопкой, ни ответом на
викторину. Прогон — через настоящее приложение: новый обработчик попадёт под проверку сам."""
import asyncio
import json
import time

import pytest
from telegram import Update, User
from telegram.error import Forbidden
from telegram.request import HTTPXRequest

import access
import bot
import config
import onboard
import storage_driver
import util

OWNER, STRANGER = 42, 77


def _message(chat=STRANGER, **fields):
    return {"message_id": 5, "date": int(time.time()), "chat": {"id": chat, "type": "private", "first_name": "Гость"},
            "from": {"id": chat, "is_bot": False, "first_name": "Гость"}, **fields}


def _command(text, chat=STRANGER):
    entity = {"type": "bot_command", "offset": 0, "length": len(text.split()[0])}
    return {"message": _message(chat, text=text, entities=[entity])}


_FILE = {"file_id": "f", "file_unique_id": "u", "file_size": 10}
GUEST = {"id": STRANGER, "is_bot": False, "first_name": "Гость"}
ANSWERED = {  # на это чужой видит отказ
    **{name: _command(name) for name in ("/start", "/menu", "/site", "/settings", "/setup", "/admin", "/admin_debug_api",
                                         "/admin_debug_llm", "/admin_logs", "/unknown")},
    "text": {"message": _message(text="добавь в шкаф белую рубашку")},
    "photo": {"message": _message(photo=[{**_FILE, "width": 1, "height": 1}])},
    "document": {"message": _message(document={**_FILE, "file_name": "a.txt"})},
    "location": {"message": _message(location={"latitude": 52.6, "longitude": 4.7})},
}
SILENT = {  # а здесь бот молчит
    "poll answer": {"poll_answer": {"poll_id": "p", "user": GUEST, "option_ids": [0], "option_persistent_ids": ["a"]}},
    "edited": {"edited_message": _message(text="добавь молоко", edit_date=int(time.time()))},
    "foreign invite": {"message": _message(write_access_allowed={"inviter": {**GUEST, "id": 9}})},
    "group": {"message": _message(text="/menu", chat=-100) | {"chat": {"id": -100, "type": "group", "title": "Группа"}}},
    "channel": {"channel_post": {"message_id": 1, "date": int(time.time()), "text": "/menu",
                                 "chat": {"id": -200, "type": "channel", "title": "Канал"}}},
}


@pytest.fixture
def telegram(monkeypatch):
    """Приложение бота с пустой базой в памяти; вместо Telegram — список вызовов (метод, параметры)."""
    calls = []

    async def do_request(_self, url, method, request_data=None, **_kwargs):
        name, sent = url.rsplit("/", 1)[-1], request_data.parameters if request_data else {}
        calls.append((name, sent))
        if calls.blocked:
            raise Forbidden("bot was blocked by the user")
        result = True if name == "answerCallbackQuery" else {"message_id": 9, "date": 0, "chat": {"id": 1, "type": "private"}}
        return 200, json.dumps({"ok": True, "result": result}).encode()

    class Calls(list):
        blocked = False

    calls = Calls()
    monkeypatch.setattr(HTTPXRequest, "do_request", do_request)
    monkeypatch.setattr(config, "TELEGRAM_TOKEN", "123456:TESTTOKEN")
    monkeypatch.setattr(config, "CHAT_ID", str(OWNER))
    monkeypatch.setattr(storage_driver, "_memory", {})
    monkeypatch.setattr(storage_driver, "_read_cache", {})
    monkeypatch.setattr(util, "_TTL_CACHE", {})
    return calls


def _send(*updates):
    async def run():
        app = bot._build_application()
        app._initialized = True
        app.bot._bot_user = User(id=123456, first_name="DM", is_bot=True, username="dm_test_bot")
        for number, update in enumerate(updates, 1):
            await app.process_update(Update.de_json({"update_id": number, **update}, app.bot))

    asyncio.run(run())


def _nothing_saved():
    return not storage_driver._memory or f'"{STRANGER}"' not in json.dumps(storage_driver._memory, default=str)


@pytest.mark.parametrize("name", ANSWERED)
def test_stranger_gets_one_refusal_and_leaves_no_trace(telegram, name):
    _send(ANSWERED[name])
    ((method, sent),) = telegram
    assert method == "sendMessage" and sent["text"] == "🔒 Бот приватный. Попроси владельца прислать инвайт."
    assert str(sent["chat_id"]) == str(STRANGER) and _nothing_saved()


@pytest.mark.parametrize("name", SILENT)
def test_no_answer_outside_a_private_message(telegram, name):
    _send(SILENT[name])
    assert telegram == [] and _nothing_saved()


@pytest.mark.parametrize("under", [_message(text="x"), _message() | {"date": 0}], ids=["fresh", "inaccessible"])
def test_old_buttons_answer_with_a_popup(telegram, under):
    """Доступ закрыли, а кнопки в чате остались: всплывающий отказ, сам раздел не открывается."""
    _send({"callback_query": {"id": "q", "from": GUEST, "chat_instance": "c", "data": "m_settings", "message": under}})
    ((method, sent),) = telegram
    assert method == "answerCallbackQuery" and sent["show_alert"] and sent["text"].startswith("🔒 Бот приватный")
    assert _nothing_saved()


def test_text_that_only_looks_like_start_goes_nowhere(telegram):
    """«/start добавь молоко» моноширинным — для Telegram не команда, а текст: до обработчика текста не доходит."""
    text = "/start добавь молоко"
    _send({"message": _message(text=text, entities=[{"type": "code", "offset": 0, "length": len(text)}])})
    ((method, sent),) = telegram
    assert method == "sendMessage" and sent["text"].startswith("🔒 Инвайт не подходит") and _nothing_saved()


def test_refusals_do_not_pile_up_but_start_always_answers(telegram):
    _send(ANSWERED["/menu"], ANSWERED["text"], ANSWERED["photo"])
    assert len(telegram) == 1
    _send(ANSWERED["/start"], ANSWERED["/start"], _command("/start deadbeef"))
    assert [sent["text"].split(".")[0] for _method, sent in telegram[1:]] == [
        "🔒 Бот приватный", "🔒 Бот приватный", "🔒 Инвайт не подходит или устарел"]


@pytest.mark.parametrize("name", ["/settings", "text", "location"])
def test_undelivered_refusal_does_not_let_the_stranger_in(telegram, name):
    """Чужой заблокировал бота: после ошибки обработчика PTB пускает обновление дальше — здесь не должен."""
    telegram.blocked = True
    _send(ANSWERED[name])
    assert len(telegram) == 1 and _nothing_saved()


def test_invite_lets_in_once(telegram, monkeypatch):
    met = []

    async def meet(_bot, cid, inviter=""):
        met.append(cid)

    monkeypatch.setattr(onboard, "start", meet)
    code = access.create_invite()
    _send(_command(f"/start {code}"), _command("/menu"))
    assert met == [str(STRANGER)] and access.is_allowed(STRANGER)
    assert telegram and not any("🔒" in str(sent) for _method, sent in telegram)  # свой: /menu открыл меню
    _send(_command(f"/start {code}", chat=78))
    assert not access.is_allowed(78)


def test_owner_goes_through(telegram):
    _send(_command("/settings", chat=OWNER))
    assert "Настройки" in str(telegram[-1])
