"""Ассистент: любой вопрос в чате — ответ ИИ; разделы открываются только кнопками, из чата — команды добавления."""
import asyncio
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import assistant
import assistant_context
import fridge

QUESTIONS = [
    "Концерты рядом",  # раньше — список концертов вместо ответа
    "Когда концерт Tove Lo?",
    "Посоветуй фильм",
    "Что надеть?",
    "Какая погода завтра",
    "Ужин?",
    "Что сегодня?",
    "Слово дня",
    "Учить английский",
]


@pytest.mark.parametrize("question", QUESTIONS)
def test_every_question_gets_an_ai_answer(monkeypatch, question):
    calls, sent = [], []
    monkeypatch.setattr(assistant.store, "chat_history", {})
    monkeypatch.setattr(assistant.research, "requires_explicit_web_search", lambda _text: False)
    monkeypatch.setattr(assistant.research, "needs_fresh_facts", lambda _text: False)
    monkeypatch.setattr(assistant_context, "build", lambda _cid, _text: "")

    async def no_draft(*_a, **_k):
        return None

    class Status:
        async def stop(self, delete=True):
            return None

        async def replace(self, text, **_kwargs):
            sent.append(text)
            return True

    async def start(*_a, **_k):
        return Status()

    async def chain(history, _cid):
        calls.append(history[-1]["content"])
        return "Ответ по делу"

    class Bot:
        async def send_chat_action(self, **_k):
            return None

        async def send_message(self, **kwargs):
            raise AssertionError(f"раздел вместо ответа: {kwargs}")

    monkeypatch.setattr(assistant.rich_delivery, "start_draft", no_draft)
    monkeypatch.setattr(assistant.util.StatusManager, "start", start)
    monkeypatch.setattr(assistant.ai, "achat_chain", chain)
    asyncio.run(assistant.chat_reply(Bot(), "42", question))
    assert len(calls) == 1 and calls[0].startswith(question) and "Справка: сегодня " in calls[0]  # дата — в запросе
    assert len(sent) == 1 and sent[0].startswith("Ответ по делу")
    assert assistant.store.chat_history["42"][0]["content"] == question  # в истории — только вопрос


def test_wardrobe_and_fridge_add_commands_are_recognised():
    detect = assistant.detect_wardrobe_add
    assert detect("Добавь в шкаф чёрную футболку Uniqlo") == "чёрную футболку Uniqlo"
    assert detect("добавь мне в гардероб: белые кеды, синие джинсы") == "белые кеды, синие джинсы"
    assert detect("Добавь бежевую ветровку в шкаф") == "бежевую ветровку"
    assert detect("добавь вещь синие джинсы") == "синие джинсы"
    assert detect("добавь в шкаф") == ""  # без вещи — спросить, что добавить
    assert detect("что у меня в шкафу?") is None and detect("добавь в словарь bespreken") is None
    assert fridge._fridge_payload_from_chat("добавь молоко и яйца в холодильник") == "молоко и яйца"
    assert fridge._fridge_payload_from_chat("добавь в холодильник: сыр") == "сыр"


@pytest.mark.parametrize("text, expected", [
    ("Добавь в шкаф чёрную футболку", "wardrobe"),
    ("добавь молоко в холодильник", "fridge"),
])
def test_add_commands_are_not_taken_by_dictionary(monkeypatch, text, expected):
    import bot_text
    handled = []

    async def wardrobe_add(_bot, _cid, payload):
        handled.append(("wardrobe", payload))

    async def fridge_add(_bot, _cid, payload, *_a):
        handled.append(("fridge", payload))

    async def dictionary(*_args):
        raise AssertionError("dictionary must not see wardrobe or fridge commands")

    async def nothing(*_args):
        return None

    monkeypatch.setattr(bot_text.access, "is_allowed", lambda _cid: True)
    monkeypatch.setattr(bot_text.tracking, "touch", lambda _cid: None)
    import wardrobe
    monkeypatch.setattr(wardrobe, "add_item", wardrobe_add)
    monkeypatch.setattr(fridge, "fridge_add_done", fridge_add)
    monkeypatch.setattr(bot_text.dictionary_import, "try_add_dict_from_chat", dictionary)
    update = SimpleNamespace(effective_chat=SimpleNamespace(id="42"), message=SimpleNamespace(text=text))
    asyncio.run(bot_text.handle(update, SimpleNamespace(bot=object()), nothing))
    assert [kind for kind, _payload in handled] == [expected]


def test_concert_question_gets_upcoming_concerts_of_my_artists(monkeypatch):
    import leisure_concerts
    monkeypatch.setattr(leisure_concerts, "cached_favorite_concerts", lambda _cid, _limit: [
        {"artist": "Tove Lo", "date": "2026-11-12", "time": "20:00", "venue": "AFAS Live", "city": "Amsterdam"}])
    assert "concerts" in assistant_context.topics("Когда концерт Tove Lo?")
    block = assistant_context._concerts("42")
    assert "Tove Lo — 2026-11-12, 20:00, AFAS Live, Amsterdam" in block


