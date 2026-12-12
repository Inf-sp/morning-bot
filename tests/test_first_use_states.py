import asyncio
import os
from types import SimpleNamespace

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import dictionary_seed_ui
import bot_callbacks
import bot_text
import cooking
import fridge
import learning
import dictionary_views
import learning_dictionary
import learning_settings
import menu
import onboard
import settings
import store
import wardrobe
import wardrobe_management
from ui import menu as menu_ui
from fakes import RecordingBot
import wardrobe_management

import contextlib as _contextlib

import pytest as _pytest


@_pytest.fixture(autouse=True)
def _no_status_message(monkeypatch):
    """Сообщение ожидания (util.waiting) здесь не проверяется: фейковые боты ловят только итоговые экраны."""
    @_contextlib.asynccontextmanager
    async def passthrough(bot, _cid, _stages=None):
        yield bot

    monkeypatch.setattr(wardrobe_management.util, "waiting", passthrough)


def _labels(markup):
    return [[button.text for button in row] for row in markup.inline_keyboard]


def test_learning_empty_state_has_one_clear_next_step():
    message = menu_ui.learning_menu({"has_material": False, "lang_code": "nl"})

    assert message.text == (
        "🇳🇱 Обучение · Нидерландский\n\n"
        "Добавляй сюда слова, которые хочешь запомнить.\n\n"
        "Можно просто написать мне в чате:\n"
        "«добавь в словарь afspraak»\n\n"
        "Я буду использовать их в практике и повторении."
    )
    assert _labels(message.reply_markup) == [
        ["✅ Добавить слова"],
        ["✨ Сгенерировать набор слов"],
        ["📚 Грамматика"],
        ["#️⃣ Главная"],
    ]
    # Грамматика дня — и без своих слов: сразу под заголовком.
    with_grammar = menu_ui.learning_menu({"has_material": False, "lang_code": "nl", "live_language": {
        "card": {"term": "bovendien", "meaning": "кроме того", "explain": "Добавляет мысль"}}})
    assert "Обучение · Нидерландский\n\n" in with_grammar.text


def test_learning_entry_shows_empty_state_without_starting_seed(monkeypatch):
    class Message:
        chat_id = 42
        updated = None

        async def edit_text(self, text, **kwargs):
            self.updated = {"text": text, **kwargs}

    class Query:
        data = "m_learn"
        message = Message()

    class Bot:
        async def send_message(self, **_kwargs):
            raise AssertionError("empty learning state should replace the current menu")

    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)
    monkeypatch.setattr(bot_callbacks.trainer, "cancel", lambda _cid: None)
    monkeypatch.setattr(learning, "build_learning_home", lambda _cid: {
        "has_material": False, "lang_code": "nl",
    })

    import asyncio

    asyncio.run(bot_callbacks.handle(
        SimpleNamespace(callback_query=Query()), SimpleNamespace(bot=Bot()), lambda: None,
    ))

    assert Query.message.updated["text"].startswith("🇳🇱 Обучение · Нидерландский\n\nДобавляй сюда слова")
    assert _labels(Query.message.updated["reply_markup"]) == [
        ["✅ Добавить слова"], ["✨ Сгенерировать набор слов"], ["📚 Грамматика"], ["#️⃣ Главная"],
    ]


def test_learning_refresh_changes_phrase_and_grammar_without_changing_dictionary(monkeypatch):
    profile = {"learning_home_variant": 0}
    entry = {"term": "morgen", "translation": "завтра", "language": "nl"}

    monkeypatch.setattr(learning.store, "learning_is_enabled", lambda _cid: True)
    monkeypatch.setattr(learning, "select_daily_material", lambda _cid: dict(entry))
    monkeypatch.setattr(learning, "_active_language_code", lambda _cid: "nl")
    monkeypatch.setattr(learning.store, "get_profile", lambda _cid: dict(profile))

    def mutate(_cid, change):
        updated, result = change(dict(profile))
        profile.clear()
        profile.update(updated)
        return result

    monkeypatch.setattr(learning.store, "mutate_profile", mutate)
    import util
    monkeypatch.setattr(learning.live_language, "lesson_card", lambda _id: None)
    queued = []
    monkeypatch.setattr(util, "build_off_loop", lambda key, _func, topic: queued.append((key, topic["id"])))
    before = learning.build_learning_home("42")
    after = learning.refresh_learning_home("42")
    # карточки темы ещё нет — экран из разбора, карточка собирается фоном
    assert queued[0] == (("grammar_card", before["live_language"]["id"]), before["live_language"]["id"])

    assert before["term"] == after["term"] == "Morgen"
    # «Новая тема» — следующая тема грамматики; словарь не меняется.
    assert before["live_language"]["topic"] != after["live_language"]["topic"]
    assert learning.build_learning_home("42")["live_language"] == after["live_language"]  # она — тема дня


