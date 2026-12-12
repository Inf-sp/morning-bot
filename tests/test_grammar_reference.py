"""Справочник «Грамматика» (NL): база валидна, карточка по образцу, кнопка только для нидерландского, маршруты."""
import asyncio
import os
import re

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import grammar_reference
import routing
from ui import grammar as grammar_ui
from ui import menu as menu_ui

_CYR = re.compile(r"[А-Яа-яЁё]")
_ID = re.compile(r"^[a-z0-9]+$")


def _all_items():
    for ch in grammar_reference.chapters():
        for item in ch["items"]:
            yield ch, item


def test_base_is_valid_and_ids_fit_callback_data():
    chapters = grammar_reference.chapters()
    assert len(chapters) >= 10 and any(ch["id"] == "prep" and len(ch["items"]) == 19 for ch in chapters)
    assert len({ch["id"] for ch in chapters}) == len(chapters)
    for ch in chapters:
        assert _ID.match(ch["id"]) and ch["title"] and ch["about"] and ch["items"]
        assert len({item["id"] for item in ch["items"]}) == len(ch["items"])
    for ch, item in _all_items():
        assert _ID.match(item["id"]), item["id"]  # без «_»: id главы и темы разделяет подчёркивание
        assert len(grammar_ui.item_cb(ch["id"], item["id"]).encode()) <= 64
        assert item["title"] and not _CYR.search(item["title"]), item["title"]
        assert _CYR.search(item["meaning"]) and item["idea"]
        assert 1 <= len(item["sections"]) <= 4, item["id"]
        assert 1 <= len(item["check"]) <= 3, item["id"]
        for section in item["sections"]:
            assert section["title"] and 1 <= len(section["items"]) <= 4, (item["id"], section["title"])
            for line in section["items"]:
                nl, sep, ru = line.partition(" — ")
                assert sep and nl and not _CYR.search(nl) and _CYR.search(ru), line
            nl, ru = section["example"]
            assert not _CYR.search(nl) and _CYR.search(ru), section["example"]


def test_texts_are_clean():
    for _ch, item in _all_items():
        text = grammar_ui.card("x", item).text.lower()
        assert "стоп" not in text and "не путаем" not in text and "—>" not in text
        for section in item["sections"]:
            assert "—" not in " ".join(section["example"])  # пример — фраза и перевод, их связывает «→»


def test_aan_card_matches_sample():
    msg = grammar_reference.screen("gr_i_prep_aan")
    assert msg.text.startswith(
        "Aan → у, на, за, к\n\n"
        "Касание края или боковой поверхности: op — сверху на столе, aan — сбоку, на стене, у воды.\n\n"
        "Место:\n• Aan zee — у моря\n• Aan de muur — на стене\n• Aan tafel — за столом\n\n"
        "Время и процесс:\n")  # без «Пример:» — пункты сами примеры, с заглавной
    assert msg.text.endswith("Как проверить:\n• Касание, край, стена, вода → aan\n"
                             "• Прибор включён, вещь надета → aan\n"
                             "• denken aan, vragen aan — учить вместе с глаголом")
    assert "Пример:" not in msg.text
    bold = [msg.text[e.offset:e.offset + e.length] for e in msg.entities if e.type == "bold"]
    assert bold[0] == "Aan → у, на, за, к" and "Как проверить:" in bold
    nav = [b.callback_data for b in msg.reply_markup.inline_keyboard[-1]]
    assert nav == ["gr_c_prep", "m_menu"]


