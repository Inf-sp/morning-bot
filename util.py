import asyncio
import contextlib
import contextvars
import logging
import random
import re
import threading
import time
from html import escape as _html_escape

_log = logging.getLogger(__name__)

_WEEKDAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
_WEEKDAY_SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
_MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня",
           "июля", "августа", "сентября", "октября", "ноября", "декабря"]
_TTL_CACHE = {}
_TTL_CACHE_MAX = 1024

LOADING_PHRASES = [
    "⏳ Готовлю ответ...",
    "🔍 Ищу нужное...",
    "🔍 Собираю данные...",
    "⏳ Разбираю вопрос...",
    "📝 Пишу ответ...",
]

def local_today():
    """Сегодня по часовому поясу бота (config.TZ, Амстердам), а не сервера: VM живёт в UTC, и с 00:00 до 01:00–02:00
    по Амстердаму date.today() ещё вчерашний."""
    from datetime import datetime
    import config
    return datetime.now(config.TZ).date()


def loading_phrase() -> str:
    return random.choice(LOADING_PHRASES)


_BACKGROUND_TASKS = set()
_OFF_LOOP_STARTED = {}
OFF_LOOP_RETRY_SECONDS = 600
OFF_LOOP_FAIL_SECONDS = 3600  # сборка упала или вернула пусто — следующая попытка не раньше чем через час


async def _detached(coro):
    import tracking  # задача — в копии контекста: действие пользователя и его лимит остаются у него
    tracking.detach_action()
    return await coro


def background(coro, name="background"):
    """Фоновая задача со ссылкой (без неё loop держит weakref и GC может её собрать) и логом ошибки; без лимита
    времени действия, из которого её запустили."""
    task = asyncio.create_task(_detached(coro))
    _BACKGROUND_TASKS.add(task)

    def done(finished):
        _BACKGROUND_TASKS.discard(finished)
        if not finished.cancelled() and finished.exception() is not None:
            _log.warning("%s failed", name, exc_info=finished.exception())

    task.add_done_callback(done)
    return task


