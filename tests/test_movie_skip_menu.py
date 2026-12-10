import asyncio

import config
import leisure_movies
import movie_recommendation
import telegram_runtime


def _rows(markup):
    return [[(b.get("text"), b.get("style"), b.get("callback_data")) for b in row]
            for row in telegram_runtime._enhance_markup(markup)["inline_keyboard"]]


def test_add_and_do_not_recommend_are_right_under_the_card():
    card = _rows(leisure_movies._movie_kb(2, kind="tv"))  # без промежуточного «Отметить»
    assert [row[0] for row in card[:2]] == [("Добавить в фильмотеку", "success", "tv_love_2"),
                                            ("Не рекомендовать", "danger", "tv_seen_2")]
    assert all(b[0] not in ("Отметить", "Выбрать жанр") for row in card for b in row)


def test_do_not_recommend_goes_to_stoplist_and_opens_next(monkeypatch):
    hidden, advanced = [], []
    import leisure_movies
    leisure_movies._remember_ref("42", "k70523", "Dark")
    monkeypatch.setattr(movie_recommendation.recommendation_stoplist, "add",
                        lambda cid, kind, value, reason: hidden.append((value, reason)))

    async def advance(bot, cid, kind="movie"):
        advanced.append(kind)
    monkeypatch.setattr(movie_recommendation, "_advance_movie", advance)
    notes = []

    class Bot:
        async def send_message(self, **kwargs):
            notes.append(kwargs)

    import ack
    ack.set_callback("42", "q1")
    asyncio.run(movie_recommendation.movie_seen(Bot(), "42", "k70523", kind="tv"))
    ack.set_callback("42", None)
    assert hidden == [("Dark", "hidden")] and advanced == ["tv"]  # в стоп-лист, не в «Смотрел»; сразу следующий
    assert [n["text"] for n in notes] == ["Больше не предложу «Dark»."]
    assert notes[0]["api_kwargs"] == {"ephemeral_message_parameters": {"callback_query_id": "q1"}}


def test_skip_menus_everywhere_are_plain_skip_then_green_add_and_red_seen():
    import leisure_music
    from ui import leisure as leisure_ui
    assert [row[0] for row in _rows(leisure_ui.concert_skip_kb("g2_3"))] == [
        ("Не рекомендовать", "danger", "lz_conc_x_g2_3"), ("Назад", "primary", "lz_conc_g2_3")]


def test_late_hub_refresh_never_sends_a_new_hub(monkeypatch):
    """Пока хаб дособирал премьеры, пользователь нажал кнопку: фоновая правка не присылает хаб заново."""
    import leisure_hub
    sent = []

    class Message:
        async def edit_text(self, *a, **k):
            raise RuntimeError("message to edit not found")

    class Query:
        message = Message()

    class Bot:
        async def send_message(self, **k):
            sent.append(k)

    async def warm(cid, kinds):
        return None

    class Msg:
        text, entities, reply_markup = "hub", [], None

    async def screen(cid):
        return Msg(), []
    monkeypatch.setattr(leisure_hub, "_warm_today_sections", warm)
    monkeypatch.setattr(leisure_hub, "_hub_screen", screen)
    monkeypatch.setattr(leisure_hub, "_edits", lambda message: 0)
    asyncio.run(leisure_hub._complete_hub(Bot(), "42", Query(), ["movie"], 0))
    assert sent == []


def test_card_buttons_carry_the_movie_key_and_survive_a_restart(monkeypatch):
    import leisure_movies
    sent = []

    class Bot:
        async def send_message(self, **kwargs):
            sent.append(kwargs)

    monkeypatch.setattr(leisure_movies.countries, "title_label", lambda _tm: "")
    asyncio.run(leisure_movies._send_movie_card(Bot(), "43", {"title": "Dune"}, 3,
                                                tm={"name": "Dune", "year": "2021", "kind": "movie"}))
    ref = leisure_movies.movie_ref({"title": "Dune"}, {"name": "Dune", "year": "2021"})
    buttons = [b.callback_data for row in sent[0]["reply_markup"].inline_keyboard for b in row]
    assert f"movie_love_{ref}" in buttons and f"movie_seen_{ref}" in buttons and "movie_love_3" not in buttons
    assert leisure_movies.card_title("43", ref) == "Dune (2021)"  # из базы, не из памяти процесса
    assert leisure_movies.movie_ref({}, {"id": 438631}) == "k438631"


def test_old_position_button_does_not_touch_another_movie(monkeypatch):
    import leisure_movies
    added, shown = [], []
    monkeypatch.setattr(leisure_movies.store, "add_to_list", lambda *args: added.append(args))

    async def current(bot, cid, kind="movie", status=None):
        shown.append(kind)

    async def notice(bot, cid, text, **_kwargs):
        shown.append(text)
    import ack
    monkeypatch.setattr(ack, "notice", notice)
    monkeypatch.setattr(leisure_movies, "send_current_movie", current)
    asyncio.run(movie_recommendation.movie_love(None, "44", "0"))
    assert added == [] and shown == ["Эта карточка устарела — вот актуальная.", "movie"]
