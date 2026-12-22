"""Telegram transport adapters shared by the application bootstrap."""

import asyncio
import logging
import re
from urllib.parse import urlparse

from telegram import InlineKeyboardMarkup, InputMediaPhoto, Message
from telegram.error import BadRequest, TimedOut
from telegram.request import HTTPXRequest
from telegram.ext import ExtBot

import store
import util
from ui import headers

_log = logging.getLogger(__name__)
_CAPTION_MAX = 1024  # подпись к фото; длиннее — экран текстом, без шапки

class RetryingHTTPXRequest(HTTPXRequest):
    """Отдельный пул Telegram API с одним безопасным повтором ConnectTimeout.

    Повторяем только ошибку установления соединения: запрос ещё не был отправлен,
    поэтому sendMessage не может продублироваться.
    """

    @staticmethod
    def _request_label(url: str, request_data=None):
        path = urlparse(url).path.rstrip("/")
        endpoint = path.rsplit("/", 1)[-1] if path else ""
        operation = endpoint or "telegram_api"
        chat_id = None
        update_type = ""
        try:
            params = getattr(request_data, "parameters", None) or {}
            chat_id = params.get("chat_id") or params.get("chatId")
            if "callback_query_id" in params:
                update_type = "callback_query"
            elif "message_id" in params and "chat_id" in params:
                update_type = "message_edit"
            elif endpoint == "getUpdates":
                update_type = "polling"
            elif endpoint == "answerCallbackQuery":
                update_type = "callback_query"
            elif endpoint == "sendMessage":
                update_type = "message"
            elif endpoint == "sendRichMessage":
                update_type = "rich_message"
            elif endpoint == "sendRichMessageDraft":
                update_type = "rich_draft"
            elif endpoint == "editMessageText":
                update_type = "edit_message"
            elif endpoint == "sendPhoto":
                update_type = "photo"
            elif endpoint == "sendDocument":
                update_type = "document"
            elif endpoint == "sendPoll":
                update_type = "poll"
        except Exception:
            _log.debug("_request_label: ignored error", exc_info=True)
        return operation, chat_id, update_type

    async def do_request(self, *args, **kwargs):
        url = args[0] if args else ""
        request_data = args[2] if len(args) > 2 else kwargs.get("request_data")
        operation, chat_id, update_type = self._request_label(url, request_data)
        attempts = 0
        try:
            attempts += 1
            return await super().do_request(*args, **kwargs)
        except TimedOut as error:
            cause = error.__cause__
            timeout_type = "connect" if type(cause).__name__ == "ConnectTimeout" else "read/write/pool"
            _log.warning(
                "Telegram timeout operation=%s chat_id=%s update_type=%s timeout_type=%s attempts=%s",
                operation, chat_id, update_type, timeout_type, attempts,
            )
            if timeout_type != "connect":
                raise
            await asyncio.sleep(0.25)
            attempts += 1
            _log.warning(
                "Telegram timeout operation=%s chat_id=%s update_type=%s timeout_type=%s attempts=%s retry=1",
                operation, chat_id, update_type, timeout_type, attempts,
            )
            return await super().do_request(*args, **kwargs)


