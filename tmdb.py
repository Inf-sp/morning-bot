"""Обёртки TMDb API для рекомендаций кино.

Все вызовы синхронные (requests), с TTL-кэшем через util.ttl_get/ttl_set.
Язык — ru-RU. Ключ — config.TMDB_API_KEY. Каждый результат нормализуется к
единому dict, совместимому с существующей карточкой (name/name_en/year/rating/
genres/kind/poster/url/overview/id).

Endpoint'ы:
- search_id      — резолв названия → (id, kind)
- recommendations / similar — основной источник кандидатов
- detail         — детали (runtime/страна/студия для movie; сезоны/статус/… для tv)
- discover       — подбор по жанру/настроению/фильтрам
"""
import difflib
import logging
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

import requests

import config
import api_usage
import util

_log = logging.getLogger(__name__)

_BASE = "https://api.themoviedb.org/3"
_IMG = "https://image.tmdb.org/t/p/w500"
_BACKDROP = "https://image.tmdb.org/t/p/w1280"  # горизонтальные кадры: размера w500 у них нет
_LANG = "ru-RU"

# genre_id → русское имя (movie + tv). Совпадает с leisure._TMDB_GENRES.
GENRES = {
    28: "боевик", 12: "приключения", 16: "анимация", 35: "комедия", 80: "криминал",
    99: "документальный", 18: "драма", 10751: "семейный", 14: "фэнтези", 36: "история",
    27: "ужасы", 10402: "музыка", 9648: "детектив", 10749: "мелодрама", 878: "фантастика",
    10770: "телефильм", 53: "триллер", 10752: "военный", 37: "вестерн",
    10759: "боевик", 10762: "детское", 10763: "новости", 10764: "реалити",
    10765: "фантастика", 10766: "мыло", 10767: "ток-шоу", 10768: "военное",
}

# Имя жанра → genre_id для discover (movie-центрично; tv-эквиваленты подставляются в discover).

_BAD = ("making of", "behind the scenes", "bonus", "featurette",
        "the making", "deleted scenes", "trailer", "teaser")


@dataclass(frozen=True)
class CinemaMovie:
    id: int | str
    title: str
    original_title: str | None
    overview: str | None
    poster_url: str | None
    release_date: date | None
    genres: list[str]
    rating: float | None
    popularity: float | None
    country_code: str
    is_theatrical: bool
    vote_count: int = 0
    original_language: str = ""
    first_release: date | None = None  # мировая премьера: у перевыпуска старого фильма она давно прошла


def _get(path, params, timeout=12, language=None):
    """GET к TMDb, возвращает json или None (без исключений наружу)."""
    if not config.TMDB_API_KEY:
        return None
    try:
        import tracking
        remaining = tracking.remaining_action_seconds()
        if remaining is not None:
            if remaining <= 0.2:
                return None
            timeout = min(float(timeout), remaining)
    except Exception:
        _log.debug("_get: ignored error", exc_info=True)
    key = config.TMDB_API_KEY.strip()
    # v4 Read Access Token (JWT «eyJ…») работает только заголовком, v3-ключ — параметром.
    bearer = key.startswith("eyJ")
    request_params = {"language": language or _LANG} if bearer else {
        "api_key": key, "language": language or _LANG,
    }
    request_params.update(params or {})
    headers = {"Authorization": f"Bearer {key}"} if bearer else None
    try:
        response = requests.get(
            f"{_BASE}{path}", params=request_params, timeout=timeout, headers=headers,
        )
        ok = 200 <= response.status_code < 300
        api_usage.record_request(
            "tmdb", ok=ok, status_code=response.status_code,
            error="" if ok else f"HTTP {response.status_code}",
            headers=response.headers,
        )
        # Тело ошибки TMDb (401/404/429) — не данные: иначе оно кэшируется
        # как пустой/битый результат на сутки.
        return response.json() if ok else None
    except Exception as exc:
        api_usage.record_request("tmdb", ok=False, error=type(exc).__name__)
        return None


def _title_key(value):
    text = str(value or "").casefold().replace("ё", "е")
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def title_similarity(query, item):
    """0..1: насколько локальное или оригинальное название совпадает с запросом."""
    wanted = _title_key(query)
    names = (item.get("title") or item.get("name"), item.get("original_title") or item.get("original_name"))
    return max((difflib.SequenceMatcher(None, wanted, _title_key(name)).ratio() for name in names if name),
               default=0.0)


STRICT_TITLE_SIMILARITY = 0.75


