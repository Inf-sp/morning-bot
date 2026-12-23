import os

import pytest

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.pop("INVOCATION_ID", None)  # раннер GitHub сам запущен из systemd: бот принял бы его за прод без базы


@pytest.fixture(autouse=True)
def _reset_ai_breaker():
    """Пауза провайдеров живёт в памяти процесса — не даём ей перетекать между тестами."""
    import provider_runtime

    provider_runtime._ai_breaker.clear()
    yield
    provider_runtime._ai_breaker.clear()


@pytest.fixture(autouse=True)
def _no_concert_notes_ai(monkeypatch):
    """Фразы об артистах концертов в тестах не запрашиваются у AI; нужный тест вернёт настоящую."""
    import leisure_concerts

    async def no_notes(_names):
        return {}

    monkeypatch.setattr(leisure_concerts, "artist_notes", no_notes)
    yield


@pytest.fixture(autouse=True)
def _no_country_network(monkeypatch):
    """Таблица стран, MusicBrainz и Wikidata в тестах не запрашиваются."""
    import countries

    monkeypatch.setattr(countries, "_table", lambda: {})
    monkeypatch.setattr(countries, "artist_label", lambda _name, fetch=True: "")
    monkeypatch.setattr(countries, "artist_years", lambda _name, fetch=True: "")
    monkeypatch.setattr(countries, "artist_latest_album", lambda _name, fetch=True: {})
    monkeypatch.setattr(countries, "artist_fans", lambda _name, fetch=True: None)
    monkeypatch.setattr(countries, "artist_photo", lambda _name, fetch=True: "")
    monkeypatch.setattr(countries, "artist_summary", lambda _name, fetch=True: "")
    monkeypatch.setattr(countries, "title_info", lambda *_a, **_k: {})
    yield


@pytest.fixture(autouse=True)
def _no_deezer(monkeypatch):
    """Резервные чарты Deezer в тестах не запрашиваются."""
    import apple_music

    monkeypatch.setattr(apple_music, "_deezer_releases", lambda *_a: [])
    monkeypatch.setattr(apple_music, "top_tracks", lambda *_a, **_k: [])
    yield


@pytest.fixture(autouse=True)
def _no_open_meteo(monkeypatch):
    """Резервная погода Open-Meteo в тестах не запрашивается — как будто тоже недоступна."""
    import weather_provider

    monkeypatch.setattr(weather_provider, "_fetch_open_meteo",
                        lambda *_a: (_ for _ in ()).throw(ConnectionError("no network in tests")))
    yield


@pytest.fixture(autouse=True)
def _no_local_events_search(monkeypatch):
    """Веб-поиск местных событий в тестах не выполняется."""
    import local_events

    monkeypatch.setattr(local_events, "_search", lambda *_a, **_k: [])
    yield


@pytest.fixture(autouse=True)
def _no_wikidata_network(monkeypatch):
    """Wikidata в тестах не вызывается по сети; нужный тест подменяет lookup сам."""
    import wikidata_books

    monkeypatch.setattr(wikidata_books, "_get", lambda _params: (_ for _ in ()).throw(
        wikidata_books._Unavailable()))
    yield


@pytest.fixture(autouse=True)
def _no_rss_reads(monkeypatch):
    """Ленты статей «Прочитать» в тестах не запрашиваются; нужный тест подставит свои."""
    import leisure_reads

    monkeypatch.setattr(leisure_reads, "_feed", lambda _source, _url: [])
    monkeypatch.setattr(leisure_reads, "_minutes", lambda _link: None)
    monkeypatch.setattr(leisure_reads, "_image", lambda _link, _summary="": "")
    monkeypatch.setattr(leisure_reads, "_excerpt", lambda _link: "")
    import local_events
    monkeypatch.setattr(local_events, "_page_html", lambda _url: "")
    import countries
    monkeypatch.setattr(countries, "wiki_image", lambda _query, fetch=True: "")
    monkeypatch.setattr(countries, "stock_photo", lambda _topic, fetch=True: "")
    import meteoalarm
    import cbs
    monkeypatch.setattr(meteoalarm, "_feed", lambda _cc: [])  # предупреждения KNMI — без сети
    monkeypatch.setattr(cbs, "_get", lambda _path: None)
    yield


@pytest.fixture(autouse=True)
def _no_trip_facts_ai(monkeypatch):
    """Факты дня поездки (кухня, язык, культура) в тестах не запрашиваются у AI; нужный тест вернёт настоящие."""
    import vacation

    monkeypatch.setattr(vacation, "trip_facts", lambda _cid, _topic: [])
    monkeypatch.setattr(vacation, "trip_dishes", lambda _cid: [])  # запас блюд поездки — тоже без AI
    monkeypatch.setattr(vacation, "eating_out_line", lambda _cid, today=None: "")  # чаевые и курс — без сети
    monkeypatch.setattr(vacation, "food_tips", lambda _cid: {})  # средний чек и часы еды — без AI
    monkeypatch.setattr(vacation, "travel_phrases", lambda _cid: [])  # ходовые фразы поездки — без AI
    monkeypatch.setattr(vacation, "travel_words", lambda _cid: [])  # слова для тренировки — без AI
    monkeypatch.setattr(vacation, "local_tz", lambda _cid: vacation.config.TZ)  # часовой пояс места — без сети
    import weather_provider
    monkeypatch.setattr(weather_provider, "week_hourly", lambda *_a: {})  # часы недели Open-Meteo — без сети
    monkeypatch.setattr(vacation, "country_brief", lambda _cid, fetch=True: {})  # справка Досуга — без AI
    monkeypatch.setattr(vacation, "trip_activities", lambda _cid, fetch=True: {})  # развлечения поездки — без AI
    import wardrobe_suitcase
    monkeypatch.setattr(wardrobe_suitcase, "_sync_today", lambda _cid, looks, _saved: looks)  # погода сегодня — без сети
    yield