# Оформление кнопок по контракту AGENTS.md (Bot API 9.4): на кнопках нет эмодзи,
# цвет задаёт смысл. Главное меню разделов остаётся с эмодзи.
_MAIN_MENU_CALLBACKS = {"m_myday", "m_wardrobe", "m_food", "m_learn", "m_leisure", "m_settings"}
# Ведущие эмодзи: пиктограммы, символы, вариационный селектор, ZWJ, тон кожи, keycap «#️⃣».
_LEADING_EMOJI_RE = re.compile(
    r"^(?:[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2190-\u21FF\u2300-\u23FF"
    r"\u2934\u2935\u3030\u303D\u3297\u3299\u00A9\u00AE\u203C\u2049\u2122\u2139]"
    r"[\uFE0F\u200D\U0001F3FB-\U0001F3FF]*|[#*0-9]\uFE0F?\u20E3)+\s*"
)
# Исключения: отметки состояния, стрелки листания и флаги несут смысл, а не украшают.
_STATE_MARKS = ("✅", "□", "☑", "🟢", "🔴")
_ARROWS = ("⬅", "➡", "◀", "▶", "⏪", "⏩", "↩", "↪", "⬆", "⬇")
# «Вернуться из отпуска» — красная: выход из режима, как «Отключить».
_DELETE_RE = re.compile(r"^(?:Удалить|Очистить|Убрать|Отключить|Отмена|Не добавлять|Вернуться из отпуска)\b")
_ADD_RE = re.compile(r"^(?:Добавить|Создать)\b(?! образ)")  # «Создать образ» в Гардеробе — стандартного цвета
# Зелёные «создать новое» — только явный список, в самом верху. Цвет не выводится из подписи:
# любая новая кнопка («Другой…», «Новый…», «Ещё…») по умолчанию стандартного цвета и на своём месте.
_GREEN_RE = re.compile(
    r"^(?:Подобрать новое задание|Сгенерировать набор слов|Другой уровень\b.*|"
    r"Обновить|Подтвердить|Запустить тренировку)$"  # «Выбрать жанр» — стандартного цвета
)
# Одна логика для всех экранов: действие над коллекцией — зелёное, наверху под «Добавить…»; настройка — синяя,
# внизу прямо над «Назад | Главная».
_CHECK_RE = re.compile(r"^(?:Надо ли оно мне\?)$")  # действие шкафа
_PREFS_RE = re.compile(r"^Выбрать (?:предпочтения|язык)$")  # настройки
_DISLIKE_TOP = ("lz_cskip_",
                "movie_no_", "tv_no_", "book_no_", "lz_conc_x_", "w_look", "food_skip",
                "a_learn_skip")  # «Пропустить» (a_learn_skip — только старые сообщения)
_PAGE_COUNTER_RE = re.compile(r"^\s*\d+\s*(?:/|из)\s*\d+\s*$")  # «3/7», «3 / 7», «8 из 16» — счётчик страниц
_BACK_HOME_RE = re.compile(r"^(?:Главная|Назад)$")
_NAV_RE = re.compile(r"^(?:Главная|Назад|Настроить(?: .+)?|Показать списком|Показать карточками)$")
# Синие — только «Главная», «Назад» и «Настроить»; листание и «Показать списком» стандартные.
# «Мой чемодан» — синий по просьбе владельца: навигация отпуска, а не действие раздела.
_BLUE_RE = re.compile(r"^(?:Главная|Назад|Настроить(?: .+)?|Мой чемодан)$")
# Листание: эмодзи-стрелки ◀️/▶️ → «←»/«→» стандартного цвета.
_PAGER_ARROWS = {"◀️": "←", "◀": "←", "⬅️": "←", "⬅": "←", "▶️": "→", "▶": "→", "➡️": "→", "➡": "→"}
# Индикатор ожидания («Подбираю рецепт...») продолжает зелёное действие — тоже зелёный.
_WAIT_RE = re.compile(r"(?:\.\.\.|…)$")
# Уровни оформления: 2 — цвет + disabled, 1 — только цвет, 0 — только текст без
# эмодзи. Если Telegram отклонил поле, этот запрос повторяется уровнем ниже; следующие снова
# начинают с полного оформления — один отказ не делает неактивные кнопки нажимаемыми во всём боте.
_KEYBOARD_ERRORS = ("button", "keyboard", "reply markup", "reply_markup", "style", "disabled")
_buttons_enhanced = True  # совместимость: False — уже только текстовый уровень
_button_level = 2


def _is_flag(text):
    return len(text) >= 2 and all("\U0001F1E6" <= char <= "\U0001F1FF" for char in text[:2])


# Переключатели: в коде «✅ X» / «□ X», в чате — зелёная / стандартного цвета кнопка без значков.
_TOGGLE_ON = ("✅", "☑")
_TOGGLE_OFF = ("□", "⬜")


def _toggle(text):
    """(подпись без значков, стиль) для переключателя, иначе None."""
    if not text.startswith(_TOGGLE_ON + _TOGGLE_OFF):
        return None
    label = _LEADING_EMOJI_RE.sub("", text[1:].lstrip("\uFE0F").lstrip()).strip()
    if not label or _ADD_RE.match(label) or _DELETE_RE.match(label):
        return None
    # Выбрано — зелёная, не выбрано — стандартного цвета (не красная).
    return label, "success" if text.startswith(_TOGGLE_ON) else None


