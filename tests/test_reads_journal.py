"""«Мой день → Статьи»: дайджест дня в Telegraph, кнопка — сразу ссылка."""
import asyncio
import json
import os
from datetime import date
from pathlib import Path

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import pytest

import bot_callbacks
import config
import journal
import language_journal
import leisure_article
import leisure_reads
import myday
import reads_journal
import restaurants
import store
import style_journal
import telegraph
import util
import vacation
from ui import article as article_ui
from ui import journal as journal_ui
from ui import leisure as leisure_ui

DAY = date(2026, 12, 22)
_ARTICLE_URL = reads_journal.article_url  # настоящая: conftest подменяет её в каждом тесте


def _story(number, theme="science", **fields):
    return {"title": f"История {number}", "original_title": f"Story {number}", "link": f"https://x.example/{number}",
            "source": "Quanta", "lang": "ENG", "minutes": 6, "published": "2026-12-20", "theme": theme,
            "about": "Коротко о главном", "image": f"https://img.example/{number}.jpg", **fields}


@pytest.fixture
def digest(monkeypatch):
    profile, pages = {}, []
    monkeypatch.setattr(util, "_TTL_CACHE", {})
    monkeypatch.setattr(reads_journal, "_today", lambda: DAY)
    monkeypatch.setattr(store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(store, "mutate_profile", lambda _cid, change: profile.update(change(dict(profile))[0]))
    monkeypatch.setattr(leisure_reads, "themes", lambda _cid: ("science", "design", "lgbt"))
    monkeypatch.setattr(leisure_reads, "build", lambda _cid, *_a, **_k: {})
    monkeypatch.setattr(leisure_reads, "ranked", lambda _cid, _day=None: [
        _story(n, theme) for n, theme in enumerate(["science"] * 5 + ["design"] * 3 + ["lgbt"])])
    monkeypatch.setattr(leisure_article, "hub_url", lambda _cid: "https://telegra.ph/Premery")
    monkeypatch.setattr(language_journal, "active", lambda _cid: True)
    monkeypatch.setattr(language_journal, "article_url", lambda _cid: "https://telegra.ph/YAzyk")
    monkeypatch.setattr(style_journal, "article_url", lambda _cid: "https://telegra.ph/Alkmaar-moda")
    monkeypatch.setattr(restaurants, "article_url", lambda _cid: "https://telegra.ph/Alkmaar-eda")
    monkeypatch.setattr(telegraph, "create_page", lambda title, nodes, author="": pages.append((title, nodes, author))
                        or {"path": f"P{len(pages)}", "url": f"https://telegra.ph/P{len(pages)}"})
    monkeypatch.setattr(telegraph, "edit_page", lambda path, title, nodes, author="": pages.append((title, nodes, author))
                        or {"path": path, "url": f"https://telegra.ph/{path}"})
    return profile, pages


def test_digest_is_a_full_article_with_a_list_of_the_rest(digest):
    _profile, pages = digest
    issue = reads_journal.ensure("42")
    title, nodes, author = pages[0]
    text = json.dumps(nodes, ensure_ascii=False)
    assert (title, author, issue["url"], issue["ready"]) == ("Что почитать · 22 декабря", "Мой день", "https://telegra.ph/P1", True)
    assert [n["children"][0] for n in nodes if n["tag"] == "h3"] == ["Главная история", "Стоит времени", "Ещё почитать",
                                                                    "Журнал недели"]
    names = [n["children"][0]["children"][0] for n in nodes if n["tag"] == "h4"]
    assert names[:3] == ["История 0", "История 5", "История 8"]  # после главной — сначала другие темы
    more, magazine = [n["children"] for n in nodes if n["tag"] == "ul"]
    assert len(names) == 6 and len(more) == 3
    for number in range(9):  # каждая статья набора — ссылкой на оригинал, один раз
        assert text.count(f'"https://x.example/{number}"') == 1
    assert "Quanta · 20 декабря · ENG · 6 мин" in text
    assert [li["children"][0]["attrs"]["href"] for li in magazine] == ["https://telegra.ph/Premery", "https://telegra.ph/YAzyk"]


def test_public_page_has_no_city_or_user_id(digest):
    _profile, pages = digest
    reads_journal.ensure("4242")
    assert "Alkmaar" not in str(pages) and "4242" not in str(pages)


def test_same_day_is_edited_and_next_day_gets_its_own_page(digest, monkeypatch):
    _profile, pages = digest
    first = reads_journal.ensure("42")
    assert reads_journal.ensure("42")["url"] == first["url"] and len(pages) == 1  # то же содержание — без запросов
    monkeypatch.setattr(leisure_reads, "ranked", lambda *_a: [_story(1, "photo")])  # сменились темы
    assert reads_journal.ensure("42")["url"] == first["url"] and len(pages) == 2
    monkeypatch.setattr(reads_journal, "_today", lambda: date(2026, 12, 23))
    assert reads_journal.ensure("42")["url"] == "https://telegra.ph/P3"


def test_button_opens_yesterdays_issue_while_today_is_being_built(digest, monkeypatch):
    profile, _pages = digest
    monkeypatch.setattr(reads_journal, "article_url", _ARTICLE_URL)
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    started = []
    monkeypatch.setattr(util, "build_off_loop", lambda key, *_a: started.append(key))

    def button():
        return next(b for row in myday._day_menu_kb("42").inline_keyboard for b in row if "Статьи" in b.text)

    assert button().callback_data == "lz_reads" and len(started) == 1  # выпусков не было — соберётся по нажатию
    reads_journal.ensure("42")
    started.clear()
    assert button().url == "https://telegra.ph/P1" and started == []  # готово — сразу ссылка, без сборки
    profile[reads_journal.PROFILE_KEY]["date"] = "2026-12-21"
    assert button().url == "https://telegra.ph/P1" and len(started) == 1
    monkeypatch.setattr(vacation, "active", lambda _cid: True)
    assert "Статьи" not in str(myday._day_menu_kb("42"))


def test_no_page_shows_links_right_on_the_screen(digest, monkeypatch):
    """Telegraph молчит — на экране содержание со ссылками на оригиналы и «Назад» в «Мой день», а не сбой."""
    monkeypatch.setattr(telegraph, "create_page", lambda *_a, **_k: None)
    issue = reads_journal.ensure("42")
    assert issue["url"] == "" and not issue["ready"]
    msg = reads_journal.message("42", issue, True)
    assert "История 0 — Quanta · 20 декабря" in msg.text
    assert "https://x.example/0" in [entity.url for entity in msg.entities if entity.type == "text_link"]
    assert journal._BUTTONS["lz_reads"] == ("reads_journal", "m_myday")
    empty = reads_journal.message("42", {**issue, "items": []}, True)
    assert "ещё собираются" in empty.text


def test_silent_sources_are_not_asked_on_every_open(digest, monkeypatch):
    asked = []
    monkeypatch.setattr(leisure_reads, "build", lambda cid, *_a, **_k: asked.append(cid) or {})
    monkeypatch.setattr(leisure_reads, "ranked", lambda *_a: [])
    assert reads_journal.ensure("42")["items"] == [] and reads_journal.ensure("42")["url"] == ""
    assert asked == ["42"]


def test_yesterdays_issue_does_not_count_as_ready_in_the_warmup(digest, monkeypatch):
    monkeypatch.setattr(journal, "_NEXT", {})
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    monkeypatch.setattr(language_journal, "active", lambda _cid: False)
    for module, name in ((style_journal, "ensure"), (restaurants, "ensure"), (leisure_article, "ensure_article")):
        monkeypatch.setattr(module, name, lambda _cid: {"url": "https://telegra.ph/x"})
    monkeypatch.setattr(reads_journal, "ensure", lambda _cid: {"url": "https://telegra.ph/old", "ready": False})
    journal.warm("42")
    assert journal._NEXT[("reads", "42")] < journal._NEXT[("fashion", "42")] - 3600  # повтор через полчаса, не через шесть


def test_old_card_feed_buttons_open_my_day(monkeypatch):
    monkeypatch.setattr(vacation, "active", lambda _cid: False)
    for data in ("lz_reads_3", "lz_rdone_0_r1a2b3c4d", "lz_rskip_1", "lz_read_next"):
        assert bot_callbacks._legacy_alias(data, "42") == "m_myday"
    assert bot_callbacks._legacy_alias("lz_reads", "42") == "lz_reads"


def test_themes_screen_returns_to_day_settings():
    rows = leisure_ui.read_themes_screen((("science", "🔭 Наука и космос"),), ("science",), {}).reply_markup.inline_keyboard
    assert rows[-1][0].callback_data == "set_myday"


def test_every_article_has_its_cover_in_the_repo():
    folder = Path(__file__).parents[1] / "assets/articles"
    names = {f"fashion-{theme['key']}" for theme in style_journal.THEMES}
    names |= {f"food-{theme['key']}" for theme in restaurants.THEMES}
    names |= {f"language-{topic['key']}" for topic in language_journal.study()["topics"]}
    names |= {f"{kind}-{article_ui.turn(n)}" for kind in ("premieres", "reads") for n in range(4)}
    names.add("line")  # полоса между разделами — одна на все статьи
    assert names == {path.stem for path in folder.glob("*.png") if not path.stem.startswith("menu-")}
    assert config.COVERS_URL.endswith("/assets/articles")


def test_article_opens_with_cover_and_lead_and_says_what_is_next():
    topic = language_journal.study_topic(DAY)
    nodes = journal_ui.language_nodes(topic, topic["tips"], language_journal.books(DAY), language_journal.media(DAY),
                                      language_journal.theme(DAY), [], [], DAY, "Читать")
    assert [node["tag"] for node in nodes[:3]] == ["figure", "p", "h3"]  # обложка, вступление, раздел — без полосы между
    assert nodes[0]["children"][0]["attrs"]["src"] == f"{config.COVERS_URL}/language-{topic['key']}.png"
    assert nodes[-1] == {"tag": "aside", "children": ["Через неделю — «Читать»"]}
    quiz = next(node for node in nodes if node["tag"] == "ol")
    assert len(quiz["children"]) == 5 and not any(char in str(quiz) for char in "→")  # вопросы без ответов


def test_photo_carries_the_caption_and_text_stays_without_photo():
    with_photo = article_ui.card("https://img.example/a.jpg", "Имя", "https://a.example", "Quanta · 6 мин", "О чём.")
    assert [node["tag"] for node in with_photo] == ["figure", "h4", "p"]
    assert with_photo[0]["children"][1] == {"tag": "figcaption", "children": ["Quanta · 6 мин"]}
    without = article_ui.card("", "Имя", "", "Quanta · 6 мин", "О чём.")
    assert [node["tag"] for node in without] == ["h4", "p", "p"] and "Quanta · 6 мин" in str(without[1])


def test_pressing_the_button_turns_it_into_the_link(monkeypatch):
    called = []

    async def link_button(_bot, cid, _q, callback):
        called.append((cid, callback))

    monkeypatch.setattr(journal, "link_button", link_button)
    route = next(r for r in bot_callbacks.ROUTES if "lz_reads" in (r.keys if isinstance(r.keys, tuple) else (r.keys,)))
    ctx = type("C", (), {"bot": None, "cid": "42", "q": None, "data": "lz_reads"})()
    asyncio.run(route.handler(ctx))
    assert called == [("42", "lz_reads")]