def lookup_title(title, title_en="", strict=False, kind="", year=""):
    """Нормализовать название в данные карточки через TMDb с суточным кэшем.

    Кандидаты ранжируются по совпадению названия, затем по популярности.
    strict — только уверенное совпадение (добавление в «Моё кино»), иначе None.
    kind («movie»/«tv») и year, если пользователь их указал, отсекают одноимённые
    проекты другого типа и при равном совпадении названия поднимают нужный год.
    """
    if not config.TMDB_API_KEY:
        return None
    kind = kind if kind in ("movie", "tv") else ""
    year = str(year or "").strip()
    cache_key = f"card-image-v5|{int(strict)}|{kind}|{year}|{title_en}|{title}".strip().lower()
    cached = util.ttl_get("tmdb_lookup", cache_key, 86400)
    if cached is not None:
        return cached
    failed = False
    for query in (value for value in (title_en, title) if value):
        data = _get(
            "/search/multi",
            {"query": query, "include_adult": "false"},
            language="ru-RU",
        )
        failed = failed or data is None
        data = data or {}
        candidates = [
            item for item in data.get("results", [])
            if item.get("media_type") in ("movie", "tv")
            and not item.get("adult")
            and not any(part in (item.get("title") or item.get("name") or "").lower()
                        for part in _BAD)
            and (not kind or item.get("media_type") == kind)
        ]
        if not candidates:
            continue

        def year_distance(value):
            if not year.isdigit() or not str(_year(value)).isdigit():
                return 0
            return min(abs(int(_year(value)) - int(year)), 99)

        candidates.sort(key=lambda value: (
            -round(title_similarity(query, value), 2), year_distance(value),
            -float(value.get("popularity") or 0),
        ))
        item = candidates[0]
        if strict and title_similarity(query, item) < STRICT_TITLE_SIMILARITY:
            continue
        kind = item.get("media_type")
        overview = item.get("overview", "")
        if not overview:
            details = _get(f"/{kind}/{item.get('id')}", {}, timeout=10, language="ru-RU") or {}
            overview = details.get("overview", "")
        value = {
            "id": item.get("id"),
            "name": item.get("title") or item.get("name") or query,
            "name_en": item.get("original_title") or item.get("original_name") or "",
            "year": _year(item),
            "release_date": item.get("release_date") or item.get("first_air_date") or "",
            "rating": item.get("vote_average") or 0,
            "vote_count": int(item.get("vote_count") or 0),
            "popularity": item.get("popularity") or 0,
            "genres": ", ".join(
                GENRES[genre_id] for genre_id in (item.get("genre_ids") or [])[:3]
                if genre_id in GENRES
            ),
            "kind": kind,
            # Горизонтальный арт или англоязычный постер, иначе обычный постер TMDb — карточка не без картинки.
            "poster": card_image(item.get("id"), kind) or _poster(item.get("poster_path")),
            "poster_vertical": _poster(item.get("poster_path")) or "",  # для сайта (docs/site.md)
            "url": f"https://www.themoviedb.org/{kind}/{item.get('id')}",
            "overview": overview,
        }
        return util.ttl_set("tmdb_lookup", cache_key, value)
    # TMDb не ответил — «не найдено» не запоминаем на сутки: сериал фильмотеки иначе пропал бы из «Новых сезонов».
    return None if failed else util.ttl_set("tmdb_lookup", cache_key, None)


def _poster(path):
    return f"{_IMG}{path}" if path else None


def english_poster(tmdb_id, kind="movie", season_number=None):
    """Возвращает только подтверждённый англоязычный постер TMDb."""
    if not tmdb_id or kind not in ("movie", "tv"):
        return None
    suffix = f":s{season_number}" if season_number is not None else ""
    cache_key = f"{kind}:{tmdb_id}{suffix}"
    cached = util.ttl_get("tmdb_english_poster", cache_key, 86400)
    if cached is not None:
        return cached or None
    path = (
        f"/tv/{tmdb_id}/season/{int(season_number)}/images"
        if kind == "tv" and season_number is not None
        else f"/{kind}/{tmdb_id}/images"
    )
    data = _get(path, {"include_image_language": "en"}, language="en-US") or {}
    posters = [item for item in (data.get("posters") or [])
               if item.get("iso_639_1") == "en" and item.get("file_path")]
    posters.sort(key=lambda item: (
        float(item.get("vote_average") or 0), int(item.get("vote_count") or 0),
        int(item.get("width") or 0),
    ), reverse=True)
    value = _poster(posters[0]["file_path"]) if posters else ""
    util.ttl_set("tmdb_english_poster", cache_key, value)
    return value or None


def landscape_image(tmdb_id, kind="movie"):
    """Горизонтальная картинка TMDb (backdrop): сначала с названием на английском, затем чистый кадр; нет — None."""
    if not tmdb_id or kind not in ("movie", "tv"):
        return None
    cache_key = f"{kind}:{tmdb_id}"
    cached = util.ttl_get("tmdb_landscape", cache_key, 86400)
    if cached is not None:
        return cached or None
    data = _get(f"/{kind}/{tmdb_id}/images", {"include_image_language": "en,null"}, language="en-US")
    if data is None:
        return None  # сбой — не запоминаем «нет картинки»
    backdrops = [item for item in (data.get("backdrops") or [])
                 if item.get("file_path") and item.get("iso_639_1") in ("en", None)]
    backdrops.sort(key=lambda item: (
        item.get("iso_639_1") == "en", float(item.get("vote_average") or 0), int(item.get("vote_count") or 0),
        int(item.get("width") or 0),
    ), reverse=True)
    value = f"{_BACKDROP}{backdrops[0]['file_path']}" if backdrops else ""
    util.ttl_set("tmdb_landscape", cache_key, value)
    return value or None