def _plain_label(text):
    """Подпись без декоративного эмодзи; None — эмодзи несёт смысл и остаётся."""
    if _is_flag(text) or text.startswith(_ARROWS) and not _NAV_RE.match(
            _LEADING_EMOJI_RE.sub("", text)):
        return None
    stripped = _LEADING_EMOJI_RE.sub("", text).strip()
    if not stripped:
        return None  # кнопка из одного значка
    is_action = _ADD_RE.match(stripped) or _DELETE_RE.match(stripped)
    if text.startswith(_STATE_MARKS) and not is_action:
        return None  # «✅ Комедия», «🟢 Яйца» — состояние, а не украшение
    return stripped


def _enhance_markup(markup, level=2):
    """Inline-клавиатура по контракту кнопок из AGENTS.md, либо None без изменений.

    Без эмодзи (кроме главного меню и исключений выше); зелёные — «Другой…/Ещё…/
    Подобрать…/Обновить» (самый верх) и «Добавить…» (под ними); красные —
    «Удалить…»; синие — «Главная», «Назад» и «Настроить»; ``noop``-кнопки (счётчик страниц,
    индикатор ожидания) становятся disabled (Bot API 10.3), индикатор ожидания — зелёный;
    переключатели «✅ X» / «□ X» — зелёная / стандартного цвета «X» (без цвета значки остаются);
    «Настроить | Главная» — в один столбец, «Главная» внизу.
    """
    if not isinstance(markup, InlineKeyboardMarkup):
        return None
    rows = markup.to_dict().get("inline_keyboard", [])
    callbacks = {button.get("callback_data") for row in rows for button in row}
    if callbacks and callbacks <= _MAIN_MENU_CALLBACKS:
        return None
    changed = False
    add_rows = set()
    refresh_rows = set()
    prefs_rows = set()
    # «Отметить» (у концертов «Пропустить») под карточками Досуга — самой первой строкой.
    dislike_rows = {
        index for index, row in enumerate(rows)
        if any(str(button.get("callback_data") or "").startswith(_DISLIKE_TOP) for button in row)
    }
    # Счётчик страниц «3/7» в строке листания не показываем — остаются только стрелки ← →.
    for row in rows:
        if any(str(button.get("text") or "").strip() in _PAGER_ARROWS for button in row):
            kept = [button for button in row if not (str(button.get("callback_data") or "") == "noop"
                                                     and _PAGE_COUNTER_RE.match(str(button.get("text") or "")))]
            if len(kept) != len(row):
                row[:] = kept
                changed = True
    for index, row in enumerate(rows):
        for button in row:
            text = str(button.get("text") or "")
            if text.strip() in _PAGER_ARROWS:
                button["text"] = _PAGER_ARROWS[text.strip()]
                changed = True
                continue
            toggle = _toggle(text) if level >= 1 else None
            if toggle:
                button["text"] = toggle[0]
                if toggle[1]:
                    button.setdefault("style", toggle[1])
                changed = True
                continue
            label = _plain_label(text)
            if label is not None and label != text:
                button["text"] = text = label
                changed = True
            if button.get("callback_data") == "noop":
                if level >= 1 and _WAIT_RE.search(text):
                    button["style"] = "success"
                    changed = True
                if level >= 2:
                    button.pop("callback_data")
                    button["disabled"] = {}
                    changed = True
                continue
            if label is None:
                continue
            # «Пропустить» под карточками — стандартного цвета, самой первой строкой (dislike_rows): она меняет кнопки
            # на «Добавить в … / Не рекомендовать» — красная там только «Не рекомендовать» (явный style).
            if text.strip() in ("Пропустить", "Отметить") and str(button.get("callback_data") or "").startswith(_DISLIKE_TOP):
                continue
            for pattern, style, bucket in (
                (_GREEN_RE, "success", refresh_rows), (_ADD_RE, "success", add_rows),
                (_PREFS_RE, "primary", prefs_rows),
                (_DELETE_RE, "danger", None), (_BLUE_RE, "primary", None),
            ):
                if pattern is _GREEN_RE and _CHECK_RE.match(text) and "style" not in button:
                    if level >= 1:
                        button["style"] = "success"
                        changed = True
                    add_rows.add(index)  # место — сразу под «Добавить…»
                    break
                if pattern.match(text):
                    # Явно заданный в коде цвет — и явно заданное место: не поднимаем наверх.
                    explicit = "style" in button
                    if level >= 1 and not explicit:
                        button["style"] = style
                        changed = True
                    if bucket is not None and not explicit:
                        bucket.add(index)
                    break
    for row in rows:
        # «Главная» всегда справа: слева «Назад» / «Настроить».
        home = [button for button in row if str(button.get("text") or "") == "Главная"]
        if home and len(row) > 1 and row[-1] is not home[0]:
            row.remove(home[0])
            row.append(home[0])
            changed = True
    if not changed:
        return None
    # Сверху «Другой/Обновить…», затем «Добавить…», дальше исходный порядок;
    # настройки («Выбрать предпочтения / язык») — синие, прямо над «Назад | Главная».
    order = sorted(
        (index for index in range(len(rows)) if index not in prefs_rows),
        key=lambda index: (
            index not in dislike_rows, index not in refresh_rows, index not in add_rows,
        ),
    )
    nav_at = next(
        (position for position, index in enumerate(order)
         if any(_BACK_HOME_RE.match(str(button.get("text") or "")) for button in rows[index])),
        len(order),
    )
    order[nav_at:nav_at] = sorted(prefs_rows)
    result = []
    for row in (rows[index] for index in order):
        # «Настроить | Главная» — в один столбец: «Настроить», в самом низу «Главная».
        texts = [str(button.get("text") or "") for button in row]
        if len(texts) == 2 and texts[0].startswith("Настроить") and texts[1] == "Главная":
            result += [[row[0]], [row[1]]]
        else:
            result.append(row)
    return {"inline_keyboard": result}


