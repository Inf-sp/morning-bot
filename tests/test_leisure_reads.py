"""«Прочитать» в хабе Досуга: одна статья, темы по очереди, время чтения, «Другая статья»."""
import os
from datetime import date, datetime

import pytest

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import ai
import config
import leisure_reads
from ui import leisure as leisure_ui

_REAL_DECIDE = ai.decide  # conftest отключает Decisions API; здесь проверяется сам вызов


@pytest.fixture(autouse=True)
def _isolated_translations(monkeypatch):
    """Общий кэш переводов — свой у каждого теста; у статей есть картинка (иначе их не переводим)."""
    cache = {}
    real_load, real_mutate = leisure_reads.store._load, leisure_reads.store.mutate_kv

    def load(key, *args, **kwargs):
        return cache.get(key) if key == config.READS_RU_KEY else real_load(key, *args, **kwargs)

    def mutate_kv(key, change, *args, **kwargs):
        if key != config.READS_RU_KEY:
            return real_mutate(key, change, *args, **kwargs)
        cache[key], result = change(cache.get(key))
        return result

    monkeypatch.setattr(leisure_reads.store, "_load", load)
    monkeypatch.setattr(leisure_reads.store, "mutate_kv", mutate_kv)
    monkeypatch.setattr(leisure_reads, "_image", lambda _link, _summary="": "https://img.example/a.jpg")


def _profile(monkeypatch):
    profile = {}

    def mutate(_cid, change):
        updated = change(dict(profile))[0]
        profile.clear()
        profile.update(updated)

    monkeypatch.setattr(leisure_reads.store, "get_profile", lambda _cid: profile)
    monkeypatch.setattr(leisure_reads.store, "mutate_profile", mutate)
    return profile


def test_day_set_puts_todays_theme_first_by_interests_and_fresh_only(monkeypatch):
    profile = _profile(monkeypatch)
    now = datetime(2026, 10, 18, 3, tzinfo=config.TZ)
    monkeypatch.setattr(leisure_reads, "themes", lambda _cid: ("science", "design"))  # выбор в «Статьях»
    theme = leisure_reads.theme_of(now.date(), ("science", "design"))
    feeds = {
        "Quanta": [{"title": "How Black Holes Grow Up", "link": "https://q.example/bh", "summary": "space",
                    "date": "Fri, 16 Oct 2026 10:00:00 +0000", "source": "Quanta"},
                   {"title": "Old news", "link": "https://q.example/old", "summary": "",
                    "date": "Fri, 02 Oct 2026 10:00:00 +0000", "source": "Quanta"}],
        "Science News": [{"title": "Soil microbes", "link": "https://s.example/soil", "summary": "",
                          "date": "2026-10-17T09:00:00Z", "source": "Science News"}],
        "Colossal": [{"title": "Paper sculptures", "link": "https://c.example/paper", "summary": "sculpture",
                      "date": "2026-10-17T09:00:00Z", "source": "Colossal"}],
    }
    monkeypatch.setattr(leisure_reads, "_feed", lambda source, _url: feeds.get(source, []))
    monkeypatch.setattr(leisure_reads, "_minutes", lambda link: 6 if "bh" in link else None)
    monkeypatch.setattr(leisure_reads.ai, "llm_json", lambda *_a, **_k: {"items": [
        {"id": 0, "about": "Как сверхмассивные чёрные дыры набирают массу так быстро"}]})

    entry = leisure_reads.build("42", now)

    links = [item["link"] for item in entry["items"]]
    assert "https://q.example/old" not in links  # старше недели — нет
    first_theme = "science" if links[0].startswith(("https://q.", "https://s.")) else "design"
    assert first_theme == theme  # тема дня — первой
    if theme == "science":
        assert links[0] == "https://q.example/bh"  # по интересам (космос) — выше
    current = leisure_reads.current("42", now.date())
    assert current == entry["items"][0] and profile["hub_reads"]["seen"]
    assert leisure_reads.current("42", date(2026, 10, 19)) is None  # набор — только на свой день


