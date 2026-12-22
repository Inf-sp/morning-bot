"""Досуг → «Премьеры»: статья недели в Telegraph — ноды, одна страница на неделю, правка, сбой, пустая лента."""
import asyncio
import json
import os
from datetime import date

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import bot_callbacks
import config
import leisure_article
import leisure_hub
import routing
import telegraph
import util
from fakes import RecordingBot
from ui import leisure as leisure_ui

_REAL_HUB_URL = leisure_article.hub_url  # до заглушки из conftest


def _movie(n):
    return {"id": n, "title": f"Film {n}", "title_ru": f"Фильм {n}", "date": "2026-12-09", "genres": "драма",
            "poster": f"https://image.tmdb.org/p/{n}.jpg", "note": f"Описание фильма {n}."}


_SERIES = {"id": 7, "name": "Show", "title_ru": "Шоу", "release_date": "2026-12-08", "season_number": 2,
           "poster": "https://image.tmdb.org/s.jpg", "note": "Второй сезон."}
_ALBUM = {"title": "Blue Rev", "artist": "Alvvays", "date": "2026-12-05", "cover": "https://cdn.deezer/c.jpg"}


def _feed(movies=7):
    return [*(("movie", _movie(n)) for n in range(movies)), ("series", _SERIES), ("music", _ALBUM)]


class _Api:
    """Подменённый Telegraph: считает вызовы, отвечает страницей или ошибкой."""

    def __init__(self, monkeypatch, ok=True):
        self.calls, self.urls, self.ok = [], [], ok
        memory = {}
        monkeypatch.setattr(telegraph.store, "_load", lambda key: memory.get(key, {}))

        def mutate(key, change):
            memory[key], result = change(memory.get(key, {}))
            return result

        monkeypatch.setattr(telegraph.store, "mutate_kv", mutate)
        monkeypatch.setattr(telegraph.requests, "post", self.post)
        self.memory = memory
        util._TTL_CACHE.clear()

    def post(self, url, data=None, timeout=None):
        method = url.rsplit("/", 2)[-2] if "/editPage/" in url else url.rsplit("/", 1)[-1]
        self.calls.append((method, data))
        self.urls.append(url)
        if not self.ok:
            raise ConnectionError("down")
        result = {"access_token": "t"} if method == "createAccount" else {
            "path": "Premery-12-10", "url": "https://telegra.ph/Premery-12-10"}
        return type("R", (), {"json": lambda _self: {"ok": True, "result": result}})()

    def methods(self):
        return [method for method, _data in self.calls]


def _setup(monkeypatch, feed, ok=True, today=date(2026, 12, 10)):
    api = _Api(monkeypatch, ok)
    monkeypatch.setattr(leisure_hub, "premieres_feed", lambda _cid: list(feed))
    monkeypatch.setattr(leisure_hub, "_today_and_cc", lambda _cid: (today, "NL"))
    monkeypatch.setattr(leisure_article.tmdb, "english_poster", lambda *_a, **_k: None)  # без сети
    leisure_article._RUNNING.clear()
    return api


def test_nodes_have_up_to_five_per_kind_with_image_name_and_link(monkeypatch):
    _setup(monkeypatch, _feed())
    sections = leisure_article.article_sections("42")
    assert [len(items) for _kind, items in sections] == [5, 1, 1]
    nodes = leisure_ui.premiere_article_nodes(sections + [("music", [])])
    text = json.dumps(nodes, ensure_ascii=False)
    # Разделы: заголовок h3 без числа; первый открывает обложка выпуска, остальные — полоса раздела.
    assert [n["children"][0] for n in nodes if n["tag"] == "h3"] == ["Фильмы", "Сериалы", "Музыка"]
    assert nodes[2] == {"tag": "h3", "children": ["Фильмы"]} and text.count("premieres-strip.png") == 2
    assert not [n for n in nodes if n["tag"] == "h3" and "·" in n["children"][0]]  # без чисел
    assert "В выпуске" not in text  # оглавления нет
    assert text.count('"img"') == 7 + 3 and text.count('"href"') == 7 and "None" not in text
    assert nodes[0]["children"][0]["attrs"]["src"].endswith("/covers/premieres-1.png")
    assert nodes[1] == {"tag": "p", "children": [{"tag": "em", "children": [
        "Свежие фильмы, сериалы и альбомы — подобрал под твой вкус."]}]}  # первым абзацем — что подборка личная
    assert leisure_ui.premiere_article_nodes([("movie", []), ("music", [])]) == []
    # Ссылка — в названии (h4), отдельной строки «Смотреть трейлер» нет.
    titles = [n for n in nodes if n["tag"] == "h4"]
    assert all(isinstance(t["children"][0], dict) and t["children"][0]["tag"] == "a" for t in titles)
    assert "Смотреть трейлер" not in text and "Слушать на YouTube Music" not in text
    assert sum(n["tag"] == "hr" for n in nodes) == 4  # линия — между позициями раздела: 5 фильмов — 4 линии
    assert not [n for n in nodes if n == {"tag": "p", "children": [{"tag": "br"}]}]
    assert "Фильм 0 (Film 0)" in text and "Alvvays — «Blue Rev»" in text
    assert leisure_ui.premiere_article_title(date(2026, 12, 7)) == "Премьеры недели · 7–13 декабря"
    assert leisure_ui.premiere_article_title(date(2026, 12, 28)) == "Премьеры недели · 28 декабря – 3 января"