def card_image(tmdb_id, kind="movie", season_number=None):
    """Картинка карточки фильма или сериала: горизонтальная (с названием → чистый кадр), иначе англоязычный
    вертикальный постер. У сезона своих горизонтальных кадров нет — берётся кадр сериала."""
    if landscape := landscape_image(tmdb_id, kind):
        return landscape
    return english_poster(tmdb_id, kind) if season_number is None else english_poster(tmdb_id, kind, season_number)


def _year(x):
    date = x.get("release_date") or x.get("first_air_date") or ""
    return date[:4] if date else ""


def _kind_of(x, default=None):
    mt = x.get("media_type")
    if mt in ("movie", "tv"):
        return mt
    return default


def _is_readable(s):
    """True, если строка содержит буквы кириллицы или латиницы (читаемо для рус. юзера).

    Названия на тайском/японском/корейском/китайском/арабском и т.п. считаем нечитаемыми —
    для них лучше показать латинское оригинальное название.
    """
    return any(("а" <= c.lower() <= "я") or ("a" <= c.lower() <= "z") for c in s)


def _display_name(localized, original):
    """Выбирает читаемое название: локализованное, если читаемо; иначе латинский оригинал."""
    localized = (localized or "").strip()
    original = (original or "").strip()
    if localized and _is_readable(localized):
        return localized
    if original and _is_readable(original):
        return original
    return localized or original


def _parse_date(raw):
    raw = str(raw or "").strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        return None


def _float_or_none(value):
    try:
        val = float(value)
    except (TypeError, ValueError):
        return None
    return val


def _genre_names(x):
    names = []
    for g in x.get("genres") or []:
        if isinstance(g, dict):
            name = (g.get("name") or "").strip()
            if name:
                names.append(name)
    if names:
        return names
    for gid in x.get("genre_ids") or []:
        name = GENRES.get(gid)
        if name and name not in names:
            names.append(name)
    return names


def _cinema_movie(x, country_code):
    localized = x.get("title") or x.get("name") or ""
    original = (x.get("original_title") or x.get("original_name") or "").strip() or None
    if not _is_readable(localized) and not _is_readable(original or ""):
        return None
    rating = _float_or_none(x.get("vote_average"))
    if rating is not None and rating <= 0:
        rating = None
    popularity = _float_or_none(x.get("popularity"))
    return CinemaMovie(
        id=x.get("id"),
        title=_display_name(localized, original or ""),
        original_title=original,
        overview=(x.get("overview") or "").strip() or None,
        poster_url=_poster(x.get("poster_path")),
        release_date=_parse_date(x.get("release_date")),
        genres=_genre_names(x),
        rating=rating,
        popularity=popularity,
        country_code=(country_code or "").upper(),
        # Региональный endpoint — только источник кандидатов. Театральный
        # статус подтверждается отдельно через /release_dates.
        is_theatrical=False,
        vote_count=int(x.get("vote_count") or 0),
        original_language=str(x.get("original_language") or "").lower(),
    )


def normalize(x, kind=None):
    """Приводит сырой TMDb-объект к единому dict карточки."""
    kind = _kind_of(x, kind) or ("tv" if x.get("name") else "movie")
    genre_ids = x.get("genre_ids") or [g.get("id") for g in (x.get("genres") or []) if isinstance(g, dict)]
    genres = ", ".join(GENRES.get(g, "") for g in genre_ids[:3] if GENRES.get(g))
    localized = x.get("title") or x.get("name") or ""
    original = x.get("original_title") or x.get("original_name") or ""
    return {
        "id": x.get("id"),
        "name": _display_name(localized, original),
        "name_en": original,
        "year": _year(x),
        "release_date": x.get("release_date") or x.get("first_air_date") or "",
        "rating": x.get("vote_average") or 0,
        "vote_count": int(x.get("vote_count") or 0),
        "popularity": _float_or_none(x.get("popularity")) or 0,
        "adult": bool(x.get("adult", False)),
        "genre_ids": [g for g in genre_ids if g],
        "genres": genres,
        "kind": kind,
        "poster": _poster(x.get("poster_path")),
        "url": f"https://www.themoviedb.org/{kind}/{x.get('id')}" if x.get("id") else "",
        "overview": x.get("overview", "") or "",
        # Для фильтра регионов кино: страна происхождения (сериалы, detail) и язык оригинала.
        "origin_country": [str(cc).upper() for cc in (x.get("origin_country") or []) if cc],
        "original_language": str(x.get("original_language") or "").lower(),
    }