def test_reading_time_counts_paragraph_words():
    page = "<html><nav>menu</nav>" + "<p>" + " ".join(["word"] * 1380) + "</p></html>"
    assert leisure_reads.minutes_of(page) == 6
    assert leisure_reads.minutes_of("<p>short</p>") is None


def test_reads_are_in_my_day_and_not_in_the_hub():
    msg = leisure_ui.leisure_today_screen([], library={"movies": 2, "artists": 1})
    assert "Прочитать" not in msg.text  # статьи — экраном «Статьи»
    import myday
    hub = [b.callback_data for row in leisure_ui.leisure_hub_kb().inline_keyboard for b in row]
    assert "lz_reads" not in hub
    assert "lz_reads" in [b.callback_data for row in myday._day_menu_kb().inline_keyboard for b in row]


def test_reads_are_a_circular_feed_most_interesting_first(monkeypatch):
    profile = _profile(monkeypatch)
    now = datetime(2026, 10, 18, 9, tzinfo=config.TZ)
    items = [{"title": f"Обычная история {n}", "original_title": f"Plain story {n}", "link": f"https://x.example/{n}",
              "source": "Colossal", "lang": "ENG", "summary": "", "about": "Обычная история",
              "image": f"https://img.example/{n}.jpg"} for n in range(3)]
    items.insert(2, {"title": "Чёрная дыра у квантовой галактики", "original_title": "A black hole near a quantum galaxy",
                     "link": "https://q.example/bh", "source": "Quanta", "lang": "ENG", "summary": "", "minutes": 6,
                     "about": "Чёрная дыра растёт быстрее моделей", "image": "https://img.example/bh.jpg"})
    # Без картинки или без перевода — не показываем.
    items.append({**items[0], "link": "https://x.example/noimg", "image": ""})
    items.append({**items[0], "link": "https://x.example/en", "title": "Plain story", "about": ""})
    profile["hub_reads"] = {"v": leisure_reads._VERSION, "date": "2026-10-18", "index": 0, "items": items}
    top = leisure_reads.top("42", now.date())
    assert [item["link"] for item in top] == ["https://q.example/bh", "https://x.example/0", "https://x.example/1"]
    feed = leisure_reads.ranked("42", now.date())
    assert len(feed) == 4 and feed[0]["link"] == "https://q.example/bh"  # лента — весь набор, интересные первыми
    msg = leisure_ui.reads_card(feed, 0)
    assert msg.text == ("📰 Чёрная дыра у квантовой галактики\n\nQuanta · ENG · 6 мин\n\n"
                        "Чёрная дыра растёт быстрее моделей.")
    assert [e.url for e in msg.entities if e.type == "text_link"][0] == "https://q.example/bh"
    rows = msg.reply_markup.inline_keyboard
    # первой строкой — «Ещё статья»; ключ ссылки — именно эта статья, а не позиция
    assert [b.callback_data for b in rows[0]] == [f"lz_rdone_0_{leisure_ui.card_ref('https://q.example/bh')}"]
    assert rows[0][0].text == "Ещё статья" and [b.callback_data for b in rows[-1]] == ["m_myday", "m_menu"]
    assert leisure_reads.top("42", date(2026, 10, 19)) == []