def test_same_feed_reuses_page_changed_feed_edits_new_week_creates(monkeypatch):
    api = _setup(monkeypatch, _feed())
    bot = RecordingBot()
    asyncio.run(leisure_article.send_article(bot, "42"))
    assert api.methods() == ["createAccount", "createPage"]
    sent = bot.sent[-1]
    assert sent["text"].startswith("Премьеры недели · 7–13 декабря\n\n"
                                   "Свежие фильмы, сериалы и альбомы — подобрал под твой вкус.\n\n"
                                   "5 фильмов · 1 сериал · 1 альбом")  # подборка личная — сказано сразу
    assert "telegra.ph" not in sent["text"] and "link_preview_options" not in sent  # ссылка — в кнопке, без превью
    first, nav = sent["reply_markup"].inline_keyboard
    assert (first[0].text, first[0].url) == ("📰 Открыть статью", "https://telegra.ph/Premery-12-10")
    assert [b.callback_data for b in nav] == ["m_leisure", "m_menu"]

    asyncio.run(leisure_article.send_article(bot, "42"))  # лента та же — ссылка без сети
    assert api.methods() == ["createAccount", "createPage"]

    monkeypatch.setattr(leisure_hub, "premieres_feed", lambda _cid: _feed(movies=3))
    asyncio.run(leisure_article.send_article(bot, "42"))  # лента изменилась — правка той же страницы
    assert api.methods()[-1] == "editPage" and api.urls[-1].endswith("/editPage/Premery-12-10")
    assert api.calls[-1][1]["access_token"] == "t"

    monkeypatch.setattr(leisure_hub, "_today_and_cc", lambda _cid: (date(2026, 12, 15), "NL"))
    # Новая неделя — новая страница; прошлонедельные премьеры уже показаны, в статье — новые.
    monkeypatch.setattr(leisure_hub, "premieres_feed", lambda _cid: [("movie", _movie(n)) for n in range(20, 23)])
    asyncio.run(leisure_article.send_article(bot, "42"))
    assert api.methods()[-1] == "createPage" and api.methods().count("createAccount") == 1


def test_telegraph_down_is_honest_and_paused(monkeypatch):
    api = _setup(monkeypatch, _feed(), ok=False)
    bot = RecordingBot()
    asyncio.run(leisure_article.send_article(bot, "42"))
    assert bot.sent[-1]["text"].startswith("Статья сейчас недоступна")
    assert "link_preview_options" not in bot.sent[-1]
    calls = len(api.calls)
    asyncio.run(leisure_article.send_article(bot, "42"))  # пауза: в API больше не ходим
    assert len(api.calls) == calls and bot.sent[-1]["text"].startswith("Статья сейчас недоступна")


def _telegraph_answers(monkeypatch, *answers):
    """Telegraph отвечает по очереди: ошибка — строкой, обрыв — исключением; возвращает паузы между попытками."""
    from types import SimpleNamespace
    util._TTL_CACHE.clear()
    memory, waits, queue = {config.TELEGRAPH_KEY: {"token": "t"}}, [], list(answers)
    monkeypatch.setattr(telegraph.store, "_load", lambda key: memory.get(key, {}))
    monkeypatch.setattr(telegraph, "_sleep", waits.append)

    def post(*_a, **_k):
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        body = {"ok": False, "error": answer} if answer else {"ok": True, "result": {"path": "P", "url": "https://telegra.ph/P"}}
        return SimpleNamespace(json=lambda: body)

    monkeypatch.setattr(telegraph.requests, "post", post)
    return waits


def test_flood_wait_is_waited_out(monkeypatch):
    waits = _telegraph_answers(monkeypatch, "FLOOD_WAIT_4", "")  # так Telegraph отвечает на серию страниц
    assert telegraph.create_page("T", [])["url"] == "https://telegra.ph/P"
    assert 5 in waits and not telegraph.down()


