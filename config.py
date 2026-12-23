import logging
import os
from pathlib import Path
from zoneinfo import ZoneInfo

_HERE = Path(__file__).parent

# --- Keys ---
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
WEATHER_API_KEY = os.environ.get("WEATHER_API_KEY", "")


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_bool(name, default=False):
    value = str(os.environ.get(name, "" if not default else "1")).strip().casefold()
    return value in {"1", "true", "yes", "on"}


def _env_first(*names, default=""):
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return default


# Потоки для блокирующих задач (to_thread: сеть, ИИ, SQLite). По умолчанию Python берёт CPU + 4 — на VM это 5–6,
# и фоновые разборы премьер занимали их все: кнопки ждали очереди.
THREAD_POOL_SIZE = _env_int("THREAD_POOL_SIZE", 32)
WEATHER_FREE_DAILY_LIMIT = _env_int("WEATHER_FREE_DAILY_LIMIT", 1000)
WEATHER_HARD_DAILY_LIMIT = _env_int("WEATHER_HARD_DAILY_LIMIT", WEATHER_FREE_DAILY_LIMIT)
# Бесплатные лимиты внешних API: (период, единица, лимит). При 80% — предупреждение в админке, с 95% бот сам
# переходит на резерв (кэш, другой источник), чтобы пользователь не увидел «лимит исчерпан». Переопределяются
# env: API_LIMIT_YOUTUBE=10000.
API_FREE_LIMITS = {
    "youtube": ("day", "units", _env_int("API_LIMIT_YOUTUBE", 10000)),  # search — 100 единиц, videos.list — 1
    # «success» — только принятые запросы: отказ (неверный ключ, 429) лимит у сервиса не тратит.
    "ticketmaster": ("day", "success", _env_int("API_LIMIT_TICKETMASTER", 5000)),
    "spoonacular": ("day", "success", _env_int("API_LIMIT_SPOONACULAR", 150)),
    "serpapi": ("month", "success", _env_int("API_LIMIT_SERPAPI", 100)),
    "openweather": ("day", "requests", WEATHER_HARD_DAILY_LIMIT),
    # Бесплатные модели OpenRouter: дневной лимит проверка ключа читает сама (free_model_daily_requests.limit);
    # по умолчанию — 50.
    "openrouter": ("day", "success", _env_int("API_LIMIT_OPENROUTER", 50)),
}
OPENROUTER_PAID_DAILY_LIMIT = _env_int("OPENROUTER_PAID_DAILY_LIMIT", 1000)
# Доля дневного лимита OpenRouter для фона (прогрев, рассылки); остальное — резерв для нажатий.
OPENROUTER_BACKGROUND_SHARE = min(100, max(0, _env_int("OPENROUTER_BACKGROUND_PERCENT", 70))) / 100
API_LIMIT_WARN_SHARE = 0.8
CBS_FACTS_KEY = "cbs_facts.json"  # {город: {v, ts, facts[]}} — город в цифрах из CBS, месяц
CITY_STATS_KEY = "city_stats.json"  # {город|CC: {v, ts, facts[]}} — Eurostat, World Bank, воздух за месяц; неделя
EVENT_NOTES_KEY = "event_notes.json"  # {название|дата: {ts, value}} — короткое описание события для «Событий», месяц
# Автобусы у вокзала: остановки со словом в названии (Station Alkmaar и Station Alkmaar Noord — обе).
CUISINE_FACTS_KEY = "cuisine_facts.json"  # {кухня: {v, facts[]}} — факты о кухне сверх базы data/cuisine_facts.json
DISH_HOW_KEY = "dish_how.json"  # {ключ блюда: короткое приготовление} — запасным блюдам меню дня (ночной прогрев)
DISH_FACT_KEY = "dish_facts.json"  # {ключ блюда: факт о блюде} — под заголовком Кухни про блюдо дня (ИИ раз, навсегда)
ADMIN_ALERTS_KEY = "admin_alerts.json"  # {сервис: дата} — что уже сообщено админу сегодня (одно сообщение на сервис в день)
API_LIMIT_RESERVE_SHARE = 0.95
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"
GEMINI_DAILY_LIMIT = _env_int("GEMINI_DAILY_LIMIT", 0)
# Gemini Decisions API (пилот на «Статьях»): модель структурированных решений; пусто — пилот выключен.
GEMINI_DECISION_MODEL = os.environ.get("GEMINI_DECISION_MODEL", "gemini-decision-1").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_SIMPLE_MODEL = os.environ.get("GROQ_SIMPLE_MODEL", "openai/gpt-oss-20b").strip() or "openai/gpt-oss-20b"
GROQ_STANDARD_MODEL = os.environ.get("GROQ_STANDARD_MODEL", "qwen/qwen3.8-27b").strip() or "qwen/qwen3.8-27b"
GROQ_COMPLEX_MODEL = os.environ.get("GROQ_COMPLEX_MODEL", "openai/gpt-oss-120b").strip() or "openai/gpt-oss-120b"
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "").strip()
LANGUAGETOOL_API_URL = os.environ.get(
    "LANGUAGETOOL_API_URL", "https://api.languagetool.org/v2",
).strip().rstrip("/")
SPOONACULAR_API_KEY = os.environ.get("SPOONACULAR_API_KEY", "").strip()
THEMEALDB_API_KEY = os.environ.get("THEMEALDB_API_KEY", "1").strip() or "1"
CF_API_TOKEN = _env_first("CLOUDFLARE_API_TOKEN", "CF_API_TOKEN")
CF_ACCOUNT_ID = _env_first("CLOUDFLARE_ACCOUNT_ID", "CF_ACCOUNT_ID")
# Резерв Cloudflare — быстрая чат-модель без «размышлений»: gpt-oss на Workers AI думает дольше лимита времени
# резерва (4 с) и отвечает в другом формате. Переопределяется CLOUDFLARE_MODEL.
# Cloudflare — резерв: лёгкая модель, бесплатный дневной запас (~10 000 «нейронов») хватает на много ответов,
# а не на пару десятков, как у 70B. Другую модель — через CLOUDFLARE_MODEL в env.
CF_MODEL = (os.environ.get("CLOUDFLARE_MODEL", "@cf/meta/llama-3.1-8b-instruct-fast").strip()
            or "@cf/meta/llama-3.1-8b-instruct-fast")