def test_old_day_set_is_rebuilt_with_a_teaser_and_the_same_articles(monkeypatch):
    profile = _profile(monkeypatch)
    now = datetime(2026, 10, 18, 9, tzinfo=config.TZ)
    profile["hub_reads"] = {"date": "2026-10-18", "index": 0, "seen": {"https://q.example/bh": "2026-10-18"},
                            "items": [{"title": "How Black Holes Grow Up", "link": "https://q.example/bh",
                                       "about": "Старое одно предложение"}]}  # версия 1
    item = {"title": "How Black Holes Grow Up", "link": "https://q.example/bh", "summary": "", "source": "Quanta",
            "date": "Sat, 17 Oct 2026 10:00:00 +0000"}
    monkeypatch.setattr(leisure_reads, "_feed", lambda source, _url: [item] if source == "Quanta" else [])
    prompts = []
    teaser = "Чёрные дыры росли быстрее, чем допускают модели. Новые наблюдения подсказывают почему."
    monkeypatch.setattr(leisure_reads.ai, "llm_json", lambda prompt, *_a, **_k: prompts.append(prompt) or {
        "items": [{"id": 0, "title": "Как растут чёрные дыры", "about": teaser}]})

    assert leisure_reads.current("42", now.date()) is None  # старый вид не показывается — хаб пересоберёт фоном
    entry = leisure_reads.build("42", now)

    assert "краткое содержание" in prompts[0] and "два-три коротких предложения" in prompts[0]
    assert entry["v"] == leisure_reads._VERSION and entry["items"][0]["link"] == "https://q.example/bh"  # та же статья, не «показанная»
    assert entry["items"][0]["about"] == teaser
    assert leisure_reads.build("42", now) is not None and len(prompts) == 1  # новый вид — без повторной сборки


def test_long_or_list_shaped_teaser_is_kept_not_dropped(monkeypatch):
    long_teaser = ("Платформа Ondesign показывает, как команды On — от архитекторов до стилистов — придумывают вещи "
                   "для спорта и города. Внутри — эскизы, споры и прототипы, которые обычно остаются за кадром. "
                   "Третье предложение уже лишнее и только растягивает анонс до неприличной длины, его не будет, "
                   "потому что два предложения — это всё, что помещается в блок «Прочитать». Четвёртое "
                   "предложение тоже лишнее, оно добавлено только для того, чтобы текст был заметно длиннее.")
    items = [{"title": "On’s new editorial platform", "link": "https://n.example/on", "summary": "Ondesign goes…"}]
    monkeypatch.setattr(leisure_reads.ai, "llm_json", lambda *_a, **_k: [{"id": "0", "about": long_teaser}])

    about = leisure_reads._texts_ru(items)["https://n.example/on"]["about"]

    assert len(long_teaser) > leisure_reads._ABOUT_MAX and len(about) <= leisure_reads._ABOUT_MAX
    assert about.endswith("«Прочитать».") and "Четвёртое" not in about  # до трёх предложений, не обрыв


def test_missing_teaser_is_filled_later_with_one_request(monkeypatch):
    profile = _profile(monkeypatch)
    now = datetime(2026, 10, 18, 12, tzinfo=config.TZ)
    profile["hub_reads"] = {"v": leisure_reads._VERSION, "date": "2026-10-18", "index": 0, "seen": {}, "items": [
        {"title": "On’s new editorial platform", "link": "https://n.example/on", "summary": "Ondesign goes…",
         "about": "", "image": "https://img.example/on.jpg"},
        {"title": "Как растут чёрные дыры", "link": "https://q.example/bh", "about": "Уже есть анонс.",
         "image": "https://img.example/bh.jpg"}]}
    asked = []
    monkeypatch.setattr(leisure_reads.ai, "llm_json", lambda prompt, *_a, **_k: asked.append(prompt) or {
        "items": [{"id": 0, "about": "Как команды On придумывают вещи для спорта и города."}]})

    entry = leisure_reads.build("42", now)

    assert [item["about"] for item in entry["items"]] == ["Как команды On придумывают вещи для спорта и города.",
                                                          "Уже есть анонс."]
    assert "On’s new editorial platform" in asked[0] and "Black Holes" not in asked[0]  # только статья без анонса
    for _ in range(5):
        leisure_reads.build("42", now)
    # Заголовок AI не перевёл — дописываем ещё, но не больше трёх попыток за день.
    assert len(asked) == leisure_reads._RU_TRIES