@pytest.fixture(autouse=True)
def _everyone_recently_active(monkeypatch):
    """Ночной прогрев в тестах идёт всем пользователям; фильтр по активности проверяет свой тест."""
    import tracking
    monkeypatch.setattr(tracking, "recently_active", lambda cids, _days, now=None: list(cids))


@pytest.fixture(autouse=True)
def _no_gemini_decisions(monkeypatch):
    """Gemini Decisions API в тестах не вызывается: сценарии идут по своим правилам; нужный тест подставит ответ."""
    import ai
    monkeypatch.setattr(ai, "decide", lambda *_a, **_k: None)
    yield


@pytest.fixture(autouse=True)
def _no_city_news(monkeypatch):
    """«Новое в городе» после смены города в тестах не ищется в сети; свой тест вызывает city_news напрямую."""
    import city_news

    monkeypatch.setattr(city_news, "kick_off", lambda _bot, _cid: None)
    yield


@pytest.fixture(autouse=True)
def _no_sky_network(monkeypatch):
    """Прогноз Kp NOAA в тестах не запрашивается; свой тест подставит ответ."""
    import sky

    monkeypatch.setattr(sky, "_download", lambda: (_ for _ in ()).throw(ConnectionError("no network in tests")))
    yield


@pytest.fixture(autouse=True)
def _no_premiere_article_build(monkeypatch):
    """Хаб Досуга в тестах не собирает статью «Премьеры» фоном; свой тест вернёт настоящую функцию."""
    import leisure_article

    monkeypatch.setattr(leisure_article, "hub_url", lambda _cid: "")
    yield


@pytest.fixture(autouse=True)
def _no_restaurants_network(monkeypatch):
    """«Лучшие рестораны» в тестах не ищутся по сети и не собираются фоном; свой тест вернёт настоящие функции."""
    import restaurants

    monkeypatch.setattr(restaurants, "_collect",
                        lambda *_a: (_ for _ in ()).throw(ConnectionError("no network in tests")))
    monkeypatch.setattr(restaurants, "kick", lambda _cid: None)
    monkeypatch.setattr(restaurants, "theme", lambda _day=None: restaurants.THEMES[0])  # тема недели — не от даты
    yield


@pytest.fixture(autouse=True)
def _no_telegraph_waits(monkeypatch):
    """Паузы между страницами Telegraph в тестах не ждём."""
    import telegraph

    monkeypatch.setattr(telegraph, "_sleep", lambda _seconds: None)
    yield


@pytest.fixture(autouse=True)
def _no_style_journal_build(monkeypatch):
    """Гардероб в тестах не собирает «Моду недели» фоном; свой тест вернёт настоящую функцию."""
    import style_journal

    monkeypatch.setattr(style_journal, "article_url", lambda _cid: "")
    yield


@pytest.fixture(autouse=True)
def _no_reads_journal_build(monkeypatch):
    """«Мой день» в тестах не собирает дайджест «Статьи» фоном; свой тест вернёт настоящую функцию."""
    import reads_journal

    monkeypatch.setattr(reads_journal, "article_url", lambda _cid: "")
    yield


@pytest.fixture(autouse=True)
def _no_language_journal_build(monkeypatch):
    """Обучение в тестах не собирает статью о языке фоном; свой тест вернёт настоящую функцию."""
    import language_journal

    monkeypatch.setattr(language_journal, "article_url", lambda _cid: "")
    yield


@pytest.fixture(autouse=True)
def _no_country_events_search(monkeypatch):
    """События страны для статей журнала в тестах не ищутся; свой тест вернёт настоящую функцию."""
    import journal_events

    monkeypatch.setattr(journal_events, "_country_events", lambda *_a: ([], True))
    yield


@pytest.fixture(autouse=True)
def _no_city_intro_network(monkeypatch):
    """Статья Википедии для карточки города в тестах не запрашивается; свой тест подставит текст."""
    import city_intro

    import wikidata_books

    monkeypatch.setattr(city_intro, "_wiki", lambda *_a: (_ for _ in ()).throw(ConnectionError("no network in tests")))
    monkeypatch.setattr(wikidata_books, "golden_hour_photo",
                        lambda *_a: (_ for _ in ()).throw(ConnectionError("no network in tests")))
    yield


@pytest.fixture(autouse=True)
def _no_day_build_after_city(monkeypatch):
    """«Мой день» после смены города в тестах фоном не собирается (сеть, кэши); свой тест подставит запись."""
    import weather_location

    monkeypatch.setattr(weather_location, "_build_day_later", lambda *_a, **_k: None)
    yield


@pytest.fixture(autouse=True)
def _no_network_at_all(monkeypatch):
    """Последний рубеж: любой HTTP-запрос через requests в тестах — сразу ConnectionError, без выхода в сеть.
    Подмены `requests.get` и функций модулей в тестах работают как раньше; забытая подмена не ходит наружу,
    а идёт по ветке «сервис недоступен»."""
    import requests

    def blocked(_self, method, url, *_a, **_k):
        raise requests.ConnectionError(f"no network in tests: {method} {str(url).split('?')[0]}")

    monkeypatch.setattr(requests.Session, "request", blocked)
    yield
