import leisure_movies  # noqa: F401 — порядок импорта: movie_recommendation ↔ leisure_movies
import movie_engine
import movie_recommendation


def test_relaxed_quality_steps_reach_lower_ratings():
    items = [{"name": "A", "rating": 6.6, "vote_count": 40, "kind": "movie"}]
    assert movie_engine.top_quality(items) == []
    assert movie_engine.top_quality(items, steps=movie_engine.RELAXED_STEPS) == items


def test_relaxed_pick_loosens_filters_then_trending(monkeypatch):
    calls = []

    def recommend(cid, prefs, relaxed=False, allow_shown=False):
        calls.append((prefs["min_rating"], prefs["max_runtime"], prefs["regions_off"], relaxed, allow_shown))
        return ([{"name": "Old", "kind": "movie"}] if allow_shown else []), {}
    monkeypatch.setattr(movie_recommendation, "_kind_prefs", lambda *_a: {"min_rating": 7, "max_runtime": 100,
                                                                         "regions_off": ["asia"], "only": "movie"})
    monkeypatch.setattr(movie_engine, "recommend", recommend)
    monkeypatch.setattr(movie_recommendation, "_candidate_to_card", lambda cid, c: ({"title": c["name"]}, c))
    it, _tm = movie_recommendation._relaxed_pick("42", "movie", avoid=["Current"])
    assert it == {"title": "Old"}  # показанный раньше — лучше ошибки
    assert calls == [(0, None, ["asia"], True, False), (0, None, ["asia"], True, True)]  # регионы — строго
    # Движок пуст совсем — тренд недели своего типа, без текущей карточки и исключённых.
    monkeypatch.setattr(movie_engine, "recommend", lambda *a, **k: ([], {}))
    monkeypatch.setattr(movie_engine, "_excluded_norms", lambda *a, **k: {"liked"})
    monkeypatch.setattr(movie_recommendation.tmdb, "trending", lambda kind: [
        {"name": "Current", "kind": "movie"}, {"name": "Liked", "kind": "movie"}, {"name": "Fresh", "kind": "movie"}])
    monkeypatch.setattr(movie_recommendation, "regions_off", lambda _cid: [])
    assert movie_recommendation._relaxed_pick("42", "movie", avoid=["Current"])[0] == {"title": "Fresh"}
    # Тренд из выключенного региона не предлагается.
    monkeypatch.setattr(movie_recommendation, "regions_off", lambda _cid: ["asia"])
    monkeypatch.setattr(movie_recommendation.tmdb, "trending", lambda kind: [
        {"name": "Seoul", "kind": "movie", "original_language": "ko"}, {"name": "Paris", "kind": "movie", "original_language": "fr"}])
    assert movie_recommendation._relaxed_pick("42", "movie")[0] == {"title": "Paris"}


def test_advance_movie_over_budget_answers_now_and_sends_card_later(monkeypatch):
    import asyncio

    sent, cards = [], []

    class Bot:
        async def send_message(self, chat_id, text, **_k):
            sent.append(text)

    async def slow_pick(*_a, **_k):
        await asyncio.sleep(0.05)
        return {"title": "Late"}, {"name": "Late"}

    async def card(bot, cid, it, ni, **_k):
        cards.append(it["title"])

    monkeypatch.setattr(movie_recommendation, "_next_pick", slow_pick)
    monkeypatch.setattr(movie_recommendation.tracking, "remaining_action_seconds", lambda: 0.0)
    real_wait_for = asyncio.wait_for
    monkeypatch.setattr(movie_recommendation.asyncio, "wait_for",
                        lambda aw, timeout: real_wait_for(aw, 0.001))
    monkeypatch.setattr(leisure_movies, "_send_movie_card", card)
    monkeypatch.setattr(movie_engine, "mark_shown", lambda *a: None)

    async def run():
        await movie_recommendation._advance_movie(Bot(), "42", "movie")
        assert sent and "дольше" in sent[0] and not cards
        await asyncio.sleep(0.1)

    asyncio.run(run())
    assert cards == ["Late"]
