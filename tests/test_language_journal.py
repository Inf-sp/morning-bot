"""Обучение → «Интересное о языке»: статья недели о нидерландском и её место в «Журнале недели»."""
import asyncio
import re
from datetime import date

import pytest

import ai
import bot
import journal
import language_journal
import leisure_reads
import notif_options
import settings
import store
import telegraph
import util
from fakes import RecordingBot
from ui import menu as menu_ui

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

    def llm(prompt, *_a, **_k):
        asked.append(prompt)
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


def test_every_theme_is_complete():
    assert len(language_journal.themes()) >= 17
    for item in language_journal.themes():
        assert len(item["phrases"]) == 5 and len(item["trap"]) == 3 and item["fact"] and item["task"] and item["intro"]
        for row in item["phrases"]:
            assert re.search(r"[а-яё]", row["meaning"], re.I) and re.search(r"[а-яё]", row["translation"], re.I)
            assert not re.search(r"[а-яё]", row["nl"] + row["example"], re.I), row["nl"]


def test_theme_changes_weekly_and_holidays_come_in_season():
    weeks = [language_journal.theme(date.fromordinal(DAY.toordinal() + 7 * n))["key"] for n in range(16)]
    assert len(set(weeks)) == 16 and "feestdagen" not in weeks
    for day in (date(2026, 12, 22), date(2026, 12, 31), date(2027, 1, 3)):
        assert language_journal.theme(day)["key"] == "feestdagen"
    assert language_journal.theme(date(2026, 12, 15))["key"] != "feestdagen"
    assert language_journal.theme(date(2027, 1, 4))["key"] != "feestdagen"


def test_article_takes_only_words_that_are_in_the_headline(page):
    _data, pages, asked = page
    issue = language_journal.ensure(DAY)
    assert [row["word"] for row in issue["news"]] == ["de vrijwilliger"]  # vertraging в заголовке нет
    assert "dood" not in asked[0]  # тяжёлые новости в урок не идут
    text = str(pages[0][1])
    for part in ("Пять выражений", "Частая ошибка", "Слова из новостей недели", "Задание на неделю"):
        assert part in text
    language_journal.ensure(DAY)
    assert len(pages) == 1 and len(asked) == 1


def test_article_comes_out_without_news_and_gets_them_later(page, monkeypatch):
    _data, pages, _asked = page
    feed = leisure_reads._feed
    monkeypatch.setattr(leisure_reads, "_feed", lambda *_a: [])
    first = language_journal.ensure(DAY)
    assert first["url"] and first["news"] == []
    monkeypatch.setattr(leisure_reads, "_feed", feed)
    util._TTL_CACHE.clear()
    second = language_journal.ensure(DAY)
    assert second["news"] and second["url"] == first["url"] and len(pages) == 2


def test_button_only_for_dutch(page, monkeypatch):
    built = []
    monkeypatch.setattr(util, "build_off_loop", lambda key, *_a: built.append(key))
    assert _ARTICLE_URL() == "" and built
    language_journal.ensure(DAY)
    ready = _ARTICLE_URL()

    def buttons(home):
        return [b for row in menu_ui.learning_menu(home).reply_markup.inline_keyboard for b in row]

    for has_material in (True, False):
        home = {"has_material": has_material, "lang_code": "nl"}
        assert "learn_week" in [b.callback_data for b in buttons({**home, "article_url": ""})]
        assert ready in [b.url for b in buttons({**home, "article_url": ready})]
        assert not [b for b in buttons({**home, "lang_code": "en"}) if "языке" in b.text]


def test_message_answers_at_once_and_knows_own_words(page, monkeypatch):
    class Repository:
        def __init__(self, _cid):
            pass

        def all(self):
            return [{"term": "de jas", "language": "nl"}]

    import dictionary_repository
    monkeypatch.setattr(dictionary_repository, "DictionaryRepository", Repository)
    monkeypatch.setattr(util, "build_off_loop", lambda *_a: None)
    recorder = RecordingBot()
    asyncio.run(language_journal.send(recorder, "42"))
    assert recorder.sent[0]["text"].startswith("Язык недели · ") and "Частая ошибка:" in recorder.sent[0]["text"]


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