def _clean(results, kind=None):
    out = []
    for x in results or []:
        nm = (x.get("title") or x.get("name") or "").lower()
        if not nm or x.get("adult") or any(b in nm for b in _BAD):
            continue
        out.append(normalize(x, kind))
    return out


# ---------- endpoints ----------
def trending(kind):
    """Тренд недели TMDb (фильмы или сериалы) в порядке тренда; кэш 6 часов, сбой — [] без кэша."""
    if not config.TMDB_API_KEY or kind not in ("movie", "tv"):
        return []
    cached = util.ttl_get("tmdb_trending", kind, 21600)
    if cached is not None:
        return cached
    data = _get(f"/trending/{kind}/week", {})
    if data is None:
        return []
    return util.ttl_set("tmdb_trending", kind, _clean(data.get("results"), kind))


def search_id(title, kind=None):
    """Резолв названия → нормализованный dict (с id/kind) или None."""
    if not config.TMDB_API_KEY or not title:
        return None
    ck = f"{kind or 'multi'}|{title}".strip().lower()
    cached = util.ttl_get("tmdb_search_id", ck, 86400)
    if cached is not None:
        return cached or None
    if kind in ("movie", "tv"):
        data = _get(f"/search/{kind}", {"query": title, "include_adult": "false"})
    else:
        data = _get("/search/multi", {"query": title, "include_adult": "false"})
    items = _clean((data or {}).get("results", []), kind)
    result = items[0] if items else None
    util.ttl_set("tmdb_search_id", ck, result or False)
    return result


def recommendations(tmdb_id, kind):
    return _related(tmdb_id, kind, "recommendations")


def similar(tmdb_id, kind):
    return _related(tmdb_id, kind, "similar")


def _related(tmdb_id, kind, endpoint):
    if not config.TMDB_API_KEY or not tmdb_id or kind not in ("movie", "tv"):
        return []
    ck = f"{endpoint}|{kind}|{tmdb_id}"
    cached = util.ttl_get("tmdb_related", ck, 86400)
    if cached is not None:
        return cached
    data = _get(f"/{kind}/{tmdb_id}/{endpoint}", {"page": 1})
    items = _clean((data or {}).get("results", []), kind)
    util.ttl_set("tmdb_related", ck, items)
    return items


def detail(tmdb_id, kind):
    """Детали фильма/сериала: runtime/страна/студия или сезоны/статус/след.серия/длит."""
    if not config.TMDB_API_KEY or not tmdb_id or kind not in ("movie", "tv"):
        return None
    ck = f"detail|{kind}|{tmdb_id}"
    cached = util.ttl_get("tmdb_detail", ck, 86400)
    if cached is not None:
        return cached or None
    data = _get(f"/{kind}/{tmdb_id}", {"append_to_response": "credits"})
    if not data:
        util.ttl_set("tmdb_detail", ck, False)
        return None
    base = normalize(data, kind)
    credits = data.get("credits") or {}
    crew = credits.get("crew") or []
    cast = credits.get("cast") or []
    base["director"] = next((c.get("name") for c in crew if c.get("job") == "Director"), "")
    base["cast"] = [c.get("name") for c in cast[:5] if c.get("name")]
    countries = [c.get("iso_3166_1") for c in (data.get("production_countries") or [])]
    base["countries"] = [c for c in countries if c]
    companies = [c.get("name") for c in (data.get("production_companies") or []) if c.get("name")]
    base["companies"] = companies  # студии — им доверяем как каналу официального трейлера
    if kind == "movie":
        base["runtime"] = data.get("runtime") or 0
        base["studio"] = companies[0] if companies else ""
    else:
        base["seasons"] = data.get("number_of_seasons") or 0
        base["episodes"] = data.get("number_of_episodes") or 0
        base["status"] = data.get("status") or ""
        base["next_episode"] = data.get("next_episode_to_air") or None
        rt = data.get("episode_run_time") or []
        base["episode_runtime"] = rt[0] if rt else 0
        networks = [n.get("name") for n in (data.get("networks") or []) if n.get("name")]
        base["network"] = networks[0] if networks else ""  # студия/канал сериала: HBO, Netflix…
        base["networks"] = networks
    util.ttl_set("tmdb_detail", ck, base)
    return base


def _pick_trailer(results):
    """Свежий официальный YouTube-трейлер; тизер — только если он новее трейлера.

    Раньше обычный трейлер всегда выигрывал у тизера, а среди старых роликов
    фильма или сериала нередко попадался трейлер многолетней давности.
    """
    videos = []
    for video in results or []:
        if str(video.get("site") or "").casefold() != "youtube":
            continue
        key = str(video.get("key") or "").strip()
        video_type = str(video.get("type") or "").casefold()
        if key and video_type in ("trailer", "teaser") and video.get("official"):
            size = int(video.get("size") or 0) if str(video.get("size") or "").isdigit() else 0
            videos.append((video.get("iso_639_1") == "en", size >= 720,
                           str(video.get("published_at") or ""), video_type == "trailer", key))
    # Только официальные ролики: английский — раньше языка оригинала, затем 720p+, затем самый свежий.
    return max(videos, key=lambda video: video[:4])[4] if videos else ""


