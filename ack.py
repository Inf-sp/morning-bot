"""Короткие отклики на действия пользователя — без лишних сообщений в чате.

- `notice` — служебная фраза на нажатие кнопки («Выбор устарел…», «Задание устарело…») эфемерным ответом
  (Bot API 10.3–10.4, `ephemeral_message_parameters.callback_query_id`): видна только нажавшему и исчезает сама.
  Нет нажатия, прошло больше 15 с или Telegram отклонил поле — обычное сообщение, как раньше.
- `react_added` — реакция 👌 на сообщение пользователя, когда из него что-то добавлено (слово, фильм, вещь).

Текущее нажатие и текущее сообщение лежат в contextvars: их ставят `bot.answer_callback` и `bot_text.handle`,
поэтому вызывающему коду не нужно передавать запрос через все функции.
"""
import contextvars
import logging
import time

_log = logging.getLogger(__name__)

EPHEMERAL_WINDOW_S = 14  # Telegram принимает эфемерный ответ в течение 15 с после нажатия
ADDED_REACTION = "👌"

_CALLBACK = contextvars.ContextVar("ack_callback", default=None)  # (чат, id нажатия, время)
_MESSAGE = contextvars.ContextVar("ack_message", default=None)  # (чат, id сообщения пользователя)


def set_callback(cid, query_id) -> None:
    _CALLBACK.set((str(cid), str(query_id), time.monotonic()) if query_id else None)


def set_message(cid, message_id) -> None:
    _MESSAGE.set((str(cid), int(message_id)) if message_id else None)


async def notice(bot, cid, text, **kwargs):
    """Служебная фраза: эфемерным ответом на свежее нажатие в этом чате, иначе — обычным сообщением."""
    current = _CALLBACK.get()
    if current and current[0] == str(cid) and time.monotonic() - current[2] < EPHEMERAL_WINDOW_S:
        try:
            return await bot.send_message(
                chat_id=cid, text=text,
                api_kwargs={"ephemeral_message_parameters": {"callback_query_id": current[1]}}, **kwargs)
        except Exception as error:  # старый клиент или API без эфемерных сообщений — как раньше
            _log.info("ephemeral notice unavailable, plain message: %s", type(error).__name__)
    return await bot.send_message(chat_id=cid, text=text, **kwargs)


async def react_added(bot, cid) -> bool:
    """👌 на сообщение пользователя, из которого что-то добавлено; один раз на сообщение, ошибки не мешают."""
    current = _MESSAGE.get()
    if not current or current[0] != str(cid):
        return False
    _MESSAGE.set(None)
    try:
        await bot.set_message_reaction(chat_id=cid, message_id=current[1], reaction=ADDED_REACTION)
        return True
    except Exception as error:
        _log.info("added reaction not set: %s", type(error).__name__)
        return False
