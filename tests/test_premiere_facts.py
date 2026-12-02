"""Факты о премьере: свой источник → Википедия → веб-поиск; найденное и пустое запоминаются."""
import premiere_facts


def _store(monkeypatch):
    saved = {}
    monkeypatch.setattr(premiere_facts.store, "_load", lambda _key: dict(saved))

    def mutate(_key, change):
        data, _ = change(dict(saved))
        saved.clear()
        saved.update(data)

    monkeypatch.setattr(premiere_facts.store, "mutate_kv", mutate)
    return saved


def test_tmdb_overview_wins_without_search(monkeypatch):
    _store(monkeypatch)
    import research
    import wikidata_books
    monkeypatch.setattr(wikidata_books, "search_titles", lambda *_a: (_ for _ in ()).throw(AssertionError("wiki")))
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("web")))
    item = {"id": 1, "title": "Film", "overview": "A detective returns home."}
    assert premiere_facts.facts("movie", "movie|1|", item) == "A detective returns home."


def test_album_from_wikipedia_only_if_article_is_about_it(monkeypatch):
    saved = _store(monkeypatch)
    import research
    import wikidata_books
    intros = {"o\\i (album)": "o\\i is the eleventh studio album by English musician Peter Gabriel, released in 2026.",
              "O (letter)": "O is the fifteenth letter of the Latin alphabet."}
    monkeypatch.setattr(wikidata_books, "search_titles", lambda *_a: ["O (letter)", "o\\i (album)"])
    monkeypatch.setattr(wikidata_books, "article_intro", lambda _lang, title, _n: intros[title])
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("web")))
    item = {"title": "o\\i", "artist": "Peter Gabriel", "date": "2026-11-27"}
    assert "eleventh studio album" in premiere_facts.facts("music", "music|peter gabriel|o\\i", item)
    assert saved["music|peter gabriel|o\\i"]["source"] == "wikipedia"


def test_web_search_when_no_wiki_and_empty_is_remembered(monkeypatch):
    saved = _store(monkeypatch)
    import research
    import wikidata_books
    monkeypatch.setattr(wikidata_books, "search_titles", lambda *_a: [])
    queries = []

    def search(query, **kwargs):
        queries.append((query, kwargs.get("scenario")))
        return [{"content": "Jorja Smith's What Are The Odds (The Afterparty) remixes her album with UK garage producers."},
                {"content": "Unrelated news about football."}]

    monkeypatch.setattr(research, "web_search", search)
    item = {"title": "What Are The Odds (The Afterparty)", "artist": "Jorja Smith"}
    text = premiere_facts.facts("music", "music|jorja", item)
    assert "UK garage" in text and "football" not in text
    assert queries[0][1] == "premiere_facts" and "album review" in queries[0][0]
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: [])
    assert premiere_facts.facts("music", "music|nothing", {"title": "Zzz", "artist": "Q"}) == ""
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("again")))
    assert premiere_facts.facts("music", "music|nothing", {"title": "Zzz", "artist": "Q"}) == ""  # пусто — неделю
    assert saved["music|nothing"]["text"] == ""
