import asyncio
import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import assistant
import leisure_collection
import telegram_runtime


class Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, **kwargs):
        self.sent.append(kwargs["text"])


def test_add_series_without_word_favorites_is_an_add_not_a_recommendation():
    assert assistant._detect_love_add("Добавить сериал Шитс крик") == ("movies", "Фильмы и сериалы", "Шитс крик")
    assert assistant._detect_love_add("люблю фильмы про космос") is None


def test_question_about_a_series_is_not_a_library_add():
    assert assistant._detect_love_add("Что за сериал шитс крик") is None
    assert assistant._detect_love_add("посоветуй сериал") is None


def test_chat_add_saves_verified_title_or_asks_to_clarify(monkeypatch):
    saved = []
    monkeypatch.setattr(assistant.store, "get_list", lambda *_a: [])
    monkeypatch.setattr(assistant.store, "add_to_list", lambda _key, _cid, value: saved.append(value))
    monkeypatch.setattr(leisure_collection, "_resolve_movie_label",
                        lambda title, allow_ai=False: {"name": "Шиттс Крик", "kind": "tv", "year": "2015"}
                        if allow_ai else None)
    bot = Bot()

    opened = []

    async def open_card(_bot, cid, title, from_chat=False):
        assert from_chat  # из чата — карточка без листания: «Удалить», «Настроить досуг», «Главная»
        opened.append((cid, title))
        return True

    import leisure_movies
    monkeypatch.setattr(leisure_movies, "open_favorite_movie", open_card)
    assert asyncio.run(assistant.try_add_love_from_chat(bot, "42", "Добавить сериал Шитс крик"))
    assert saved == ["Шиттс Крик (сериал, 2015)"]
    # Один фильм — сразу после подтверждения открывается его карточка в «Моём кино».
    assert opened == [("42", "Шиттс Крик (сериал, 2015)")]

    monkeypatch.setattr(leisure_collection, "_resolve_movie_label", lambda *_a, **_k: None)
    assert asyncio.run(assistant.try_add_love_from_chat(bot, "42", "Добавь сериал Абвгд"))
    assert saved == ["Шиттс Крик (сериал, 2015)"] and bot.sent[-1].startswith("Не нашёл «Абвгд»")
    assert len(opened) == 1  # не нашли — карточки нет


def test_library_add_commands_reach_the_right_tab():
    detect = assistant._detect_love_add
    assert detect("Добавить музыку Radiohead") == ("artists", "Музыка", "Radiohead")
    assert detect("добавить фильмы Дюна") == ("movies", "Фильмы и сериалы", "Дюна")
    assert detect("Добавить фильмы или сериалы Матрица") == ("movies", "Фильмы и сериалы", "Матрица")
    assert detect("Добавить музыку") == ("artists", "Музыка", "")  # без названия — открыть добавление
    assert detect("добавь фильм в словарь") is None  # это словарь
    assert detect("Добавить книги Мастер и Маргарита") is None  # книг в библиотеке больше нет
    assert detect("люблю фильмы про космос") is None


def test_library_add_saves_a_list_and_reports_once(monkeypatch):
    saved = []
    monkeypatch.setattr(assistant.store, "get_list", lambda *_a: ["Placebo"])
    monkeypatch.setattr(assistant.store, "add_to_list", lambda _key, _cid, value: saved.append(value))
    _artists_as_typed(monkeypatch)
    bot = Bot()

    assert asyncio.run(assistant.try_add_love_from_chat(bot, "42", "добавить музыку: Muse, Placebo\nRadiohead"))
    assert saved == ["Muse", "Radiohead"]
    assert bot.sent == ["❤️ Добавил в библиотеку · Музыка: «Muse», «Radiohead».\nУже в библиотеке: «Placebo»."]


def test_library_add_without_title_opens_the_tab_add_flow(monkeypatch):
    import personal_collections
    started = []

    async def start(_bot, cid, key, origin="base"):
        started.append((cid, key, origin))

    monkeypatch.setattr(personal_collections, "love_add_start", start)
    assert asyncio.run(assistant.try_add_love_from_chat(Bot(), "42", "Добавить музыку"))
    assert started == [("42", "artists", "leisure")]