def test_navigation_and_unknown_ids_fall_back():
    home = grammar_reference.screen("gr_home")
    assert home.text.startswith("📚 Грамматика · Нидерландский\n\n")
    assert [b.callback_data for b in home.reply_markup.inline_keyboard[-1]] == ["m_learn", "m_menu"]
    assert [b.callback_data for b in home.reply_markup.inline_keyboard[0]] == ["a_train_nl"]  # тренировка — над темами
    prep = grammar_reference.screen("gr_c_prep")
    assert prep.text.startswith("Предлоги · 19\n\n")
    rows = prep.reply_markup.inline_keyboard
    assert [b.text for b in rows[0]] == ["Aan", "Op", "In"]  # предлоги — по три в ряд
    assert [b.callback_data for b in rows[-1]] == ["gr_home", "m_menu"]
    assert grammar_reference.screen("gr_i_prep_zz").text == prep.text  # тема пропала — её глава
    assert grammar_reference.screen("gr_c_zz").text == home.text  # глава пропала — оглавление


def test_send_shows_screen_for_callback():
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)

    asyncio.run(grammar_reference.send(Bot(), 1, "gr_i_er_prep"))
    assert sent[0]["text"].startswith("Erover, ermee → предлог + это\n\n")


def _learning(code, has_material=True):
    return menu_ui.learning_menu({"has_material": has_material, "lang_code": code, "live_language": {}})


def test_grammar_button_only_for_dutch():
    def callbacks(msg):
        return [b.callback_data for row in msg.reply_markup.inline_keyboard for b in row]

    for has_material in (True, False):
        assert "gr_home" in callbacks(_learning("nl", has_material))
        assert "gr_home" not in callbacks(_learning("en", has_material))
    rows = _learning("nl").reply_markup.inline_keyboard
    labels = [[b.text for b in row] for row in rows]
    game = next(i for i, row in enumerate(rows) if row[0].callback_data == "a_game")
    assert labels.index(["📚 Грамматика"]) == game - 1 == 0  # первой, над «Угадай слово»
    assert "a_train_nl" not in [b.callback_data for row in rows for b in row]  # тренировка — внутри «Грамматики»


def test_every_grammar_callback_is_routed():
    data = ["gr_home"] + [f"gr_c_{ch['id']}" for ch in grammar_reference.chapters()]
    data += [grammar_ui.item_cb(ch["id"], item["id"]) for ch, item in _all_items()]
    for callback in data:
        assert routing.resolve_callback_handler(callback)["handled"], callback


def test_card_with_word_offers_add_to_training_and_routes_to_dictionary(monkeypatch):
    import bot_callbacks
    import dictionary_import
    from dictionary_model import is_dictionary_word

    for _ch, item in _all_items():
        if item.get("word"):
            assert is_dictionary_word(item["word"]), item["word"]  # словарь хранит только отдельные слова
    aan = grammar_reference.screen("gr_i_prep_aan").reply_markup.inline_keyboard
    assert [(b.text, b.callback_data) for b in aan[0]] == [("✅ Добавить в тренировку", "gr_a_prep_aan")]
    plain = grammar_reference.screen("gr_i_art_dehet").reply_markup.inline_keyboard
    assert [b.callback_data for row in plain for b in row] == ["gr_c_art", "m_menu"]  # темы без слова — без кнопки
    assert routing.resolve_callback_handler("gr_a_prep_aan")["handled"]
    assert bot_callbacks._first(bot_callbacks.ROUTES, "gr_a_prep_aan").keys == "gr_a_*"
    assert "gr_a_*" in bot_callbacks._KEEP  # слово — новым сообщением, карточка темы остаётся

    added, sent = [], []

    async def add(bot, cid, payload, lang=None, source_text=""):
        added.append((cid, payload, lang, source_text))

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)

    monkeypatch.setattr(dictionary_import, "add_dict_entry_from_chat", add)
    asyncio.run(grammar_reference.add_to_training(Bot(), 7, "gr_a_prep_aan"))
    assert added == [(7, "aan", "nl", "We wonen aan zee.")]
    asyncio.run(grammar_reference.add_to_training(Bot(), 7, "gr_a_prep_zz"))  # старая кнопка — глава, не ошибка
    assert len(added) == 1 and sent[0]["text"].startswith("Предлоги · 19")
