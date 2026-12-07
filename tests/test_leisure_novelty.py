import asyncio
import os
from datetime import date, timedelta

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import apple_music
import leisure_novelty
import recommendation_stoplist
from ui import leisure as leisure_ui


class Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)

    async def send_photo(self, **kwargs):
        self.sent.append({**kwargs, "text": kwargs["caption"]})


def _movies(n=3):
    today = date.today()
    return [{"id": i, "title": f"Фильм {i}", "date": (today - timedelta(days=i)).isoformat(),
             "genres": "драма", "overview": "Первое предложение. Второе."} for i in range(n)]


def _send(monkeypatch, kind, items, *, dislike=False):
    async def fetch(_cid, _kind):
        return [dict(item) for item in items]

    async def no_image(_kind, _item):
        return ""

    monkeypatch.setattr(leisure_novelty, "_items", fetch)
    monkeypatch.setattr(leisure_novelty, "_image", no_image)
    bot = Bot()
    action = leisure_novelty.dislike_novelty if dislike else leisure_novelty.send_novelty
    asyncio.run(action(bot, CID, kind))
    return bot.sent[-1]


CID = "novelty-test"


def test_movie_novelty_card_says_now_in_cinema_and_has_actions(monkeypatch):
    sent = _send(monkeypatch, "movie", _movies(1))

    today = leisure_ui._event_date_label(date.today().isoformat())
    assert sent["text"].startswith(f"🎬 Уже в кино\n\n«Фильм 0»\nдрама · {today}\n\nПервое предложение.")
    rows = sent["reply_markup"].inline_keyboard
    assert [(row[0].text, row[0].callback_data) for row in rows[:2]] == [
        ("Отметить фильм", "nov_skip_movie"), ("Выбрать жанр", "nov_pick_movie"),
    ]
    assert not rows[0][0].api_kwargs  # стандартного цвета
    picker = leisure_novelty.genre_picker(CID, "movie", back="nov_card_movie").inline_keyboard
    assert picker[0][0].text == "🆕 Новинка" and all("Любой" not in r[0].text for r in picker)
    assert picker[-1][0].callback_data == "nov_card_movie"


def test_upcoming_movie_and_album_show_date_like_concerts():
    later = date.today() + timedelta(days=10)
    label = leisure_ui._event_date_label(later.isoformat())

    assert leisure_ui._novelty_status("movie", {"date": later.isoformat()}) == "🎬 Уже в кино"
    card = leisure_ui.novelty_card("movie", {"title": "Дюна", "date": later.isoformat(), "genres": "фантастика"})
    assert f"фантастика · {label}" in card.text
    assert leisure_ui._novelty_status("music", {"date": "2026-09-01"}).startswith("🎧 Новый альбом · 1 сентября")


def test_other_novelty_does_not_repeat_and_dislike_hides_it(monkeypatch):
    items = _movies(3)
    titles = [_send(monkeypatch, "movie", items)["text"].split("«")[1].split("»")[0] for _ in range(3)]
    assert len(set(titles)) == 3

    hidden = _send(monkeypatch, "movie", items, dislike=True)
    assert titles[-1] in recommendation_stoplist.values(CID, "movie")
    for _ in range(4):
        assert f"«{titles[-1]}»" not in _send(monkeypatch, "movie", items)["text"]
    assert hidden["text"]


def test_music_novelty_is_a_real_album_with_artist(monkeypatch):
    sent = _send(monkeypatch, "music", [{"title": "Brat", "artist": "Charli XCX",
                                         "date": "2026-10-02", "url": "https://music.apple.com/album/1"}])

    assert sent["text"].startswith("🎧 Новый альбом · 2 октября")
    assert "«Brat» — Charli XCX" in sent["text"]


