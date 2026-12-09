import asyncio
import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import learning_game
import learning_router
import travel_photos
from ui import learning as learning_ui


class FakeBot:
    def __init__(self):
        self.photos = []
        self.messages = []

    async def send_photo(self, **kwargs):
        self.photos.append(kwargs)

    async def send_message(self, **kwargs):
        self.messages.append(kwargs)


def test_dutch_detective_result_shows_fact_without_word_list_or_russian_labels():
    message = learning_ui.game_found(
        learning_game.GAME_UI["нидерландский"], "De kat",
        "Een kat heeft snorharen en jaagt soms op muizen.",
    )

    assert message.text == "✅ Zaak opgelost!\n\nDe kat\n\nEen kat heeft snorharen en jaagt soms op muizen."
    assert "Onthoud:" not in message.text and "→" not in message.text
    assert "Дело раскрыто" not in message.text
    assert "Почему:" not in message.text
    assert "Waarom:" not in message.text


def test_hint_comes_as_quiz_and_answer_reveals_the_riddle(monkeypatch):
    class Message:
        edited_markup = None

        async def edit_reply_markup(self, **kwargs):
            self.edited_markup = kwargs["reply_markup"]

    class Bot:
        def __init__(self):
            self.polls, self.sent = [], []

        async def send_poll(self, **kwargs):
            self.polls.append(kwargs)
            return type("Sent", (), {"poll": type("Poll", (), {"id": "p1"})()})()

    finished = []

    async def finish(_bot, cid, state, ui, solved=True):
        finished.append((cid, state["answer"], solved))

    monkeypatch.setattr(learning_game.store, "game_state", {"42": {
        "answer": "de kat", "hint": "Ik heb snorharen.", "hint_used": False,
        "options": ["de hond", "de kat", "het konijn"], "correct": 1}})
    monkeypatch.setattr(learning_game.store, "game_config", {"42": {"lang": "нидерландский"}})
    monkeypatch.setattr(learning_game, "_finish_game_round", finish)
    message, bot = Message(), Bot()

    asyncio.run(learning_game.game_hint(bot, "42", type("Q", (), {"message": message})()))

    poll = bot.polls[0]
    assert poll["type"] == "quiz" and poll["options"] == ["de hond", "de kat", "het konijn"]
    assert poll["correct_option_id"] == 1 and "Ik heb snorharen." in poll["question"]
    assert poll["question"] == "💡 Hint\n\nIk heb snorharen."  # без «Kies het juiste antwoord»
    labels = [b.text for row in poll["reply_markup"].inline_keyboard for b in row]
    assert labels == ["⬅️ Назад", "#️⃣ Главная"]  # без «Сдаюсь»
    assert [b.text for row in message.edited_markup.inline_keyboard for b in row] == ["⬅️ Назад", "#️⃣ Главная"]

    # Неверный вариант — следом разгадка с верным ответом (не «Zaak opgelost»).
    answer = type("Answer", (), {"poll_id": "p1", "option_ids": [0]})()
    assert asyncio.run(learning_game.game_poll_answer(bot, answer)) is True
    assert finished == [("42", "de kat", False)]
    # Чужая викторина (тренажёр) — не игра.
    assert asyncio.run(learning_game.game_poll_answer(bot, type("A", (), {"poll_id": "x", "option_ids": [0]})())) is False


def test_detective_starts_easy_riddle_without_difficulty_prompt(monkeypatch):
    calls = []

    async def send_game(bot, cid, status=None):
        calls.append((bot, cid, status))

    monkeypatch.setattr(learning_game.store, "game_config", {})
    monkeypatch.setattr(learning_game, "_active_language_code", lambda _cid: "nl")
    monkeypatch.setattr(learning_game, "send_game", send_game)

    asyncio.run(learning_game.start(object(), "42"))

    assert calls == [(calls[0][0], "42", None)]
    assert learning_game.store.game_config["42"] == {"lang": "нидерландский"}


def test_detective_start_reuses_inline_status(monkeypatch):
    calls = []

    async def send_game(bot, cid, status=None):
        calls.append((bot, cid, status))

    marker = object()
    monkeypatch.setattr(learning_game.store, "game_config", {})
    monkeypatch.setattr(learning_game, "_active_language_code", lambda _cid: "nl")
    monkeypatch.setattr(learning_game, "send_game", send_game)

    asyncio.run(learning_game.start(object(), "42", status=marker))

    assert calls[0][2] is marker


