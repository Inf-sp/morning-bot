"""Обучение → «Интересное о языке»: статья недели о нидерландском и её место в «Журнале недели»."""
import re
from datetime import date

import pytest

import ai
import config
import bot
import journal
import journal_events
import language_journal
import leisure_reads
import notif_options
import research
import settings
import store
import telegraph
import util
from ui import menu as menu_ui

_COVER = language_journal._cover
_ARTICLE_URL = language_journal.article_url  # до заглушки conftest
DAY = date(2027, 2, 3)
_TITLES = ("Gemeente zoekt vrijwilligers voor de markt", "Man dood gevonden in Utrecht", "Treinen rijden weer volgens dienstregeling")


@pytest.fixture
def page(monkeypatch):
    data, pages, asked = {}, [], []
    monkeypatch.setattr(util, "_TTL_CACHE", {})
    monkeypatch.setattr(language_journal, "_today", lambda: DAY)
    monkeypatch.setattr(store, "_load", lambda key: data.get(key))
    monkeypatch.setattr(store, "mutate_kv", lambda key, change: data.__setitem__(key, change(data.get(key) or {})[0]))
    monkeypatch.setattr(leisure_reads, "_feed", lambda source, _url: [
        {"title": title, "link": f"https://nos.nl/{index}", "summary": "", "date": ""}
        for index, title in enumerate(_TITLES)] if source == "NOS" else [])

    monkeypatch.setattr(store, "get_settings", lambda _cid: {"city": "Alkmaar", "cc": "NL"})
    monkeypatch.setattr(journal_events, "find", lambda *_a: ([], True))
    monkeypatch.setattr(language_journal, "_cover", lambda _book: "https://covers.openlibrary.org/b/id/1-L.jpg")
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: [
        {"title": "Learn", "url": f"https://blog.example/{index}", "content": "Repeat every sentence out loud."}
        for index in range(2)])

    def llm(prompt, *_a, **_k):
        asked.append(prompt)
        if '"tips"' in prompt:
            return {"tips": [{"id": 0, "name": "Повторяй вслух", "about": "Речь закрепляет", "how": "Прочитай фразу",
                              "evidence": "Repeat every sentence out loud"},
                             {"id": 1, "name": "Выдуманный совет", "about": "Нет в статье", "how": "Никак",
                              "evidence": "this is not in the article"}]}
        return {"words": [
            {"id": 0, "form": "vrijwilligers", "word": "de vrijwilliger", "translation": "волонтёр",
             "headline_ru": "Город ищет волонтёров для рынка"},
            {"id": 1, "form": "vertraging", "word": "de vertraging", "translation": "задержка",
             "headline_ru": "Поезда снова ходят по расписанию"}]}

    monkeypatch.setattr(ai, "llm_json", llm)
    monkeypatch.setattr(telegraph, "create_page", lambda title, nodes, author="": pages.append((title, nodes))
                        or {"path": f"P{len(pages)}", "url": f"https://telegra.ph/P{len(pages)}"})
    monkeypatch.setattr(telegraph, "edit_page", lambda path, title, nodes, author="": pages.append((title, nodes))
                        or {"path": path, "url": f"https://telegra.ph/{path}"})
    return data, pages, asked


def _text(pages, index=-1):
    return str(pages[index][1])


def test_every_theme_is_complete():
    assert len(language_journal.themes()) >= 17
    for item in language_journal.themes():
        assert len(item["phrases"]) == 5 and len(item["trap"]) == 3 and item["fact"] and item["task"] and item["intro"]
        for row in item["phrases"]:
            assert re.search(r"[а-яё]", row["meaning"], re.I) and re.search(r"[а-яё]", row["translation"], re.I)
            assert not re.search(r"[а-яё]", row["nl"] + row["example"], re.I), row["nl"]


