"""«Проверить фильм» в «Моей фильмотеке»: на что похоже из любимого и стоит ли смотреть."""
import asyncio
import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import leisure_movies
from ui import leisure as leisure_ui

DUNE = {"name": "Dune: Part Two", "year": "2024", "kind": "movie", "genres": "фантастика, приключения",
        "rating": 8.2, "vote_count": 5000, "overview": "Пол Атрейдес объединяется с фрименами."}
FAVORITES = [{"title": "Arrival", "genres": ["Фантастика"]}, {"title": "Blade Runner 2049", "genres": ["Фантастика"]},
             {"title": "Notting Hill", "genres": ["Романтика"]}]


def test_result_screen_has_similar_list_and_verdict():
    text = leisure_ui.movie_check_result(DUNE, {"verdict": "yes", "similar": ["Arrival", "Blade Runner 2049"],
                                                "reason": "Ты любишь медленную умную фантастику.",
                                                "hook": "Пол Атрейдес объединяется с фрименами ради мести"}).text
    assert text.startswith("🎬 Проверка · Dune: Part Two (2024)\n\n⭐ 8.2 · Фильм · фантастика, приключения\n\n"
                           "Пол Атрейдес объединяется с фрименами ради мести.\n\n")
    assert "Похоже на:\n• Arrival\n• Blade Runner 2049\n\nПриговор:" in text
    assert text.endswith("Приговор: Стоит смотреть — ты любишь медленную умную фантастику.")


def test_ai_similar_titles_are_only_from_the_film_library(monkeypatch):
    import ai

    async def fake(*_a, **_k):
        return {"verdict": "maybe", "similar": ["arrival", "Interstellar"], "reason": "Похоже по настроению.",
                "hook": "Изгнанный принц ведёт пустынный народ на войну."}

    monkeypatch.setattr(ai, "allm_json", fake)
    result = asyncio.run(leisure_movies._check_verdict("1", DUNE, FAVORITES))
    assert result == {"verdict": "maybe", "similar": ["Arrival"], "reason": "Похоже по настроению.",
                      "hook": "Изгнанный принц ведёт пустынный народ на войну."}


def test_reason_about_the_bot_itself_is_dropped(monkeypatch):
    import ai

    async def fake(*_a, **_k):
        return {"verdict": "maybe", "similar": [], "hook": "",
                "reason": "Не уверен, что ты оценишь его так же, как и меня."}

    monkeypatch.setattr(ai, "allm_json", fake)
    result = asyncio.run(leisure_movies._check_verdict("1", DUNE, FAVORITES))
    assert result["reason"] == "" and result["hook"] == "Пол Атрейдес объединяется с фрименами."


def test_without_ai_verdict_comes_from_library_genres(monkeypatch):
    import ai

    async def broken(*_a, **_k):
        raise RuntimeError("down")

    monkeypatch.setattr(ai, "allm_json", broken)
    result = asyncio.run(leisure_movies._check_verdict("1", DUNE, FAVORITES))
    assert result["verdict"] == "yes" and result["similar"] == ["Arrival", "Blade Runner 2049"]
    assert result["hook"] == "Пол Атрейдес объединяется с фрименами."  # без ИИ — первое предложение описания


def test_green_check_button_sits_right_under_add():
    import telegram_runtime
    from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as M
    kb = M([[B("✅ Добавить в фильмотеку", callback_data="as_loveadd_movies")],
            [B("🔍 Понравится ли мне?", callback_data="movie_check")], [B("Драма · 3", callback_data="g")],
            [B("📝 Выбрать предпочтения", callback_data="movie_prefs")], [B("#️⃣ Главная", callback_data="m_menu")]])
    rows = telegram_runtime._enhance_markup(kb)["inline_keyboard"]
    assert [row[0]["text"] for row in rows] == ["Добавить в фильмотеку", "Понравится ли мне?", "Драма · 3",
                                              "Выбрать предпочтения", "Главная"]
    assert rows[1][0]["style"] == "success"  # зелёная