def _videos(path, languages):
    """Ролики TMDb на этих языках; None — сбой запроса (не запоминается как «трейлера нет»)."""
    data = _get(path, {"include_video_language": languages}, timeout=10, language="en-US")
    return None if data is None else data.get("results") or []


def _english_title(tmdb_id, kind):
    data = _get(f"/{kind}/{tmdb_id}", {}, timeout=8, language="en-US") or {}
    return str(data.get("title") or data.get("name") or "").strip()


def english_overview(tmdb_id, kind="movie") -> str:
    """Описание на английском — резерв, когда русского в TMDb нет (кэш на неделю); сбой — ""."""
    if not config.TMDB_API_KEY or not tmdb_id or kind not in ("movie", "tv"):
        return ""
    cached = util.ttl_get("tmdb_overview_en", f"{kind}|{tmdb_id}", 7 * 86400)
    if cached is not None:
        return cached
    data = _get(f"/{kind}/{tmdb_id}", {}, timeout=8, language="en-US") or {}
    return util.ttl_set("tmdb_overview_en", f"{kind}|{tmdb_id}", str(data.get("overview") or "").strip())


def trailer_url(tmdb_id, kind="movie"):
    """Официальный YouTube-трейлер (youtube.com/watch).

    Сначала ролики карточки TMDb — английские, без языка и на языке оригинала: у местных фильмов трейлер
    часто только на их языке. У сериала — сначала ролики последнего сезона: общий список видео часто
    начинается с трейлера первого сезона многолетней давности. Нет в TMDb — официальный трейлер из поиска
    YouTube по английскому и оригинальному названию (`youtube_tracks.find_trailer_url`). Сбой сети не
    запоминается как «трейлера нет».
    """
    if not config.TMDB_API_KEY or not tmdb_id or kind not in ("movie", "tv"):
        return ""
    cache_key = f"trailer-v3|{kind}|{tmdb_id}"
    cached = util.ttl_get("tmdb_trailer", cache_key, 7 * 24 * 3600)
    if cached is not None:
        return str(cached or "")
    info = detail(tmdb_id, kind) or {}
    languages = ",".join(dict.fromkeys(("en", "null", info.get("original_language") or "en")))
    seasons = int(info.get("seasons") or 0) if kind == "tv" else 0
    key, failed = "", False
    for path in [f"/tv/{tmdb_id}/season/{seasons}/videos"] * bool(seasons) + [f"/{kind}/{tmdb_id}/videos"]:
        videos = _videos(path, languages)
        failed = failed or videos is None
        key = _pick_trailer(videos)
        if key:
            break
    url = f"https://www.youtube.com/watch?v={key}" if key else ""
    if not url:
        import youtube_tracks
        url = youtube_tracks.find_trailer_url((_english_title(tmdb_id, kind), info.get("name_en")),
                                              info.get("year") if kind == "movie" else "", season=seasons,
                                              channels=(*info.get("companies", ()), *info.get("networks", ())))
    if url or not failed:
        util.ttl_set("tmdb_trailer", cache_key, url or False)
    return url


def cached_trailer_url(tmdb_id, kind="movie") -> str:
    """Трейлер из кэша `trailer_url` без сети; не искали — ""."""
    if not tmdb_id or kind not in ("movie", "tv"):
        return ""
    return str(util.ttl_get("tmdb_trailer", f"trailer-v3|{kind}|{tmdb_id}", 7 * 24 * 3600) or "")


def discover(kind, genre_ids=None, min_rating=None, year_gte=None, year_lte=None, region=None,
             keywords=None, sort_by="popularity.desc", page=1, any_genre=False):
    """Подбор кандидатов по жанру/фильтрам/настроению. any_genre — хотя бы один из жанров (OR), иначе все сразу."""
    if not config.TMDB_API_KEY or kind not in ("movie", "tv"):
        return []
    params = {"sort_by": sort_by, "page": page, "vote_count.gte": 50}
    if genre_ids:
        params["with_genres"] = ("|" if any_genre else ",").join(str(g) for g in genre_ids)
    if min_rating:
        params["vote_average.gte"] = min_rating
    if keywords:
        params["with_keywords"] = ",".join(str(k) for k in keywords)
    if region:
        params["with_origin_country"] = region
    if year_gte:
        key = "primary_release_date.gte" if kind == "movie" else "first_air_date.gte"
        params[key] = f"{year_gte}-01-01"
    if year_lte:
        key = "primary_release_date.lte" if kind == "movie" else "first_air_date.lte"
        params[key] = f"{year_lte}-12-31"
    ck = f"discover|{kind}|" + "|".join(f"{k}={v}" for k, v in sorted(params.items()))
    cached = util.ttl_get("tmdb_discover", ck, 21600)
    if cached is not None:
        return cached
    data = _get(f"/discover/{kind}", params)
    items = _clean((data or {}).get("results", []), kind)
    util.ttl_set("tmdb_discover", ck, items)
    return items