CHAT_ID = os.environ.get("CHAT_ID", "")
DATABASE_PATH = os.environ.get("DATABASE_PATH", "").strip()  # SQLite-файл KV на VM
BACKUP_DIR = os.environ.get("BACKUP_DIR", "/var/backups/morning-bot")  # ежедневные копии базы на VM
# Старая PostgreSQL: нужна только скрипту tools/migrate_to_sqlite.py.
DATABASE_URL = os.environ.get("DATABASE_URL", "")
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip().strip("\"'")  # пробел, перевод строки или кавычки из env — не часть ключа
# GitHub Models: токен GitHub с правом models:read.
GITHUB_API_KEY = os.environ.get("GITHUB_API_KEY", "").strip()
GITHUB_MODEL = os.environ.get("GITHUB_MODEL", "openai/gpt-4.1-mini").strip() or "openai/gpt-4.1-mini"
OPENROUTER_FREE_ROUTER = "openrouter/free"  # случайная бесплатная модель


def openrouter_free_models(names) -> tuple:
    """Только бесплатные модели: платная в этом списке списала бы деньги со счёта молча. Пусто — общий роутер."""
    names = list(dict.fromkeys(name.strip() for name in names if name and name.strip()))
    paid = [name for name in names if name != OPENROUTER_FREE_ROUTER and not name.endswith(":free")]
    if paid:
        logging.getLogger("config").warning("OpenRouter: платные модели пропущены: %s", ", ".join(paid))
    return tuple(name for name in names if name not in paid) or (OPENROUTER_FREE_ROUTER,)


OPENROUTER_MODELS = openrouter_free_models([
    os.environ.get("OPENROUTER_MODEL", ""), *os.environ.get("OPENROUTER_MODELS", "").split(",")])
