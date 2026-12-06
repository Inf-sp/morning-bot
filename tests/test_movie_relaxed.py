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
    assert calls == [(0, None, [], True, False), (0, None, [], True, True)]
    # Движок пуст совсем — тренд недели своего типа, без текущей карточки и исключённых.
    monkeypatch.setattr(movie_engine, "recommend", lambda *a, **k: ([], {}))
    monkeypatch.setattr(movie_engine, "_excluded_norms", lambda *a, **k: {"liked"})
    monkeypatch.setattr(movie_recommendation.tmdb, "trending", lambda kind: [
        {"name": "Current", "kind": "movie"}, {"name": "Liked", "kind": "movie"}, {"name": "Fresh", "kind": "movie"}])
    assert movie_recommendation._relaxed_pick("42", "movie", avoid=["Current"])[0] == {"title": "Fresh"}