def test_one_dropped_connection_is_retried(monkeypatch):
    _telegraph_answers(monkeypatch, ConnectionError("reset"), "")
    assert telegraph.create_page("T", []) and not telegraph.down()


def test_refused_page_does_not_stop_the_others(monkeypatch):
    _telegraph_answers(monkeypatch, "CONTENT_TOO_BIG", "")
    assert telegraph.create_page("T", []) is None
    assert telegraph.create_page("T", []) and not telegraph.down()


def test_empty_feed_says_still_building_and_warms_in_background(monkeypatch):
    api = _setup(monkeypatch, [])
    warmed = []

    async def warm(cid, only=None, **_k):
        warmed.append((cid, only))

    monkeypatch.setattr(leisure_hub, "warm_hub_cache", warm)
    monkeypatch.setattr(util, "background", lambda coro, _name: asyncio.ensure_future(coro))
    bot = RecordingBot()

    async def run():
        await leisure_article.send_article(bot, "42")
        await asyncio.sleep(0)

    asyncio.run(run())
    assert bot.sent[-1]["text"] == "Премьеры недели ещё собираются — открой через минуту."
    assert api.calls == [] and warmed and "premiere_article" in warmed[0][1]


def test_hub_button_route_vacation_and_warm_step():
    rows = [[b.callback_data for b in row] for row in leisure_ui.leisure_hub_kb().inline_keyboard]
    assert rows[3] == ["lz_article"]  # под Концертами
    assert routing.resolve_callback_handler("lz_article")["handled"]
    assert "lz_article" in bot_callbacks._KEEP and "lz_article" in bot_callbacks.TRIP_LEISURE_KEYS
    assert bot_callbacks._status_stages("lz_article")[-1][1] == "📰 Верстаю статью..."
    assert "premiere_article" in leisure_hub.WARM_PARTS["premieres"]
    assert config.TELEGRAPH_KEY == "telegraph.json"


def test_article_uses_vertical_posters_not_landscape_frames():
    from ui import leisure as leisure_ui
    landscape = "https://image.tmdb.org/t/p/w1280/frame.jpg"
    vertical = "https://image.tmdb.org/t/p/w500/poster.jpg"
    nodes = leisure_ui.premiere_article_nodes([
        ("movie", [{"title": "Новый", "poster": landscape, "poster_vertical": vertical},
                   {"title": "Старый кэш", "poster": landscape}]),
        ("music", [_ALBUM])])
    images = [node["children"][0]["attrs"]["src"] for node in nodes if node["tag"] == "figure"
              and "/covers/" not in node["children"][0]["attrs"]["src"]]
    assert images == [vertical, _ALBUM["cover"]]  # кадр w1280 — не в статью, обложка альбома — как была


def test_premiere_items_keep_the_vertical_tmdb_poster():
    import movie_discovery
    from datetime import date
    from types import SimpleNamespace
    movie = SimpleNamespace(id=1, title="Film", original_title="Film", release_date=date(2026, 12, 10),
                            genres=[], overview="", poster_url="https://image.tmdb.org/t/p/w500/p.jpg",
                            rating=7, popularity=1, vote_count=10, original_language="en")
    item = movie_discovery._movie_premiere_item(movie, date(2026, 12, 10))
    assert item and item["poster_vertical"] == "https://image.tmdb.org/t/p/w500/p.jpg"


def test_article_takes_english_tmdb_posters_and_remembers_them(monkeypatch):
    api = _setup(monkeypatch, _feed())
    calls = []

    def english(tmdb_id, kind="movie", season_number=None):
        calls.append((tmdb_id, kind))
        return f"https://image.tmdb.org/t/p/w500/en-{kind}-{tmdb_id}.jpg" if tmdb_id != 1 else None

    monkeypatch.setattr(leisure_article.tmdb, "english_poster", english)
    page = leisure_article.ensure_article("42")
    assert page and api.methods() == ["createAccount", "createPage"]
    text = json.dumps(api.calls[-1][1], ensure_ascii=False)
    assert "en-movie-2.jpg" in text and "en-tv-7.jpg" in text
    assert "https://image.tmdb.org/p/1.jpg" in text  # английского нет — постер из ленты
    first = len(calls)
    asyncio.run(leisure_article.send_article(RecordingBot(), "42"))  # кнопка: постеры — сохранённые, без сети
    assert len(calls) == first and api.methods() == ["createAccount", "createPage"]


