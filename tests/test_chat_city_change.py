import asyncio
from types import SimpleNamespace

import pytest

import ai
import assistant


@pytest.mark.parametrize("text, city", [
    ("Смени город на Alkmaar", "Alkmaar"),
    ("поменяй мне город на Den Haag.", "Den Haag"),
    ("Переключи локацию на «Aachen»", "Aachen"),
    ("Город: Utrecht", "Utrecht"),
    ("смени город", ""),
])
def test_city_change_command_is_recognised(text, city):
    assert assistant.detect_city_change(text) == city


@pytest.mark.parametrize("text", ["какой город лучше для жизни?", "город Амстердам красивый?",
                                  "смени обувь на зимнюю"])
def test_other_messages_are_not_a_city_change(text):
    assert assistant.detect_city_change(text) is None


def test_chat_city_change_sets_city_instead_of_ai_answer(monkeypatch):
    import bot_text
    import vacation
    import weather
    calls = []

    async def set_city(_bot, cid, name, **kwargs):
        calls.append((cid, name, kwargs))
        return True

    async def chat(*_a):
        raise AssertionError("ИИ не меняет город: ответ «Готово, переключил» был неправдой")

    async def nothing(*_a):
        return None

    monkeypatch.setattr(bot_text.access, "is_allowed", lambda _cid: True)
    monkeypatch.setattr(bot_text.tracking, "touch", lambda _cid: None)
    monkeypatch.setattr(weather, "set_city_text", set_city)
    monkeypatch.setattr(vacation, "forget", lambda _cid: None)
    monkeypatch.setattr(bot_text.assistant, "chat_reply", chat)
    update = SimpleNamespace(effective_chat=SimpleNamespace(id="42"),
                             message=SimpleNamespace(text="Смени город на Alkmaar"))
    asyncio.run(bot_text.handle(update, SimpleNamespace(bot=object()), nothing))
    assert calls == [("42", "Alkmaar", {"confirm": True})]


def test_assistant_does_not_claim_actions():
    assert "«Готово»" in ai.CHAT_SYSTEM and "Сменить локацию" in ai.CHAT_SYSTEM


def test_back_under_chat_answer_keeps_it_and_opens_menu(monkeypatch):
    import bot_callbacks
    sent, edits = [], []

    class Message:
        async def edit_reply_markup(self, reply_markup=None):
            edits.append(reply_markup)

        async def edit_text(self, *_a, **_k):
            raise AssertionError("ответ не затирается словом «Готово.»")

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)

    monkeypatch.setattr(bot_callbacks.menu, "main_menu_screen", lambda _cid: ("Главная", [], "kb"))
    ctx = SimpleNamespace(q=SimpleNamespace(message=Message()), bot=Bot(), cid="42")
    asyncio.run(bot_callbacks._close(ctx))
    assert edits == [None] and sent[0]["text"] == "Главная" and sent[0]["reply_markup"] == "kb"