def test_article_preview_image_comes_from_og_image_or_feed_picture():
    page = '<html><head><meta property="og:image" content="https://img.example/a.jpg"></head></html>'
    assert leisure_reads.image_of(page) == "https://img.example/a.jpg"
    assert leisure_reads.image_of("", '<p><img src="https://img.example/b.png"></p>') == "https://img.example/b.png"
    assert leisure_reads.image_of('<meta property="og:image" content="http://insecure/a.jpg">') == ""


def test_reads_card_is_sent_as_photo_and_flips_in_place(monkeypatch):
    import asyncio
    import leisure_hub
    items = [{"title": f"Story {n}", "link": f"https://x.example/{n}", "source": "Colossal", "lang": "EN",
              "about": "История", "image": f"https://img.example/{n}.jpg"} for n in range(3)]
    monkeypatch.setattr(leisure_reads, "ranked", lambda _cid: items)
    shown = []

    async def show_card(_bot, _cid, msg, image, q=None):
        shown.append((msg.text, image))

    monkeypatch.setattr(leisure_hub, "_show_card", show_card)
    asyncio.run(leisure_hub.send_reads(None, "42", "4"))
    assert shown == [("📰 Story 1\n\nColossal · EN\n\nИстория.", "https://img.example/1.jpg")]  # 4 % 3


def test_reads_card_shows_publication_date_and_summary_from_article_text(monkeypatch):
    item = {"title": "The Incredible, Elegant DNA Repair System", "link": "https://q.example/dna", "source": "Quanta",
            "lang": "EN", "minutes": 8, "published": "2026-11-21",
            "about": "Клетки чинят разрывы ДНК сами. На этом и держится редактирование генов"}
    monkeypatch.setattr(leisure_ui, "local_today", lambda: date(2026, 11, 23))
    text = leisure_ui.reads_card([item]).text
    assert "Quanta · 21 ноября · EN · 8 мин" in text and text.endswith("редактирование генов.")
    assert "клетки" in leisure_reads.excerpt_of("<p>Cells repair broken DNA.</p><p>клетки</p>")
    prompts = []
    monkeypatch.setattr(leisure_reads.ai, "llm_json", lambda prompt, *_a, **_k: prompts.append(prompt) or {})
    leisure_reads._texts_ru([{"title": "T", "link": "https://x", "summary": "", "text": "Cells repair broken DNA."}])
    assert "Cells repair broken DNA." in prompts[0]


def test_titles_are_russian_with_source_language_and_themes_are_chosen(monkeypatch):
    profile = _profile(monkeypatch)
    now = datetime(2026, 10, 18, 9, tzinfo=config.TZ)
    chosen = {"themes": ("lgbt",)}
    monkeypatch.setattr(leisure_reads, "themes", lambda _cid: chosen["themes"])
    item = {"title": "Queer history of Amsterdam", "link": "https://e.example/q", "summary": "", "source": "Expreszo",
            "date": "Sat, 17 Oct 2026 10:00:00 +0000"}
    monkeypatch.setattr(leisure_reads, "_feed", lambda source, _url: [item] if source == "Expreszo" else [])
    monkeypatch.setattr(leisure_reads.ai, "llm_json", lambda *_a, **_k: {"items": [
        {"id": 0, "title": "Квир-история Амстердама", "about": "Как город стал столицей прайдов."}]})
    entry = leisure_reads.build("42", now)
    article = entry["items"][0]
    assert (article["title"], article["original_title"], article["lang"]) == (
        "Квир-история Амстердама", "Queer history of Amsterdam", "NL")
    assert leisure_reads.lang_label("It's Nice That") == "ENG"
    chosen["themes"] = ("science",)  # сменил темы — набор дня собирается заново
    assert leisure_reads.top("42", now.date()) == []
    card = leisure_ui.reads_card([{**article, "published": "2026-10-17"}]).text
    assert card.startswith("📰 Квир-история Амстердама\n\nExpreszo · 17 октября · NL")