def test_detective_route_uses_preserving_inline_status(monkeypatch):
    calls = []

    async def run_with_status(callback, **kwargs):
        calls.append(kwargs)
        await callback(object())

    async def start(bot, cid, status=None):
        calls.append((bot, cid, status))

    monkeypatch.setattr(learning_router.game, "start", start)

    asyncio.run(learning_router.handle_action(object(), "42", object(), "game", run_with_status))

    assert calls[0] == {"preserve_message": True}
    assert calls[1][1:] == ("42", calls[1][2])


def test_trainer_start_uses_preserving_inline_status(monkeypatch):
    calls = []

    async def run_with_status(callback, **kwargs):
        calls.append(kwargs)
        await callback(object())

    async def start(bot, cid, language):
        calls.append((bot, cid, language))

    monkeypatch.setattr(learning_router.trainer, "start", start)

    asyncio.run(learning_router.handle_action(
        object(), "42", object(), "train_nl", run_with_status,
    ))

    assert calls[0] == {"preserve_message": True}  # тренировка — новым сообщением, экран Обучения остаётся


def test_trainer_next_task_uses_preserving_inline_status(monkeypatch):
    calls = []

    async def run_with_status(callback, **kwargs):
        calls.append(kwargs)
        await callback(object())

    async def next_exercise(bot, cid, task_id=""):
        calls.append((bot, cid, task_id))

    monkeypatch.setattr(learning_router.trainer, "next_exercise", next_exercise)

    asyncio.run(learning_router.handle_callback(
        object(), "42", "ex_next_task-1", run_with_status,
    ))

    assert calls[0] == {"preserve_message": True}


def test_detective_buttons_stay_in_russian_while_clue_message_is_dutch(monkeypatch):
    class Bot:
        messages = []

        async def send_message(self, **kwargs):
            self.messages.append(kwargs)

    monkeypatch.setattr(learning_game.store, "game_config", {"42": {"lang": "нидерландский"}})
    monkeypatch.setattr(learning_game, "_game_recent", lambda _cid: [])
    monkeypatch.setattr(learning_game, "_remember_game_answer", lambda *_args: None)
    monkeypatch.setattr(learning_game, "_stored_card", lambda *_a, **_k: {})  # загадка от AI
    monkeypatch.setattr(learning_game, "game_data", lambda *_args, **_kwargs: {
        "description": "Ik woon vaak bij mensen. Overdag slaap ik graag op warme plekken. Ik kan heel stil lopen en soms jaag ik op kleine dieren.",
        "answer": "De kat", "answer_en": "Cat", "aliases": [],
        "hint": "Ik heb snorharen en ik zeg miauw.",
        "explain": "Een kat woont vaak bij mensen en jaagt soms op muizen.",
        "words": [{"word": "snorharen", "translation": "усы"}],
    })

    bot = Bot()
    asyncio.run(learning_game.send_game(bot, "42"))

    text = bot.messages[0]["text"]
    assert text.startswith("🕵️ Raad het woord\n\nCategorie: dier\n\n")
    assert text.endswith("Schrijf je antwoord in het volgende bericht — elke taal is goed.")
    assert not any("а" <= char <= "я" for char in text.casefold())
    assert "Wie ben ik?" not in bot.messages[0]["text"]
    assert "Verdachte:" not in bot.messages[0]["text"]
    assert "• " not in bot.messages[0]["text"]
    labels = [button.text for row in bot.messages[0]["reply_markup"].inline_keyboard for button in row]
    # Сразу — только «Подсказка» и навигация: варианты и «Сдаюсь» появятся под подсказкой.
    assert labels == ["💡 Подсказка", "⬅️ Назад", "#️⃣ Главная"]
    assert [len(row) for row in bot.messages[0]["reply_markup"].inline_keyboard] == [1, 2]
    state = learning_game.store.game_state["42"]
    assert state["options"][state["correct"]] == "De kat" and len(state["options"]) == 3


def test_detective_card_is_fully_in_the_study_language():
    ui = learning_game.GAME_UI["английский"]
    message = learning_ui.game_card(ui, "I have whiskers and I like warm places.",
                                    category=ui["categories"]["животное"])

    assert message.text == (
        "🕵️ Guess the word\n\nCategory: animal\n\nI have whiskers and I like warm places."
        "\n\nWrite your answer in the next message — any language works."
    )
    assert learning_ui.game_card(learning_game.GAME_UI["русский"], "Я кот.", category="животное").text \
        .startswith("🕵️ Угадай слово · Русский\n\nКатегория: животное")


