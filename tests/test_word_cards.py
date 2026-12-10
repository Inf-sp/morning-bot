"""«Карточки» — HTML-виджет тренажёра (Bot API 10.4): набор, запись ответов, запросы виджета, резерв без виджета."""
import asyncio
import json
import os
import zlib
from types import SimpleNamespace

os.environ.setdefault("TELEGRAM_TOKEN", "x")

import access  # noqa: E402
import bot as bot_module  # noqa: E402
import srs  # noqa: E402
import store  # noqa: E402
import tracking  # noqa: E402
import trainer  # noqa: E402
import word_cards  # noqa: E402
from telegram import Update  # noqa: E402
from ui import word_cards as ui  # noqa: E402


def _entry(term, ru, due, level=1):
    return {"term": term, "translation": ru, "srs_due_at": due, "srs_level": level}


class Repo:
    answers = []

    def __init__(self, cid):
        pass

    def training_entries(self, lang):
        return [_entry("de kat", "кошка", "2026-12-12"), _entry("lopen", "идти", "2026-12-01"),
                _entry("huis", "дом", "2026-12-01", level=0)]

    def record_answer(self, *args):
        Repo.answers.append(args)


class Bot:
    def __init__(self, fail=False):
        self.fail, self.widgets, self.answers = fail, [], []

    async def send_widget(self, chat_id, html, **kwargs):
        if self.fail:
            raise RuntimeError("Bad Request: method not found")
        self.widgets.append((chat_id, html, kwargs))
        return SimpleNamespace(message_id=40 + len(self.widgets))

    async def answer_widget_query(self, query_id, data=None):
        self.answers.append((query_id, data))


def _setup(monkeypatch):
    profiles = {}
    monkeypatch.setattr(word_cards, "DictionaryRepository", Repo)
    monkeypatch.setattr(store, "get_profile", lambda cid: profiles.get(str(cid), {}))

    def mutate(cid, fn):
        profiles[str(cid)], _ = fn(profiles.get(str(cid), {}))
    monkeypatch.setattr(store, "mutate_profile", mutate)
    monkeypatch.setattr(access, "is_allowed", lambda cid: True)
    Repo.answers = []
    return profiles


def test_html_fits_widget_limits():
    html = ui.widget_html().encode()
    assert len(html) <= 32768 and len(zlib.compress(html, 9)) <= 4096 and b"\x00" not in html
    data = ui.chat_data("🇳🇱", [["слово" * 10, "перевод" * 10]] * 20)
    assert len(data.encode()) <= 1024 and json.loads(data)["c"]


def test_send_picks_due_words_and_keeps_session(monkeypatch):
    profiles = _setup(monkeypatch)
    bot = Bot()
    asyncio.run(word_cards.send(bot, "42", "nl"))
    (chat, _html, kwargs), = bot.widgets
    assert chat == "42" and kwargs["allow_queries"] is True and kwargs["caption"] == "🇳🇱 Карточки · 3 слова"
    assert [card[0] for card in json.loads(kwargs["chat_data"])["c"]] == ["Huis", "Lopen", "De kat"]  # как в словаре
    assert profiles["42"]["word_cards"] == {"message_id": 41, "lang": "nl", "terms": ["huis", "lopen", "de kat"],
                                            "done": ""}


def test_widget_unavailable_falls_back_to_classic_trainer(monkeypatch):
    _setup(monkeypatch)
    started = []

    async def start(bot, cid, lang, mode=None):
        started.append((cid, lang))
    monkeypatch.setattr(trainer, "start", start)
    errors, notes = [], []
    monkeypatch.setattr(tracking, "log_error", lambda source, msg, *args, **kwargs: errors.append(msg))
    bot = Bot(fail=True)

    async def send_message(**kwargs):
        notes.append(kwargs["text"])
    bot.send_message = send_message
    asyncio.run(word_cards.send(bot, "42", "nl"))
    assert started == [("42", "nl")]
    # Точный ответ Telegram — в «⚠️ Ошибки» админки; пользователю — короткая подсказка без сырого текста.
    assert errors == ["Карточки: Telegram не принял виджет — Bad Request: method not found"]
    assert notes == ["Карточки сейчас не открылись — вот обычная тренировка."]


def test_widget_retried_without_keyboard(monkeypatch):
    profiles = _setup(monkeypatch)
    bot = Bot()
    sent = bot.send_widget

    async def keyboard_rejected(chat_id, html, **kwargs):
        if kwargs.get("reply_markup") is not None:
            raise RuntimeError("Bad Request: can't parse reply keyboard markup")
        return await sent(chat_id, html, **kwargs)
    bot.send_widget = keyboard_rejected
    monkeypatch.setattr(trainer, "start", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("fallback")))
    asyncio.run(word_cards.send(bot, "42", "nl"))
    assert len(bot.widgets) == 1 and profiles["42"]["word_cards"]["message_id"] == 41


def test_runtime_send_widget_survives_pre_send_failure(monkeypatch):
    import telegram_runtime

    class Runtime(telegram_runtime.MenuCleanupBot):
        def __init__(self):
            pass

        async def do_api_request(self, *args, **kwargs):
            return SimpleNamespace(message_id=7, reply_markup=None)

        async def _pre_send(self, chat_id):
            raise RuntimeError("cleanup failed")

        def _post_send(self, *args, **kwargs):
            pass
    msg = asyncio.run(Runtime().send_widget(42, "<p>x</p>", caption="c"))
    assert msg.message_id == 7


def test_queries_record_each_answer_once_and_more_sends_new_set(monkeypatch):
    profiles = _setup(monkeypatch)
    bot = Bot()
    asyncio.run(word_cards.send(bot, "42", "nl"))

    def query(data, message_id=41, user=42):
        return {"id": f"q{len(bot.answers)}", "from": {"id": user}, "chat": {"id": 42, "type": "private"},
                "message_id": message_id, "data": data}
    asyncio.run(word_cards.handle_query(bot, query("r:1--")))
    asyncio.run(word_cards.handle_query(bot, query("r:10-")))  # накопительная строка: первая уже записана
    assert Repo.answers == [("nl", "huis", "recall", srs.RECALLED_FREE), ("nl", "lopen", "recall", srs.NOT_REMEMBERED)]
    assert profiles["42"]["word_cards"]["done"] == "10-"
    asyncio.run(word_cards.handle_query(bot, query("r:111", message_id=7)))  # старый виджет
    asyncio.run(word_cards.handle_query(bot, query("r:111", user=99)))  # чужой
    assert [data for _id, data in bot.answers] == ["ok", "ok", "stale", "stale"] and len(Repo.answers) == 2
    asyncio.run(word_cards.handle_query(bot, query("m:101")))
    assert len(Repo.answers) == 3 and len(bot.widgets) == 2 and profiles["42"]["word_cards"]["message_id"] == 42


def test_bot_routes_widget_query_updates(monkeypatch):
    handled = []

    async def handle(_bot, query):
        handled.append(query["data"])
    monkeypatch.setattr(word_cards, "handle_query", handle)
    update = Update.de_json({"update_id": 1, "widget_query": {
        "id": "9", "from": {"id": 1, "is_bot": False, "first_name": "A"}, "chat": {"id": 1, "type": "private"},
        "message_id": 5, "chat_instance": "x", "data": "r:1"}}, None)
    try:
        asyncio.run(bot_module.widget_query_handler(update, SimpleNamespace(bot=None)))
    except bot_module.ApplicationHandlerStop:
        pass
    assert handled == ["r:1"]
    assert "widget_query" in bot_module.ALLOWED_UPDATES and "chat_member" not in bot_module.ALLOWED_UPDATES