def upcoming_tv_releases(start, end, page=1):
    """Новые сериалы с первой датой выхода в заданном интервале."""
    if not config.TMDB_API_KEY:
        return []
    start_value = start.isoformat() if hasattr(start, "isoformat") else str(start)
    end_value = end.isoformat() if hasattr(end, "isoformat") else str(end)
    params = {
        "first_air_date.gte": start_value,
        "first_air_date.lte": end_value,
        "sort_by": "popularity.desc",
        "vote_average.gte": 7.0,
        "vote_count.gte": 20,
        "page": page,
    }
    ck = "upcoming_tv|" + "|".join(f"{key}={value}" for key, value in sorted(params.items()))
    cached = util.ttl_get("tmdb_upcoming_tv", ck, 21600)
    if cached is not None:
        return cached
    data = _get("/discover/tv", params) or {}
    items = _clean(data.get("results", []), "tv")
    util.ttl_set("tmdb_upcoming_tv", ck, items)
    return items


def airing_tv(start, end, country_code, pages=2):
    """Сериалы, у которых в окне выходят эпизоды на стриминге страны по подписке (новые сезоны и новые шоу,
    в том числе местные — Videoland, SkyShowtime), популярные первыми; кэш 6 ч, сбой — без кэша."""
    if not config.TMDB_API_KEY:
        return []
    cc = (country_code or "").upper()
    start_value = start.isoformat() if hasattr(start, "isoformat") else str(start)
    end_value = end.isoformat() if hasattr(end, "isoformat") else str(end)
    items = []
    for page in range(1, pages + 1):
        params = {"air_date.gte": start_value, "air_date.lte": end_value, "watch_region": cc,
                  "with_watch_monetization_types": "flatrate", "sort_by": "popularity.desc", "page": page}
        ck = "airing_tv|" + "|".join(f"{key}={value}" for key, value in sorted(params.items()))
        cached = util.ttl_get("tmdb_airing_tv", ck, 21600)
        if cached is None:
            data = _get("/discover/tv", params)
            if not isinstance(data, dict):
                break
            cached = _clean(data.get("results", []), "tv")
            util.ttl_set("tmdb_airing_tv", ck, cached)
        items.extend(cached)
        if len(cached) < 20:
            break
    return items


def upcoming_tv_seasons(tmdb_id, start, end):
    """Будущие сезоны конкретного сериала по официальным датам TMDb."""
    if not config.TMDB_API_KEY or not tmdb_id:
        return []
    start_value = start.isoformat() if hasattr(start, "isoformat") else str(start)
    end_value = end.isoformat() if hasattr(end, "isoformat") else str(end)
    ck = f"{tmdb_id}|{start_value}|{end_value}"
    cached = util.ttl_get("tmdb_upcoming_tv_seasons", ck, 21600)
    if cached is not None:
        return cached
    data = _get(f"/tv/{tmdb_id}", {})
    if data is None:
        return []  # сбой TMDb — без кэша: «сезонов нет» не запоминаем на 6 часов
    base = normalize(data, "tv") if data else {}
    items = []
    for season in data.get("seasons") or []:
        air_date = str(season.get("air_date") or "")
        season_number = int(season.get("season_number") or 0)
        if not air_date or season_number < 1 or not (start_value <= air_date <= end_value):
            continue
        item = dict(base)
        item.update({
            "release_date": air_date,
            "season_number": season_number,
            "poster": _poster(season.get("poster_path")) or base.get("poster"),
        })
        items.append(item)
    util.ttl_set("tmdb_upcoming_tv_seasons", ck, items)
    return items


def _regional_movie_page(endpoint, country_code, language, page, *, success_ttl, empty_ttl, error_ttl):
    cc = (country_code or "").upper()
    lang = language or _LANG
    key = f"{endpoint}|{cc}|{lang}|{page}"
    cached = util.ttl_get("tmdb_cinema_success", key, success_ttl)
    if cached is not None:
        return cached
    cached_empty = util.ttl_get("tmdb_cinema_empty", key, empty_ttl)
    if cached_empty is not None:
        return []
    cached_error = util.ttl_get("tmdb_cinema_error", key, error_ttl)
    if cached_error is not None:
        return []

    data = _get(f"/movie/{endpoint}", {"region": cc, "page": page}, timeout=15, language=lang)
    if not isinstance(data, dict):
        util.ttl_set("tmdb_cinema_error", key, True)
        return []

    results = data.get("results", [])
    items = [m for x in results if x.get("id") and (m := _cinema_movie(x, cc)) is not None]
    if items:
        util.ttl_set("tmdb_cinema_success", key, items)
    else:
        util.ttl_set("tmdb_cinema_empty", key, True)
    return items