def test_detective_expands_local_catalogue_after_the_legacy_cards_are_played(monkeypatch):
    """После старого набора игра продолжает новой локальной загадкой без повтора."""
    cid = "detective-no-repeat-regression"
    repeated = {
        "description": (
            "I often live with people. During the day I like to sleep in warm places. "
            "I can walk very quietly and sometimes hunt small animals."
        ),
        "answer": "the cat", "answer_en": "cat", "aliases": ["cat", "kat"],
        "hint": "I have whiskers and I say meow.",
        "explain": "A cat often lives with people and sometimes hunts mice.",
        "words": [{"word": "whiskers", "translation": "усы"}],
    }
    all_played = [
        name
        for card in learning_game._LOCAL_GAME_CARDS["английский"]
        for name in [card["answer"], *card["aliases"]]
    ]

    monkeypatch.setattr(learning_game, "game_data", lambda *_args, **_kwargs: repeated)
    learning_game.store.game_config[cid] = {"lang": "английский"}
    learning_game.store.game_state.pop(cid, None)
    learning_game._set_game_recent(cid, all_played)
    bot = FakeBot()
    try:
        asyncio.run(learning_game.send_game(bot, cid))

        assert learning_game.store.game_state[cid]["answer"] not in all_played
        assert "Новой загадки сейчас нет. Попробуй позже." not in bot.messages[-1]["text"]
    finally:
        learning_game.store.game_config.pop(cid, None)
        learning_game.store.game_state.pop(cid, None)
        learning_game.store.game_recent.pop(cid, None)
        profile = learning_game.store.get_profile(cid)
        profile.pop("game_recent", None)
        profile.pop("game_seen", None)
        learning_game.store.set_profile(cid, profile)


def test_detective_result_keyboard_uses_renamed_followup_button():
    kb = learning_game._game_result_kb(learning_game.GAME_UI["русский"])

    assert kb.inline_keyboard[0][0].text == "✨ Ещё загадка"


def test_detective_rejects_vague_clues_without_a_signature():
    assert not learning_game._description_is_guessable({
        "description": "Het is 's nachts actief. Het heeft grote ogen. Het houdt van vis.",
        "answer": "de kat", "aliases": ["kat"],
        "hint": "Het is een huisdier.",
    })


def test_detective_accepts_connected_description_with_a_unique_hint():
    assert learning_game._description_is_guessable({
        "description": "Ik woon vaak bij mensen. Overdag slaap ik graag op warme plekken. Ik kan heel stil lopen en soms jaag ik op kleine dieren.",
        "answer": "de kat", "aliases": ["kat", "кошка", "cat"],
        "hint": "Ik heb snorharen en ik zeg miauw.",
        "explain": "Een kat woont vaak bij mensen en jaagt soms op muizen.",
        "lang": "нидерландский",
    })


def test_game_data_uses_description_and_parses_learning_words(monkeypatch):
    captured = {}

    def fake_llm(*_args, **kwargs):
        captured.update(kwargs)
        return (
            "DESCRIPTION: Ik woon vaak bij mensen. Ik slaap graag op warme plekken. "
            "Soms jaag ik op kleine dieren.\n"
            "ANSWER: de kat\n"
            "CATEGORY: animal\n"
            "ALIASES: кошка|cat|kat\n"
            "ENGLISH: cat\n"
            "HINT: Ik heb snorharen en ik zeg miauw.\n"
            "EXPLAIN: Een kat woont vaak bij mensen en jaagt soms op muizen.\n"
            "WORDS: snorharen|усы; jagen|охотиться; ik|я"
        )

    monkeypatch.setattr(learning_game.ai, "llm", fake_llm)

    data = learning_game.game_data("нидерландский", [])

    assert data["description"].startswith("Ik woon vaak bij mensen.")
    assert data["category"] == "animal"
    assert captured["fallback_allowed"] is True
    assert captured["privacy_level"] == "public"
    assert "clues" not in data
    assert "hint2" not in data
    assert data["words"] == [
        {"word": "snorharen", "translation": "усы"},
        {"word": "jagen", "translation": "охотиться"},
    ]


