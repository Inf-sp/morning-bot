"""«Журнал недели»: три статьи по очереди в чат — вторник мода, четверг премьеры, суббота куда сходить поесть.

Статьи собирает ночной прогрев (`warm`), рассылка только отдаёт готовое; какие выпуски присылать — в настройках
рассылки (`notif_options`)."""
import asyncio
import logging
from datetime import datetime

from telegram import InlineKeyboardMarkup

import config
import notif_options

_log = logging.getLogger(__name__)
DAYS = {1: "fashion", 3: "premieres", 5: "food"}  # понедельник и пятница заняты праздниками и концертами


def _today():
    return datetime.now(config.TZ).date()


def days(cid) -> tuple:
    """Дни недели, когда пользователю приходит выпуск."""
    chosen = notif_options.get(cid, "journal", "issues")
    return tuple(day for day, key in DAYS.items() if key in chosen)


def issue(cid, day=None) -> str:
    """Выпуск этого дня с учётом выбора пользователя; "" — сегодня ничего."""
    weekday = (day or _today()).weekday()
    return DAYS[weekday] if weekday in days(cid) else ""


def _next(cid) -> str:
    """Ближайший выпуск — для проверки рассылки в другой день."""
    today = _today().weekday()
    return DAYS[min(days(cid), key=lambda day: (day - today) % 7)]


def _build(cid, key):
    """Сообщение выпуска или None — статьи нет."""
    if key == "fashion":
        import style_journal
        found = style_journal.ensure(cid)
        return style_journal.message(cid, found, back=False) if found else None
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
    msg = await asyncio.to_thread(_build, cid, key)
    if msg is None:
        _log.warning("journal: %s is not ready cid=%s", key, cid)
        return
    links = [[button] for row in msg.reply_markup.inline_keyboard for button in row if button.url]
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities,
                           reply_markup=InlineKeyboardMarkup([*links, settings.notif_row()]))


def warm(cid):
    """Ночью: все три статьи недели собраны и обновлены; готовые — без сети."""
    import leisure_article
    import restaurants
    import style_journal
    for name, build in (("fashion", style_journal.ensure), ("food", restaurants.ensure),
                        ("premieres", leisure_article.ensure_article)):
        try:
            build(cid)
        except Exception:
            _log.warning("journal warm: %s failed", name, exc_info=True)