# Сколько раз бот менял или удалял сообщение (chat_id, message_id): индикатор ожидания по нему
# понимает, что обработчик уже показал новый экран, и не затирает его старыми кнопками.
_EDIT_ENDPOINTS = {"editMessageText", "editMessageCaption", "editMessageMedia",
                   "editMessageReplyMarkup", "deleteMessage"}
_message_edits: dict = {}
_MESSAGE_EDITS_MAX = 5000


def message_edits(chat_id, message_id) -> int:
    return _message_edits.get((str(chat_id), int(message_id or 0)), 0)


# Правки содержимого (не только кнопок) и отправки в чат: по ним «Другой…» понимает, заменил ли
# обработчик карточку на месте или прислал новую (тогда прежнюю удаляет роутер).
_CONTENT_ENDPOINTS = _EDIT_ENDPOINTS - {"editMessageReplyMarkup"}
_SEND_ENDPOINTS = {"sendMessage", "sendPhoto", "sendMediaGroup", "sendAnimation", "sendVideo", "sendPoll"}
_content_edits: dict = {}
_chat_sends: dict = {}


_last_markup: dict = {}  # (чат, сообщение) → кнопки последней правки обработчика (без плашки ожидания)


def _is_waiting_plaque(markup) -> bool:
    """Плашка ожидания роутера — одна неактивная кнопка noop."""
    rows = getattr(markup, "inline_keyboard", None)
    if rows is None and isinstance(markup, dict):
        rows = markup.get("inline_keyboard")
    buttons = [button for row in rows or () for button in row]
    data = [getattr(button, "callback_data", None) if not isinstance(button, dict) else button.get("callback_data")
            for button in buttons]
    return len(buttons) == 1 and data == ["noop"]


def last_markup(chat_id, message_id):
    """(есть ли правка, кнопки) последней правки обработчика: плашка ожидания роутера не в счёт; без кнопок — None."""
    key = (str(chat_id), int(message_id or 0))
    return (key in _last_markup), _last_markup.get(key)


def message_content_edits(chat_id, message_id) -> int:
    return _content_edits.get((str(chat_id), int(message_id or 0)), 0)


def chat_sends(chat_id) -> int:
    return _chat_sends.get(str(chat_id), 0)


