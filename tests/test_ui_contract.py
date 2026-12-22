"""Тексты для пользователя по UI-контракту (AGENTS.md): на «ты», без «не удалось», без названий ИИ и сервисов."""
import ast
import re
from pathlib import Path

import pytest

import notif_options
from ui import food, leisure, transport, vacation

ROOT = Path(__file__).resolve().parent.parent
# Админка и мониторинг называют сервисы намеренно; остальные файлы — тексты пользователя.
_SERVICE_FILES = {"admin.py", "ui/admin.py", "ai.py", "provider_runtime.py", "service_monitor.py", "tracking.py"}
_RULES = {
    "на «вы»": r"\b(?:[Хх]отите|[Оо]тметьте|[Нн]апишите|[Вв]ашего|[Вв]ыберите|[Нн]ажмите|[Пп]опробуйте|[Вв]ведите)\b",
    "«не удалось»": r"[Нн]е удалось|[Чч]то-то пошло не так",
    "«снова»": r"[Пп]опробуй снова|[Пп]роверить снова",
    "ИИ и сервисы": r"\b(?:AI-адаптаци\w+|Gemini|Groq|OpenRouter|Spoonacular —)",
}


def _user_strings():
    for path in (*sorted(ROOT.glob("*.py")), *sorted((ROOT / "ui").glob("*.py"))):
        name = path.relative_to(ROOT).as_posix()
        if name in _SERVICE_FILES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        skip = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}  # докстринги
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and re.search(r"log|re\.", ast.unparse(node.func)):
                skip.update(id(child) for child in ast.walk(node))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip
                    and len(node.value) < 400 and re.search("[а-яА-Я]", node.value)):  # длинные — запросы к ИИ
                yield f"{name}:{node.lineno}", node.value


@pytest.mark.parametrize("rule", _RULES)
def test_user_texts_follow_the_contract(rule):
    found = [f"{place} {text[:80]!r}" for place, text in _user_strings() if re.search(_RULES[rule], text)]
    assert not found, f"{rule}: {found}"


def test_small_labels():
    assert "Моих продуктах" in food.fridge_empty_for_recipe().text
    assert food.food_card({"name": "Паста", "cuisine": "Итальянская"}).text.startswith("🍳 Что приготовить · ")
    assert leisure.concerts_list("Концерты · Нидерланды", []).text.startswith("🎫 Концерты · Нидерланды")
    assert "•" not in vacation.extended("до 30 октября").text
    assert "08:29–11:47" in transport.ns_restored(
        "A → B", since="2026-10-08T08:29", until="2026-10-08T11:47").text


def test_buttons_fit_a_phone():
    quiz = notif_options.option("daily_words", "quiz")
    assert max(len(f"{quiz.title}: {label}") for _key, label in quiz.choices) <= 34