OPENROUTER_MODEL = OPENROUTER_MODELS[0]
TICKETMASTER_API_KEY = os.environ.get("TICKETMASTER_API_KEY", "")
NS_API_KEY = os.environ.get("NS_API_KEY", "").strip()  # сбои поездов NS
# Публикации авиадилов (ошибочные тарифы, распродажи): «Название|RSS-URL» через запятую.
FLIGHT_DEAL_FEEDS = [
    tuple(part.strip() for part in item.split("|", 1))
    for item in os.environ.get(
        "FLIGHT_DEAL_FEEDS",
        "Secret Flying|https://www.secretflying.com/feed/,Fly4free|https://www.fly4free.com/feed/",
    ).split(",")
    if "|" in item and item.split("|", 1)[1].strip()
]
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "")
TAVILY_API_KEY = os.environ.get("TAVILY_API_KEY", "")
FIRECRAWL_API_KEY = os.environ.get("FIRECRAWL_API_KEY", "")
PEXELS_API_KEY = os.environ.get("PEXELS_API_KEY", "")
UNSPLASH_ACCESS_KEY = os.environ.get("UNSPLASH_ACCESS_KEY", "")
SERP_API_KEY = os.environ.get("SERP_API_KEY", "").strip()
ADMIN_CHAT_ID = os.environ.get("ADMIN_CHAT_ID") or CHAT_ID
# Сайт «DM | Daily Manager» (web/, docs/site.md): без SITE_SECRET ничего не отправляется и пункта в меню команд нет.
SITE_URL = os.environ.get("SITE_URL", "https://dm.inf-sp.workers.dev").strip().rstrip("/")
SITE_SECRET = os.environ.get("SITE_SECRET", "").strip()
# Classic Telegram messages keep the same readable text size on every client.
# Rich Messages remain an opt-in compatibility experiment.
TELEGRAM_RICH_MESSAGES = _env_bool("TELEGRAM_RICH_MESSAGES", False)


def _read_text_file(path, default=""):
    try:
        return (_HERE / path).read_text(encoding="utf-8").strip()
    except Exception:
        return default


APP_VERSION = os.environ.get("APP_VERSION", "").strip() or _read_text_file("VERSION")

API_USAGE_KEY = "api_usage.json"
AI_MODULE_USAGE_KEY = "ai_module_usage.json"
GRAMMAR_CARDS_KEY = "grammar_cards.json"  # {id темы: {v, meaning, intro, usage[{when, form, example}]}}
SERVICE_MONITOR_KEY = "service_monitor.json"

TZ = ZoneInfo("Europe/Amsterdam")