def _count_edit(endpoint, data):
    if endpoint in _SEND_ENDPOINTS and data.get("chat_id") is not None:
        _chat_sends[str(data["chat_id"])] = _chat_sends.get(str(data["chat_id"]), 0) + 1
    if endpoint in _EDIT_ENDPOINTS and data.get("message_id"):
        if len(_message_edits) > _MESSAGE_EDITS_MAX:
            _message_edits.clear()  # ponytail: грубая очистка, счётчик нужен только на секунды нажатия
            _content_edits.clear()
        key = (str(data.get("chat_id")), int(data["message_id"]))
        _message_edits[key] = _message_edits.get(key, 0) + 1
        if endpoint != "deleteMessage" and not _is_waiting_plaque(data.get("reply_markup")):
            if len(_last_markup) > _MESSAGE_EDITS_MAX:
                _last_markup.clear()
            _last_markup[key] = data.get("reply_markup")
        if endpoint in _CONTENT_ENDPOINTS:
            _content_edits[key] = _content_edits.get(key, 0) + 1


# Экраны с картинкой-шапкой (ui/headers.py): (чат, сообщение) → ключ картинки; file_id — чтобы Telegram не качал её заново.
_headers: dict = {}
_header_files: dict = {}


def _header_file(key):
    return _header_files.get(key) or headers.url(key)


def _note_header(chat_id, sent, key, message_id=None):
    message_id = getattr(sent, "message_id", None) or message_id
    if message_id is None:
        return
    if len(_headers) > _MESSAGE_EDITS_MAX:
        _headers.clear()  # ключ нажатого экрана роутер восстановит по подписи (is_header)
    _headers[(str(chat_id), int(message_id))] = key
    photo = getattr(sent, "photo", None)
    if photo:
        _header_files[key] = photo[-1].file_id


def _header_of(chat_id, message_id) -> str:
    return _headers.get((str(chat_id), int(message_id or 0)), "")


def is_header(message) -> bool:
    """Нажатое сообщение — экран с шапкой, а не карточка с фото. После перезапуска бота ключ берётся из подписи."""
    if message is None or not getattr(message, "photo", None) or getattr(message, "message_id", None) is None:
        return False
    key = _header_of(message.chat_id, message.message_id) or headers.key(getattr(message, "caption", None))
    if key:
        _headers[(str(message.chat_id), int(message.message_id))] = key
    return bool(key)


# «Настроить продукты / шкаф / библиотеку» — свои данные дома; в отпуске эти кнопки не показываются.
_HOME_DATA_CALLBACKS = {"as_fridge_home", "w_closet", "lz_lib", "lz_settings"}


def _without_home_settings(markup, chat_id):
    """В отпуске убирает кнопки «🎚️ Настроить …» своих данных дома; без изменений — исходная разметка."""
    if not isinstance(markup, InlineKeyboardMarkup) or chat_id is None:
        return markup
    configure = [button for row in markup.inline_keyboard for button in row
                 if button.callback_data in _HOME_DATA_CALLBACKS and str(button.text).startswith("🎚️ Настроить")]
    if not configure:
        return markup
    import vacation
    if not vacation.active(str(chat_id)):
        return markup
    rows = [[button for button in row if button not in configure] for row in markup.inline_keyboard]
    return InlineKeyboardMarkup([row for row in rows if row])


