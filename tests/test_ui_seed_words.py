"""Стартовые слова словаря: «ты», без дублей и служебных значков, с навигацией и верным падежом."""
import asyncio

import dictionary_seed
import dictionary_seed_ui as ui
import telegram_runtime


def _state(**extra):
    return {"lang": "nl", "level": "simple", "sid": "ab", "selected": [1], "page": 0,
            "items": [{"word": f"woord{i}", "ru": f"слово{i}"} for i in range(8)], **extra}


def test_words_are_a_clean_list_and_marks_live_on_buttons():
    message = ui.render_text(_state())
    assert message.text.startswith("📚 Популярные слова · Простой, A1–A2\n\n• woord0 → слово0\n")
    assert not any(mark in message.text for mark in ("✅", "□", "Страница", "Отметьте", "🔽"))
    assert "Отметь слова" in message.text
    rows = ui.render_keyboard(_state()).inline_keyboard
    assert [button.callback_data for button in rows[-1]] == ["a_dictlang_nl", "m_menu"]
    labels = [button.text for row in rows for button in row]
    assert "📶 Другой уровень (Простой, A1–A2)" in labels and "✅ woord1" in labels


def test_level_button_stays_green_and_home_stays_last():
    rows = telegram_runtime._enhance_markup(ui.render_keyboard(_state()))["inline_keyboard"]
    level = [b for row in rows for b in row if str(b["text"]).startswith("Другой уровень")]
    assert level[0]["style"] == "success" and rows[-1][-1]["text"] == "Главная"


def test_added_words_are_declined():
    assert ui.added_words(["fiets"]).text.startswith("✅ Добавлено 1 слово\n\n• fiets")
    assert ui.added_words(["a", "b"]).text.startswith("✅ Добавлено 2 слова\n")
    many = ui.added_words([f"w{i}" for i in range(12)]).text
    assert many.startswith("✅ Добавлено 12 слов\n") and "И ещё 2" in many


def test_level_change_offer_speaks_informally(monkeypatch):
    shown = []

    async def show(_bot, _cid, message, *, reply_markup=None, query=None):
        shown.append((message.text, reply_markup))
    monkeypatch.setattr(dictionary_seed.rich_delivery, "show", show)
    monkeypatch.setattr(dictionary_seed, "_seed_candidates", lambda *_a: [{"word": "fiets", "ru": "велосипед"}])
    asyncio.run(dictionary_seed.offer_seed_for_level_change(None, "42", "нидерландский", "hard"))
    text, markup = shown[0]
    assert text.startswith("✅ Уровень изменён на «Сложный, B1+»") and "Хотите" not in text
    assert markup.inline_keyboard[0][0].text == "Показать слова"
