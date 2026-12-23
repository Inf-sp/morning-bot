import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import ai  # noqa: E402
from ui import assistant as assistant_ui  # noqa: E402


def test_how_to_answer_is_steps_without_a_bold_summary():
    msg = assistant_ui.assistant_answer(
        "Разогрей сковороду с 1–2 ст. л. масла на среднем огне (6 из 9) 2 минуты.\n"
        "Положи котлету и жарь 4 минуты до корочки, не двигая.\n"
        "Переверни, убавь огонь до 4 и доведи под крышкой 8–10 минут, внутри — 70 °C.")
    assert not any(entity.type == "bold" for entity in msg.entities or [])  # первый шаг — не заголовок
    fact = assistant_ui.assistant_answer("25 декабря 2026 г.\nКонцерт в Ziggo Dome.")
    assert any(entity.type == "bold" for entity in fact.entities)  # прямой ответ на факт — жирным
    assert "на «ты»" in ai.CHAT_SYSTEM and "без пересказа тех" in ai.CHAT_SYSTEM


def test_reference_line_and_stock_talk_do_not_reach_the_answer():
    import assistant
    import assistant_context
    answer = ("Очисти картофель и нарежь кубиками 2 см.\nОбжарь на среднем огне 12 минут.\n"
              "Справка: 30 ноября 2026, Alkmaar, Нидерланды.")
    visible = assistant._visible_model_text(answer)
    assert "Справка" not in visible and visible.startswith("Очисти картофель")
    assert "в ответе её не повторяй" in ai.CHAT_SYSTEM
    source = open(assistant_context.__file__, encoding="utf-8").read()
    assert "Продукты в наличии" not in source and "не список того, что сейчас дома" in source



def _bold(msg):
    raw = msg.text.encode("utf-16-le")
    return [raw[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le") for e in msg.entities or [] if e.type == "bold"]


def test_how_to_answer_has_a_bold_title_over_the_steps():
    steps = "1. Нарежь картофель кубиками 1–1,5 см.\n2. Обжарь на среднем огне 10 минут."
    titled = assistant_ui.assistant_answer("Жареная картошка с вешенками\n" + steps)
    assert _bold(titled) == ["Жареная картошка с вешенками"] and "1. Нарежь" in titled.text
    # Модель дала одни шаги — заголовок из вопроса.
    hinted = assistant_ui.assistant_answer(steps, title_hint="рецепт жареной картошки с устричными грибами?")
    assert _bold(hinted) == ["Рецепт жареной картошки с устричными грибами"]
    assert "короткий\nзаголовок" in ai.CHAT_SYSTEM


def test_food_question_carries_products_and_restrictions(monkeypatch):
    """Разделы вызываются по имени (`globals()` в build): простой поиск считает их неиспользуемыми."""
    import assistant_context
    import settings
    monkeypatch.setattr(assistant_context.store, "get_list", lambda *_a: [])
    monkeypatch.setattr(settings, "cuisine_labels", lambda _cid: [])
    monkeypatch.setattr(settings, "food_restrictions_prompt", lambda _cid: "без орехов")
    assert "Ограничения в еде (обязательные): без орехов" in assistant_context.build("42", "Дай рецепт ужина")
    assert all(callable(getattr(assistant_context, f"_{name}", None)) for name, *_ in assistant_context._TOPICS)
