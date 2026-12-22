"""Представление мастера начального наполнения словаря."""

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from ui.builder import MessageBuilder
from ui.navigation import nav_row
from ui.text import ru_plural


LEVEL_LABELS = {
    "simple": "🔽 Простой (A1–A2)",
    "hard": "🔼 Сложный (B1+)",
}
SEED_LEVELS = tuple(LEVEL_LABELS)
PAGE_SIZE = 5
SOURCE_NOTE = "Частые разговорные слова этого уровня, без редких книжных."


def level_name(level) -> str:
    """«Простой, A1–A2» — уровень внутри фразы или подписи: без значка и вложенных скобок."""
    label = LEVEL_LABELS.get(level, LEVEL_LABELS["simple"]).split(" ", 1)[-1]
    return label.replace(" (", ", ").rstrip(")")


def level_offer(level):
    """Уровень сменили: подтверждение и предложение посмотреть слова этого уровня."""
    b = MessageBuilder()
    b.title(f"✅ Уровень изменён на «{level_name(level)}»")
    b.line("Показать частые слова этого уровня? Отметишь, какие добавить в словарь.")
    return b.build_stripped()


def catalog_empty():
    b = MessageBuilder()
    b.title("📚 Популярные слова")
    b.line("Новых слов твоего уровня больше нет. Добавь своё слово — просто напиши его в чат.")
    return b.build_stripped()


def level_question():
    b = MessageBuilder()
    b.title("📶 Уровень слов")
    b.line("Выбери сложность — соберу слова заново.")
    return b.build_stripped()


def added_words(words):
    """«✅ Добавлено 3 слова» и сами слова пунктами (не больше десяти)."""
    words = [str(word) for word in words if word]
    b = MessageBuilder()
    b.title(f"✅ Добавлено {len(words)} {ru_plural(len(words), 'слово', 'слова', 'слов')}")
    for word in words[:10]:
        b.bullet(word)
    if len(words) > 10:
        b.line(f"И ещё {len(words) - 10}")
    return b.build_stripped()


def _item_line(item):
    text = f"{item.get('word')} → {item.get('ru')}"
    if item.get("note"):
        text += f" ({item['note']})"
    return text


def render_text(state):
    """Слова страницы с переводом; отметка — цветом кнопки, в тексте не повторяется."""
    items = state.get("items") or []
    total_pages = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
    start = max(0, min(int(state.get("page") or 0), total_pages - 1)) * PAGE_SIZE
    b = MessageBuilder()
    b.title(f"📚 Популярные слова · {level_name(state.get('level'))}")
    for item in items[start:start + PAGE_SIZE]:
        b.bullet(_item_line(item))
    b.spacer()
    b.line("Отметь слова, которые хочешь добавить в словарь.")
    b.spacer()
    b.italic(SOURCE_NOTE)
    return b.build_stripped()


def render_keyboard(state):
    items = state.get("items") or []
    selected = set(state.get("selected") or [])
    page = int(state.get("page") or 0)
    total_pages = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    start = page * PAGE_SIZE
    rows = []
    sid = f"{state['sid']}_" if state.get("sid") else ""  # номер подборки: старая подборка не меняет новую
    for offset, item in enumerate(items[start:start + PAGE_SIZE]):
        index = start + offset
        mark = "✅" if index in selected else "□"
        rows.append([InlineKeyboardButton(
            f"{mark} {item.get('word')[:38]}", callback_data=f"a_dictseed_toggle_{sid}{index}")])
    navigation = []
    if page > 0:
        navigation.append(InlineKeyboardButton("◀️", callback_data=f"a_dictseed_page_{sid}{page - 1}"))
    if page < total_pages - 1:
        navigation.append(InlineKeyboardButton("▶️", callback_data=f"a_dictseed_page_{sid}{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows.append([InlineKeyboardButton(
        f"📶 Другой уровень ({level_name(state.get('level'))})", callback_data="a_dictseed_level")])
    add_label = f"✅ Добавить отмеченные ({len(selected)})" if selected else "✅ Добавить отмеченные"
    rows.insert(0, [InlineKeyboardButton(add_label, callback_data="a_dictseed_add")])
    rows.append(nav_row(f"a_dictlang_{state.get('lang') or 'active'}"))
    return InlineKeyboardMarkup(rows)


def level_keyboard(code, current):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            f"{'✅ ' if level == current else '□ '}{LEVEL_LABELS[level]}",
            callback_data=f"a_dictseedlvl_{code}_{level}")]
        for level in SEED_LEVELS
    ] + [
        nav_row(f"a_dictseed_start_{code}"),
    ])
