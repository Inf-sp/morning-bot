"""«Журнал недели»: статьи по очереди в чат — вторник мода, четверг премьеры, суббота куда сходить поесть,
воскресенье — нидерландский язык (кто его учит).

Статьи собирает ночной прогрев (`warm`), рассылка только отдаёт готовое; какие выпуски присылать — в настройках
рассылки (`notif_options`)."""
import asyncio
import logging
from datetime import datetime

from telegram import InlineKeyboardMarkup

import config
import notif_options

_log = logging.getLogger(__name__)
DAYS = {1: "fashion", 3: "premieres", 5: "food", 6: "language"}  # понедельник и пятница заняты праздниками и концертами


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
        return style_journal.message(cid, found) if found else None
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
    """Ночью: все статьи недели собраны и обновлены; готовые — без сети."""
    import language_journal
    import leisure_article
    import restaurants
    import style_journal
    for name, build in (("fashion", style_journal.ensure), ("food", restaurants.ensure),
                        ("premieres", leisure_article.ensure_article),
                        ("language", lambda user: language_journal.active(user) and language_journal.ensure(user))):
        try:
            build(cid)
        except Exception:
            _log.warning("journal warm: %s failed", name, exc_info=True)


# Кнопка раздела, пока статьи в городе ещё не было: callback → (модуль, куда «Назад», если не собралась).
_BUTTONS = {"w_style": ("style_journal", "m_wardrobe"), "learn_week": ("language_journal", "m_learn")}


async def link_button(bot, cid, q, callback):
    """Статья собирается по нажатию, и та же кнопка становится ссылкой — без отдельного сообщения. Не уложились в
    лимит действия — кнопка сменится, когда статья будет готова, если экран не менялся."""
    import importlib

    import telegram_runtime
    import tracking
    import util
    from ui import journal as journal_ui
    name, back = _BUTTONS[callback]
    markup, message_id = q.message.reply_markup, q.message.message_id
    edits = telegram_runtime.message_content_edits(cid, message_id)
    build = util.background(asyncio.to_thread(importlib.import_module(name).ensure, cid), f"{name} button")

    async def swap(found):
        url = (found or {}).get("url")
        if url and telegram_runtime.message_content_edits(cid, message_id) == edits:
            await bot.edit_message_reply_markup(chat_id=cid, message_id=message_id,
                                                reply_markup=journal_ui.with_link(markup, callback, url))
        return bool(url)

    async def later():
        await swap(await build)

    remaining = tracking.remaining_action_seconds()
    done, _pending = await asyncio.wait({build}, timeout=None if remaining is None else max(1.0, remaining - 1.0))
    if not done:
        util.background(later(), f"{name} link")
    elif not await swap(build.result()):
        msg = journal_ui.not_ready(back)
        await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=msg.reply_markup)