def test_library_command_is_not_taken_by_dictionary(monkeypatch):
    import bot_text
    from types import SimpleNamespace
    handled = []

    async def love(_bot, _cid, text):
        handled.append(text)
        return True

    async def dictionary(*_args):
        raise AssertionError("dictionary must not see library commands")

    monkeypatch.setattr(bot_text.access, "is_allowed", lambda _cid: True)
    monkeypatch.setattr(bot_text.tracking, "touch", lambda _cid: None)
    monkeypatch.setattr(bot_text.assistant, "try_add_love_from_chat", love)
    monkeypatch.setattr(bot_text.dictionary_import, "try_add_dict_from_chat", dictionary)
    update = SimpleNamespace(effective_chat=SimpleNamespace(id="42"), message=SimpleNamespace(text="Добавить музыку Radiohead"))

    async def nothing(*_args):
        return None

    asyncio.run(bot_text.handle(update, SimpleNamespace(bot=Bot()), nothing))
    assert handled == ["Добавить музыку Radiohead"]


def test_do_not_add_button_is_red():
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("❌ Не добавлять", callback_data="a_dictbatch_cancel")]])
    button = telegram_runtime._enhance_markup(markup)["inline_keyboard"][0][0]
    assert (button["text"], button["style"]) == ("Не добавлять", "danger")


def test_anime_and_cartoons_from_chat_go_to_the_film_library_not_the_dictionary():
    import assistant
    assert assistant._detect_love_add("Добавь аниме Унесенные призраками") == (
        "movies", "Фильмы и сериалы", "Унесенные призраками")
    assert assistant._detect_love_add("добавь мультфильм Холодное сердце")[2] == "Холодное сердце"
    assert assistant._detect_love_add("добавь слово Instructies") is None  # слово — по-прежнему словарь


def _artists_as_typed(monkeypatch):
    import personal_collections

    async def same(name):
        return name

    monkeypatch.setattr(personal_collections, "resolve_artist", same)
    monkeypatch.setattr(personal_collections.store, "ensure_list_ids", lambda *_a: [])


class MarkupBot(Bot):
    def __init__(self):
        super().__init__()
        self.markups = []

    async def send_message(self, **kwargs):
        self.sent.append(kwargs["text"])
        self.markups.append(kwargs.get("reply_markup"))


def _library(monkeypatch, records):
    """Список «Моей музыки» в памяти: записи с id, добавление и удаление по id."""
    import cleanup
    import personal_collections
    store = personal_collections.store
    monkeypatch.setattr(store, "get_list", lambda *_a: [item["value"] for item in records])
    monkeypatch.setattr(store, "add_to_list", lambda _key, _cid, value: records.append(
        {"id": f"{len(records):012d}ffff", "value": value}))
    monkeypatch.setattr(store, "ensure_list_ids", lambda *_a: list(records))
    removed = []

    def view_delete(ctx, _cid, ids):
        removed.append(ctx)
        records[:] = [item for item in records if item["id"] not in ids]
        return 1

    monkeypatch.setattr(cleanup, "_view_delete", view_delete)
    return removed


def _deezer(monkeypatch, known, down=False):
    import apple_music

    def lookup(name):
        if down:
            raise RuntimeError("deezer down")
        return next(({"name": real} for real in known if real.casefold() == name.casefold()), None)

    monkeypatch.setattr(apple_music, "_deezer_artist", lookup)


def _ai(monkeypatch, names):
    import personal_collections
    asked = []

    async def candidates(key, text):
        asked.append(text)
        return [{"value": name, "label": name} for name in names]

    monkeypatch.setattr(personal_collections, "_analyze_collection_candidates", candidates)
    return asked