def test_dictionary_contains_only_dictionary_actions(monkeypatch):
    monkeypatch.setattr(learning_dictionary, "_dict_lang_entries", lambda *_args: [])
    monkeypatch.setattr(dictionary_views, "_dict_lang_entries", lambda *_args: [])
    bot = RecordingBot()

    asyncio.run(learning_dictionary.send_dict_lang(bot, "42", "nl"))

    rows = _labels(bot.message["reply_markup"])
    assert "📝 Выбрать предпочтения" not in [label for row in rows for label in row]
    assert rows == [
        ["✅ Добавить своё слово"],
        ["📝 Выбрать язык"],  # язык и уровень обучения — сразу под «Добавить»
        ["✨ Сгенерировать набор слов"],
        ["⬅️ Назад", "#️⃣ Главная"],
    ]


def test_dictionary_home_opens_categories_instead_of_old_word_grid(monkeypatch):
    entries = [
        {"id": "1", "term": "Mooi", "pos": "adjective"},
        {"id": "2", "term": "Lopen", "pos": "verb"},
        {"id": "3", "term": "Huis", "pos": "noun"},
        {"id": "4", "term": "Ik", "pos": "pronoun"},
        {"id": "5", "term": "Snel", "pos": "adverb"},
        {"id": "6", "term": "Met", "pos": "preposition"},
        {"id": "7", "term": "Hoe gaat het?", "pos": "sentence"},
    ]
    monkeypatch.setattr(learning_dictionary, "_dict_lang_entries", lambda *_args: entries)
    monkeypatch.setattr(dictionary_views, "_dict_lang_entries", lambda *_args: entries)
    bot = RecordingBot()

    asyncio.run(learning_dictionary.send_dict_lang(bot, "42", "nl"))

    rows = _labels(bot.message["reply_markup"])
    assert rows[0] == ["✅ Добавить своё слово"]
    assert rows[1] == ["📝 Выбрать язык"]
    assert ["Темы обучения"] not in rows  # кнопку убрал владелец
    assert rows[2:8] == [
        [f"{category} · 1"]
        for category in learning_dictionary._DICT_VISIBLE_CATEGORY_ORDER[:6]
    ]
    assert any("Местоимения" in label for row in rows for label in row)
    assert not any("Предложения" in label for row in rows for label in row)
    assert not any("Mooi" in label or "Lopen" in label for row in rows for label in row)
    assert not any("Проверить весь словарь" in label for row in rows for label in row)


def test_dictionary_home_does_not_wait_for_ai_migrations(monkeypatch):
    async def forbidden(*_args, **_kwargs):
        raise AssertionError("dictionary home must not wait for an AI migration")

    monkeypatch.setattr(learning_dictionary, "rebuild_dictionary_entries", forbidden)
    monkeypatch.setattr(learning_dictionary, "_dict_lang_entries", lambda *_args: [])
    monkeypatch.setattr(dictionary_views, "_dict_lang_entries", lambda *_args: [])

    asyncio.run(learning_dictionary.send_dict_lang(RecordingBot(), "42", "nl"))


def test_dictionary_pagination_shows_current_page(monkeypatch):
    entries = [
        {
            "id": str(index), "lang": "nl", "term": f"Word{index}",
            "translation": f"Слово {index}", "pos": "noun",
        }
        for index in range(21)
    ]
    monkeypatch.setattr(learning_dictionary, "_dict_lang_entries", lambda *_args: entries)
    monkeypatch.setattr(dictionary_views, "_dict_lang_entries", lambda *_args: entries)
    monkeypatch.setattr(learning_dictionary, "_entry_needs_ai_refresh", lambda _entry: True)
    async def forbidden(*_args, **_kwargs):
        raise AssertionError("opening a card must not start an AI rebuild")
    monkeypatch.setattr(learning_dictionary, "_refresh_dict_entry", forbidden)
    bot = RecordingBot()

    asyncio.run(learning_dictionary.send_dict_category(bot, "42", "nl", 2, page=1))

    assert bot.message["text"].startswith("Существительные · 2/21")
    assert "Word1 → Слово 1" in bot.message["text"]
    assert ["◀️", "2 / 21", "▶️"] in _labels(bot.message["reply_markup"])
    navigation = bot.message["reply_markup"].inline_keyboard[1]
    assert bot.message["reply_markup"].inline_keyboard[0][0].text == "❌ Удалить"
    assert navigation[0].callback_data == "a_dictcat_nl_2_0"
    assert navigation[2].callback_data == "a_dictcat_nl_2_2"