def test_fresh_fact_question_is_answered_from_a_fresh_english_search(monkeypatch):
    import research
    assert research.needs_fresh_facts("Когда выйдет сериал о Гарри Поттере?")
    assert research.needs_fresh_facts("Дата премьеры нового сезона Severance")
    assert not research.needs_fresh_facts("Что надеть сегодня?") and not research.needs_fresh_facts("Посоветуй фильм")
    searched, calls = [], []
    monkeypatch.setattr(assistant.store, "chat_history", {})
    monkeypatch.setattr(assistant_context, "build", lambda _cid, _text: "")
    monkeypatch.setattr(assistant, "_english_query", lambda _text: "HBO Harry Potter series release date")
    monkeypatch.setattr(assistant.research, "web_search", lambda query, n, **kw: searched.append((query, n, kw["scenario"]))
                        or [{"title": "HBO confirms Harry Potter premiere", "content": "The series premieres December 25, 2026 on HBO Max."}])

    async def no_draft(*_a, **_k):
        return None

    class Status:
        async def stop(self, delete=True):
            return None

        async def replace(self, text, **_kwargs):
            return True

    async def start(*_a, **_k):
        return Status()

    async def chain(history, _cid):
        calls.append(history[-1]["content"])
        return "Подтверждено 25 декабря 2026 года!\nЧто известно:\n- 8 серий"

    class Bot:
        async def send_chat_action(self, **_k):
            return None

    monkeypatch.setattr(assistant.rich_delivery, "start_draft", no_draft)
    monkeypatch.setattr(assistant.util.StatusManager, "start", start)
    monkeypatch.setattr(assistant.ai, "achat_chain", chain)
    asyncio.run(assistant.chat_reply(Bot(), "42", "Когда выйдет сериал о Гарри Поттере?"))
    assert searched == [("HBO Harry Potter series release date", 5, "fresh_facts")]
    assert "December 25, 2026" in calls[0] and "не по своим старым знаниям" in calls[0]
    assert "December" not in assistant.store.chat_history["42"][0]["content"]  # источники не копятся в истории


def test_answer_keeps_its_final_period_and_bot_style_bullets():
    from ui.assistant import assistant_answer
    one = assistant_answer("Точного срока пока нет — сериал в разработке у HBO Max.")
    assert one.text == "Точного срока пока нет — сериал в разработке у HBO Max." and not one.entities
    many = assistant_answer("Подтверждено 25 декабря 2026 года!\nЧто известно:\n* Первый сезон — 8 серий.")
    assert many.text == "Подтверждено 25 декабря 2026 года!\n\nЧто известно:\n• Первый сезон — 8 серий."


def test_answer_cut_mid_phrase_ends_at_the_last_full_sentence():
    cut = "25 декабря 2026 года – премьера первого сезона.\n\nСериал будет выпускаться HBO, первый сезон охватит «Гарри Поттер и"
    assert assistant._with_final_period(cut) == "25 декабря 2026 года – премьера первого сезона."
    assert assistant._with_final_period("Да, это так") == "Да, это так."  # просто без точки — дописать
    assert assistant._with_final_period("Первый сезон — 8 серий и") == "Первый сезон — 8 серий и…"


def test_short_direct_answer_on_the_first_line_is_bold():
    from ui.assistant import assistant_answer
    msg = assistant_answer("25 декабря 2026 г.\nПремьера первого сезона запланирована на этот день.")
    bold = [msg.text[e.offset:e.offset + e.length] for e in msg.entities if e.type == "bold"]
    assert msg.text == "25 декабря 2026 г.\n\nПремьера первого сезона запланирована на этот день." and bold == [
        "25 декабря 2026 г."]


def test_user_city_is_marked_as_his_own_not_of_people_he_asks_about(monkeypatch):
    import ai
    monkeypatch.setattr(assistant.store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    line = assistant._today_line("42")
    assert line.startswith("Справка: сегодня ") and "сам пользователь живёт в Alkmaar" in line
    system = ai._chat_system()
    assert "не переноси на них его город" in system and "держись его во всех следующих ответах" in system


def test_examples_of_a_foreign_word_become_an_explicit_word_question():
    import assistant
    asked = assistant._examples_request("Примеры hierbij")
    assert "«hierbij»" in asked and "фраза → перевод" in asked
    assert assistant._examples_request("примеры со словом «eigenlijk»").count("«eigenlijk»") == 2
    assert assistant._examples_request("Примеры блюд из курицы") == "Примеры блюд из курицы"  # русское — как есть
