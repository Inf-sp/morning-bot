"""«Журнал недели»: статьи по очереди в чат — вторник мода, четверг премьеры, суббота куда сходить поесть,
воскресенье — нидерландский язык (кто его учит).

Статьи собирает фоновый прогрев (`warm`, каждые 30 минут; готовые — без сети), рассылка и кнопки только отдают готовое;
какие выпуски присылать — в настройках рассылки (`notif_options`)."""
import asyncio
import importlib
import logging
import time
from datetime import datetime

from telegram import InlineKeyboardMarkup

import config
import notif_options

_log = logging.getLogger(__name__)
DAYS = {1: "fashion", 3: "premieres", 5: "food", 6: "language"}  # понедельник и пятница заняты праздниками и концертами
# Статьи нет — следующая попытка через полчаса; вышла (готова или ждёт раздел от источника) — через шесть часов.
_RETRY_SECONDS, _REFRESH_SECONDS = 25 * 60, 6 * 3600
_NEXT: dict = {}  # (статья, cid) → когда собирать снова


def _today():
    return datetime.now(config.TZ).date()


def days(cid) -> tuple:
    """Дни недели, когда пользователю приходит выпуск."""
    import language_journal
    chosen = notif_options.get(cid, "journal", "issues")
    return tuple(day for day, key in DAYS.items()
                 if key in chosen and (key != "language" or language_journal.active(cid)))


def issue(cid, day=None) -> str:
    """Выпуск этого дня с учётом выбора пользователя; "" — сегодня ничего."""
    weekday = (day or _today()).weekday()
    return DAYS[weekday] if weekday in days(cid) else ""


def _next(cid) -> str:
    """Ближайший выпуск — для проверки рассылки в другой день; "" — ни одного."""
    today = _today().weekday()
    found = sorted(days(cid), key=lambda day: (day - today) % 7)
    return DAYS[found[0]] if found else ""


def _build(cid, key):
    """Сообщение выпуска или None — статьи нет."""
    if key == "fashion":
        import style_journal
        found = style_journal.ensure(cid)
        return style_journal.message(cid, found) if found["trends"] or found["shops"] else None
    if key == "language":
        import language_journal
        return language_journal.message(cid, language_journal.ensure(cid))
    if key == "premieres":
        import leisure_article
        from ui import leisure as leisure_ui
        found = leisure_article.ensure_article(cid)
        return leisure_ui.premiere_article_message(found["title"], found["sections"], found["url"]) if found else None
    import restaurants
    return restaurants.message(cid, restaurants.ensure(cid))


async def send(bot, cid):
    """Выпуск дня в чат; под статьёй — «Настроить уведомления | Главная». Статьи нет — ничего."""
    import settings
    key = issue(cid) or _next(cid)
    msg = await asyncio.to_thread(_build, cid, key) if key else None
    if msg is None:
        _log.warning("journal: %s is not ready cid=%s", key, cid)
        return
    links = [[button] for row in msg.reply_markup.inline_keyboard for button in row if button.url]
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities,
                           reply_markup=InlineKeyboardMarkup([*links, settings.notif_row()]))


def warm(cid):
    """Фоном: все статьи недели и дайджест дня собраны и обновлены; готовые — без сети."""
    import language_journal
    import leisure_article
    import reads_journal
    import restaurants
    import style_journal
    import vacation
    for name, build in (("fashion", style_journal.ensure), ("food", restaurants.ensure),
                        ("premieres", leisure_article.ensure_article),
                        ("language", lambda user: language_journal.active(user) and language_journal.ensure(user)),
                        ("reads", lambda user: not vacation.active(user) and reads_journal.ensure(user))):
        if time.monotonic() < _NEXT.get((name, str(cid)), 0.0):
            continue
        found = None
        try:
            found = build(cid)
        except Exception:
            _log.warning("journal warm: %s failed", name, exc_info=True)
        ready = isinstance(found, dict) and found.get("url") and found.get("ready", True)  # прошлый дайджест — не готово
        _NEXT[(name, str(cid))] = time.monotonic() + (_REFRESH_SECONDS if ready else _RETRY_SECONDS)