def test_chat_artist_is_saved_under_its_catalog_name(monkeypatch):
    records = []
    _library(monkeypatch, records)
    _deezer(monkeypatch, ["Kylie Minogue", "Muse"])
    _ai(monkeypatch, ["Kylie Minogue"])
    bot = MarkupBot()
    assert asyncio.run(assistant.try_add_love_from_chat(bot, "42", "Добавь исполнитель калий Миноуг"))
    assert [item["value"] for item in records] == ["Kylie Minogue"]
    assert bot.sent == ["❤️ Добавил в библиотеку · Музыка: «Kylie Minogue»."]
    button = bot.markups[0].inline_keyboard[0][0]
    assert (button.text, button.callback_data) == ("❌ Удалить", "lovedel:a:000000000000")

    asked = _ai(monkeypatch, [])
    asyncio.run(assistant.try_add_love_from_chat(bot, "42", "Добавить музыку muse"))
    assert records[-1]["value"] == "Muse" and asked == []  # нашёлся в каталоге — ИИ не нужен

    asyncio.run(assistant.try_add_love_from_chat(bot, "42", "Добавь исполнитель калий миноуг"))
    _ai(monkeypatch, ["Kylie Minogue"])
    asyncio.run(assistant.try_add_love_from_chat(bot, "42", "Добавь исполнитель калий миноуг"))
    assert bot.sent[-1] == "Уже в библиотеке: «Kylie Minogue»." and len(records) == 2


def test_chat_artist_not_found_is_not_saved(monkeypatch):
    records = []
    _library(monkeypatch, records)
    _deezer(monkeypatch, [])
    _ai(monkeypatch, ["Кто-то Выдуманный"])
    bot = MarkupBot()
    asyncio.run(assistant.try_add_love_from_chat(bot, "42", "Добавить музыку Абвгд"))
    assert records == [] and bot.sent == ["Не нашёл «Абвгд» среди артистов. Уточни имя — можно латиницей."]
    assert bot.markups == [None]

    _deezer(monkeypatch, [], down=True)  # каталог недоступен — имя от ИИ лучше сырого запроса
    _ai(monkeypatch, ["Kylie Minogue"])
    asyncio.run(assistant.try_add_love_from_chat(bot, "42", "Добавь исполнитель калий Миноуг"))
    assert [item["value"] for item in records] == ["Kylie Minogue"]


class Query:
    def __init__(self, markup):
        self.message = type("M", (), {"reply_markup": markup})()
        self.edits = []

    async def edit_message_text(self, text, reply_markup=None):
        self.edits.append(("text", text, reply_markup))

    async def edit_message_reply_markup(self, reply_markup=None):
        self.edits.append(("markup", reply_markup))


def test_delete_button_under_chat_add_removes_the_artist(monkeypatch):
    import ack
    import personal_collections
    records = []
    removed = _library(monkeypatch, records)
    _deezer(monkeypatch, ["Muse", "Radiohead"])
    _ai(monkeypatch, [])
    notices = []

    async def notice(_bot, _cid, text, **_k):
        notices.append(text)

    monkeypatch.setattr(ack, "notice", notice)
    bot = MarkupBot()
    asyncio.run(assistant.try_add_love_from_chat(bot, "42", "Добавить музыку: Muse, Radiohead"))
    markup = bot.markups[0]
    assert [[b.text for b in row] for row in markup.inline_keyboard] == [["❌ Удалить Muse"], ["❌ Удалить Radiohead"]]

    first = markup.inline_keyboard[0][0].callback_data
    q = Query(markup)
    asyncio.run(personal_collections.handle_collection_callback(bot, "42", q, first))
    assert [item["value"] for item in records] == ["Radiohead"] and removed == ["music_favorite_artists"]
    assert [[b.text for b in row] for row in q.edits[-1][1].inline_keyboard] == [["❌ Удалить Radiohead"]]
    assert notices == ["✅ «Muse» удалён из «Моей музыки»"]

    last = q.edits[-1][1]
    q = Query(last)
    asyncio.run(personal_collections.handle_collection_callback(bot, "42", q, last.inline_keyboard[0][0].callback_data))
    assert records == [] and q.edits == [("text", "✅ «Radiohead» удалён из «Моей музыки»", None)]

    q = Query(last)  # старая кнопка — записи уже нет
    asyncio.run(personal_collections.handle_collection_callback(bot, "42", q, last.inline_keyboard[0][0].callback_data))
    assert notices[-1] == "Уже нет в библиотеке" and q.edits == [("markup", None)]


def test_chat_delete_button_has_a_route():
    import routing
    assert routing.resolve_callback_handler("lovedel:a:0123456789ab")["handled"]