def test_apple_music_keeps_only_fresh_albums_of_the_genre(monkeypatch):
    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"feed": {"results": [
                {"name": "Brat", "artistName": "Charli XCX", "releaseDate": "2026-10-02",
                 "genres": [{"genreId": "14"}], "artworkUrl100": "x/100x100bb.jpg", "url": "u"},
                {"name": "Old", "artistName": "A", "releaseDate": "2025-01-01", "genres": [{"genreId": "14"}]},
                {"name": "Rock", "artistName": "B", "releaseDate": "2026-10-01", "genres": [{"genreId": "21"}]},
                # Детское и не новое не попадает: Apple помечает часть детских альбомов просто «Pop».
                {"name": "47 - Spot aan", "artistName": "Kinderen Voor Kinderen", "releaseDate": "2026-10-03",
                 "genres": [{"genreId": "14"}]},
                {"name": "Slaapliedjes", "artistName": "C", "releaseDate": "2026-10-03",
                 "genres": [{"genreId": "14"}, {"genreId": "4"}]},
                {"name": "Fabric (DJ Mix)", "artistName": "D", "releaseDate": "2026-10-03", "genres": [{"genreId": "14"}]},
                {"name": "Rubber Soul (Super Deluxe)", "artistName": "The Beatles", "releaseDate": "2026-10-03",
                 "genres": [{"genreId": "14"}]},
                {"name": "Live at Carnegie Hall", "artistName": "E", "releaseDate": "2026-10-03",
                 "genres": [{"genreId": "14"}]},
            ]}}

    monkeypatch.setattr(apple_music.util, "ttl_get", lambda *_a: None)
    monkeypatch.setattr(apple_music.util, "ttl_set", lambda *_a: None)
    monkeypatch.setattr(apple_music.requests, "get", lambda *_a, **_k: Response())
    assert apple_music.new_releases("pop", "nl", today=date(2026, 10, 8)) == [{
        "title": "Brat", "artist": "Charli XCX", "date": "2026-10-02",
        "cover": "x/600x600bb.jpg", "url": "u", "genre": "pop",
    }]

    def boom(*_a, **_k):
        raise OSError("offline")

    monkeypatch.setattr(apple_music.requests, "get", boom)
    assert apple_music.new_releases("rock", "nl") == []
    assert apple_music.new_releases("unknown") == []


def test_empty_novelty_offers_genres(monkeypatch):
    sent = _send(monkeypatch, "movie", [])

    assert sent["text"] == "Свежих премьер в кино пока нет — загляни позже."
    # Новинок нет — под сообщением сразу выбор жанра.
    assert sent["reply_markup"].inline_keyboard[0][0].callback_data == "nov_movie"




def test_movie_novelty_only_offers_films_already_in_cinemas(monkeypatch):
    today = date.today()

    async def premieres(_cid):
        return [{"title": "Вышел", "date": (today - timedelta(days=3)).isoformat()},
                {"title": "Скоро", "date": (today + timedelta(days=5)).isoformat()}]

    monkeypatch.setattr(leisure_novelty.leisure_movies, "get_movie_premieres", premieres)

    items = asyncio.run(leisure_novelty._items("42", "movie"))

    assert [item["title"] for item in items] == ["Вышел"]


def test_new_releases_put_deezer_new_albums_first_and_fall_back_to_apple_chart(monkeypatch):
    class Response:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    deezer = {"data": [
        {"title": "Foreign Tongues, Loose Lips", "artist": {"name": "The Rolling Stones"}, "release_date": "2026-11-27",
         "record_type": "album", "cover_xl": "stones.jpg", "link": "https://deezer/1"},
        {"title": "Single", "artist": {"name": "X"}, "release_date": "2026-11-27", "record_type": "single"},  # не альбом
        {"title": "Greatest Hits", "artist": {"name": "Y"}, "release_date": "2026-11-27", "record_type": "album"},
        {"title": "Old", "artist": {"name": "Z"}, "release_date": "2026-09-01", "record_type": "album"},  # не новинка
    ]}
    apple = {"feed": {"results": [
        {"name": "Chart Hit", "artistName": "Charli XCX", "releaseDate": "2026-11-20", "genres": [{"genreId": "21"}]},
        {"name": "Foreign Tongues, Loose Lips", "artistName": "The Rolling Stones", "releaseDate": "2026-11-27",
         "genres": [{"genreId": "21"}]},  # уже есть из Deezer — без повтора
    ]}}
    monkeypatch.setattr(apple_music.util, "ttl_get", lambda *_a: None)
    monkeypatch.setattr(apple_music.util, "ttl_set", lambda *_a: None)
    monkeypatch.setattr(apple_music.requests, "get",
                        lambda url, **_k: Response(deezer if "deezer" in url else apple))

    items = apple_music.new_releases("rock", "nl", today=date(2026, 11, 29))
    assert [(item["artist"], item["title"]) for item in items] == [
        ("The Rolling Stones", "Foreign Tongues, Loose Lips"), ("Charli XCX", "Chart Hit")]

    def deezer_down(url, **_k):
        if "deezer" in url:
            raise OSError("offline")
        return Response(apple)

    monkeypatch.setattr(apple_music.requests, "get", deezer_down)
    assert [item["title"] for item in apple_music.new_releases("rock", "nl", today=date(2026, 11, 29))] == [
        "Foreign Tongues, Loose Lips", "Chart Hit"]  # Deezer недоступен — только чарт Apple