def test_dictionary_category_opens_a_full_word_card(monkeypatch):
    entry = {
        "id": "noun-1", "lang": "nl", "term": "huis", "article": "het",
        "translation": "дом", "pos": "noun", "plural": "huizen",
        "examples": [{"text": "Dit huis is groot.", "translation": "Этот дом большой."}],
    }
    monkeypatch.setattr(learning_dictionary, "_dict_lang_entries", lambda *_args: [entry])
    monkeypatch.setattr(dictionary_views, "_dict_lang_entries", lambda *_args: [entry])
    monkeypatch.setattr(learning_dictionary, "_entry_needs_ai_refresh", lambda _entry: False)
    bot = RecordingBot()

    asyncio.run(learning_dictionary.send_dict_category(bot, "42", "nl", 2))

    assert bot.message["text"].startswith("Существительные · 1/1")
    assert "Het huis → Дом" in bot.message["text"]
    assert "Разбор: существительное · het-слово" in bot.message["text"]
    assert "Множественное число: de huizen" in bot.message["text"]
    assert _labels(bot.message["reply_markup"]) == [
        ["❌ Удалить"], ["🔊 Прослушать"],
        ["🔢 Показать списком"],
        ["⬅️ Назад", "#️⃣ Главная"],
    ]


def test_dictionary_category_delete_returns_to_the_next_card(monkeypatch):
    entries = [
        {"id": "first", "lang": "nl", "term": "huis", "pos": "noun"},
        {"id": "second", "lang": "nl", "term": "boek", "pos": "noun"},
    ]
    shown = []
    monkeypatch.setattr(learning_dictionary, "normalize_user_dictionary", lambda _cid: list(entries))

    def save(_key, _cid, values):
        entries[:] = values

    monkeypatch.setattr(learning_dictionary.store, "set_list", save)
    monkeypatch.setattr(learning_dictionary, "_dict_lang_entries", lambda *_args: list(entries))
    monkeypatch.setattr(dictionary_views, "_dict_lang_entries", lambda *_args: list(entries))

    async def show(_bot, _cid, lang, category_index, page=0, q=None):
        shown.append((lang, category_index, page, q))

    monkeypatch.setattr(learning_dictionary, "send_dict_category", show)
    monkeypatch.setattr(dictionary_views, "send_dict_category", show)
    query = object()

    asyncio.run(learning_dictionary.del_dict_category_entry(
        object(), "42", "nl", 2, 1, "second", q=query,
    ))

    assert [entry["id"] for entry in entries] == ["first"]
    assert shown == [("nl", 2, 0, query)]


def test_learning_preferences_return_to_active_dictionary():
    keyboard = learning_settings.learning_settings_kb("нидерландский", "simple", back="a_dictlang_active")

    assert keyboard.inline_keyboard[0][0].callback_data == "set_learning_language_nl_dict"
    assert keyboard.inline_keyboard[1][0].callback_data == "set_learning_language_en_dict"
    assert keyboard.inline_keyboard[2][0].callback_data == "set_learning_language_none_dict"
    assert all(len(row) == 1 for row in keyboard.inline_keyboard[:-1])
    assert keyboard.inline_keyboard[-1][0].callback_data == "a_dictlang_active"


def test_dictionary_overview_has_learning_language_preferences(monkeypatch):
    monkeypatch.setattr(learning_dictionary, "_dict_counts", lambda _cid: {"nl": 12, "en": 8})
    bot = RecordingBot()
    asyncio.run(learning_dictionary.send_dict(bot, "42"))

    assert _labels(bot.message["reply_markup"]) == [
        ["🇳🇱 Нидерландский (12)"],
        ["🇬🇧 Английский (8)"],
        ["📝 Выбрать предпочтения"],
        ["⬅️ Назад", "#️⃣ Главная"],
    ]
    assert bot.message["reply_markup"].inline_keyboard[2][0].callback_data == "set_learning_dictionary"


def test_dictionary_preferences_return_to_dictionary_overview():
    keyboard = learning_settings.learning_settings_kb("nl", "simple", back="a_dict")

    assert keyboard.inline_keyboard[0][0].callback_data == "set_learning_language_nl_dict_home"
    assert keyboard.inline_keyboard[1][0].callback_data == "set_learning_language_en_dict_home"
    assert keyboard.inline_keyboard[-1][0].callback_data == "a_dict"