# Кнопка раздела, пока статьи в городе ещё не было: callback → (модуль, куда «Назад» с её содержания).
_BUTTONS = {"w_style": ("style_journal", "m_wardrobe"), "learn_week": ("language_journal", "m_learn"),
            "lz_reads": ("reads_journal", "m_myday")}


class _Screen:
    """Экран с кнопкой статьи: меняем его, только пока пользователь с него не ушёл."""

    def __init__(self, bot, cid, message_id, markup, callback):
        import telegram_runtime
        self.bot, self.cid, self.markup, self.callback = bot, cid, markup, callback
        self.message_id = message_id
        self.module = importlib.import_module(_BUTTONS[callback][0])
        self._count = telegram_runtime.message_content_edits
        self._edits = self._count(cid, self.message_id)

    def build(self) -> dict:
        """Выпуск; сборка упала — то, что известно без источников."""
        try:
            return self.module.ensure(self.cid)
        except Exception:
            _log.warning("journal: %s build failed", self.callback, exc_info=True)
            return self.module.offline(self.cid)

    async def link(self, found) -> bool:
        """Кнопка становится ссылкой; False — страницы нет."""
        from ui import journal as journal_ui
        if not found.get("url"):
            return False
        if self._count(self.cid, self.message_id) == self._edits:
            await self.bot.edit_message_reply_markup(
                chat_id=self.cid, message_id=self.message_id,
                reply_markup=journal_ui.with_link(self.markup, self.callback, found["url"]))
        return True

    async def show(self, found):
        """Страницы нет — содержание статьи на месте этого же экрана."""
        from ui import journal as journal_ui
        if self._count(self.cid, self.message_id) != self._edits:
            return
        msg = await asyncio.to_thread(self.module.message, self.cid, found, True)
        screen = {"chat_id": self.cid, "text": msg.text, "entities": msg.entities,
                  "reply_markup": journal_ui.back_markup(_BUTTONS[self.callback][1])}
        try:
            await self.bot.edit_message_text(message_id=self.message_id, **screen)
        except Exception:  # экран с фото текстом не правится
            _log.debug("journal: in-place contents failed, sending", exc_info=True)
            await self.bot.send_message(**screen)


async def link_button(bot, cid, q, callback):
    """Нажали раньше, чем статья готова: собираем, и та же кнопка становится ссылкой — без отдельного сообщения. Не
    уложились в лимит действия — сменится, как будет готова. Страницы так и нет — содержание статьи прямо на экране."""
    import tracking
    import util
    screen = _Screen(bot, cid, q.message.message_id, q.message.reply_markup, callback)
    build = util.background(asyncio.to_thread(screen.build), f"{callback} button")

    async def finish():
        found = await build
        if not await screen.link(found):
            await screen.show(found)

    remaining = tracking.remaining_action_seconds()
    done, _pending = await asyncio.wait({build}, timeout=None if remaining is None else max(1.0, remaining - 1.0))
    if done:
        await finish()
    else:
        util.background(finish(), f"{callback} link")


def link_when_ready(bot, cid, message_id, markup) -> None:
    """Раздел открыт, а его статья ещё собирается: кнопка сама станет ссылкой на этом же экране. Зовёт
    telegram_runtime после каждой отправки и правки экрана."""
    rows = getattr(markup, "inline_keyboard", None) or ()
    waiting = [button.callback_data for row in rows for button in row if button.callback_data in _BUTTONS]
    if not waiting or not message_id:
        return
    import util
    screen = _Screen(bot, str(cid), message_id, markup, waiting[0])

    async def swap():
        await screen.link(await asyncio.to_thread(screen.build))

    util.background(swap(), "journal link")