class MenuCleanupBot(ExtBot):
    """Telegram delivery wrapper that keeps previously sent inline controls usable."""

    async def _post(self, endpoint, data=None, *, api_kwargs=None, **kwargs):
        data = {**(data or {}), **(api_kwargs or {})}
        # Правку и отправку считаем, только когда Telegram их принял («not modified» — экран уже такой же): по
        # счётчикам роутер решает, встал ли новый экран на место, — неудачная правка (фото, удалённое сообщение) не
        # должна выглядеть как новый экран.
        try:
            result = await self._deliver(endpoint, data, **kwargs)
        except BadRequest as error:
            if "not modified" in str(error).casefold():
                _count_edit(endpoint, data)
            raise
        _count_edit(endpoint, data)
        if endpoint in _SEND_ENDPOINTS | _CONTENT_ENDPOINTS and data.get("reply_markup") is not None:
            self._link_articles(data, result)
        return result

    def _link_articles(self, data, result):
        """Кнопка статьи, которая ещё собирается, сама станет ссылкой (journal.link_when_ready)."""
        message_id = data.get("message_id") or (result.get("message_id") if isinstance(result, dict) else None)
        try:
            import journal
            journal.link_when_ready(self, data.get("chat_id"), message_id, data["reply_markup"])
        except Exception:
            _log.debug("article link skipped", exc_info=True)

    async def _deliver(self, endpoint, data, **kwargs):
        if "reply_markup" in data:
            data["reply_markup"] = _without_home_settings(data["reply_markup"], data.get("chat_id"))
        start = _button_level if _buttons_enhanced else 0
        last_error = None
        for level in range(start, -1, -1):
            enhanced = _enhance_markup(data.get("reply_markup"), level)
            if enhanced is None:
                return await super()._post(endpoint, data, **kwargs)
            try:
                result = await super()._post(endpoint, {**data, "reply_markup": enhanced}, **kwargs)
            except BadRequest as error:
                if "not modified" in str(error).casefold():
                    raise
                last_error = error
                if not any(marker in str(error).casefold() for marker in _KEYBOARD_ERRORS):
                    break  # ошибка не про кнопки — сразу исходный запрос
                continue
            if level < start:
                _log.warning("Telegram rejected button fields in %s; sent with button level %s: %s",
                             endpoint, level, last_error)
            return result
        # Даже текстовый уровень не прошёл — ошибка не в кнопках: исходный запрос.
        return await super()._post(endpoint, data, **kwargs)

    @staticmethod
    def _without_link_preview(kwargs):
        """Глобальный UI-контракт: бот не прикрепляет превью ссылок (фото — обычным фото с подписью, статьи — кнопкой)."""
        kwargs = dict(kwargs)
        kwargs.pop("link_preview_options", None)
        kwargs["disable_web_page_preview"] = True
        return kwargs

    @staticmethod
    def _header_caption(args, kwargs):
        """(ключ картинки, подпись к фото) экрана с шапкой; без шапки или текст длиннее подписи — ("", {})."""
        text = kwargs["text"] if "text" in kwargs else (args[0] if args else "")
        key = headers.key(text) if len(args) <= 1 else ""
        if not key or len(str(text).encode("utf-16-le")) // 2 > _CAPTION_MAX:
            return "", {}
        caption = {name: value for name, value in kwargs.items()
                   if name not in ("text", "entities", "link_preview_options", "disable_web_page_preview")}
        return key, {**caption, "caption": text, "caption_entities": kwargs.get("entities")}

    @staticmethod
    def _header_failed(key, error):
        """Картинка не ушла: экран важнее шапки. «Not modified» — экран уже такой, это решает вызвавший."""
        if util.not_modified(error):
            raise error
        _header_files.pop(key, None)
        _log.warning("screen header rejected: %s", error)

    async def _send_screen(self, chat_id, args, kwargs):
        """Экран с шапкой — фото с подписью; остальное — текст. Telegram не принял картинку — тот же экран текстом."""
        key, caption = self._header_caption(args, kwargs)
        if key:
            try:
                sent = await super().send_photo(chat_id, photo=_header_file(key), **caption)
                _note_header(chat_id, sent, key)
                return sent
            except BadRequest as error:
                self._header_failed(key, error)
        return await super().send_message(chat_id, *args, **self._without_link_preview(kwargs))

    def mark_transient_message(self, chat_id, message_id):
        """Compatibility hook: temporary screens now remain available in chat."""
        key = str(chat_id)
        store.transient_message.pop(key, None)
        store.clear_persisted_transient_message_id(key)

    def mark_persistent_inline_message(self, chat_id, message_id):
        """Не снимает кнопки с полезной карточки при следующих сообщениях бота."""
        key = str(chat_id)
        if message_id and store.last_inline_message.get(key) == message_id:
            store.last_inline_message.pop(key, None)
        if message_id and store.transient_message.get(key) == message_id:
            store.transient_message.pop(key, None)
        if message_id:
            store.clear_persisted_transient_message_id(key, message_id)

    async def _delete_transient(self, chat_id):
        """Forget legacy cleanup markers without deleting a message or its buttons."""
        key = str(chat_id)
        store.transient_message.pop(key, None)
        store.last_inline_message.pop(key, None)
        store.clear_persisted_transient_message_id(key)

    async def _pre_send(self, chat_id):
        await self._delete_transient(chat_id)

    def _post_send(self, chat_id, msg, transient=False, persistent_inline=False):
        if (not persistent_inline
                and isinstance(getattr(msg, "reply_markup", None), InlineKeyboardMarkup)):
            store.last_inline_message[str(chat_id)] = msg.message_id
        if transient:
            self.mark_transient_message(chat_id, msg.message_id)

    async def _send_message_once(self, chat_id, *args, **kwargs):
        transient = kwargs.pop("transient", False)
        preserve_previous_inline = kwargs.pop("preserve_previous_inline", False)
        persistent_inline = kwargs.pop("persistent_inline", False)
        send = asyncio.create_task(self._send_screen(chat_id, args, kwargs))
        if preserve_previous_inline:
            msg = await send
        else:
            msg, _ = await asyncio.gather(send, self._pre_send(chat_id))
        self._post_send(
            chat_id, msg, transient=transient, persistent_inline=persistent_inline)
        return msg

    async def send_message(self, chat_id, *args, **kwargs):
        """Безопасная единая отправка: Telegram не принимает текст длиннее 4096.

        Большинство экранов вызывают ``bot.send_message`` напрямую, поэтому
        защита здесь покрывает и AI-ответы, и редкие длинные служебные карточки.
        Для HTML оставляем специальным доставщикам их разметочное разбиение.
        """
        text = kwargs.get("text") if "text" in kwargs else (args[0] if args else "")
        if (isinstance(text, str) and not kwargs.get("parse_mode")
                and len(text.encode("utf-16-le")) // 2 > 4000):
            entities = kwargs.get("entities")
            chunks = util.chunk_text_with_entities(text, entities, 4000)
            tail_args = args[1:] if args else ()
            last = None
            for index, (chunk_text, chunk_entities) in enumerate(chunks):
                part = dict(kwargs)
                part["text"] = chunk_text
                if chunk_entities:
                    part["entities"] = chunk_entities
                else:
                    part.pop("entities", None)
                if index < len(chunks) - 1:
                    part.pop("reply_markup", None)
                    part.pop("transient", None)
                    part.pop("persistent_inline", None)
                last = await self._send_message_once(chat_id, *tail_args, **part)
            return last
        return await self._send_message_once(chat_id, *args, **kwargs)

    async def edit_message_text(self, *args, **kwargs):
        """Следующий экран на месте прежнего. С шапкой: та же картинка — меняется подпись, другая (или был текст) —
        фото с подписью. Без шапки поверх шапки: фото текстом не станет — новое сообщение, прежнее удаляется."""
        key, caption = self._header_caption(args, kwargs)
        chat_id, message_id = kwargs.get("chat_id"), kwargs.get("message_id")
        shown = _header_of(chat_id, message_id)
        if key and message_id is not None:
            try:
                if shown == key:
                    return await super().edit_message_caption(**caption)
                media = InputMediaPhoto(_header_file(key), **{
                    name: caption.pop(name) for name in ("caption", "caption_entities", "parse_mode") if name in caption})
                sent = await super().edit_message_media(media=media, **caption)
                _note_header(chat_id, sent, key, message_id)
                return sent
            except BadRequest as error:
                self._header_failed(key, error)
        if not shown:
            return await super().edit_message_text(*args, **self._without_link_preview(kwargs))
        text = kwargs["text"] if "text" in kwargs else args[0]
        fresh = {name: kwargs[name] for name in ("entities", "parse_mode", "reply_markup") if name in kwargs}
        sent = await self.send_message(chat_id, text=text, **fresh)
        _headers.pop((str(chat_id), int(message_id)), None)
        try:
            await self.delete_message(chat_id=chat_id, message_id=message_id)
        except Exception:
            _log.debug("old header screen not deleted", exc_info=True)
        return sent

    async def edit_message_media(self, *args, **kwargs):
        """Карточка с фото (фильм, артист) встала на место экрана с шапкой — это больше не шапка."""
        _headers.pop((str(kwargs.get("chat_id")), int(kwargs.get("message_id") or 0)), None)
        return await super().edit_message_media(*args, **kwargs)

    async def _send_rich_message_once(self, chat_id, rich_message, **kwargs):
        """Send a Bot API Rich Message while preserving normal send semantics.

        PTB 21.x intentionally exposes ``do_api_request`` for Bot API methods
        that have appeared before the SDK has typed wrappers.  This stays here,
        rather than in every UI module, so transient-screen cleanup, inline
        button preservation and first-feedback telemetry keep working exactly
        like they do for ``send_message``.
        """
        transient = kwargs.pop("transient", False)
        preserve_previous_inline = kwargs.pop("preserve_previous_inline", False)
        persistent_inline = kwargs.pop("persistent_inline", False)
        api_kwargs = {"chat_id": chat_id, "rich_message": rich_message}
        for key in (
            "reply_markup", "disable_notification", "protect_content",
            "message_thread_id", "business_connection_id", "message_effect_id",
            "reply_parameters",
        ):
            value = kwargs.pop(key, None)
            if value is not None:
                api_kwargs[key] = value
        # Keep unknown caller options visible instead of silently discarding a
        # future Bot API field. They are still sent through PTB's public API.
        api_kwargs.update({key: value for key, value in kwargs.items() if value is not None})
        send = asyncio.create_task(self.do_api_request(
            "sendRichMessage", api_kwargs=api_kwargs, return_type=Message,
        ))
        if preserve_previous_inline:
            msg = await send
        else:
            msg, _ = await asyncio.gather(send, self._pre_send(chat_id))
        self._post_send(
            chat_id, msg, transient=transient, persistent_inline=persistent_inline,
        )
        return msg

    async def send_rich_message(self, chat_id, rich_message, **kwargs):
        """Public project adapter for Bot API ``sendRichMessage``.

        Callers always supply a classic fallback through ``rich_delivery``;
        this method deliberately only handles the successful Rich transport.
        """
        return await self._send_rich_message_once(chat_id, rich_message, **kwargs)

    async def edit_rich_message(self, chat_id, message_id, rich_message, **kwargs):
        """Public project adapter for ``editMessageText.rich_message``."""
        api_kwargs = {
            "chat_id": chat_id,
            "message_id": message_id,
            "rich_message": rich_message,
        }
        for key in ("reply_markup", "business_connection_id"):
            value = kwargs.pop(key, None)
            if value is not None:
                api_kwargs[key] = value
        api_kwargs.update({key: value for key, value in kwargs.items() if value is not None})
        edit = asyncio.create_task(self.do_api_request(
            "editMessageText", api_kwargs=api_kwargs, return_type=Message,
        ))
        return await edit

    async def send_message_draft(self, chat_id, draft_id, text=""):
        """Живой черновик ответа (Bot API 9.3+): исчезает сам, итог отправляет send_message.

        Bot API требует text длиной 1–4096 символов, поэтому пустой текст заменяется на «Думаю…».
        """
        text = str(text or "").strip() or "Думаю…"
        draft = asyncio.create_task(self.do_api_request(
            "sendMessageDraft",
            api_kwargs={"chat_id": chat_id, "draft_id": int(draft_id), "text": text[:4000]},
        ))
        return await draft

    async def send_rich_message_draft(self, chat_id, draft_id, rich_message, **kwargs):
        """Send the short-lived Rich draft used by the free-chat stream."""
        api_kwargs = {
            "chat_id": chat_id,
            "draft_id": int(draft_id),
            "rich_message": rich_message,
        }
        value = kwargs.pop("message_thread_id", None)
        if value is not None:
            api_kwargs["message_thread_id"] = value
        api_kwargs.update({key: value for key, value in kwargs.items() if value is not None})
        draft = asyncio.create_task(self.do_api_request(
            "sendRichMessageDraft", api_kwargs=api_kwargs,
        ))
        return await draft

    async def send_photo(self, chat_id, *args, **kwargs):
        send = asyncio.create_task(super().send_photo(chat_id, *args, **kwargs))
        msg, _ = await asyncio.gather(send, self._pre_send(chat_id))
        self._post_send(chat_id, msg)
        return msg

    async def send_document(self, chat_id, *args, **kwargs):
        send = asyncio.create_task(super().send_document(chat_id, *args, **kwargs))
        msg, _ = await asyncio.gather(send, self._pre_send(chat_id))
        self._post_send(chat_id, msg)
        return msg

    async def send_poll(self, chat_id, *args, **kwargs):
        send = asyncio.create_task(super().send_poll(chat_id, *args, **kwargs))
        msg, _ = await asyncio.gather(send, self._pre_send(chat_id))
        self._post_send(chat_id, msg)
        return msg