def test_translations_go_in_small_batches_so_a_long_answer_is_not_cut(monkeypatch):
    calls = []

    def llm(prompt, *_a, **_k):
        count = prompt.count('"title": "T')
        calls.append(count)
        return {"items": [{"id": i, "title": "Заголовок", "about": "Краткое содержание."} for i in range(count)]}

    monkeypatch.setattr(leisure_reads.ai, "llm_json", llm)
    items = [{"title": f"T{i}", "link": f"https://a/{i}", "summary": "", "text": ""} for i in range(12)]
    texts = leisure_reads._texts_ru(items)
    assert calls == [5, 5, 2] and len(texts) == 12


def test_themes_screen_lists_sources_of_chosen_themes_and_old_profiles_keep_three_themes(monkeypatch):
    import settings as user_settings
    monkeypatch.setattr(user_settings, "get", lambda *_a: None)
    assert leisure_reads.themes("42") == ("science", "design", "lgbt")  # не все девять — набор не тяжелеет
    assert [leisure_reads.per_theme(n) for n in (3, 5, 9)] == [5, 3, 2]
    sources = {theme: [name for name, _url in feeds] for theme, feeds in leisure_reads.SOURCES.items()}
    msg = leisure_ui.read_themes_screen(tuple(leisure_reads.THEME_LABELS.items()), ("ux",), sources)
    assert "UI/UX и продукт: Nielsen Norman Group · Smashing Magazine · UX Collective" in msg.text
    assert "Наука" not in msg.text  # источники — только выбранных тем
    rows = msg.reply_markup.inline_keyboard
    assert len(rows[0]) == 2 and rows[0][0].callback_data == "lz_rt_science"


def test_announcements_are_not_shown_and_read_articles_leave_the_feed(monkeypatch):
    profile = _profile(monkeypatch)
    today = datetime.now(config.TZ).date()
    base = {"image": "https://img/x.jpg", "about": "Краткое содержание.", "source": "Quanta"}
    items = [{**base, "title": "Как растут чёрные дыры", "original_title": "How black holes grow", "link": "https://a"},
             {**base, "title": "UX-конференция марта объявлена", "original_title": "UX Conference March Announced",
              "link": "https://b"},
             {**base, "title": "Курс по типографике", "original_title": "Typography class", "link": "https://c",
              "ad": True},
             {**base, "title": "Почему мы спим", "original_title": "Why we sleep", "link": "https://d"}]
    profile["hub_reads"] = {"v": leisure_reads._VERSION, "date": today.isoformat(),
                            "themes": list(leisure_reads.themes("42")), "items": items}
    assert [item["link"] for item in leisure_reads.ranked("42")] == ["https://a", "https://d"]  # без объявлений
    leisure_reads.mark_read("42", "https://a")
    assert [item["link"] for item in leisure_reads.ranked("42")] == ["https://d"]
    assert not leisure_reads.all_read("42")
    leisure_reads.mark_read("42", "https://d")
    assert leisure_reads.ranked("42") == [] and leisure_reads.all_read("42")
    assert "прочитаны" in leisure_ui.reads_card([], done=True).text


def test_recipes_are_not_articles_and_discoveries_rank_higher():
    assert leisure_reads.is_announcement({"original_title": "23 Best Pasta Recipes for Fall"})
    assert leisure_reads.is_announcement({"original_title": "How to Make Perfect Sourdough"})
    assert not leisure_reads.is_announcement({"original_title": "Scientists discover how bees count"})
    found = {"title": "Scientists discover a new state of matter", "summary": ""}
    plain = {"title": "A quiet walk in the park", "summary": ""}
    assert leisure_reads._score(found, "science") > leisure_reads._score(plain, "science")


def test_photo_galleries_are_not_articles():
    for title in ("Photographs of the day", "The week in wildlife – in pictures", "Фотографии дня"):
        assert leisure_reads.is_announcement({"original_title": title, "title": title})
    assert not leisure_reads.is_announcement({"original_title": "How black holes grow", "title": "Как растут дыры"})