def test_learning_level_picker_has_two_levels_and_returns_to_language_selection():
    keyboard = learning_settings.learning_level_kb("simple", back="a_dictlang_active")

    assert [row[0].text for row in keyboard.inline_keyboard[:2]] == [
        "✅ 🔽 Простой (A1 - A2)",
        "□ 🔼 Сложный (B1+)",
    ]
    assert [row[0].callback_data for row in keyboard.inline_keyboard[:2]] == [
        "set_learning_level_simple_dict",
        "set_learning_level_hard_dict",
    ]
    assert keyboard.inline_keyboard[-1][0].callback_data == "set_learning_dict"


def test_onboarding_and_dictionary_seed_show_only_two_complexities():
    assert _labels(onboard._lvl_kb("nl")) == [
        ["🔽 Простой (A1 - A2)"],
        ["🔼 Сложный (B1+)"],
    ]
    assert _labels(dictionary_seed_ui.level_keyboard("nl", "hard"))[:2] == [
        ["□ 🔽 Простой (A1 - A2)"],
        ["✅ 🔼 Сложный (B1+)"],
    ]


def test_learning_preferences_can_disable_language_study():
    keyboard = learning_settings.learning_settings_kb("", "")
    labels = [row[0].text for row in keyboard.inline_keyboard[:-1]]

    assert labels == ["□ 🇳🇱 Нидерландский", "□ 🇬🇧 Английский", "✅ 🚫 Не изучаю"]


def test_learning_preferences_from_settings_return_to_settings():
    keyboard = learning_settings.learning_settings_kb("", "", back="m_settings")

    assert keyboard.inline_keyboard[0][0].callback_data == "set_learning_language_nl_settings"
    assert keyboard.inline_keyboard[-1][0].callback_data == "m_settings"


def test_cuisine_preferences_use_one_column():
    keyboard = settings._cuisines_kb("42")

    cuisine_rows = keyboard.inline_keyboard[:len(settings.CUISINE_OPTIONS)]
    assert all(len(row) == 1 for row in cuisine_rows)
    assert _labels(keyboard)[len(settings.CUISINE_OPTIONS):-1] == [
        ["□ Вегетарианское"], ["□ Без свинины"], ["□ Без лактозы"],  # без «Завтрак | Обед | Ужин»
    ]
    assert _labels(keyboard)[:len(settings.CUISINE_OPTIONS)] == [
        ["□ 🍕 Итальянская"],
        ["□ 🍣 Японская"],
        ["□ 🍜 Тайская"],
        ["□ 🌶️ Мексиканская"],
        ["□ 🍛 Индийская"],
        ["□ 🥢 Китайская"],
        ["□ 🥙 Турецкая"],
        ["□ 🥐 Французская"],
        ["□ 🥞 Русская"],
        ["□ 🫓 Грузинская"],
    ]


def test_legacy_group_cuisines_expand_to_concrete_ones(monkeypatch):
    monkeypatch.setattr(settings, "get", lambda *_args: ["asian", "mediterranean", "eastern_european"])

    assert settings.cuisines("42") == ["japanese", "chinese", "thai", "italian", "turkish", "russian", "georgian"]


def test_cuisine_settings_screen_has_no_descriptions_or_current_line():
    text = settings.settings_ui.cuisines().text

    assert text == ("📝 Предпочтения\n\nВыбери кухни, которые нравятся — подберу рецепт дня и блюда из твоих продуктов "
                    "с их учётом.\nНиже — какие приёмы пищи готовишь и ограничения в еде.")


def test_onboarding_creates_a_level_only_for_the_selected_language(monkeypatch):
    selected_languages = []
    level_calls = []
    asked = []
    finished = []
    onboard._ob.clear()

    monkeypatch.setattr(store, "set_learning_language", lambda _cid, code: selected_languages.append(code))
    monkeypatch.setattr(settings, "set_", lambda *_args: None)
    monkeypatch.setattr(store, "ensure_level", lambda *_args: (_ for _ in ()).throw(AssertionError("unexpected")))

    async def ask_level(_bot, _cid, _q, code):
        asked.append(code)

    monkeypatch.setattr(onboard, "_ask_level", ask_level)

    asyncio.run(onboard.handle_callback(object(), "42", object(), "ob_lang_nl"))

    assert selected_languages == ["nl"]
    assert asked == ["nl"]

    monkeypatch.setattr(store, "set_level", lambda *args: level_calls.append(args))

    async def finish(_bot, cid):
        finished.append(cid)

    monkeypatch.setattr(onboard, "_finish", finish)
    asyncio.run(onboard.handle_callback(object(), "42", object(), "ob_lvl_nl_simple"))

    assert level_calls == [("42", "нидерландский", "simple")]
    assert finished == ["42"]
    onboard._ob.clear()