def test_hub_premieres_button_opens_ready_article_at_once(monkeypatch):
    _setup(monkeypatch, _feed())
    builds = []
    monkeypatch.setattr(util, "build_off_loop", lambda key, func, *args: builds.append(key))
    assert _REAL_HUB_URL("42") == "" and builds == [("lz_article", "42")]  # статьи нет — собирается фоном
    button = leisure_ui.leisure_hub_kb().inline_keyboard[3][0]
    assert (button.callback_data, button.url) == ("lz_article", None)

    leisure_article.ensure_article("42")
    builds.clear()
    url = _REAL_HUB_URL("42")
    assert url == "https://telegra.ph/Premery-12-10" and builds == []  # готова и свежая — без сборки
    button = leisure_ui.leisure_hub_kb(url).inline_keyboard[3][0]
    assert (button.text, button.url, button.callback_data) == ("🎟️ Премьеры", url, None)

    monkeypatch.setattr(leisure_hub, "premieres_feed", lambda _cid: _feed(movies=3))
    assert _REAL_HUB_URL("42") == url and builds == [("lz_article", "42")]  # лента изменилась: ссылка та же, правка фоном
    monkeypatch.setattr(leisure_hub, "_today_and_cc", lambda _cid: (date(2026, 12, 15), "NL"))
    assert _REAL_HUB_URL("42") == ""  # новая неделя — прошлую статью не открываем


def _profiles(monkeypatch):
    import store
    profiles = {}
    monkeypatch.setattr(store, "get_profile", lambda cid: dict(profiles.get(str(cid), {})))

    def mutate(cid, change):  # тот же контракт, что у store.mutate_profile: change → (профиль, результат)
        profiles[str(cid)], result = change(dict(profiles.get(str(cid), {})))
        return result
    monkeypatch.setattr(store, "mutate_profile", mutate)
    return profiles


def test_article_skips_premieres_shown_before_this_week(monkeypatch):
    _setup(monkeypatch, _feed())  # неделя 7–13 декабря, сегодня 10-е
    profiles = _profiles(monkeypatch)
    profiles["42"] = {"premieres_shown": {"movie|film 0": "2026-12-01",  # прошлая неделя — не повторяем
                                          "movie|1": "2026-12-07",  # эта неделя — остаётся
                                          "music|alvvays|blue rev": "2026-12-03"}}
    sections = dict(leisure_article.article_sections("42"))
    assert [item["id"] for item in sections["movie"]] == [1, 2, 3, 4, 5]  # на место «Фильма 0» — следующий
    assert sections["music"] == [] and [item["id"] for item in sections["series"]] == [7]


def test_shown_premieres_are_remembered_once_and_forgotten_after_60_days(monkeypatch):
    profiles = _profiles(monkeypatch)
    profiles["42"] = {"premieres_shown": {"movie|old": "2026-09-01"}}
    writes = []
    import store
    real = store.mutate_profile
    monkeypatch.setattr(store, "mutate_profile", lambda cid, change: writes.append(cid) or real(cid, change))
    leisure_hub.mark_premieres_shown("42", [("movie", {"id": 5}), ("series", {"id": 7, "season_number": 2})],
                                     date(2026, 12, 10))
    assert profiles["42"]["premieres_shown"] == {"movie|5": "2026-12-10", "series|7": "2026-12-10"}
    leisure_hub.mark_premieres_shown("42", [("movie", {"id": 5})], date(2026, 12, 15))  # уже было — без записи
    assert len(writes) == 1 and profiles["42"]["premieres_shown"]["movie|5"] == "2026-12-10"
    assert leisure_hub.shown_before_week("42", date(2026, 12, 15)) == {"movie|5", "series|7"}


def test_built_article_marks_its_premieres_as_shown(monkeypatch):
    _setup(monkeypatch, _feed(movies=2))
    profiles = _profiles(monkeypatch)
    leisure_article.ensure_article("42")
    assert profiles["42"]["premieres_shown"] == {
        "movie|film 0": "2026-12-10", "movie|1": "2026-12-10", "series|7": "2026-12-10",
        "music|alvvays|blue rev": "2026-12-10"}


def test_shown_premieres_are_saved_by_the_real_store(monkeypatch):
    import store
    from datetime import date
    cid = "shown-real-store"
    store.set_profile(cid, {"name": "Dmitry"})
    leisure_hub.mark_premieres_shown(cid, [("movie", {"id": 5, "title": "Film"})], date(2026, 12, 1))
    profile = store.get_profile(cid)
    assert profile["premieres_shown"] == {"movie|5": "2026-12-01"} and profile["name"] == "Dmitry"
    assert leisure_hub.shown_before_week(cid, date(2026, 12, 9)) == {"movie|5"}
