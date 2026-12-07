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
    assert card[0] == [("Пропустить", None, "movie_skip_2")]  # стандартного цвета
    reasons = _rows(leisure_movies._movie_skip_kb(2, kind="tv"))
    assert [row[0][:2] for row in reasons] == [("Добавить в фильмотеку", "success"), ("Уже видел", "danger"),
                                               ("Назад", "primary")]
    assert [row[0][2] for row in reasons] == ["tv_love_2", "tv_seen_2", "tv_card_2"]


def test_seen_goes_to_watched_list_and_opens_next(monkeypatch):
    saved, advanced = {}, []
    monkeypatch.setattr(movie_recommendation.store, "last_recos", {"42|tv": {"items": ["Dark"]}})
    monkeypatch.setattr(movie_recommendation.store, "get_list", lambda key, cid: saved.get(key, []))
    monkeypatch.setattr(movie_recommendation.store, "add_to_list",
                        lambda key, cid, value: saved.setdefault(key, []).append(value))

    async def advance(bot, cid, kind="movie"):
        advanced.append(kind)
    monkeypatch.setattr(movie_recommendation, "_advance_movie", advance)
    asyncio.run(movie_recommendation.movie_seen(None, "42", 0, kind="tv"))
    asyncio.run(movie_recommendation.movie_seen(None, "42", 0, kind="tv"))
    assert saved[config.MOVIE_SEEN_KEY] == ["Dark"] and advanced == ["tv", "tv"]  # без дублей, сразу следующий
