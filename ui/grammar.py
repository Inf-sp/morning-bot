"""Справочник «Грамматика»: оглавление, глава и карточка темы. Только текст и кнопки."""
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from .builder import MessageBuilder
from .navigation import nav_row
from .text import ru_plural

HOME = "gr_home"


def chapter_cb(chapter_id):
    return f"gr_c_{chapter_id}"


def item_cb(chapter_id, item_id):
    return f"gr_i_{chapter_id}_{item_id}"


def _rows(buttons, per_row):
    return [buttons[i:i + per_row] for i in range(0, len(buttons), per_row)]


def _per_row(labels):
    """Короткие подписи (предлоги) — по три в ряд, средние — по две, длинные — по одной."""
    longest = max((len(label) for label in labels), default=0)
    return 3 if longest <= 8 else 2 if longest <= 16 else 1


def home(chapters):
    """«📚 Грамматика · Нидерландский»: сверху «Запустить тренировку» (тренировка новым сообщением, справочник
    остаётся), ниже главы кнопками по две в ряд; внизу курсивом — сколько глав и карточек."""
    cards = sum(len(ch["items"]) for ch in chapters)
    b = MessageBuilder()
    b.title("📚 Грамматика · Нидерландский")
    b.line("Темы как в учебнике A1–B1: короткая карточка, примеры и как себя проверить.")
    b.spacer()
    b.italic(f"{len(chapters)} {ru_plural(len(chapters), 'глава', 'главы', 'глав')} · "
             f"{cards} {ru_plural(cards, 'карточка', 'карточки', 'карточек')}")
    buttons = [InlineKeyboardButton(ch["title"], callback_data=chapter_cb(ch["id"])) for ch in chapters]
    train = [InlineKeyboardButton("🎯 Запустить тренировку", callback_data="a_train_nl")]
    return b.build_stripped(reply_markup=InlineKeyboardMarkup([train] + _rows(buttons, 2) + [nav_row("m_learn")]))


def chapter(ch):
    """Глава: «Предлоги · 19», суть одной строкой, пункты кнопками; внизу курсивом — подсказка."""
    items = ch["items"]
    b = MessageBuilder()
    b.title(f"{ch['title']} · {len(items)}")
    b.line(ch["about"])
    b.spacer()
    b.italic(ch.get("pick") or "Выбери тему — откроется карточка.")
    labels = [item["title"] for item in items]
    buttons = [InlineKeyboardButton(item["title"], callback_data=item_cb(ch["id"], item["id"])) for item in items]
    return b.build_stripped(reply_markup=InlineKeyboardMarkup(
        _rows(buttons, _per_row(labels)) + [nav_row(HOME)]))


def add_cb(chapter_id, item_id):
    return f"gr_a_{chapter_id}_{item_id}"


def _capital(text) -> str:
    """Пункт с заглавной: «ik werk vandaag» → «Ik werk vandaag»; у «'s ochtends» — следующее слово («'s Ochtends»)."""
    text = str(text or "").strip()
    match = re.match(r"('[a-z]+ )(\w)", text)
    if match:
        return match.group(1) + match.group(2).upper() + text[match.end():]
    return text[:1].upper() + text[1:]


def card(chapter_id, item):
    """Карточка: «**Aan → у, на, за, к**», образ одной строкой, разделы списком (пункты — с заглавной, без строки
    «Пример:» — пункты сами примеры), «Как проверить:» обычным списком; у темы со словом — «Добавить в тренировку».
    section["example"] в данных — контекст слова для «Добавить в тренировку», в карточке не показывается."""
    b = MessageBuilder()
    b.title(f"{item['title']} → {item['meaning']}")
    b.line(item["idea"])
    for section in item["sections"]:
        b.spacer()
        b.labeled_list(section["title"], [_capital(point) for point in section["items"]])
    if item.get("check"):
        b.spacer()
        b.labeled_list("Как проверить", item["check"])
    # «Добавить в тренировку» — только у темы со словом для словаря (word): предлог, модальный глагол, geen, er…
    rows = ([[InlineKeyboardButton("✅ Добавить в тренировку", callback_data=add_cb(chapter_id, item["id"]))]]
            if item.get("word") else [])
    return b.build_stripped(reply_markup=InlineKeyboardMarkup(rows + [nav_row(chapter_cb(chapter_id))]))