def on_event_loop() -> bool:
    """True — код идёт в потоке событий бота: синхронная сеть или AI здесь заморозят всех пользователей."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def build_off_loop(key, func, *args) -> None:
    """Запускает func(*args) в отдельном потоке, не дожидаясь результата: из потока событий — в его executor, из
    рабочего потока — фоновым потоком.

    Один запуск на key не чаще OFF_LOOP_RETRY_SECONDS; если сборка упала или вернула пусто — следующая не раньше
    OFF_LOOP_FAIL_SECONDS (без этого каждое открытие экрана снова звало ИИ, который не отвечает).
    """
    now = time.monotonic()
    started = _OFF_LOOP_STARTED.get(key)
    if started is not None and now - started < OFF_LOOP_RETRY_SECONDS:
        return
    _OFF_LOOP_STARTED[key] = now

    def failed():
        _OFF_LOOP_STARTED[key] = time.monotonic() + OFF_LOOP_FAIL_SECONDS - OFF_LOOP_RETRY_SECONDS

    def guarded(*call_args):
        try:
            result = func(*call_args)
        except Exception:
            failed()
            raise
        if not result:
            failed()
        return result

    def done(future):
        if not future.cancelled() and future.exception() is not None:
            _log.warning("off-loop build %s failed", key, exc_info=future.exception())

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # Вызов из рабочего потока (экран собирается в asyncio.to_thread): цикла событий тут нет —
        # раньше это падало RuntimeError, и экран открывался только со второго раза. Запускаем фоновым потоком.
        def run():
            try:
                guarded(*args)
            except Exception:
                _log.warning("off-loop build %s failed", key, exc_info=True)

        threading.Thread(target=run, name=f"off-loop-{key}", daemon=True).start()
        return
    loop.run_in_executor(None, guarded, *args).add_done_callback(done)


# Нажатие кнопки: сюда StatusManager отмечает «у сценария свой индикатор» — плашка роутера не ставится второй.
status_marks: contextvars.ContextVar = contextvars.ContextVar("status_marks", default=None)
# Внутри bot_callbacks._replaced: возврат прежних кнопок ждёт решения, удаляется ли карточка (без мигания).
pending_restores: contextvars.ContextVar = contextvars.ContextVar("pending_restores", default=None)


async def restore_later(restore):
    """Вернуть прежние кнопки: сразу или после решения _replaced (удалённой карточке кнопки не нужны)."""
    pending = pending_restores.get()
    if pending is None:
        await restore()
    else:
        pending.append(restore)


def _mark_status():
    marks = status_marks.get()
    if marks is not None:
        marks.append(True)


class StatusManager:
    """Редактируемый индикатор ожидания для долгих операций."""

    STAGES = (
        (0, "⏳ Ищу ответ..."),
        (2, "🔍 Проверяю данные..."),
        (6, "📝 Готовлю ответ..."),
    )

    # Тематические фразы ожидания по разделу — вместо общего "Ищу ответ" на
    # экране конкретного раздела (гардероб, готовка и т.п.), см. TOPIC_STAGES.
    TOPIC_STAGES = {
        "wardrobe": (
            (0, "⏳ Ищу образ..."),
            (2, "🌦️ Учитываю погоду..."),
            (6, "🧩 Собираю образ..."),
        ),
        "food": (
            (0, "⏳ Ищу рецепт..."),
            (2, "🧊 Сверяю продукты..."),
            (6, "🥣 Собираю рецепт..."),
        ),
        "learning": (
            (0, "🧠 Ищу задание..."),
            (2, "📚 Подбираю слова..."),
            (6, "🎯 Готовлю упражнение..."),
        ),
        "leisure": (
            (0, "✨ Ищу рекомендацию..."),
            (2, "🎯 Учитываю предпочтения..."),
            (6, "📝 Готовлю карточку..."),
        ),
    }

    def __init__(self, bot, cid=None, message=None, parse_mode=None, mode="message", stages=None,
                 preserve_message=False):
        self.bot = bot
        self.cid = cid
        self.message = message
        self.parse_mode = parse_mode
        self.mode = mode
        self.stages = stages or self.STAGES
        self.preserve_message = preserve_message
        self._inline_original_markup = getattr(message, "reply_markup", None)
        self._content_edits = self._content_edit_count()
        self._inline_cleared = False
        self._inline_replaced = False
        self._finalized = False
        self._task = None
        self._stopped = asyncio.Event()

    @classmethod
    async def start(cls, bot, cid=None, message=None, text=None, parse_mode=None, stages=None):
        manager = cls(bot, cid=cid, message=message, parse_mode=parse_mode, stages=stages)
        _mark_status()
        first_text = text or manager.stages[0][1]
        if manager.message is None:
            manager.message = await bot.send_message(chat_id=cid, text=first_text, parse_mode=parse_mode)
        else:
            await manager._edit(first_text)
        manager._task = asyncio.create_task(manager._run())
        return manager

    @classmethod
    async def start_inline(cls, q, bot=None, cid=None, text=None, stages=None, preserve_message=False):
        manager = cls(
            bot,
            cid=cid,
            message=q.message,
            mode="inline",
            stages=stages,
            preserve_message=preserve_message,
        )
        _mark_status()
        # Inline-статус живёт только в кнопке. Раньше обычный режим одновременно
        # заменял текст карточки и добавлял такую же кнопку, из-за чего в чате
        # появлялись две одинаковые строки ожидания.
        await manager._edit_loading_button(text or manager.stages[0][1])
        manager._task = asyncio.create_task(manager._run())
        return manager

    async def _run(self):
        started = time.monotonic()
        for delay, text in self.stages[1:]:
            timeout = max(0, delay - (time.monotonic() - started))
            try:
                await asyncio.wait_for(self._stopped.wait(), timeout=timeout)
                return
            except asyncio.TimeoutError:
                pass
            if self._stopped.is_set():
                return
            if self.mode == "inline":
                if self._finalized or self._content_edit_count() != self._content_edits:
                    return  # экран уже сменился (результат тренажёра, реакция) — этап не затирает его кнопки
                await self._edit_loading_button(text)
            else:
                await self._edit(text)

    async def _edit_loading_button(self, text):
        if self.message is None:
            return False
        try:
            from telegram import InlineKeyboardButton, InlineKeyboardMarkup
            markup = InlineKeyboardMarkup([[
                InlineKeyboardButton(str(text), callback_data="noop"),
            ]])
            await self.message.edit_reply_markup(reply_markup=markup)
            return True
        except Exception:
            return False

    async def _edit(self, text, **kwargs):
        if self.message is None:
            return False
        if self.mode == "inline" and self._inline_cleared:
            return False
        try:
            await self.message.edit_text(text, **kwargs)
            return True
        except Exception as error:
            return not_modified(error)

    def _content_edit_count(self):
        message = self.message
        if message is None or getattr(message, "message_id", None) is None:
            return 0
        import telegram_runtime
        return telegram_runtime.message_content_edits(getattr(message, "chat_id", None), message.message_id)

    async def stop(self, delete=True):
        await self._cancel()
        if self.mode == "inline" and not self._finalized and self._content_edit_count() != self._content_edits:
            self._finalized = True  # экран уже встал на место этого сообщения — его не удаляем и кнопки не возвращаем
        if (self.mode == "inline" and delete and self._inline_replaced
                and not self._finalized and self.message is not None):
            try:
                await self.message.delete()
            except Exception as e:
                _log.warning("StatusManager.stop: inline status delete failed: %r", e)
        if (self.mode == "inline" and not self._finalized and self.message is not None
                and (self.preserve_message or not self._inline_replaced)):
            self._finalized = True
            await restore_later(self._restore_markup)
        if self.mode != "inline" and delete and self.message is not None and not self._finalized:
            _log.debug("StatusManager.stop: deleting message_id=%s cid=%s",
                      getattr(self.message, "message_id", None), self.cid)
            try:
                await self.message.delete()
            except Exception as e:
                _log.warning("StatusManager.stop: delete failed: %r", e)

    async def _restore_markup(self):
        try:
            await self.message.edit_reply_markup(reply_markup=self._inline_original_markup)
        except Exception as e:
            if not not_modified(e):
                _log.warning("StatusManager: inline markup restore failed: %r", e)

    async def replace(self, text, **kwargs):
        await self._cancel()
        if self.mode == "inline":
            import telegram_runtime  # экран с шапкой правится на месте, как текст
            photo = (self.message is not None and getattr(self.message, "text", None) is None
                     and bool(getattr(self.message, "photo", None)) and not telegram_runtime.is_header(self.message))
            if photo and not self.preserve_message and self.bot is not None and self.cid is not None:
                # Экран с фото текстом не правится — новый экран отдельным сообщением. Прежние кнопки фото-карточке
                # возвращает stop() (плашка не застревает), а если карточку убирает роутер — не возвращает.
                await self.bot.send_message(chat_id=self.cid, text=text, **kwargs)
                return True
            if self.preserve_message and self.bot is not None and self.cid is not None:
                try:
                    await self.bot.send_message(chat_id=self.cid, text=text, **kwargs)
                except Exception as e:
                    _log.warning(
                        "StatusManager.replace(inline): preserved result delivery failed: %r",
                        e,
                    )
                else:
                    # Бот раздела (_InPlaceBot) поставил результат на место этого сообщения — старые кнопки под новый
                    # экран не возвращаем. Результат отдельным сообщением — прежнему экрану кнопки возвращаем.
                    if self._content_edit_count() == self._content_edits:
                        await restore_later(self._restore_markup)
                    self._finalized = True
                    return True
            if await self._edit(text, **kwargs):
                self._finalized = True
                return True
            if self._inline_replaced:
                # Исходное сообщение уже было превращено в статус. Если ответ
                # Telegram потерялся после применения edit, безусловный fallback
                # через send_message создаст дубликат готовой карточки. Повторяем
                # идемпотентное редактирование один раз и затем считаем доставку
                # завершённой, не отправляя второй экран.
                if await self._edit(text, **kwargs):
                    self._finalized = True
                    return True
                _log.warning(
                    "StatusManager.replace(inline): result edit uncertain; skip duplicate send cid=%s",
                    self.cid,
                )
                self._finalized = True
                return False
            if self.cid is not None and self.bot is not None:
                _log.debug("StatusManager.replace(inline): sending fallback message cid=%s text_len=%s",
                           self.cid, len(text or ""))
                await self.bot.send_message(chat_id=self.cid, text=text, **kwargs)
                self._finalized = True
                return True
            _log.warning("StatusManager.replace(inline): no cid/bot, cid=%s bot=%s", self.cid, self.bot is not None)
            return False
        ok = await self._edit(text, **kwargs)
        if ok:
            self._finalized = True  # статус стал результатом — stop() его не удаляет
            return True
        if self.cid is not None:
            await self.bot.send_message(chat_id=self.cid, text=text, **kwargs)
            return True
        return ok

    async def _cancel(self):
        self._stopped.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    def screen_bot(self):
        return _StatusScreenBot(self)


class _StatusScreenBot:
    """Бот сценария под статус-сообщением: первый ответ с текстом встаёт на место статуса (правка) — в чате одно
    сообщение «⏳ Ищу…» → результат, без второго сообщения и без удаления. Правка не удалась — обычная отправка,
    статус потом удаляет stop(). Остальное — как у бота."""

    def __init__(self, status):
        self._status = status

    def __getattr__(self, name):
        return getattr(self._status.bot, name)

    async def send_message(self, *args, **kwargs):
        from telegram import InlineKeyboardMarkup
        status = self._status
        chat_id = kwargs.get("chat_id", args[0] if args else None)
        text = kwargs.get("text", args[1] if len(args) > 1 else None)
        markup = kwargs.get("reply_markup")
        message = status.message
        if (not status._finalized and status.mode != "inline" and message is not None and text and len(args) <= 2
                and getattr(message, "message_id", None) is not None and str(chat_id) == str(status.cid)
                and (markup is None or isinstance(markup, InlineKeyboardMarkup))):
            await status._cancel()
            edit = {key: kwargs[key] for key in ("entities", "parse_mode", "reply_markup", "link_preview_options")
                    if key in kwargs}
            try:
                result = await status.bot.edit_message_text(
                    text=text, chat_id=chat_id, message_id=message.message_id,
                    disable_web_page_preview=True if "link_preview_options" not in edit else None, **edit)
            except Exception:
                _log.debug("status screen: edit failed, sending new message", exc_info=True)
            else:
                status._finalized = True
                if kwargs.get("persistent_inline") and hasattr(status.bot, "mark_persistent_inline_message"):
                    status.bot.mark_persistent_inline_message(chat_id, message.message_id)
                return result
        return await status.bot.send_message(*args, **kwargs)


@contextlib.asynccontextmanager
async def waiting(bot, cid, stages=None):
    """Одно сообщение ожидания на действие из чата («⏳ Ищу «drew»…» → этапы), которое само становится результатом.
    Внутри блока сценарий шлёт ответ через выданного бота как обычно."""
    status = await StatusManager.start(bot, cid, stages=stages)
    screen = getattr(status, "screen_bot", None)
    try:
        yield screen() if screen else bot
    finally:
        await status.stop()

def reco_date_ok(saved, stale=False) -> bool:
    """Дата карточки дня: свежая — сегодняшняя; stale — до config.RECO_STALE_DAYS дней (резерв при сбое подбора)."""
    from datetime import date, datetime
    import config
    try:
        age = (datetime.now(config.TZ).date() - date.fromisoformat(str(saved or ""))).days
    except ValueError:
        return False
    return age == 0 or (stale and 0 <= age < config.RECO_STALE_DAYS)


def ttl_get(namespace: str, key: str, ttl: int):
    hit = _TTL_CACHE.get((namespace, key))
    if not hit:
        return None
    ts, value = hit
    if time.time() - ts > ttl:
        _TTL_CACHE.pop((namespace, key), None)
        return None
    return value

def not_modified(error) -> bool:
    """Telegram ответил «message is not modified»: экран уже такой — это успех, а не повод слать дубль."""
    return "message is not modified" in str(error or "").casefold()


def same_message(sent, message) -> bool:
    """Ответ встал на место нажатого сообщения (правка через _InPlaceBot) — его нельзя удалять как «прежний экран»."""
    sent_id = getattr(sent, "message_id", None)
    return sent_id is not None and sent_id == getattr(message, "message_id", None)


FAIL_PAUSE = 600  # внешний сервис не ответил — 10 минут не ждём его таймаут на каждом экране


def failed_recently(namespace: str, key: str) -> bool:
    """Сервис недавно упал: экраны сразу берут резерв, а не ждут полный таймаут при каждом нажатии."""
    return ttl_get(f"{namespace}:fail", key, FAIL_PAUSE) is not None


def mark_failed(namespace: str, key: str):
    ttl_set(f"{namespace}:fail", key, True)


def ttl_set(namespace: str, key: str, value):
    cache_key = (namespace, key)
    now = time.time()
    _TTL_CACHE[cache_key] = (now, value)
    if len(_TTL_CACHE) > _TTL_CACHE_MAX:
        oldest = min(_TTL_CACHE, key=lambda item: _TTL_CACHE[item][0])
        _TTL_CACHE.pop(oldest, None)
    return value

def esc(t: str | None) -> str:
    return _html_escape(t or "", quote=False)

def cap_sentence(t: str | None) -> str:
    """Заглавная первая буква для коротких LLM-фраз, не меняя остальной текст."""
    s = (t or "").strip()
    return s[:1].upper() + s[1:] if s else s

async def ack_loading(q) -> None:
    """Меняет клавиатуру на статус ожидания пока идёт медленная LLM-операция. Ошибки игнорирует."""
    try:
        from telegram import InlineKeyboardMarkup, InlineKeyboardButton
        kb = InlineKeyboardMarkup([[InlineKeyboardButton(loading_phrase(), callback_data="noop")]])
        await q.edit_message_reply_markup(reply_markup=kb)
    except Exception:
        _log.debug("ack_loading: ignored error", exc_info=True)

async def clear_loading(q) -> None:
    """Убирает клавиатуру-индикатор загрузки после того, как готовый ответ уже отправлен новым сообщением."""
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except Exception:
        _log.debug("clear_loading: ignored error", exc_info=True)


# Имя страны (ru/en, нижний регистр) -> ISO-2 код. Офлайн, без LLM.
_COUNTRY_CC = {
    "нидерланды": "NL", "голландия": "NL", "netherlands": "NL", "holland": "NL",
    "бельгия": "BE", "belgium": "BE", "германия": "DE", "germany": "DE",
    "франция": "FR", "france": "FR", "испания": "ES", "spain": "ES",
    "италия": "IT", "italy": "IT", "португалия": "PT", "portugal": "PT",
    "великобритания": "GB", "англия": "GB", "соединённое королевство": "GB",
    "uk": "GB", "united kingdom": "GB", "england": "GB", "britain": "GB",
    "ирландия": "IE", "ireland": "IE", "австрия": "AT", "austria": "AT",
    "швейцария": "CH", "switzerland": "CH", "польша": "PL", "poland": "PL",
    "чехия": "CZ", "czechia": "CZ", "czech republic": "CZ", "словакия": "SK", "slovakia": "SK",
    "венгрия": "HU", "hungary": "HU", "швеция": "SE", "sweden": "SE",
    "норвегия": "NO", "norway": "NO", "дания": "DK", "denmark": "DK",
    "финляндия": "FI", "finland": "FI", "исландия": "IS", "iceland": "IS",
    "греция": "GR", "greece": "GR", "хорватия": "HR", "croatia": "HR",
    "словения": "SI", "slovenia": "SI", "румыния": "RO", "romania": "RO",
    "болгария": "BG", "bulgaria": "BG", "сербия": "RS", "serbia": "RS",
    "люксембург": "LU", "luxembourg": "LU", "эстония": "EE", "estonia": "EE",
    "латвия": "LV", "latvia": "LV", "литва": "LT", "lithuania": "LT",
    "россия": "RU", "russia": "RU", "украина": "UA", "ukraine": "UA",
    "сша": "US", "америка": "US", "usa": "US", "united states": "US", "us": "US",
    "канада": "CA", "canada": "CA", "мексика": "MX", "mexico": "MX",
    "бразилия": "BR", "brazil": "BR", "аргентина": "AR", "argentina": "AR",
    "чили": "CL", "chile": "CL", "колумбия": "CO", "colombia": "CO",
    "япония": "JP", "japan": "JP", "китай": "CN", "china": "CN",
    "южная корея": "KR", "корея": "KR", "south korea": "KR", "korea": "KR",
    "таиланд": "TH", "thailand": "TH", "вьетнам": "VN", "vietnam": "VN",
    "индия": "IN", "india": "IN", "индонезия": "ID", "indonesia": "ID",
    "турция": "TR", "turkey": "TR", "türkiye": "TR", "оаэ": "AE",
    "uae": "AE", "эмираты": "AE", "united arab emirates": "AE",
    "египет": "EG", "egypt": "EG", "марокко": "MA", "morocco": "MA",
    "юар": "ZA", "южная африка": "ZA", "южно-африканская республика": "ZA",
    "south africa": "ZA", "кения": "KE", "kenya": "KE",
    "израиль": "IL", "israel": "IL", "грузия": "GE", "georgia": "GE",
    "австралия": "AU", "australia": "AU", "новая зеландия": "NZ", "new zealand": "NZ",
    "кипр": "CY", "cyprus": "CY", "мальта": "MT", "malta": "MT",
}

def cc_of(name):
    """ISO-2 код по названию страны (ru/en) или '' если неизвестно."""
    return _COUNTRY_CC.get((name or "").strip().lower(), "")


def country_flag(name):
    """Эмодзи флага по названию страны - офлайн, без LLM. Неизвестное -> ''."""
    from ui.constants import COUNTRY_EMOJI

    cc = cc_of(name)
    return COUNTRY_EMOJI.get(cc.lower(), "") if cc else ""

def flag_from_cc(cc: str) -> str:
    cc = (cc or "").upper()
    if len(cc) != 2 or not cc.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in cc)

# --- markdown -> Telegram HTML (страховка поверх системного промпта) ---
_ALLOWED_TAGS = ("b", "i", "u", "s", "code", "pre", "a")
_TAG_RE = re.compile(r"</?(?:" + "|".join(_ALLOWED_TAGS) + r")(?:\s[^>]*)?>", re.I)
_PLAIN_LABEL_LINE_RE = re.compile(
    r"^(?P<indent>\s*)(?P<label>[^:<>{}\n]{1,64}):(?P<space>\s+)(?P<body>.+)$"
)
_CASE_SENSITIVE_LABELS = {
    "автор", "город", "дата", "имя", "место", "название", "ссылка",
    "страна", "фраза", "твой ответ",
}


def _format_plain_label_line(line: str) -> str:
    """Страховка для свободного AI-текста: ``Подпись: текст`` -> Telegram HTML."""
    match = _PLAIN_LABEL_LINE_RE.match(line)
    if not match:
        return line
    label = match.group("label").strip()
    if not any(char.isalpha() for char in label) or len(label.split()) > 7:
        return line
    first_alpha = next((char for char in label if char.isalpha()), "")
    if not first_alpha.isupper():
        return line
    body = match.group("body").strip()
    return f'{match.group("indent")}<b>{label}:</b> {body}'


def tg_html(text: str | None) -> str:
    """Чистит ответ модели под Telegram HTML: убирает markdown, оставляет
    только разрешённые теги, приводит списки к «• ». Безопасно при любом вводе."""
    if not text:
        return ""
    t = text.replace("\r\n", "\n")

    # 1) Спрятать уже существующие разрешённые теги, чтобы не экранировать их
    saved = []
    def _stash(m):
        saved.append(m.group(0))
        return f"\x00{len(saved)-1}\x00"
    t = _TAG_RE.sub(_stash, t)

    # 2) Экранировать всё остальное
    t = t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    # 3) markdown -> теги
    t = re.sub(r"\*\*\*(.+?)\*\*\*", r"<b><i>\1</i></b>", t, flags=re.S)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t, flags=re.S)
    t = re.sub(r"(?<!\w)\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"<i>\1</i>", t, flags=re.S)
    t = re.sub(r"(?<!\w)__(?!\s)(.+?)(?<!\s)__(?!\w)", r"<b>\1</b>", t, flags=re.S)

    # 4) построчная чистка: маркеры списков и заголовки
    out = []
    for line in t.split("\n"):
        s = line.lstrip()
        indent = line[:len(line) - len(s)]
        s = re.sub(r"^#{1,6}\s+", "", s)          # markdown-заголовки -> обычный текст
        s = re.sub(r"^[-*•]\s+", "• ", s)         # маркеры списка -> «• »
        out.append(_format_plain_label_line(indent + s))
    t = "\n".join(out)

    # 5) вернуть спрятанные теги
    t = re.sub(r"\x00(\d+)\x00", lambda m: saved[int(m.group(1))], t)
    # Preserve capitalization in free text and proper names.  MessageBuilder
    # handles intentional lowercasing for generated UI labels explicitly.

    # 6) убрать лишние пустые строки (макс одна подряд)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t


_ENTITY_TYPE = {"b": "bold", "i": "italic", "u": "underline", "s": "strikethrough", "code": "code", "pre": "pre"}
_HTML_TOKEN_RE = re.compile(r'<(/?)(\w+)((?:\s+\w+="[^"]*")*)\s*>')
_HTML_ATTR_RE = re.compile(r'(\w+)="([^"]*)"')


def u16_len(text: str) -> int:
    return len((text or "").encode("utf-16-le")) // 2


def html_to_entities(text: str | None):
    """Разбирает Telegram-HTML (только теги из tg_html) в (plain_text, [MessageEntity]).
    Нужен там, где раньше отправляли parse_mode='HTML', а теперь — entities."""
    from telegram import MessageEntity

    if not text:
        return "", []

    plain_parts = []
    entities = []
    open_stack = []  # [(tag, u16_offset_start, url_or_None)]
    pos = 0
    for m in _HTML_TOKEN_RE.finditer(text):
        chunk = _html_unescape(text[pos:m.start()])
        plain_parts.append(chunk)
        pos = m.end()

        is_close, tag, attrs = m.group(1), m.group(2).lower(), m.group(3)
        if tag not in _ENTITY_TYPE and tag != "a":
            continue
        offset_now = u16_len("".join(plain_parts))
        if not is_close:
            url = None
            if tag == "a":
                am = _HTML_ATTR_RE.search(attrs)
                url = am.group(2) if am else None
            open_stack.append((tag, offset_now, url))
        else:
            for i in range(len(open_stack) - 1, -1, -1):
                if open_stack[i][0] == tag:
                    open_tag, start, url = open_stack.pop(i)
                    length = offset_now - start
                    if length > 0:
                        if open_tag == "a" and url:
                            entities.append(MessageEntity(MessageEntity.TEXT_LINK, start, length, url=url))
                        elif open_tag in _ENTITY_TYPE:
                            entities.append(MessageEntity(_ENTITY_TYPE[open_tag], start, length))
                    break
    plain_parts.append(_html_unescape(text[pos:]))
    plain = "".join(plain_parts)
    entities.sort(key=lambda e: e.offset)
    return plain, entities


def _html_unescape(s: str) -> str:
    return s.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def entities_to_json(entities) -> list:
    """list[MessageEntity] -> список JSON-совместимых словарей, для хранения в JSONB (store.py).
    Обратная операция — entities_from_json()."""
    out = []
    for e in entities or []:
        item = {"type": str(e.type), "offset": e.offset, "length": e.length}
        url = getattr(e, "url", None)
        if url:
            item["url"] = url
        out.append(item)
    return out


def entities_from_json(data) -> list:
    """Обратная операция к entities_to_json() — список словарей из JSONB -> list[MessageEntity]."""
    from telegram import MessageEntity

    return [
        MessageEntity(item["type"], item["offset"], item["length"], url=item.get("url"))
        for item in (data or [])
    ]


def chunk_text_with_entities(text: str, entities, limit: int = 4000):
    """Режет text на части по limit UTF-16-юнитов, сохраняя форматирование: каждая entity
    либо целиком попадает в один чанк со сдвинутым offset, либо (если пересекает границу)
    обрезается по границе чанка — никогда не выходит за пределы своего чанка с невалидным
    offset/length. Возвращает [(chunk_text, chunk_entities), ...]."""
    entities = sorted(entities or [], key=lambda e: e.offset)
    u16 = (text or "").encode("utf-16-le")
    total = len(u16) // 2
    if total <= limit:
        return [(text or "", list(entities))]

    chunks = []
    start = 0
    while start < total:
        end = min(start + limit, total)
        # Не разрезаем суррогатную пару (эмодзи) на границе чанка.
        if end < total and 0xD800 <= int.from_bytes(u16[end * 2 - 2:end * 2], "little") <= 0xDBFF:
            end -= 1
        chunk_text = u16[start * 2:end * 2].decode("utf-16-le")
        chunk_entities = []
        for e in entities:
            e_start, e_end = e.offset, e.offset + e.length
            if e_end <= start or e_start >= end:
                continue
            clipped_start = max(e_start, start) - start
            clipped_end = min(e_end, end) - start
            if clipped_end > clipped_start:
                from telegram import MessageEntity
                chunk_entities.append(
                    MessageEntity(e.type, clipped_start, clipped_end - clipped_start, url=getattr(e, "url", None))
                )
        chunks.append((chunk_text, chunk_entities))
        start = end
    return chunks


def telegram_text_chunks(text: str | None, limit: int = 4000):
    """Готовит безопасные Telegram-чанки без разрыва HTML-тегов и entities."""
    rendered = tg_html(text)
    plain, entities = html_to_entities(rendered)
    return chunk_text_with_entities(plain, entities, limit)