def _regional_movies(endpoint, country_code, language, *, max_pages, success_ttl, empty_ttl, error_ttl):
    seen = {}
    ordered = []
    for page in range(1, max_pages + 1):
        items = _regional_movie_page(
            endpoint,
            country_code,
            language,
            page,
            success_ttl=success_ttl,
            empty_ttl=empty_ttl,
            error_ttl=error_ttl,
        )
        if not items:
            break
        for movie in items:
            if movie.id in seen:
                continue
            seen[movie.id] = movie
            ordered.append(movie.id)
        if len(items) < 20:
            break
    return [seen[mid] for mid in ordered]


def _recent_release_bucket(movie, today):
    rel = movie.release_date
    if rel is None:
        return 1
    delta = (today - rel).days
    return 0 if 0 <= delta <= 7 else 1


def _regional_theatrical_release_date(movie_id, country_code):
    """Подтверждённая региональная дата кинотеатрального релиза TMDB.

    Типы TMDB 2 и 3 означают limited theatrical и theatrical. Цифровой,
    телевизионный и физический релизы намеренно не принимаются.
    """
    cc = (country_code or "").upper()
    key = f"{movie_id}|{cc}"
    cached = util.ttl_get("tmdb_theatrical_release", key, 24 * 3600)
    if cached is not None:
        return _parse_date(cached) if cached else None

    data = _get(f"/movie/{movie_id}/release_dates", {}, timeout=15, language="en-US")
    if not isinstance(data, dict):
        # Сетевую ошибку не кэшируем как отсутствие проката.
        return None
    dates = []
    for region in data.get("results") or []:
        if str(region.get("iso_3166_1") or "").upper() != cc:
            continue
        for release in region.get("release_dates") or []:
            if release.get("type") not in (2, 3):
                continue
            parsed = _parse_date(str(release.get("release_date") or "")[:10])
            if parsed:
                dates.append(parsed)
    result = min(dates) if dates else None
    util.ttl_set("tmdb_theatrical_release", key, result.isoformat() if result else False)
    return result


def _regional_digital_release_date(movie_id, country_code):
    """Дата цифрового релиза фильма в стране (тип TMDb 4 — стриминг/цифровой прокат); нет — None. Кэш сутки."""
    cc = (country_code or "").upper()
    key = f"{movie_id}|{cc}"
    cached = util.ttl_get("tmdb_digital_release", key, 24 * 3600)
    if cached is not None:
        return _parse_date(cached) if cached else None
    data = _get(f"/movie/{movie_id}/release_dates", {}, timeout=15, language="en-US")
    if not isinstance(data, dict):
        return None
    dates = [parsed for region in data.get("results") or [] if str(region.get("iso_3166_1") or "").upper() == cc
             for release in region.get("release_dates") or [] if release.get("type") == 4
             if (parsed := _parse_date(str(release.get("release_date") or "")[:10]))]
    result = min(dates) if dates else None
    util.ttl_set("tmdb_digital_release", key, result.isoformat() if result else False)
    return result


_DIGITAL_NEW_DAYS = 30  # анонс без провайдера: мировая премьера не раньше — новый фильм, а не прокат старого


def _digital_discover(params, cc, language):
    ck = "digital|" + "|".join(f"{key}={value}" for key, value in sorted(params.items())) + f"|{language}"
    cached = util.ttl_get("tmdb_digital", ck, 21600)
    if cached is None:
        data = _get("/discover/movie", params, timeout=15, language=language)
        if not isinstance(data, dict):
            return None  # сбой не кэшируем
        cached = [m for x in data.get("results") or [] if x.get("id") and (m := _cinema_movie(x, cc)) is not None]
        util.ttl_set("tmdb_digital", ck, cached)
    return cached


def digital_releases(country_code, start_date, end_date, language=_LANG):
    """Фильмы, вышедшие в окне на стриминге страны (подписка: Netflix, Prime Video…), популярные первыми.
    Дата — цифровой релиз в стране; first_release — мировая премьера (перевыпуск старого фильма не новинка).
    Ещё не вышедшие (Netflix завтра) у TMDb без провайдера — их даёт второй запрос, без фильтра подписки: только
    новые фильмы (мировая премьера не раньше чем за _DIGITAL_NEW_DAYS до окна), а не цифровой прокат старых."""
    if not config.TMDB_API_KEY:
        return []
    cc = (country_code or "").upper()
    window = {"region": cc, "with_release_type": 4, "release_date.gte": start_date.isoformat(),
              "release_date.lte": end_date.isoformat(), "sort_by": "popularity.desc"}
    streaming = _digital_discover({**window, "watch_region": cc, "with_watch_monetization_types": "flatrate"},
                                  cc, language)
    announced = _digital_discover(window, cc, language) or []
    if streaming is None and not announced:
        return []
    newest = start_date - timedelta(days=_DIGITAL_NEW_DAYS)
    cached, seen = [], set()
    for movie in [*(streaming or [])[:20],
                  *(m for m in announced[:20] if m.release_date and m.release_date >= newest)]:
        if movie.id not in seen:
            seen.add(movie.id)
            cached.append(movie)
    out = []
    for movie in cached:
        local = _regional_digital_release_date(movie.id, cc)
        if local and start_date <= local <= end_date:
            out.append(replace(movie, release_date=local, first_release=movie.release_date or local))
    return out