# --- Storage keys ---
TRANSIENT_MESSAGES_KEY = "transient_messages.json"
SETTINGS_FILE = "settings.json"
LEVELS_FILE = "levels.json"
WARDROBE_FILE = "wardrobe.json"
WARDROBE_GAPS_KEY = "wardrobe_gaps.json"
DIARY_KEY = "diary.json"
# Канонические имена пользовательских коллекций.
FAVORITE_ARTISTS_KEY = "favorite_artists.json"
FAVORITE_MOVIES_KEY = "favorite_movies.json"
FAVORITE_BOOKS_KEY = "favorite_books.json"
FAVORITE_GAMES_KEY = "favorite_games.json"
BOOK_RECO_CACHE_KEY = "book_reco_cache.json"  # {cid: {date, item}} — текущая карточка книги на день
READS_RU_KEY = "reads_ru_cache.json"  # {ссылка статьи: {title, about, ad, ts}} — общий перевод статей для всех
MOVIE_RECO_CACHE_KEY = "movie_reco_cache.json"  # {cid: {date, signature, item, tm}} — персональная карточка кино на день
MOVIE_CARD_REFS_KEY = "movie_card_refs.json"  # {cid: {ключ карточки: название}} — кнопки карточек кино после рестарта
MOVIE_PREMIERES_CACHE_KEY = "movie_premieres_cache.json"  # {country: {expires, items}} — новые региональные релизы на неделю
WARDROBE_TRENDS_CACHE_KEY = "wardrobe_trends_cache.json"  # {version, styles: {стили: {expires, items}}} — тренды сезона на неделю
NIGHT_WARM_KEY = "night_warm.json"  # {section: {ts, ok, steps}} — итог ночного прогрева для админки
RECO_STALE_DAYS = 7  # карточка дня (фильм, сериал, артист) — резерв неделю, если новую не собрать
YOUTUBE_TRACK_CACHE_KEY = "youtube_track_cache.json"  # {artist + track: {ts, url}} — подтверждённые ссылки на треки
MOVIE_BLACKLIST_KEY = "movie_blacklist.json"
BOOK_BLACKLIST_KEY = "book_blacklist.json"
MUSIC_DISLIKE_KEY = "music_dislike.json"
MOVIE_SEEN_KEY = "movie_seen.json"
MOVIE_SHOWN_KEY = "movie_shown.json"
BOOK_SEEN_KEY = "book_seen.json"
MUSIC_SEEN_KEY = "music_seen.json"
RECOMMENDATION_STOPLIST_KEY = "recommendation_stoplist.json"
THOUGHTS_KEY = "thoughts.json"  # удалённый раздел; чтение только для экспорта старых данных
DICT_KEY = "dict.json"
TTS_CACHE_KEY = "tts_cache.json"
PROFILE_KEY = "profile.json"   # память пользователя: фокус, фидбек гардероба, наблюдения
FRIDGE_KEY = "fridge.json"
LEFTOVER_RECIPES_SEEN_KEY = "leftover_recipes_seen.json"  # anti-repeat: {cid: [последние N названий]}
ACTIVE_MEAL_KEY = "active_meal.json"          # {cid: "breakfast"|"lunch"|"dinner"|"fridge"}
RECIPE_QUEUE_KEY = "recipe_queue.json"        # {cid: {"meal":..., "items":[...], "pos": int}}
RECIPE_HISTORY_KEY = "recipe_history.json"    # {cid: [последние 100 названий]} — общая anti-repeat история
CUISINE_WEIGHTS_KEY = "cuisine_weights.json"  # {cid: {"italian": 3, "japanese": -1, ...}} — обучение по действиям
QUOTE_AUTHORS_KEY = "quote_authors_seen.json"
CONCERTS_CACHE_KEY = "concerts_cache.json"  # {cid: {"ts": epoch, "cc": "NL", "events": [...]}}, прогревается перед пятничной афишей
CONCERT_ARTIST_CHECKS_KEY = "concert_artist_checks.json"  # {cid: {country: {artist: last check + future events}}}
TMDB_TITLE_INFO_KEY = "tmdb_title_info.json"  # {kind:id: {ts, value: {countries, network}}} — для строк Досуга
COUNTRIES_TABLE_KEY = "countries_table.json"  # {ts, value: {cc: [название, регион]}} — mledoze, 90 дней
ARTIST_COUNTRY_KEY = "artist_country_v2.json"  # {артист: {ts, value: cc}} — MusicBrainz, полгода; v2 — без стран тёзок у дуэтов
ARTIST_GENRE_KEY = "artist_genre.json"  # {артист: {ts, value: «K-pop»}} — главный жанр по тегам MusicBrainz, полгода
ARTIST_YEARS_KEY = "artist_years.json"  # {артист: {ts, value: «с 2011»}} — годы группы из MusicBrainz, полгода
ARTIST_SUMMARY_KEY = "artist_summary.json"  # {артист: {ts, value}} — описание из Википедии для карточки без AI, месяц
ARTIST_ALBUM_KEY = "artist_album.json"  # {артист: {ts, value: {title, date}}} — последний альбом, MusicBrainz, месяц
ARTIST_PHOTO_KEY = "artist_photo_v2.json"  # {артист: {ts, value: url}} — фото артиста с Deezer (самый известный тёзка), месяц; v2 — после фото тёзок
TITLE_POSTER_KEY = "title_poster.json"  # {вид|год|название: {ts, value: url}} — вертикальный постер TMDb для сайта, месяц
EVENT_IMAGE_KEY = "event_image.json"  # {запрос: {ts, value: url}} — картинка события из Википедии, месяц
ARTIST_FANS_KEY = "artist_fans.json"  # {артист: {ts, value: {fans}}} — поклонники на Deezer, месяц
GAME_CATALOG_KEY = "game_catalog.json"  # {язык: [загадки AI, прошедшие проверку]} — до 500 на язык
PUBLIC_HOLIDAYS_KEY = "public_holidays.json"  # {cc|год: [праздники]} — резерв при сбое Nager.Date
WEB_CONCERTS_KEY = "web_concerts.json"  # {cc|понедельник: {ts, events}} — концерты недели из открытых источников
LOCAL_EVENTS_KEY = "local_events.json"  # {город|cc и afisha|город|cc: {ts, events[{name, about, start, end, url}]}} — неделя
CITY_NEWS_KEY = "city_news.json"  # {город|CC: {v, ts, opened[], soon[]}} — «Новое в городе», две недели
CITY_INTRO_KEY = "city_intro.json"  # {город|CC: {v, ts, about, mood, taste, fact, nearby, photo}} — карточка города, 90 дней
ALBUM_NOTES_KEY = "album_notes.json"  # {«артист|альбом»: {ts, value: короткое описание}} — «Новая музыка»
PREMIERE_FACTS_KEY = "premiere_facts.json"  # {«вид|id|сезон»: {ts, text, source}} — факты о премьере для описания
RESTAURANTS_KEY = "restaurants.json"  # {город|CC: {v, ts, items[], pick, path, url, hash}} — «Лучшие рестораны», 30 дней
JOURNAL_KEY = "journal.json"  # {trends|, shops|город|CC|тема, events|тема|CC, issue|город|CC} — «Мода недели» и события статей
# Обложки статей (assets/articles, рисует tools/covers.py): Telegram загружает их по ссылке, поэтому адрес — публичный.
COVERS_URL = os.environ.get("COVERS_URL", "https://raw.githubusercontent.com/inf-sp/morning-bot/main/assets/articles").rstrip("/")
TELEGRAPH_KEY = "telegraph.json"  # {token, pages: {cid: {week, hash, path, url}}} — статья «Премьеры»
PREMIERE_NOTES_KEY = "premiere_notes.json"  # {«вид|id|сезон»: {ts, value: 1–2 предложения}} — лента «Премьеры»
COUNTRY_FACTS_KEY = "country_facts.json"  # {cc: {ts, value}} — факты о стране отпуска, 30 дней
FX_RATES_KEY = "fx_rates.json"  # {"YYYY-MM-DD:ZAR": {ts, value}} — курс евро на день
CONCERT_ARTIST_NOTES_KEY = "concert_artist_notes.json"  # {артист: короткая фраза, известность 1–10, ts}
POPULAR_MUSIC_EVENTS_CACHE_KEY = "popular_music_events_cache.json"  # {country + week: подтверждённые крупные события}
ARTIST_EXTERNAL_EVENTS_KEY = "artist_external_events.json"  # глобальный кэш внешнего поиска концертов (Tavily+Firecrawl) по нормализованному имени артиста, TTL 7 дней: {artist_key: {"ts": epoch, "events": [...]}}
AI_RESPONSE_CACHE_KEY = "ai_response_cache.json"  # кэш дорогих AI-ответов по хэшу промпта
WEATHER_CACHE_KEY = "weather_cache.json"  # устойчивый кэш OpenWeather: {cache_key: {"ts": epoch, "data": {...}}}
ALLOWED_CIDS_KEY = "allowed_cids.json"    # список разрешённых chat_id (мульти-юзер)
PENDING_INVITES_KEY = "pending_invites.json"  # одноразовые инвайт-коды {code: ts}
ERROR_LOG_KEY = "error_log.json"   # rolling-лог ошибок для админ-экрана «Ошибки» {log: [{ts, source, kind, msg}]}
ACTIVITY_KEY = "activity.json"     # last_seen + счётчики и состояние напоминания после неактивности
DEPLOY_REPORT_KEY = "deploy_report.json"  # служебное состояние деплой-уведомлений

LEGACY_STORAGE_KEYS = {
    FAVORITE_ARTISTS_KEY: ("artists.json",),
    FAVORITE_MOVIES_KEY: ("watchlist.json",),
    FAVORITE_BOOKS_KEY: ("mybooks.json",),
    THOUGHTS_KEY: ("worries.json",),
}

DEFAULT_CITY = {"lat": 52.63, "lon": 4.74, "city": "Алкмар", "country": "Нидерланды", "cc": "NL"}