def test_study_material_is_complete_and_rotates():
    data = language_journal.study()
    for topic in data["topics"]:
        assert len(topic["tips"]) == 3 and topic["query"].isascii() and topic["intro"]
        assert all(tip["name"] and tip["about"] and tip["how"] for tip in topic["tips"])
    assert all(book["level"] in ("A2", "B1", "B2") and book["about"] and book["tip"] for book in data["books"])
    assert all(item["url"].startswith("https://") for item in data["media"])
    days = [date.fromordinal(DAY.toordinal() + 7 * n) for n in range(8)]
    assert len({language_journal.study_topic(day)["key"] for day in days}) == 8
    assert len({book["title"] for day in days for book in language_journal.books(day)}) == 16
    assert [book["level"] == "B2" for book in language_journal.books(DAY)] == [False, True]


def test_theme_changes_weekly_and_holidays_come_in_season():
    weeks = [language_journal.theme(date.fromordinal(DAY.toordinal() + 7 * n))["key"] for n in range(16)]
    assert len(set(weeks)) == 16 and "feestdagen" not in weeks
    for day in (date(2026, 12, 22), date(2026, 12, 31), date(2027, 1, 3)):
        assert language_journal.theme(day)["key"] == "feestdagen"
    assert language_journal.theme(date(2026, 12, 15))["key"] != "feestdagen"
    assert language_journal.theme(date(2027, 1, 4))["key"] != "feestdagen"


def test_article_is_collected_like_the_others(page):
    _data, pages, asked = page
    issue = language_journal.ensure("42", DAY)
    assert issue["tips"][0]["name"] == "Повторяй вслух" and len(issue["tips"]) == 3  # выдуманная цитата не прошла
    assert "Выдуманный совет" not in _text(pages)
    headings = [node["children"][0].split(" · ")[0] for node in pages[-1][1] if node["tag"] == "h3"]
    assert headings == ["Советы недели", "Пять выражений", "Интересный факт", "Частая ошибка", "Слова из новостей недели",
                        "Что почитать", "Что послушать и посмотреть", "Проверь себя", "Задание на неделю"]
    for part in ("Дословно: ", "Пример: ", "covers.openlibrary.org"):
        assert part in _text(pages), part
    assert "!." not in _text(pages)
    assert "de vrijwilliger" in _text(pages) and "de vertraging" not in _text(pages)  # слова нет в заголовке
    assert not [prompt for prompt in asked if "Man dood" in prompt]
    spent = len(asked)
    assert language_journal.ensure("43", DAY)["url"] == issue["url"] and len(pages) == 1 and len(asked) == spent


def test_tips_have_no_photo_and_a_short_source_link(page, monkeypatch):
    def visit(*_a):
        raise AssertionError("за фото совета на сайт не ходим")

    monkeypatch.setattr(leisure_reads, "_image", visit)
    issue = language_journal.ensure("42", DAY)
    nodes = page[1][-1][1]
    start = next(i for i, node in enumerate(nodes) if node.get("children") == ["Советы недели"])
    tip = nodes[start + 1:start + 4]
    assert [node["tag"] for node in tip] == ["h4", "p", "blockquote"]
    assert tip[1]["children"][-1] == {"tag": "a", "attrs": {"href": issue["tips"][0]["url"]}, "children": ["blog.example"]}
    assert "Читать в" not in str(nodes) and not any("image" in item for item in issue["tips"])


def test_issue_of_the_previous_kind_is_updated_on_its_page(page):
    data, pages, _asked = page
    first = language_journal.ensure("42", DAY)
    saved = data[config.JOURNAL_KEY][language_journal._key("42")]
    saved.update(hash="old")
    saved.pop("v")  # так записан выпуск до объединения
    assert language_journal.ensure("42", DAY)["url"] == first["url"] and len(pages) == 2


def test_failed_edit_keeps_the_ready_page(page, monkeypatch):
    data, _pages, _asked = page
    first = language_journal.ensure("42", DAY)
    data[config.JOURNAL_KEY][language_journal._key("42")].update(hash="old", full=False)
    monkeypatch.setattr(telegraph, "edit_page", lambda *_a, **_k: None)
    assert language_journal.ensure("42", DAY)["url"] == first["url"]


