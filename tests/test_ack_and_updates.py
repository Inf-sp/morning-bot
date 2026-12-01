"""Отклики без лишних сообщений и обработка обновлений: эфемерные ответы, 👌, ранний ответ на нажатие, старое."""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import ack  # noqa: E402
import update_processor  # noqa: E402


class _Bot:
    def __init__(self, reject=False):
        self.sent, self.reactions, self.reject = [], [], reject

    async def send_message(self, **kwargs):
        if self.reject and "api_kwargs" in kwargs:
            raise RuntimeError("Bad Request: unknown field")
        self.sent.append(kwargs)

    async def set_message_reaction(self, **kwargs):
        self.reactions.append(kwargs)


def test_notice_is_ephemeral_reply_to_a_fresh_tap_otherwise_plain():
    async def run():
        bot = _Bot()
        ack.set_callback("42", "q1")
        await ack.notice(bot, "42", "Выбор устарел.")
        assert bot.sent[-1]["api_kwargs"] == {"ephemeral_message_parameters": {"callback_query_id": "q1"}}
        ack.set_callback("42", None)
        await ack.notice(bot, "42", "Задание устарело.")
        assert "api_kwargs" not in bot.sent[-1]  # без нажатия — обычное сообщение
        rejecting = _Bot(reject=True)
        ack.set_callback("42", "q2")
        await ack.notice(rejecting, "42", "Подборка устарела.")
        assert rejecting.sent == [{"chat_id": "42", "text": "Подборка устарела."}]  # API отклонил — как раньше
    asyncio.run(run())


def test_added_reaction_once_and_only_on_own_chat_message():
    async def run():
        bot = _Bot()
        ack.set_message("42", 777)
        assert not await ack.react_added(bot, "43")  # чужой чат — ничего
        assert await ack.react_added(bot, "42") and not await ack.react_added(bot, "42")  # один раз
        assert bot.reactions == [{"chat_id": "42", "message_id": 777, "reaction": "👌"}]
    asyncio.run(run())


def test_busy_chat_answers_the_tap_before_waiting_in_queue():
    async def run():
        answered, order = [], []
        processor = update_processor.PerChatUpdateProcessor()

        async def query_answer():
            answered.append(1)

        def update(with_query):
            chat = SimpleNamespace(id=42)
            query = SimpleNamespace(answer=query_answer) if with_query else None
            return SimpleNamespace(effective_chat=chat, effective_user=None, callback_query=query)

        release = asyncio.Event()

        async def long_build():
            order.append("build")
            await release.wait()

        async def tap():
            order.append(f"tap after {len(answered)} answers")

        first = asyncio.create_task(processor.do_process_update(update(False), long_build()))
        await asyncio.sleep(0)
        second = asyncio.create_task(processor.do_process_update(update(True), tap()))
        await asyncio.sleep(0.01)
        assert answered == [1] and order == ["build"]  # ответ на нажатие — сразу, обработка ждёт очередь
        release.set()
        await asyncio.gather(first, second)
        assert order == ["build", "tap after 1 answers"]
    asyncio.run(run())


def test_old_messages_after_downtime_are_skipped_fresh_ones_pass():
    import bot
    from telegram.ext import ApplicationHandlerStop

    def message(age):
        return SimpleNamespace(message=SimpleNamespace(date=datetime.now(timezone.utc) - timedelta(seconds=age)),
                               effective_chat=SimpleNamespace(id=42))

    asyncio.run(bot._skip_stale_message(message(30), None))  # свежее — дальше по обработчикам
    try:
        asyncio.run(bot._skip_stale_message(message(bot.STALE_MESSAGE_SECONDS + 5), None))
        raise AssertionError("старое сообщение не отсеяно")
    except ApplicationHandlerStop:
        pass


def test_label_style_is_the_same_everywhere():
    """Подпись с двоеточием: одно значение — в той же строке, список — с новой строки «• »; перед «Пример:» — пустая
    строка: в «Слове дня», карточке нового слова и рецепте одинаково."""
    import sys
    sys.path.insert(0, os.path.dirname(__file__))
    from test_dictionary_formatting import _complete_study_entry
    from ui import learning as learning_ui
    from ui import menu as menu_ui
    import dictionary_import
    verb = {**_complete_study_entry("verdienen", "зарабатывать"), "pos": "глагол"}
    for text in (learning_ui.morning_words("🇳🇱", entries=[verb], language="Нидерландский").text,
                 dictionary_import._dict_entry_message(verb, status="added").text):
        assert "\n\nСпряжение:\n• ik verdien\n• jij/u/hij verdient\n• wij/jullie/zij verdienen\n\nПример: " in text
    recipe = menu_ui.food_menu({"name": "Омлет", "cuisine": "french", "ingredients": ["яйца 2 шт."],
                                "missing": ["зелень"], "steps": [{"text": "Взбей яйца"}]}, meal="breakfast",
                               from_fridge=True).text
    assert "Не хватает: зелень" in recipe and "Не хватает:\n" not in recipe


def test_label_lines_in_a_row_get_a_blank_line_between_them():
    from ui.builder import MessageBuilder
    b = MessageBuilder()
    b.title("🔴 Сбой NS")
    b.labeled_line("Причина", "сбой поезда.")
    b.labeled_line("Ожидаемое восстановление", "18:15.", lowercase=False)
    b.text_line("🚲 ")  # значок в начале строки — пустая строка встаёт перед ним
    b.labeled_line("Велосипед", "сухо")
    b.spacer()
    b.labeled_line("Причины")  # подпись-заголовок: пункты под ним и строки группы — вплотную
    b.bullet("ветер")
    b.labeled_line("Утром")
    b.labeled_line("Температура", "+4°", lowercase=False)
    b.labeled_line("Ветер", "5 м/с", lowercase=False)
    msg = b.build_stripped()
    assert msg.text == ("🔴 Сбой NS\n\nПричина: сбой поезда.\n\nОжидаемое восстановление: 18:15.\n\n🚲 Велосипед: сухо\n\n"
                        "Причины:\n• ветер\nУтром:\nТемпература: +4°\nВетер: 5 м/с")
    raw = msg.text.encode("utf-16-le")
    bold = [raw[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le") for e in msg.entities]
    assert bold == ["🔴 Сбой NS", "Причина:", "Ожидаемое восстановление:", "Велосипед:", "Причины:", "Утром:",
                    "Температура:", "Ветер:"]  # entities сдвинуты вместе со вставленной строкой