def test_game_data_rotates_subject_categories_between_attempts(monkeypatch):
    prompts = []

    monkeypatch.setattr(learning_game.ai, "llm", lambda prompt, *_args, **_kwargs: prompts.append(prompt) or "")

    learning_game.game_data("английский", [], attempt=0)
    learning_game.game_data("английский", [], attempt=1)

    assert "Choose exactly one very familiar animal" in prompts[0]
    assert "Choose exactly one very familiar fruit or vegetable" in prompts[1]


def test_game_data_uses_public_openrouter_fallback_and_local_card(monkeypatch):
    captured = {}

    def unavailable(*_args, **kwargs):
        captured.update(kwargs)
        raise RuntimeError("all providers unavailable")

    monkeypatch.setattr(learning_game.ai, "llm", unavailable)

    data = learning_game.game_data("английский", [])

    assert captured["fallback_allowed"] is True
    assert captured["privacy_level"] == "public"
    assert data["answer"] == "the cat"
    assert learning_game._description_is_guessable(data, "английский")


def test_local_detective_fallback_skips_played_cards():
    data = learning_game._local_game_data(
        "английский", ["the cat", "cat", "the dog", "dog"],
    )

    assert data["answer"] not in {"the cat", "the dog"}
    assert learning_game._description_is_guessable(data, "английский")


def test_detective_uses_local_round_when_ai_repeats_every_attempt(monkeypatch):
    repeated = {
        "description": (
            "I often live with people. During the day I like to sleep in warm places. "
            "I can walk very quietly and sometimes hunt small animals."
        ),
        "answer": "the cat", "answer_en": "cat", "aliases": ["cat", "kat"],
        "hint": "I have whiskers and I say meow.",
        "explain": "A cat often lives with people and sometimes hunts mice.",
        "words": [{"word": "whiskers", "translation": "усы"}],
    }
    fallback = dict(learning_game._LOCAL_GAME_CARDS["английский"][1])
    remembered = []

    monkeypatch.setattr(learning_game.store, "game_config", {"42": {"lang": "английский"}})
    monkeypatch.setattr(learning_game, "_game_recent", lambda _cid: ["the cat", "cat", "kat"])
    monkeypatch.setattr(learning_game, "game_data", lambda *_args, **_kwargs: repeated)
    monkeypatch.setattr(learning_game, "_local_game_data", lambda *_args: fallback)
    monkeypatch.setattr(learning_game, "_stored_card", lambda *_a, **_k: {})  # каталог и набор пройдены
    monkeypatch.setattr(learning_game, "_remember_game_answer", lambda _cid, data: remembered.append(data))

    bot = FakeBot()
    asyncio.run(learning_game.send_game(bot, "42"))

    assert "Not able to" not in bot.messages[0]["text"]
    assert "Who am I?" not in bot.messages[0]["text"]
    assert remembered == [fallback]


