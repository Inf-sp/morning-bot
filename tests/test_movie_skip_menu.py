import asyncio

import config
import leisure_movies
import movie_recommendation
import telegram_runtime


def _rows(markup):
    return [[(b.get("text"), b.get("style"), b.get("callback_data")) for b in row]
            for row in telegram_runtime._enhance_markup(markup)["inline_keyboard"]]


def test_skip_is_red_on_top_and_opens_reasons():
    card = _rows(leisure_movies._movie_kb(2))
    assert card[0] == [("Отметить", None, "movie_skip_2")]  # стандартного цвета
    reasons = _rows(leisure_movies._movie_skip_kb(2, kind="tv"))
    assert [row[0][:2] for row in reasons] == [("Добавить в фильмотеку", "success"), ("Не рекомендовать", "danger"),
                                               ("Назад", "primary")]
    assert [row[0][2] for row in reasons] == ["tv_love_2", "tv_seen_2", "tv_card_2"]


def test_do_not_recommend_goes_to_stoplist_and_opens_next(monkeypatch):
    hidden, advanced = [], []
    import leisure_movies
    leisure_movies._remember_ref("42", "k70523", "Dark")
    monkeypatch.setattr(movie_recommendation.recommendation_stoplist, "add",
                        lambda cid, kind, value, reason: hidden.append((value, reason)))

    async def advance(bot, cid, kind="movie"):
        advanced.append(kind)
    monkeypatch.setattr(movie_recommendation, "_advance_movie", advance)
    asyncio.run(movie_recommendation.movie_seen(None, "42", "k70523", kind="tv"))
    assert hidden == [("Dark", "hidden")] and advanced == ["tv"]  # в стоп-лист, не в «Смотрел»; сразу следующий


def test_premiere_card_has_skip_menu_for_movies_and_series():
    from ui import leisure as leisure_ui
    feed = [("series", {"name": "Dark", "release_date": "2026-12-10"})]
    card = _rows(leisure_ui.premiere_card(feed, 0, "s").reply_markup)
    assert card[0] == [("Отметить", None, "lz_prem_skip_s_0")]  # стандартного цвета, сверху
    music = _rows(leisure_ui.premiere_card([("music", {"artist": "A", "title": "B"})], 0, "m").reply_markup)
    assert music[0] == [("Отметить", None, "lz_prem_skip_m_0")]
    assert [row[0][:2] for row in _rows(leisure_ui.premiere_skip_kb("m", "0"))] == [
        ("Добавить в мою музыку", "success"), ("Не рекомендовать", "danger"), ("Назад", "primary")]
    reasons = _rows(leisure_ui.premiere_skip_kb("s", "0"))
    assert [row[0] for row in reasons] == [("Добавить в фильмотеку", "success", "lz_prem_love_s_0"),
                                           ("Не рекомендовать", "danger", "lz_prem_seen_s_0"), ("Назад", "primary", "lz_prem_s_0")]


def test_premiere_love_and_seen_go_to_lists_without_duplicates(monkeypatch):
    import leisure_hub
    saved = {}
    monkeypatch.setattr(leisure_hub.store, "get_list", lambda key, cid: saved.get(key, []))
    monkeypatch.setattr(leisure_hub.store, "add_to_list", lambda key, cid, value: saved.setdefault(key, []).append(value))
    leisure_hub._keep_premiere("42", "series", {"name": "Dark"}, "love")
    leisure_hub._keep_premiere("42", "series", {"name": "Dark"}, "love")
    leisure_hub._keep_premiere("42", "movie", {"title": "Dune"}, "seen")
    assert saved == {config.FAVORITE_MOVIES_KEY: ["Dark"], config.MOVIE_SEEN_KEY: ["Dune"]}
    assert leisure_hub._premiere_section("love_k_3") == ("k", "3", "love")
    assert leisure_hub._premiere_section("x_s_2") == ("s", "2", "x")


def test_skip_menus_everywhere_are_plain_skip_then_green_add_and_red_seen():
    import leisure_music
    from ui import leisure as leisure_ui
    assert [row[0] for row in _rows(leisure_ui.concert_skip_kb("g2_3"))] == [
        ("Не рекомендовать", "danger", "lz_conc_x_g2_3"), ("Назад", "primary", "lz_conc_g2_3")]


def test_music_release_love_adds_artist_to_my_music(monkeypatch):
    import leisure_hub
    import leisure_music
    added = []
    monkeypatch.setattr(leisure_music, "_add_unique", lambda key, cid, value: added.append((key, value)))
    leisure_hub._keep_premiere("42", "music", {"artist": "Kehlani", "title": "Album"}, "love")
    leisure_hub._keep_premiere("42", "music", {"artist": "Muse", "title": "X"}, "seen")
    assert added == [(config.FAVORITE_ARTISTS_KEY, "Kehlani")]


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
    assert f"movie_skip_{ref}" in buttons and "movie_skip_3" not in buttons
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


def test_premiere_reaction_acts_on_the_premiere_of_its_card_not_its_position(monkeypatch):
    import leisure_hub
    from ui import leisure as leisure_ui
    feed = [("movie", {"id": 1, "name": "A", "note": "x"}), ("movie", {"id": 2, "name": "B", "note": "x"})]
    hidden, kept, shown = [], [], []
    monkeypatch.setattr(leisure_hub, "premieres_feed", lambda _cid: [e for e in feed if e[1]["id"] not in hidden])
    monkeypatch.setattr(leisure_hub, "hide_premiere", lambda _cid, _kind, item: hidden.append(item["id"]))
    monkeypatch.setattr(leisure_hub, "_keep_premiere", lambda _cid, _kind, item, _how: kept.append(item["id"]))

    async def none(*_a, **_k):
        return ""

    async def show(_bot, _cid, msg, _image, _q=None):
        shown.append(msg)
    monkeypatch.setattr(leisure_hub, "_premiere_trailer", none)
    monkeypatch.setattr(leisure_hub, "_premiere_image", none)
    monkeypatch.setattr(leisure_hub, "_show_card", show)
    ref_b = leisure_ui.card_ref(leisure_hub._premiere_key(*feed[1]))
    asyncio.run(leisure_hub.send_week_premieres(None, "42", f"love_k_0_{ref_b}"))  # позиция 0, но карточка — «B»
    assert kept == [2] and hidden == [2]
    skip = [b.callback_data for row in shown[0].reply_markup.inline_keyboard for b in row][0]
    assert skip.startswith("lz_prem_skip_k_0_r")
    assert [b.callback_data for row in leisure_ui.premiere_skip_kb("k", "0", ref_b).inline_keyboard
            for b in row][:2] == [f"lz_prem_love_k_0_{ref_b}", f"lz_prem_seen_k_0_{ref_b}"]