def test_political_articles_are_skipped():
    for title in ("Trump signs new tariffs", "Election results in the Netherlands", "Kabinet valt over asielbeleid",
                  "Почему война меняет кино"):
        assert leisure_reads.is_announcement({"original_title": title, "title": title}), title
    for title in ("A warm welcome to the new Bauhaus museum", "Award-winning photographer on light",
                  "How the brain stores memories"):
        assert not leisure_reads.is_announcement({"original_title": title, "title": title}), title
    for title in ("Cabinet design by Studio X", "Democratizing type design"):  # дизайн — не политика
        assert not leisure_reads.is_political({"title": title}), title


def test_every_article_theme_has_label_interests_and_https_sources():
    import leisure_reads as reads
    for theme in reads._THEMES:
        assert reads.THEME_LABELS[theme] and reads._INTERESTS[theme], theme
        assert reads.SOURCES[theme] and all(url.startswith("https://") for _name, url in reads.SOURCES[theme]), theme
    names = {theme: {name for name, _url in sources} for theme, sources in reads.SOURCES.items()}
    assert {"MIT Technology Review", "Undark", "Nautilus"} <= names["science"] and "IGNANT" in names["design"]
    assert "BPS Research Digest" in names["mind"] and "Gastro Obscura" in names["food"]
    assert {"De Correspondent", "Follow the Money"} <= names["nl"] and reads._SOURCE_LANG["Follow the Money"] == "NL"
    assert {"Autostraddle", "LGBTQ Nation", "GCN", "Out Magazine", "Advocate"} <= names["lgbt"]
    assert names["places"] == {"Atlas Obscura", "Smithsonian Magazine"} and names["nature"] == {"Mongabay"}


def test_decisions_drop_non_articles_and_rank_by_interest(monkeypatch):
    pools = [("science", [{"title": "Webinar: register now", "summary": ""},
                          {"title": "Black holes merge", "summary": ""},
                          {"title": "Quantum clock", "summary": ""}])]
    calls = []

    def decide(text, questions, budget_seconds=8):
        calls.append((text, questions))
        return {"i0_skip": {"choice": "yes", "confidence": 0.9}, "i1_skip": {"choice": "no", "confidence": 0.9},
                "i2_skip": {"choice": "yes", "confidence": 0.4},  # неуверенно — остаётся
                "i0_interest": {"choice": 0.9, "confidence": 1}, "i1_interest": {"choice": 0.3, "confidence": 1},
                "i2_interest": {"choice": 0.8, "confidence": 1}}

    monkeypatch.setattr(leisure_reads.ai, "decide", decide)
    assert leisure_reads._decided(pools, 2) == [("science", [pools[0][1][2], pools[0][1][1]])]
    assert len(calls) == 1 and calls[0][1]["i0_skip"]["type"] == "noul"  # один запрос на все статьи
    assert calls[0][1]["i1_interest"]["type"] == "score"


def test_without_decisions_reads_keep_own_order():
    pools = [("science", [{"title": "A"}, {"title": "B"}, {"title": "C"}]), ("design", [])]
    assert leisure_reads._decided(pools, 2) == [("science", [{"title": "A"}, {"title": "B"}]), ("design", [])]


def test_decision_answers_accept_dict_or_list():
    import ai
    assert ai.decision_answers({"answers": {"a": {"choice": "YES", "confidence": "0.8"}}}) == {
        "a": {"choice": "yes", "confidence": 0.8}}
    assert ai.decision_answers({"answers": [{"question": "b", "answer": "0.6"}, {"name": "c"}]}) == {
        "b": {"choice": 0.6, "confidence": 1.0}}
    assert ai.decision_answers({"error": "x"}) == {} and ai.decision_answers(None) == {}