def test_detective_fallback_uses_only_played_cards(monkeypatch):
    seen_recent = []

    def fake_game_data(_lang, recent, attempt=0):
        return {
            "description": "I live with people and like warm places.",
            "answer": "the dog",
            "answer_en": "dog",
            "aliases": ["собака"],
            "hint": "I have a wet nose and say woof.",
            "explain": "A dog often lives with people.",
            "words": [],
        }

    def fake_local_game_data(_lang, recent):
        seen_recent.append(list(recent))
        return {
            "description": "I am big and have a trunk.",
            "answer": "the elephant",
            "answer_en": "elephant",
            "aliases": ["слон"],
            "hint": "I have a long trunk.",
            "explain": "An elephant is very large.",
            "words": [],
        }

    monkeypatch.setattr(learning_game.store, "game_config", {"42": {"lang": "английский"}})
    monkeypatch.setattr(learning_game, "_game_recent", lambda _cid: [])
    monkeypatch.setattr(learning_game, "game_data", fake_game_data)
    monkeypatch.setattr(learning_game, "_local_game_data", fake_local_game_data)
    monkeypatch.setattr(learning_game, "_description_is_guessable", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(learning_game, "_remember_game_answer", lambda *_args: None)

    bot = FakeBot()
    asyncio.run(learning_game.send_game(bot, "42"))

    assert seen_recent == [[]]


def test_detective_rejects_answer_inside_description():
    assert not learning_game._description_is_guessable({
        "description": "Ik ben een kat. Ik woon bij mensen. Ik maak soms een zacht geluid.",
        "answer": "de kat", "aliases": ["kat"],
        "hint": "Ik heb snorharen.",
        "explain": "Dit past bij een kat.",
        "lang": "нидерландский",
    })


def test_second_wrong_answer_uses_common_round_completion(monkeypatch):
    calls = []

    async def finish(bot, cid, state, ui):
        calls.append((bot, cid, state, ui))

    monkeypatch.setattr(learning_game, "_finish_game_round", finish)
    monkeypatch.setattr(
        learning_game.store, "game_state",
        {"42": {
            "answer": "De kat", "aliases": ["cat"], "tries": 1,
            "hint_used": False, "options": ["Кошка", "Собака", "Кролик"], "correct": 0, "wrong_picked": [2],
            "rid": "ab12",
        }},
    )
    monkeypatch.setattr(
        learning_game.store, "game_config",
        {"42": {"lang": "нидерландский"}},
    )

    class Message:
        async def edit_reply_markup(self, **_k):
            return None

    asyncio.run(learning_game.game_option(object(), "42", type("Q", (), {"message": Message()})(), "ab12_1"))

    assert len(calls) == 1
    assert calls[0][2]["tries"] == 2


def test_option_from_another_riddle_is_not_counted(monkeypatch):
    finished, replies = [], []

    async def finish(*args):
        finished.append(args)
    monkeypatch.setattr(learning_game, "_finish_game_round", finish)
    state = {"answer": "De kat", "tries": 0, "options": ["Кошка", "Собака"], "correct": 0, "rid": "new1"}
    monkeypatch.setattr(learning_game.store, "game_state", {"42": state})
    monkeypatch.setattr(learning_game.store, "game_config", {"42": {"lang": "нидерландский"}})

    class Message:
        async def reply_text(self, text, **_k):
            replies.append(text)

    q = type("Q", (), {"message": Message()})()
    for ref in ("old9_0", "0"):  # другой раунд и старая кнопка без номера
        asyncio.run(learning_game.game_option(object(), "42", q, ref))
    monkeypatch.setattr(learning_game.store, "game_state", {})
    monkeypatch.setattr(learning_game.store, "get_profile", lambda _cid: {})
    asyncio.run(learning_game.game_reveal(object(), "42", q))
    assert finished == [] and state["tries"] == 0
    assert replies == [learning_game.GAME_UI["нидерландский"]["ended"]] * 3  # не тишина, а новая загадка


def test_detective_rejects_portrait_photo(monkeypatch):
    monkeypatch.setattr(
        travel_photos,
        "find_illustration",
        lambda _query: {"url": "https://example.test/portrait.jpg", "width": 800, "height": 1200},
    )
    monkeypatch.setattr(learning_game.store, "game_config", {"42": {"lang": "нидерландский"}})
    bot = FakeBot()
    state = {"answer": "De kat", "explain": "Een kat is een huisdier."}

    asyncio.run(learning_game._send_game_result(bot, "42", state, learning_game.GAME_UI["нидерландский"], None))

    assert bot.photos == []
    assert len(bot.messages) == 1


def test_detective_searches_by_english_answer(monkeypatch):
    queries = []
    monkeypatch.setattr(
        travel_photos,
        "find_illustration",
        lambda query: queries.append(query) or {
            "url": "https://example.test/cat.jpg", "width": 1600, "height": 900,
        },
    )
    bot = FakeBot()
    state = {
        "answer": "De kat",
        "aliases": ["Кошка", "Cat", "Kat"],
        "answer_en": "Cat",
        "explain": "Een kat is een huisdier.",
    }

    asyncio.run(learning_game._send_game_result(
        bot, "42", state, learning_game.GAME_UI["нидерландский"], None))

    assert queries == ["Cat"]
    assert len(bot.photos) == 1


def test_detective_photo_search_returns_first_horizontal_result(monkeypatch):
    class Response:
        status_code = 200
        headers = {}

        def json(self):
            return {"results": [
                {
                    "id": "first", "width": 1200, "height": 700,
                    "alt_description": "first result",
                    "urls": {"regular": "https://example.test/first.jpg"},
                    "user": {}, "links": {},
                },
                {
                    "id": "second", "width": 2400, "height": 1300,
                    "alt_description": "second result",
                    "urls": {"regular": "https://example.test/second.jpg"},
                    "user": {}, "links": {},
                },
            ]}

    monkeypatch.setattr(travel_photos.config, "UNSPLASH_ACCESS_KEY", "test-key")
    monkeypatch.setattr(travel_photos.requests, "get", lambda *_args, **_kwargs: Response())
    monkeypatch.setattr(travel_photos.api_usage, "record_request", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(travel_photos.provider_runtime, "record_result", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(travel_photos.provider_runtime, "activate_fallback", lambda *_args, **_kwargs: None)

    photo = travel_photos.find_illustration("Кошка")

    assert photo["id"] == "first"


def test_hint_offers_three_options_in_the_riddle_language():
    ui = learning_game.GAME_UI["нидерландский"]
    card = {"answer": "de kat", "aliases": ["кошка", "cat"], "category": "animal", "wrong": ["de vos", "De Kat"]}
    options, correct = learning_game._game_options(card, "нидерландский")

    assert len(options) == 3 and options[correct] == "de kat" and "de vos" in options  # дубль ответа не берётся
    assert all(not any("а" <= ch <= "я" for ch in option.casefold()) for option in options)
    kb = learning_game._game_hint_kb(ui, options, hidden=[(correct + 1) % 3], rid="ab12")
    datas = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert (f"game_opt_ab12_{correct}" in datas and f"game_opt_ab12_{(correct + 1) % 3}" not in datas
            and "game_reveal" not in datas)


def test_leaving_the_game_stops_waiting_for_a_text_answer(monkeypatch):
    import bot_callbacks
    monkeypatch.setattr(bot_callbacks.access, "is_allowed", lambda _cid: True)
    monkeypatch.setattr(bot_callbacks.settings, "handle_callback", lambda *_a, **_k: asyncio.sleep(0))
    learning_game.store.game_state["42"] = {"answer": "de kat"}
    query = type("Q", (), {"data": "set_vacation", "message": type("M", (), {"chat_id": "42", "message_id": 1})()})()
    asyncio.run(bot_callbacks.handle(type("U", (), {"callback_query": query})(), type("C", (), {"bot": None})(), None))
    assert "42" not in learning_game.store.game_state  # город отпуска уже не примется за ответ

def test_game_in_vacation_uses_country_language(monkeypatch):
    import vacation
    monkeypatch.setattr(vacation, "replaces_learning", lambda _cid: True)
    monkeypatch.setattr(vacation, "guide", lambda _cid: {"language_ru": "Африкаанс", "language_code": "af"})
    assert learning_game._game_lang("42") == "африкаанс"
    assert learning_game._game_ui("африкаанс")["title"] == "Угадай слово · Африкаанс"

    card = {"description": "Ek is 'n groot dier. Ek het 'n baie lang nek en lang bene. Ek eet blare van hoë bome in Afrika en ek is geel met bruin kolle.",
            "answer": "kameelperd", "aliases": ["жираф", "giraffe"], "hint": "Ek is die langste dier.",
            "explain": "Die kameelperd is baie lank."}
    # Маркеры признаков — только для английского и нидерландского; карточку языка страны принимаем.
    assert learning_game._description_is_guessable(card, "африкаанс")

    monkeypatch.setattr(vacation, "replaces_learning", lambda _cid: False)
    assert learning_game._game_lang("42") in ("английский", "нидерландский")


def test_riddle_and_hint_are_quotes_and_fact_closes_the_answer():
    from ui import learning as learning_ui
    ui = learning_game.GAME_UI["нидерландский"]

    def styled(msg, kind):
        raw = msg.text.encode("utf-16-le")
        return [raw[e.offset * 2:(e.offset + e.length) * 2].decode("utf-16-le") for e in msg.entities if e.type == kind]

    card = learning_ui.game_card(ui, "Ik ben rond en mensen maken vaak sap van mij.")
    assert styled(card, "blockquote") == ["Ik ben rond en mensen maken vaak sap van mij."]
    found = learning_ui.game_found(ui, "de watermeloen", "Een watermeloen bestaat voor 92% uit water.")
    assert found.text.startswith("✅ Zaak opgelost!\n\nde watermeloen")
    assert found.text.endswith("Een watermeloen bestaat voor 92% uit water.")
    assert styled(found, "italic")[-1] == "Een watermeloen bestaat voor 92% uit water."
    missed = learning_ui.game_found(ui, "de watermeloen", "", title=ui["answer_was"])
    assert missed.text.startswith("💡 Het juiste antwoord\n\nde watermeloen")


def test_fallback_card_gets_ai_fact_instead_of_generic_line(monkeypatch):
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)

    monkeypatch.setattr(learning_game.store, "game_config", {"42": {"lang": "нидерландский"}})
    monkeypatch.setattr(learning_game.ai, "llm_json", lambda *_a, **_k: {
        "fact": "Broccoli is familie van de bloemkool."})
    monkeypatch.setattr(learning_game, "_get_english_query", lambda _st: "")
    state = {"answer": "de broccoli", "answer_en": "broccoli", "explain": "", "local": True}
    asyncio.run(learning_game._send_game_result(Bot(), "42", state, learning_game.GAME_UI["нидерландский"], None))

    assert sent[0]["text"] == "✅ Zaak opgelost!\n\nde broccoli\n\nBroccoli is familie van de bloemkool."
    assert "Deze extra hint" not in sent[0]["text"]


def test_ordinary_ai_riddle_is_accepted_without_magic_marker_words():
    riddle = {
        "description": "Ik ben een grote vrucht. Van buiten ben ik groen en hard, van binnen rood en zoet. "
                       "In de zomer eten mensen mij graag koud.",
        "answer": "de watermeloen", "aliases": ["арбуз", "watermelon"],
        "hint": "Ik heb veel zwarte pitjes.", "explain": "Een watermeloen bestaat voor 92% uit water.",
    }
    assert learning_game._description_is_guessable(riddle, "нидерландский")
    # Подсказка, которая просто повторяет описание, — брак.
    assert not learning_game._description_is_guessable({**riddle, "hint": "Ik ben een grote vrucht."}, "нидерландский")


def test_when_every_riddle_was_played_the_oldest_comes_back_instead_of_error(monkeypatch):
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)

    cards = learning_game._all_local_cards("нидерландский")
    played = [card["answer"] for card in cards]  # всё сыграно, первой — самая давняя
    monkeypatch.setattr(learning_game.store, "game_config", {"42": {"lang": "нидерландский"}})
    monkeypatch.setattr(learning_game, "_game_recent", lambda _cid: played)
    monkeypatch.setattr(learning_game, "_remember_game_answer", lambda *_a: None)
    monkeypatch.setattr(learning_game, "game_data", lambda *_a, **_k: {})  # AI недоступен
    asyncio.run(learning_game.send_game(Bot(), "42"))

    assert "geen nieuw raadsel" not in sent[0]["text"]
    assert learning_game.store.game_state["42"]["answer"] == cards[0]["answer"]


def test_builtin_riddles_are_all_valid_with_fact_and_three_options():
    for lang in ("нидерландский", "английский"):
        cards = learning_game._builtin_riddles(lang)
        assert len(cards) == 100
        for card in cards:
            assert learning_game._description_is_guessable(card, lang), card["answer"]
            assert card["explain"] and len(card["wrong"]) == 2 and card["aliases"][0]
            options, correct = learning_game._game_options(card, lang)
            assert len(set(options)) == 3 and options[correct] == card["answer"]


def test_stored_riddles_come_first_and_ai_riddles_fill_the_catalog(monkeypatch):
    saved = {}
    monkeypatch.setattr(learning_game.store, "_load", lambda _key: dict(saved))
    monkeypatch.setattr(learning_game.store, "mutate_kv",
                        lambda _key, change: saved.update(change(dict(saved))[0]))
    riddle = {"description": "Ik ben een groot grijs dier met een heel dikke huid. Ik woon in Afrika of Azië. "
                             "Op mijn neus groeit iets hards en puntigs.",
              "answer": "de neushoorn", "aliases": ["носорог", "rhino"], "hint": "Soms heb ik er zelfs twee.",
              "explain": "Dit dier ziet slecht, maar ruikt heel goed.", "category": "animal"}
    learning_game._catalog_add("нидерландский", riddle)
    learning_game._catalog_add("нидерландский", riddle)  # без дублей
    assert [card["answer"] for card in saved["нидерландский"]] == ["de neushoorn"]

    played = [c["answer"] for c in learning_game._all_local_cards("нидерландский")]
    # Встроенные сыграны — остаётся загадка из каталога, с фактом от AI.
    assert learning_game._stored_card("нидерландский", recent=played)["answer"] == "de neushoorn"
    assert learning_game._stored_card("нидерландский", recent=[])  # несыгранные есть — без AI
    # Для языка страны отпуска встроенные загадки (на других языках) не подходят — только его каталог.
    assert learning_game._stored_card("африкаанс", recent=[]) == {}


def test_played_riddle_returns_only_after_half_a_year(monkeypatch):
    from datetime import date, timedelta
    old = (date.today() - timedelta(days=200)).isoformat()
    fresh = (date.today() - timedelta(days=10)).isoformat()
    monkeypatch.setattr(learning_game, "_game_seen_all", lambda _cid: ["de kat", "de hond", "de beer"])
    monkeypatch.setattr(learning_game.store, "get_profile", lambda _cid: {
        "game_seen_at": {"de kat": old, "de hond": fresh}})
    # Кошка — 200 дней назад (снова можно), собака — 10 дней (нельзя), медведь без даты — пока нельзя.
    assert learning_game._game_recent("42") == ["de hond", "de beer"]


def test_riddle_survives_bot_restart_and_finished_riddle_offers_new_one(monkeypatch):
    profile = {}

    def mutate(_cid, change):
        updated, _ = change(dict(profile))
        profile.clear()
        profile.update(updated)

    monkeypatch.setattr(learning_game.store, "get_profile", lambda _cid: dict(profile))
    monkeypatch.setattr(learning_game.store, "mutate_profile", mutate)
    monkeypatch.setattr(learning_game.store, "game_state", {"42": {
        "answer": "de kat", "hint": "Ik heb snorharen.", "options": ["de hond", "de kat", "het konijn"],
        "correct": 1, "lang": "нидерландский"}})
    monkeypatch.setattr(learning_game.store, "game_config", {})
    learning_game._save_round("42")
    learning_game.store.game_state.clear()  # перезапуск бота: память пуста

    assert learning_game.has_round("42") and learning_game._round("42")["answer"] == "de kat"
    assert learning_game._round_ui("42", learning_game._round("42"))["title"] == "Raad het woord"

    replies = []

    class Message:
        async def reply_text(self, text, **kwargs):
            replies.append((text, kwargs))

    learning_game.drop_round("42")
    asyncio.run(learning_game.game_hint(None, "42", type("Q", (), {"message": Message()})()))
    text, kwargs = replies[0]
    assert text == "Эта загадка уже закончилась — держи новую." and "Hint" not in text
    assert kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "game_again"


def test_vacation_riddle_is_only_an_animal_or_plant_of_the_country(monkeypatch):
    prompts = []
    monkeypatch.setattr(learning_game.ai, "llm", lambda prompt, *_args, **_kwargs: prompts.append(prompt) or "")

    learning_game.game_data("африкаанс", [], attempt=0, country="South Africa")
    learning_game.game_data("африкаанс", [], attempt=1, country="South Africa")

    assert "Choose exactly one wild animal native to or iconic for South Africa" in prompts[0]
    assert "CATEGORY: exactly animal" in prompts[0]
    assert "plant: tree, flower or edible plant native to or iconic for South Africa" in prompts[1]
    assert "CATEGORY: exactly plant" in prompts[1] and "not a dish, place" in prompts[1]
    assert learning_game._game_category_label({"category": "plant"}) == "растение"


def test_vacation_game_skips_the_old_catalog_and_falls_back_to_animals(monkeypatch):
    import vacation
    asked, fallback_category = [], []
    monkeypatch.setattr(vacation, "country_name_en", lambda _cid: "South Africa")
    monkeypatch.setattr(learning_game.store, "game_config", {"42": {"lang": "африкаанс"}})
    monkeypatch.setattr(learning_game, "_game_recent", lambda _cid: [])
    monkeypatch.setattr(learning_game, "_stored_card",
                        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("catalog used on vacation")))

    def fake_game_data(_lang, _recent, attempt=0, country=""):
        asked.append(country)
        return {}  # AI не дал загадку

    def fake_local(_lang, _recent, category=None):
        fallback_category.append(category)
        return {"description": "I am big and have a trunk. I live in Africa and Asia. I like water.",
                "answer": "the elephant", "answer_en": "elephant", "aliases": ["слон"], "category": "animal",
                "hint": "I have a long trunk.", "explain": "An elephant is very large.", "words": [], "_local": True}

    monkeypatch.setattr(learning_game, "game_data", fake_game_data)
    monkeypatch.setattr(learning_game, "_local_game_data", fake_local)
    monkeypatch.setattr(learning_game, "_remember_game_answer", lambda *_args: None)

    asyncio.run(learning_game.send_game(FakeBot(), "42"))

    assert asked and set(asked) == {"South Africa"}  # каждая загадка — от AI под страну
    assert fallback_category == ["animal"]  # без AI — встроенная загадка про животное
