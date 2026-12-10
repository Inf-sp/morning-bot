"""Сворачиваемые цитаты: шаги рецепта, «Как проверить» в грамматике, длинный список работ ЖД в «Моём дне»."""
from datetime import date

import grammar_reference
from telegram import MessageEntity
from ui import food as food_ui
from ui import myday as myday_ui
from ui.builder import MessageBuilder


def _expandable(msg):
    raw = msg.text.encode("utf-16-le")
    return [raw[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le")
            for e in msg.entities or [] if e.type == MessageEntity.EXPANDABLE_BLOCKQUOTE]


def test_builder_expandable_covers_inner_text_without_edges():
    b = MessageBuilder()
    b.title("Рецепт")
    b.bold("Приготовление:")
    b.newline()
    with b.expandable():
        b.bullet("Нарезать 🧅")
        b.bullet("Обжарить")
    b.spacer()
    b.italic("совет")
    assert _expandable(b.build_stripped()) == ["• Нарезать 🧅\n• Обжарить"]
    empty = MessageBuilder()
    with empty.expandable():
        pass
    assert _expandable(empty.build()) == []


def test_recipe_steps_are_collapsed():
    msg = food_ui.food_card({"name": "Блины", "ingredients": "мука, молоко, яйца",
                             "steps": ["Смешать всё.", "Дать постоять.", "Жарить."], "chef_tip": "Тонко."})
    assert _expandable(msg) == ["• Смешать всё.\n• Дать постоять.\n• Жарить."]


def test_grammar_check_is_collapsed():
    msg = grammar_reference.screen("gr_i_prep_aan")
    (block,) = _expandable(msg)
    assert block.startswith("Как проверить:\n• ") and msg.text.endswith(block)


def test_long_rail_works_list_is_collapsed():
    works = [{"title": f"Alkmaar – Stop{i}", "start": date(2026, 10, 10), "end": date(2026, 10, 12)}
             for i in range(4)]
    (block,) = _expandable(myday_ui.day_summary("Сб", "Alkmaar", rail_works=works))
    assert block.count("• ") == 4
    assert _expandable(myday_ui.day_summary("Сб", "Alkmaar", rail_works=works[:2])) == []
