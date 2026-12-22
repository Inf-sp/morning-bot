"""Геолокация и нажатия под недоступными сообщениями: настройки не портятся, бот не молчит и не падает."""
import asyncio
from types import SimpleNamespace

import pytest
from telegram import CallbackQuery, Chat, InaccessibleMessage, User
from telegram.ext import ApplicationHandlerStop

import bot
import onboard
import vacation
import weather_location


class _Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)
        return SimpleNamespace(message_id=1)


_PLACE = {"city": "Alkmaar", "countryName": "Netherlands", "countryCode": "NL"}


@pytest.fixture
def world(monkeypatch):
    state = SimpleNamespace(settings=[], forgot=[], pending={}, payload=dict(_PLACE), requests=0)

    def get(*_a, **_k):
        state.requests += 1
        if state.payload is None:
            raise OSError("down")
        return SimpleNamespace(json=lambda: state.payload)

    import city_news
    import myday
    monkeypatch.setattr(weather_location.requests, "get", get)
    monkeypatch.setattr(weather_location.store, "pending_input", state.pending)
    monkeypatch.setattr(weather_location.store, "set_settings", lambda *args, **_k: state.settings.append(args))
    monkeypatch.setattr(weather_location, "_build_day_later", lambda *_a: None)
    monkeypatch.setattr(vacation, "forget", state.forgot.append)
    monkeypatch.setattr(city_news, "kick_off", lambda *_a: None)
    monkeypatch.setattr(myday, "reset_day_cache", lambda _cid: None)
    monkeypatch.setattr(bot.access, "is_allowed", lambda cid: str(cid) == "42")
    return state


def _send_point(chat_id=42):
    tg = _Bot()
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=chat_id),
                             message=SimpleNamespace(location=SimpleNamespace(latitude=52.6, longitude=4.7)))
    asyncio.run(weather_location.location_handler(update, SimpleNamespace(bot=tg)))
    return tg.sent


def test_stranger_location_changes_nothing(world):
    assert _send_point(chat_id=666) == []
    assert world.settings == [] and world.requests == 0


@pytest.mark.parametrize("payload", [None, {}])
def test_unknown_city_is_not_saved_and_is_asked(world, payload):
    world.payload = payload
    sent = _send_point()
    assert world.settings == [] and world.forgot == []
    assert [item["text"] for item in sent] == ["Не получилось определить город. Напиши его одним сообщением."]
    assert world.pending == {"42": "setcity"}  # ответ текстом — город


def test_location_works_like_typed_city(world):
    world.pending["42"] = "setcity"
    sent = _send_point()
    assert world.settings[0][:4] == ("42", 52.6, 4.7, "Alkmaar")
    assert sent[0]["text"] == "✅ Город изменён на Alkmaar, NL 🇳🇱"
    assert world.pending == {} and world.forgot == ["42"]  # следующий текст не город, отпуск закончен


def test_location_on_onboarding_goes_to_language(world, monkeypatch):
    world.pending["42"] = "onboard_city"
    monkeypatch.setattr(onboard, "_save_step", lambda *_a: None)
    sent = _send_point()
    assert len(sent) == 2 and sent[1]["reply_markup"] is onboard._LANG_KB
    assert world.pending == {}


def test_edited_message_and_live_location_are_skipped():
    update = SimpleNamespace(message=None, edited_message=SimpleNamespace(), effective_chat=SimpleNamespace(id=42))
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(bot._skip_stale_message(update, None))


@pytest.mark.parametrize("chat_id, answers", [(42, 1), (666, 0)])
def test_button_under_inaccessible_message_opens_home(world, monkeypatch, chat_id, answers):
    query = CallbackQuery("1", User(chat_id, "a", False), "x", data="m_food",
                          message=InaccessibleMessage(Chat(chat_id, "private"), 5))
    tg = _Bot()

    async def answer_callback_query(*_a, **_k):
        return True
    tg.answer_callback_query = answer_callback_query
    query.set_bot(tg)
    asyncio.run(bot.answer_callback(SimpleNamespace(callback_query=query), SimpleNamespace(bot=tg)))
    assert len(tg.sent) == answers
    if answers:
        assert bot.menu.is_main_menu_markup(tg.sent[0]["reply_markup"])