def test_decide_posts_one_request_and_pauses_after_404(monkeypatch):
    sent = []

    class Response:
        def __init__(self, status, body):
            self.status_code, self.ok, self._body = status, status < 400, body

        def json(self):
            return self._body

    replies = [Response(200, {"answers": {"x": {"choice": "no", "confidence": 0.9}}}), Response(404, {})]
    monkeypatch.setattr(ai.requests, "post", lambda url, headers, json, timeout: sent.append((url, json)) or replies.pop(0))
    monkeypatch.setattr(ai.config, "GEMINI_API_KEY", "test-key")  # не полагаемся на окружение других тестов
    monkeypatch.setattr(ai.config, "GEMINI_DECISION_MODEL", "gemini-decision-1")
    monkeypatch.setattr(ai, "_DECISIONS_OFF_UNTIL", {"ts": 0.0})
    questions = {"x": {"type": "noul", "instructions": "Is it?"}}
    assert _REAL_DECIDE("text", questions) == {"x": {"choice": "no", "confidence": 0.9}}
    assert sent[0][0].endswith("/v1beta/decisions") and sent[0][1]["model"] == "gemini-decision-1"
    assert _REAL_DECIDE("text", questions) is None  # 404 — схема не та
    assert _REAL_DECIDE("text", questions) is None and len(sent) == 2  # сутки без запросов


def test_next_article_marks_current_read_and_says_when_all_are_read(monkeypatch):
    import asyncio
    import leisure_hub
    profile = _profile(monkeypatch)
    today = datetime.now(config.TZ).date()
    base = {"image": "https://img/x.jpg", "about": "Краткое содержание.", "source": "Quanta"}
    items = [{**base, "title": "Первая", "original_title": "First", "link": "https://a"},
             {**base, "title": "Вторая", "original_title": "Second", "link": "https://b"}]
    profile["hub_reads"] = {"v": leisure_reads._VERSION, "date": today.isoformat(),
                            "themes": list(leisure_reads.themes("42")), "items": items}
    shown = []

    async def show(_bot, _cid, msg, _image, _q=None):
        shown.append(msg.text)

    monkeypatch.setattr(leisure_hub, "_show_card", show)
    monkeypatch.setattr(leisure_reads, "build", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no build")))
    from ui import leisure as leisure_ui
    notices = []

    async def notice(_bot, _cid, text, **_k):
        notices.append(text)
    import ack
    monkeypatch.setattr(ack, "notice", notice)
    first, second = (item["link"] for item in leisure_reads.ranked("42"))
    asyncio.run(leisure_hub.read_done(None, "42", "0"))  # старая кнопка без ключа — ничего не отмечаем
    assert notices and "read" not in profile["hub_reads"]
    asyncio.run(leisure_hub.read_done(None, "42", f"1_{leisure_ui.card_ref(first)}"))  # позиция сдвинулась
    assert first in profile["hub_reads"]["read"] and len(leisure_reads.ranked("42")) == 1
    asyncio.run(leisure_hub.read_done(None, "42", f"0_{leisure_ui.card_ref(second)}"))
    assert "Все статьи на сегодня прочитаны" in shown[-1]


def test_translation_is_shared_between_users_and_skips_articles_without_image(monkeypatch):
    asked = []
    monkeypatch.setattr(leisure_reads.ai, "llm_json", lambda prompt, *_a, **_k: asked.append(prompt) or {
        "items": [{"id": 0, "title": "Как растут чёрные дыры", "about": "Они растут быстрее моделей."}]})
    item = {"title": "How Black Holes Grow Up", "link": "https://q.example/bh", "summary": ""}

    first = leisure_reads._texts_ru([item])
    second = leisure_reads._texts_ru([item])  # другой пользователь, та же статья — из общего кэша

    assert first == second and first["https://q.example/bh"]["title"] == "Как растут чёрные дыры"
    assert len(asked) == 1
    assert not leisure_reads._worth_translating({**item, "image": ""})  # без картинки статью не покажем
    assert not leisure_reads._worth_translating({"title": "Register now for our webinar",
                                                 "image": "https://img.example/a.jpg"})
    assert leisure_reads._worth_translating({**item, "image": "https://img.example/a.jpg"})