def test_fill_wardrobe_returns_to_the_normal_home_after_saving(monkeypatch):
    opened = []

    async def parse(_text):
        return [{"name": "Белая футболка", "zone": "Верх"}]

    async def send_home(_bot, cid):
        opened.append(cid)

    monkeypatch.setattr(wardrobe, "_parse_items", parse)
    monkeypatch.setattr(wardrobe_management, "_parse_items", parse)
    monkeypatch.setattr(wardrobe.store, "add_wardrobe_items", lambda *_args: [{"name": "Белая футболка"}])
    monkeypatch.setattr(wardrobe, "send_home", send_home)

    asyncio.run(wardrobe.add_item(object(), "42", "Белая футболка", return_to_home=True))

    assert opened == ["42"]


def _prepare_pending_text_router(monkeypatch):
    async def no_async_match(*_args, **_kwargs):
        return False

    monkeypatch.setattr(bot_text.access, "is_allowed", lambda _cid: True)
    monkeypatch.setattr(bot_text.tracking, "touch", lambda _cid: None)
    monkeypatch.setattr(bot_text.dictionary_import, "try_add_dict_from_chat", no_async_match)


def test_fill_wardrobe_text_input_opens_normal_home(monkeypatch):
    cid = "first-wardrobe-text"
    sent = []
    opened = []

    async def parse(_text):
        return [{"name": "Белая футболка", "zone": "Верх"}]

    async def send_home(_bot, routed_cid):
        opened.append(routed_cid)

    monkeypatch.setattr(wardrobe, "_parse_items", parse)
    monkeypatch.setattr(wardrobe_management, "_parse_items", parse)
    monkeypatch.setattr(wardrobe.store, "add_wardrobe_items", lambda *_args: [{"name": "Белая футболка"}])
    monkeypatch.setattr(wardrobe, "send_home", send_home)
    _prepare_pending_text_router(monkeypatch)

    bot = RecordingBot(sent)
    asyncio.run(wardrobe.handle_callback(bot, cid, None, "w_fill"))
    update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=cid),
        message=SimpleNamespace(text="Белая футболка"),
    )
    asyncio.run(bot_text.handle(
        update,
        SimpleNamespace(bot=bot),
        lambda *_args: asyncio.sleep(0),
    ))

    assert opened == [cid]
    assert cid not in store.pending_input
    assert [message["text"] for message in sent] == [
        "Пришли список всей своей одежды одним сообщением — я сам разложу всё по шкафу.",
    ]


def test_first_fridge_fill_returns_to_normal_cooking_home(monkeypatch):
    """The first product list must finish on a recipe, not a fridge status screen."""

    saved = []
    opened = []
    sent = []

    monkeypatch.setattr(fridge.store, "get_list", lambda _key, _cid: list(saved))
    monkeypatch.setattr(
        fridge.store,
        "set_list",
        lambda _key, _cid, values: saved.__setitem__(slice(None), values),
    )

    async def send_food_home(_bot, cid, *, refresh=False, **_kwargs):
        opened.append((str(cid), refresh))

    async def unexpected_fridge_screen(*_args, **_kwargs):
        raise AssertionError("first fill must not end on the fridge screen")

    monkeypatch.setattr(menu, "send_food_menu", send_food_home)
    monkeypatch.setattr(fridge, "send_fridge", unexpected_fridge_screen)

    asyncio.run(fridge.fridge_add_done(RecordingBot(sent), "42", "курица, рис"))

    assert opened == [("42", False)]
    assert sent == []


def test_first_fridge_fill_text_input_opens_normal_cooking_home(monkeypatch):
    cid = "first-fridge-text"
    saved = []
    sent = []
    opened = []

    monkeypatch.setattr(fridge.store, "get_list", lambda _key, _cid: list(saved))
    monkeypatch.setattr(
        fridge.store,
        "set_list",
        lambda _key, _cid, values: saved.__setitem__(slice(None), values),
    )

    async def send_food_home(_bot, routed_cid, *, refresh=False, **_kwargs):
        opened.append((str(routed_cid), refresh))

    monkeypatch.setattr(menu, "send_food_menu", send_food_home)
    _prepare_pending_text_router(monkeypatch)

    bot = RecordingBot(sent)
    update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=cid),
        message=SimpleNamespace(text="добавь в продукты: курица, рис"),
    )
    asyncio.run(bot_text.handle(
        update,
        SimpleNamespace(bot=bot),
        lambda *_args: asyncio.sleep(0),
    ))

    assert opened == [(cid, False)]  # первые мои продукты — сразу рецепт дня
    assert cid not in store.pending_input
    assert sent == []