def test_silent_sources_do_not_stop_the_article(page, monkeypatch):
    _data, pages, _asked = page
    feed, search = leisure_reads._feed, research.web_search
    monkeypatch.setattr(leisure_reads, "_feed", lambda *_a: [])
    monkeypatch.setattr(research, "web_search", lambda *_a, **_k: [])
    first = language_journal.ensure("42", DAY)
    assert first["url"] and first["tips"] == language_journal.study_topic(DAY)["tips"]
    monkeypatch.setattr(leisure_reads, "_feed", feed)
    monkeypatch.setattr(research, "web_search", search)
    util._TTL_CACHE.clear()
    second = language_journal.ensure("42", DAY)
    assert second["tips"][0]["name"] == "Повторяй вслух" and "de vrijwilliger" in _text(pages)
    assert second["url"] == first["url"] and len(pages) == 2  # та же страница дописана


def test_cover_falls_back_to_the_exact_title(monkeypatch):
    monkeypatch.setattr(util, "_TTL_CACHE", {})

    class Response:
        def __init__(self, docs):
            self.docs = docs

        def raise_for_status(self):
            pass

        def json(self):
            return {"docs": self.docs}

    monkeypatch.setattr(language_journal.requests, "get", lambda _url, params, **_k: Response(
        [{"title": "Pluk"}] if "author" in params else [{"title": "Pluk en ik", "cover_i": 1}, {"title": "Pluk", "cover_i": 2}]))
    assert _COVER({"title": "Pluk", "author": "A"}).endswith("/2-L.jpg")


def test_button_only_for_dutch(page, monkeypatch):
    built = []
    monkeypatch.setattr(util, "build_off_loop", lambda key, *_a: built.append(key))
    assert _ARTICLE_URL("42") == "" and built
    language_journal.ensure("42", DAY)
    ready = _ARTICLE_URL("42")

    def buttons(home):
        return [b for row in menu_ui.learning_menu(home).reply_markup.inline_keyboard for b in row]

    for has_material in (True, False):
        home = {"has_material": has_material, "lang_code": "nl"}
        assert "learn_week" in [b.callback_data for b in buttons({**home, "article_url": ""})]
        assert ready and ready in [b.url for b in buttons({**home, "article_url": ready})]
        assert not [b for b in buttons({**home, "lang_code": "en"}) if "Книги" in b.text]


def test_journal_message_has_tips_books_and_own_words_only_in_chat(page, monkeypatch):
    _data, pages, _asked = page
    word = "zzwoord"
    monkeypatch.setattr(language_journal, "_known", lambda *_a: [word])
    msg = language_journal.message("42", language_journal.ensure("42", DAY))
    for part in ("Язык недели · ", "Советы:", "Что почитать:", "Выражение недели:", f"Уже есть в твоём словаре: {word}"):
        assert part in msg.text
    assert word not in _text(pages) and msg.reply_markup.inline_keyboard[0][0].url


def test_sunday_issue_only_for_those_who_learn_dutch(monkeypatch):
    monkeypatch.setattr(settings, "get", lambda _cid, _key, default=None: default)
    monkeypatch.setattr(language_journal, "active", lambda _cid: True)
    assert journal.issue("42", date(2026, 12, 27)) == "language"
    label = settings.user_notif_label("42", "journal")
    assert label == "Журнал недели · вт чт сб вс 10:00" and len(label) <= 34
    monkeypatch.setattr(language_journal, "active", lambda _cid: False)
    assert journal.issue("42", date(2026, 12, 27)) == ""
    monkeypatch.setattr(notif_options, "get", lambda *_a: ("language",))
    assert journal._next("42") == ""  # ни одного выпуска — не падает


def test_jobs_run_on_the_days_they_promise():
    """run_daily считает дни с воскресенья: понедельник — 1, вт/чт/сб/вс — 2, 4, 6, 0."""
    assert bot._ptb_days((0,)) == (1,) and bot._ptb_days((1, 3, 5, 6)) == (2, 4, 6, 0)
    from telegram.ext import JobQueue
    names = [JobQueue._CRON_MAPPING[day] for day in bot._ptb_days(journal.DAYS)]
    assert names == ["tue", "thu", "sat", "sun"]

