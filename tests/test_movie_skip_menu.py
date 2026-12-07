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
    monkeypatch.setattr(movie_recommendation.store, "last_recos", {"42|tv": {"items": ["Dark"]}})
    monkeypatch.setattr(movie_recommendation.recommendation_stoplist, "add",
                        lambda cid, kind, value, reason: hidden.append((value, reason)))

    async def advance(bot, cid, kind="movie"):
        advanced.append(kind)
    monkeypatch.setattr(movie_recommendation, "_advance_movie", advance)
    asyncio.run(movie_recommendation.movie_seen(None, "42", 0, kind="tv"))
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
    import leisure_novelty
    from ui import leisure as leisure_ui
    assert _rows(leisure_music._listen_kb())[0] == [("Отметить", None, "listen_skip")]
    assert [row[0] for row in _rows(leisure_music._listen_skip_kb())] == [
        ("Добавить в мою музыку", "success", "listen_love"), ("Не рекомендовать", "danger", "listen_seen"),
        ("Назад", "primary", "listen_card")]
    assert _rows(leisure_novelty.card_keyboard("movie"))[0] == [("Отметить", None, "nov_skip_movie")]
    assert _rows(leisure_novelty.card_keyboard("music"))[0] == [("Отметить", None, "nov_skip_music")]
    assert [row[0][:2] for row in _rows(leisure_novelty.skip_keyboard("movie"))] == [
        ("Добавить в фильмотеку", "success"), ("Не рекомендовать", "danger"), ("Назад", "primary")]
    assert [row[0] for row in _rows(leisure_ui.reads_skip_kb(2))] == [
        ("Не рекомендовать", "danger", "lz_rdone_2"), ("Назад", "primary", "lz_reads_2")]
    assert [row[0] for row in _rows(leisure_ui.concert_skip_kb("g2_3"))] == [
        ("Не рекомендовать", "danger", "lz_conc_x_g2_3"), ("Назад", "primary", "lz_conc_g2_3")]


def test_music_release_love_adds_artist_to_my_music(monkeypatch):
    import leisure_hub
    import leisure_music
    added = []
    monkeypatch.setattr(leisure_music, "_add_unique", lambda key, cid, value: added.append((key, value)))
    monkeypatch.setattr(leisure_music, "_invalidate_artist", lambda cid: None)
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