def test_product_outside_the_shared_list_is_not_added(monkeypatch):
    cid = "first-fridge-unknown"
    saved = []
    opened = []
    sent = []

    monkeypatch.setattr(fridge.store, "get_list", lambda _key, _cid: list(saved))
    monkeypatch.setattr(fridge.store, "set_list", lambda _key, _cid, values: saved.__setitem__(slice(None), values))

    async def send_food_home(_bot, routed_cid, *, refresh=False, **_kwargs):
        opened.append((str(routed_cid), refresh))

    monkeypatch.setattr(menu, "send_food_menu", send_food_home)

    asyncio.run(fridge.fridge_add_done(RecordingBot(sent), cid, "дуриан"))

    assert opened == [] and not fridge._fridge_available(saved)  # своих продуктов нет — единый список


def test_daily_phrase_pool_has_300_unique_conversational_phrases_per_language():
    import live_language

    for language in ("nl", "en"):
        phrases = live_language.daily_phrases(language)
        texts = [phrase["text"].casefold() for phrase in phrases]
        assert len(phrases) >= 300 and len(set(texts)) == len(texts)  # запас 300+ без повторов
        assert all(phrase["translation"].strip() and " → " not in phrase["text"] for phrase in phrases)
        assert all(not phrase["text"].endswith("...") for phrase in phrases)


def test_daily_phrase_never_repeats_until_the_pool_is_used_up(monkeypatch):
    import live_language
    from datetime import date, datetime
    profile = {}
    monkeypatch.setattr(live_language.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(live_language.store, "mutate_profile",
                        lambda _cid, change: profile.update(change(dict(profile))[0]))
    pool = live_language.daily_phrases("en")
    days = iter(range(len(pool) + 1))

    class Clock:
        @staticmethod
        def now(_tz=None):
            return datetime.combine(date.fromordinal(date(2026, 1, 1).toordinal() + current[0]), datetime.min.time())

    current = [0]
    monkeypatch.setattr(live_language, "datetime", Clock)
    shown = []
    for current[0] in days:
        first = live_language.daily_phrase("42", "en")["text"]
        assert live_language.daily_phrase("42", "en")["text"] == first  # весь день — одна фраза
        shown.append(first)

    assert len(set(shown[:len(pool)])) == len(pool)  # весь запас без единого повтора
    assert shown[len(pool)] != shown[len(pool) - 1]  # новый круг не начинается со вчерашней


def test_choose_language_button_is_blue_right_above_back_and_home():
    import telegram_runtime
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Добавить своё слово", callback_data="a_dictadd_smart_nl")],
        [InlineKeyboardButton("📝 Выбрать язык", callback_data="set_learning_dict")],
        [InlineKeyboardButton("Глаголы · 3", callback_data="a_dictcat_nl_0_0")],
        [InlineKeyboardButton("⬅️ Назад", callback_data="m_learn"), InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")],
    ])
    rows = telegram_runtime._enhance_markup(markup)["inline_keyboard"]
    assert rows[-2][0]["text"] == "Выбрать язык" and rows[-2][0].get("style") == "primary"


def test_learning_home_keeps_trainer_and_detective_as_wide_actions():
    message = menu_ui.learning_menu({
        "has_material": True, "lang_code": "nl", "live_language": {
            "rule": "_Zodra_ — как только. В придаточном предложении глагол стоит в конце: _zodra ik thuis ben_.",
            "more": "Ik bel je terug zodra ik klaar ben.", "more_translation": "Я перезвоню тебе, как только закончу"},
        "stats": {"words": 120, "topics": 14}})
    assert _labels(message.reply_markup) == [
        ["📚 Грамматика"], ["🕵️ Угадай слово"], ["🎚️ Настроить словарь", "#️⃣ Главная"]]
    english = menu_ui.learning_menu({"has_material": True, "lang_code": "en", "live_language": {}})
    assert _labels(english.reply_markup)[0] == ["🎯 Запустить тренировку"]  # справочника нет — тренировка здесь
    assert message.text.split("\n\n")[1:] == [
        "Zodra → Как только",
        "В придаточном предложении глагол стоит в конце: zodra ik thuis ben.",
        "Пример: Ik bel je terug zodra ik klaar ben → Я перезвоню тебе, как только закончу.",
        "Твой нидерландский · 120 слов"]