def watch_provider(tmdb_id, kind, country_code) -> str:
    """Стриминг по подписке в стране: «Netflix», «Prime Video»; нет — "". Кэш неделю, сбой — без кэша."""
    if not config.TMDB_API_KEY or not tmdb_id or kind not in ("movie", "tv"):
        return ""
    cc = (country_code or "").upper()
    key = f"{kind}|{tmdb_id}|{cc}"
    cached = util.ttl_get("tmdb_watch_provider", key, 7 * 86400)
    if cached is not None:
        return cached
    data = _get(f"/{kind}/{tmdb_id}/watch/providers", {}, timeout=10)
    if not isinstance(data, dict):
        return ""
    flatrate = ((data.get("results") or {}).get(cc) or {}).get("flatrate") or []
    name = str((flatrate[0] or {}).get("provider_name") or "") if flatrate else ""
    name = {"Amazon Prime Video": "Prime Video", "Apple TV Plus": "Apple TV+"}.get(name, name)
    if not name:  # до выхода провайдера у TMDb ещё нет: оригинал Netflix узнаём по студии или каналу
        details = _get(f"/{kind}/{tmdb_id}", {}, timeout=10)
        if not isinstance(details, dict):
            return ""
        owners = [str(item.get("name") or "") for field in ("production_companies", "networks")
                  for item in details.get(field) or [] if isinstance(item, dict)]
        name = "Netflix" if any(owner.casefold().startswith("netflix") for owner in owners) else ""
    util.ttl_set("tmdb_watch_provider", key, name)
    return name


def get_now_playing(country_code, language=_LANG, max_results=10):
    """Только подтверждённый текущий кинотеатральный прокат страны."""
    if not config.TMDB_API_KEY:
        return []
    movies = _regional_movies(
        "now_playing",
        country_code,
        language,
        max_pages=3,
        success_ttl=24 * 3600,
        empty_ttl=30 * 60,
        error_ttl=15 * 60,
    )
    today = util.local_today()
    earliest = today - timedelta(days=70)
    limit = max(1, int(max_results or 10))
    confirmed = []
    # Сначала наиболее популярные кандидаты; проверяем не более 30 и завершаем,
    # как только набран экран. Это удерживает время ответа и расход API под контролем.
    candidates = sorted(movies, key=lambda movie: -(movie.popularity or 0.0))[:30]
    for movie in candidates:
        theatrical_date = _regional_theatrical_release_date(movie.id, country_code)
        if theatrical_date is None or not (earliest <= theatrical_date <= today):
            continue
        confirmed.append(replace(
            movie,
            release_date=theatrical_date,
            is_theatrical=True,
            first_release=movie.release_date,
        ))
        if len(confirmed) >= limit:
            break
    ranked = list(enumerate(confirmed))
    ranked.sort(key=lambda pair: (
        _recent_release_bucket(pair[1], today),
        -(pair[1].popularity or 0.0),
        pair[0],
    ))
    return [movie for _idx, movie in ranked[:limit]]


def get_upcoming_theatrical_releases(country_code, start_date, end_date, language=_LANG):
    """Будущие региональные кинопремьеры в заданном окне дат."""
    if not config.TMDB_API_KEY:
        return []
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    movies = _regional_movies(
        "upcoming",
        country_code,
        language,
        max_pages=3,
        success_ttl=24 * 3600,
        empty_ttl=60 * 60,
        error_ttl=15 * 60,
    )
    # Дата — прокат в стране пользователя (release_dates региона), а не мировая премьера: в карточке «в кино с …».
    # Проверяем не больше 30 самых популярных; региональной даты нет — остаётся дата TMDb для региона.
    filtered = []
    for movie in sorted(movies, key=lambda movie: -(movie.popularity or 0.0))[:30]:
        local = _regional_theatrical_release_date(movie.id, country_code) if movie.id else None
        release = local or movie.release_date
        if release and start_date <= release <= end_date:
            filtered.append(replace(movie, release_date=release, is_theatrical=bool(local) or movie.is_theatrical,
                                    first_release=movie.release_date))
    ranked = list(enumerate(filtered))
    ranked.sort(key=lambda pair: (
        pair[1].release_date,
        -(pair[1].popularity or 0.0),
        pair[0],
    ))
    return [movie for _idx, movie in ranked]
