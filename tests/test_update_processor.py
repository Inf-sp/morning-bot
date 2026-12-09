import asyncio
import os
from types import SimpleNamespace

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import update_processor


def _update(chat):
    return SimpleNamespace(effective_chat=SimpleNamespace(id=chat), effective_user=None)


def test_other_chats_do_not_wait_but_one_chat_keeps_order():
    log = []

    async def handler(name, delay):
        log.append(f"{name}+")
        await asyncio.sleep(delay)
        log.append(f"{name}-")

    async def main():
        processor = update_processor.PerChatUpdateProcessor(8)
        await asyncio.gather(
            processor.process_update(_update(1), handler("a1", 0.05)),  # долгий ответ ИИ в чате 1
            processor.process_update(_update(1), handler("a2", 0)),  # второе нажатие в том же чате — после первого
            processor.process_update(_update(2), handler("b1", 0)),  # другой чат — не ждёт
        )
        return processor

    processor = asyncio.run(main())
    assert log.index("b1-") < log.index("a1-")  # чужой чат закончил раньше долгого ответа
    assert log.index("a1-") < log.index("a2+")  # в одном чате — строго по очереди
    assert processor._locks == {} and processor._waiting == {}  # замки не копятся


def test_poll_answers_are_queued_per_user():
    update = SimpleNamespace(effective_chat=None, effective_user=SimpleNamespace(id=7))
    assert update_processor.chat_key(update) == "user:7"
    assert update_processor.chat_key(SimpleNamespace(effective_chat=None, effective_user=None)) == "other"


def test_extra_presses_of_a_busy_chat_are_answered_and_dropped_messages_are_kept():
    answers, ran = [], []

    def _press(chat, name):
        async def answer(text=None):
            answers.append((name, text))
        return SimpleNamespace(effective_chat=SimpleNamespace(id=chat), effective_user=None,
                               callback_query=SimpleNamespace(answer=answer))

    async def handler(name, delay=0):
        ran.append(name)
        await asyncio.sleep(delay)

    async def main():
        processor = update_processor.PerChatUpdateProcessor(32)
        busy = asyncio.ensure_future(processor.process_update(_update(1), handler("slow", 0.05)))
        await asyncio.sleep(0)
        jobs = [processor.process_update(_press(1, f"p{i}"), handler(f"p{i}")) for i in range(5)]
        jobs.append(processor.process_update(_update(1), handler("msg")))  # сообщение не отбрасывается
        await asyncio.gather(busy, *jobs)
        await asyncio.sleep(0)
        return processor

    processor = asyncio.run(main())
    assert ran == ["slow", "p0", "p1", "p2", "msg"]
    busy = [name for name, text in answers if text == update_processor.BUSY_TEXT]
    assert busy == ["p3", "p4"]
    assert processor._presses == {} and processor._locks == {} and processor._waiting == {}