_BOVENDIEN_CARD = {"pos": "Наречие", "meaning": "Кстати · впрочем",
                   "explain": "Используй trouwens, когда хочешь добавить вспомнившуюся информацию к уже начатой теме. "
                              "Если поставить слово в начало предложения, после него обычно следует глагол.",
                   "examples": [{"text": "Hij had trouwens het boek al gelezen.",
                                 "translation": "Он, кстати, уже прочитал книгу."},
                                {"text": "Trouwens, heb je hem al gebeld?", "translation": "Кстати, ты ему уже звонил?"}]}


def test_grammar_card_is_term_with_part_of_speech_meanings_explanation_and_two_examples():
    import live_language
    card = live_language._clean_card(_BOVENDIEN_CARD)
    message = menu_ui.learning_menu({
        "has_material": True, "lang_code": "nl", "stats": {"words": 192, "topics": 37},
        "live_language": {"id": "trouwens", "topic": "Trouwens", "meaning": "кстати", "explain": "", "card": card}})
    assert message.text == (
        "🇳🇱 Обучение · Нидерландский\n\n"
        "Trouwens (нар.) → Кстати · впрочем\n\n"
        "Используй trouwens, когда хочешь добавить вспомнившуюся информацию к уже начатой теме. Если поставить "
        "слово в начало предложения, после него обычно следует глагол.\n\n"
        "Примеры:\n"
        "• Hij had trouwens het boek al gelezen → Он, кстати, уже прочитал книгу.\n"
        "• Trouwens, heb je hem al gebeld? → Кстати, ты ему уже звонил?\n\n"
        "Твой нидерландский · 192 слова")
    assert "Разбор" not in message.text
    raw = message.text.encode("utf-16-le")
    bold = [raw[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le") for e in message.entities if e.type == "bold"]
    assert "Trouwens" in bold and "Примеры:" in bold


def test_term_comes_first_and_explanation_is_three_sentences_without_the_term():
    import live_language
    card = live_language._clean_card({**_BOVENDIEN_CARD, "pos": "", "meaning": "может быть, что",
                                      "explain": "Het zou kunnen dat… — это осторожное предположение. После него "
                                                 "глагол в конце. Бывает и в прошедшем. Не путай с Het kan."})
    text = menu_ui.learning_menu({"has_material": True, "lang_code": "nl", "live_language": {
        "id": "zou", "topic": "Het zou kunnen dat", "card": card}}).text
    parts = text.split("\n\n")
    assert parts[1] == "Het zou kunnen dat → Может быть, что"
    assert parts[2] == "Это осторожное предположение. После него глагол в конце. Не путай с Het kan."
    assert menu_ui._meaning_parts("кроме того, к тому же") == ["кроме того", "к тому же"]


def test_example_already_in_explanation_is_not_repeated_and_meaning_has_no_quotes():
    import live_language
    card = live_language._clean_card({"pos": "", "meaning": "«Должно быть»",
                                      "explain": "Moeten — уверенное предположение: Dat moet hij zijn — это, должно "
                                                 "быть, он. Не путай с обычным «быть обязанным».",
                                      "examples": [{"text": "Dat moet hij zijn.", "translation": "Это, должно быть, он."},
                                                   {"text": "Je moet wel moe zijn na zo'n reis.",
                                                    "translation": "Ты, должно быть, устал после такой поездки."}]})
    text = menu_ui.learning_menu({"has_material": True, "lang_code": "nl", "live_language": {
        "id": "nl-274", "topic": "Moeten (предположение)", "card": card}}).text
    assert "Moeten (предположение) → Должно быть\n" in text
    assert "Пример: Je moet wel moe zijn na zo'n reis → Ты, должно быть, устал после такой поездки." in text
    assert text.count("Dat moet hij zijn") == 1 and "Примеры:" not in text


def test_grammar_card_is_built_once_and_rejects_bad_answers(monkeypatch):
    import live_language
    assert live_language._clean_card({**_BOVENDIEN_CARD, "explain": ""}) is None  # нужно объяснение
    assert live_language._clean_card({**_BOVENDIEN_CARD, "examples": [
        {"text": "Он опоздал.", "translation": "Он опоздал."}]}) is None  # пример — на изучаемом языке
    old = {"explain": "Связывает мысли.", "example": "Hij was te laat.", "translation": "Он опоздал"}
    assert live_language._clean_card(old)["examples"] == [{"text": "Hij was te laat.", "translation": "Он опоздал"}]
    saved, asked = {}, []
    monkeypatch.setattr(live_language.store, "_load", lambda key: saved.get(key))
    monkeypatch.setattr(live_language.store, "mutate_kv",
                        lambda key, change: saved.__setitem__(key, change(saved.get(key))[0]))
    import ai
    monkeypatch.setattr(ai, "llm_json", lambda prompt, *_a, **_k: asked.append(prompt) or _BOVENDIEN_CARD)
    topic = {"id": "trouwens", "topic": "Trouwens", "meaning": "кстати", "explain": "…", "example": "",
             "translation": ""}
    assert len(live_language.build_lesson_card(topic)["examples"]) == 2
    assert live_language.build_lesson_card(topic) is not None and len(asked) == 2  # сборка + проверка, один раз на тему
    assert "B1" in asked[0] and "ровно два" in asked[0] and "не дословно" in asked[0]
    assert "«Ik → я»" in asked[0] and "только реальная путаница из разбора" in asked[0]
    assert "редактор учебника" in asked[1] and "«Ik» — «я», не «ты»" in asked[1]  # вторая проверка

def test_failed_grammar_card_is_not_retried_for_a_day(monkeypatch):
    import ai
    import live_language
    saved, asked = {}, []
    monkeypatch.setattr(live_language.store, "_load", lambda key: saved.get(key))
    monkeypatch.setattr(live_language.store, "mutate_kv",
                        lambda key, change: saved.__setitem__(key, change(saved.get(key))[0]))
    monkeypatch.setattr(ai, "llm_json", lambda *_a, **_k: asked.append(1) or {"explain": ""})
    topic = {"id": "trouwens", "topic": "Trouwens", "meaning": "кстати", "explain": "…"}
    assert live_language.build_lesson_card(topic) is None and len(asked) == 1
    assert live_language.build_lesson_card(topic) is None and len(asked) == 1  # сутки не спрашиваем
    later = live_language.time.time() + 25 * 3600
    monkeypatch.setattr(live_language.time, "time", lambda: later)
    monkeypatch.setattr(ai, "llm_json", lambda *_a, **_k: asked.append(1) or _BOVENDIEN_CARD)
    assert live_language.build_lesson_card(topic) and len(asked) == 3  # сборка + проверка
    assert live_language.lesson_card("trouwens") and "trouwens" not in saved["grammar_cards.json"]["_failed"]


def test_grammar_explanation_has_no_secret_label_and_meanings_after_the_first_are_lowercase():
    import live_language
    card = live_language._clean_card({**_BOVENDIEN_CARD, "meaning": "Кстати · Впрочем",
                                      "explain": "Добавляет мысль к теме. Секрет: в начале — с инверсией."})
    text = menu_ui.learning_menu({"has_material": True, "lang_code": "nl", "live_language": {
        "id": "trouwens", "topic": "Trouwens", "card": card}}).text
    assert "Trouwens (нар.) → Кстати · впрочем" in text
    assert "Секрет" not in text and "Добавляет мысль к теме. В начале — с инверсией." in text


def test_proofread_fixes_the_card_and_keeps_it_on_failure(monkeypatch):
    import ai
    import live_language
    card = live_language._clean_card({**_BOVENDIEN_CARD})
    fixed = {**_BOVENDIEN_CARD, "explain": "Исправленное объяснение."}
    monkeypatch.setattr(ai, "llm_json", lambda *_a, **_k: fixed)
    assert live_language._proofread_card({}, card)["explain"] == "Исправленное объяснение."
    monkeypatch.setattr(ai, "llm_json", lambda *_a, **_k: {"explain": ""})  # не по форме — карточка первого шага
    assert live_language._proofread_card({}, card) == card
    monkeypatch.setattr(ai, "llm_json", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("down")))
    assert live_language._proofread_card({}, card) == card


def test_old_card_version_is_rebuilt(monkeypatch):
    import live_language
    saved = {"grammar_cards.json": {"t": {"v": 7, "explain": "старое"}}}
    monkeypatch.setattr(live_language.store, "_load", lambda key: saved.get(key))
    assert live_language.lesson_card("t") is None
    saved["grammar_cards.json"]["t"]["v"] = live_language._CARD_VERSION
    assert live_language.lesson_card("t")
