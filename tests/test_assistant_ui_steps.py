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
    assert "на «ты»" in ai.CHAT_SYSTEM and "без пересказа тех же шагов" in ai.CHAT_SYSTEM
