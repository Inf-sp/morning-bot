"""Обработка обновлений Telegram: разные чаты — параллельно, один чат — строго по очереди.

python-telegram-bot по умолчанию обрабатывает обновления по одному: пока один пользователь ждёт ответа ИИ (до 15 с),
нажатия и сообщения всех остальных стоят в очереди. Здесь у каждого чата своя очередь (asyncio.Lock): внутри чата
порядок как прежде (двойное нажатие, ввод после вопроса), а чаты друг друга не ждут.
"""
import asyncio

from telegram.ext import BaseUpdateProcessor

MAX_CONCURRENT_UPDATES = 32
MAX_QUEUED_PRESSES = 3  # нажатий в очереди занятого чата; лишние отвечаем сразу и не выполняем
BUSY_TEXT = "Секунду, ещё выполняю прошлые нажатия"


def chat_key(update):
    """Чей это апдейт: чат, иначе пользователь (ответ на опрос), иначе общая очередь."""
    chat = getattr(update, "effective_chat", None)
    if chat is not None:
        return f"chat:{chat.id}"
    user = getattr(update, "effective_user", None)
    return f"user:{user.id}" if user is not None else "other"


def answer_early(update, text=None):
    """Ответ на нажатие кнопки в фоне, до очереди чата; повторный ответ в обработчике глушится там же."""
    query = getattr(update, "callback_query", None)
    if query is None:
        return None
    task = asyncio.ensure_future(query.answer(text) if text else query.answer())
    _EARLY_ANSWERS.add(task)
    task.add_done_callback(_finish_early_answer)
    return task


_EARLY_ANSWERS = set()  # ссылки на фоновые ответы, пока они идут (иначе задачу может собрать сборщик мусора)


def _finish_early_answer(task):
    _EARLY_ANSWERS.discard(task)
    if not task.cancelled():
        task.exception()  # прочитать ошибку («уже отвечено» и т. п.), чтобы не было предупреждения в логе


class PerChatUpdateProcessor(BaseUpdateProcessor):
    def __init__(self, max_concurrent_updates: int = MAX_CONCURRENT_UPDATES):
        super().__init__(max_concurrent_updates)
        self._locks = {}
        self._waiting = {}
        self._presses = {}

    async def do_process_update(self, update, coroutine) -> None:
        key = chat_key(update)
        lock = self._locks.setdefault(key, asyncio.Lock())
        press = getattr(update, "callback_query", None) is not None
        if lock.locked():  # чат занят долгой сборкой — нажатие отвечаем сразу, а не после очереди (часики до 15 с)
            if press and self._presses.get(key, 0) >= MAX_QUEUED_PRESSES:
                # Чат «долбит» кнопки: ждущие нажатия держат общий семафор и тормозят остальные чаты. Лишнее
                # нажатие отвечаем и отбрасываем; сообщения не отбрасываем никогда.
                answer_early(update, BUSY_TEXT)
                coroutine.close()
                return
            answer_early(update)
            if press:
                self._presses[key] = self._presses.get(key, 0) + 1
        else:
            press = False  # выполняется сразу — в очередь не входит
        self._waiting[key] = self._waiting.get(key, 0) + 1
        try:
            async with lock:
                if press:
                    press = self._dequeue_press(key)
                await coroutine
        finally:
            if press:  # отменено, пока ждало очереди
                self._dequeue_press(key)
            self._waiting[key] -= 1
            if not self._waiting[key]:  # очередь чата пуста — замок не копится в памяти
                self._waiting.pop(key, None)
                self._locks.pop(key, None)

    def _dequeue_press(self, key) -> bool:
        self._presses[key] -= 1
        if not self._presses[key]:
            self._presses.pop(key, None)
        return False

    async def initialize(self) -> None:
        return None

    async def shutdown(self) -> None:
        return None
