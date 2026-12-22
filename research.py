"""Research-first: слой доверенных данных (Wikidata, веб-поиск).

Принцип: сначала получить факты из источника, затем дать их LLM как источник истины -
вместо «уверенной фантазии». Источники бесплатные, без ключей. TTL-кеш по образцу
weather._WX_CACHE.
"""
import logging
import re
import time

import requests

_log = logging.getLogger(__name__)
import config
import tracking
import api_usage
import provider_runtime


_ENGLISH_SEARCH_SCENARIOS = {
    "concert_specific", "game_releases", "local_events", "city_news", "restaurants", "journal",
}
_ENGLISH_PLACE_NAMES = {
    "нидерланды": "Netherlands", "алкмар": "Alkmaar", "амстердам": "Amsterdam",
    "германия": "Germany", "франция": "France", "бельгия": "Belgium",
    "испания": "Spain", "италия": "Italy", "великобритания": "United Kingdom",
    "сша": "United States", "польша": "Poland", "швеция": "Sweden",
    "дания": "Denmark", "португалия": "Portugal", "исландия": "Iceland",
}
_CYRILLIC_TRANSLITERATION = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e",
    "ё": "e", "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k",
    "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "",
    "э": "e", "ю": "yu", "я": "ya",
})


def english_search_query(query: str, scenario: str = "") -> str:
    """Нормализует автоматический продуктовый поиск до английской латиницы."""
    text = re.sub(r"\s+", " ", str(query or "")).strip()
    if scenario not in _ENGLISH_SEARCH_SCENARIOS or not re.search(r"[А-Яа-яЁё]", text):
        return text
    for russian, english in _ENGLISH_PLACE_NAMES.items():
        text = re.sub(rf"\b{re.escape(russian)}\b", english, text, flags=re.I)
    parts = []
    for char in text:
        lower = char.casefold()
        replacement = _CYRILLIC_TRANSLITERATION.get(ord(lower))
        if replacement is None:
            parts.append(char)
        elif char.isupper():
            parts.append(replacement[:1].upper() + replacement[1:])
        else:
            parts.append(replacement)
    return re.sub(r"\s+", " ", "".join(parts)).strip()

# ================= WIKIDATA =================


# ================= TAVILY =================

_TV_CACHE: dict = {}    # query -> (ts, results)
_TAVILY_SCENARIOS = {
    "explicit_research": {"ttl": 24 * 3600, "economy": True, "advanced": False},
    "explicit_research_advanced": {"ttl": 24 * 3600, "economy": True, "advanced": True},
    "concert_specific": {"ttl": 12 * 3600, "economy": False, "advanced": False},
    "game_releases": {"ttl": 7 * 86400, "economy": False, "advanced": False},
    "local_events": {"ttl": 7 * 86400, "economy": False, "advanced": False},  # раз в неделю на город
    "city_news": {"ttl": 14 * 86400, "economy": False, "advanced": False},  # «Новое в городе»: при смене города
    "restaurants": {"ttl": 30 * 86400, "economy": True, "advanced": False},  # «Лучшие рестораны»: Michelin, раз в месяц
    "journal": {"ttl": 7 * 86400, "economy": False, "advanced": False},  # мода и события статей: 1–3 запроса в неделю
    # Вопрос ассистенту о свежих фактах (дата выхода, премьера, новости): без поиска модель отвечает по старым знаниям.
    "fresh_facts": {"ttl": 6 * 3600, "economy": False, "advanced": False},
    # Факты о премьере недели (альбом, фильм, сериал), когда нет обзора TMDb и статьи Википедии: ~5–15 запросов в неделю.
    "premiere_facts": {"ttl": 30 * 86400, "economy": True, "advanced": False},
}
_EXPLICIT_RESEARCH_RE = re.compile(
    r"\b(?:найди\s+(?:актуальн|источник)|что\s+сейчас\s+известно|проверь\s+в\s+интернете|"
    r"какие\s+новые|что\s+изменил|найди\s+источники)\b", re.I,
)


def requires_explicit_web_search(text: str) -> bool:
    return bool(_EXPLICIT_RESEARCH_RE.search(str(text or "")))


# Вопросы, ответ на которые меняется со временем: даты выхода, премьеры, сезоны, новости, курсы, результаты.
_FRESH_FACTS_RE = re.compile(
    r"(когда\s+(?:выйд|выход|выйдет|начн|стартует|покаж|будет\s+(?:премьер|релиз|сезон|концерт|выход))|"
    r"дат[аыу]\s+(?:выход|премьер|релиз|старт)|премьер|релиз|нов(?:ый|ого)\s+сезон|\d+\s*(?:-?й)?\s+сезон|"
    r"анонс|новост|что\s+известно|последн(?:ие|яя|ий|ее)\s+(?:новост|верси|данн)|вышел\s+ли|выйдет\s+ли|"
    r"подтвержд|расписани|курс\s+(?:евро|доллар|валют)|кто\s+выиграл|результат\w*\s+(?:матч|выбор|игр))",
    re.I,
)


def needs_fresh_facts(text: str) -> bool:
    """Вопрос о том, что меняется со временем (дата выхода, премьера, новости) — ответ по свежему поиску."""
    return bool(_FRESH_FACTS_RE.search(str(text or "")))


def _tavily_allowed(scenario: str, *, search_depth: str = "basic") -> bool:
    policy = _TAVILY_SCENARIOS.get(str(scenario or ""))
    if (not policy or search_depth not in ("basic", "advanced")
            or (search_depth == "advanced" and not policy["advanced"])):
        api_usage.record_tavily_event(scenario, "skipped_policy")
        return False
    budget = api_usage.tavily_budget()
    if budget["mode"] == "blocked" or provider_runtime.tavily_monthly_quota_exhausted():
        api_usage.record_tavily_event(scenario, "skipped_quota")
        return False
    if budget["mode"] == "economy" and not policy["economy"]:
        api_usage.record_tavily_event(scenario, "skipped_policy")
        return False
    return True


def tavily_search(query: str, max_results: int = 5, include_domains=None, *,
                  scenario: str = "", search_depth: str = "basic",
                  topic: str = "general", time_range: str = "",
                  start_date: str = "", end_date: str = "") -> list:
    """Поиск через Tavily. Возвращает list[{title, url, content}] или [] при ошибке/нет ключа."""
    query = english_search_query(query, scenario)
    if not config.TAVILY_API_KEY or not _tavily_allowed(scenario, search_depth=search_depth):
        return []
    domains = tuple(str(x).strip().casefold() for x in (include_domains or []) if str(x).strip())
    ttl = _TAVILY_SCENARIOS[scenario]["ttl"]
    normalized_query = re.sub(r"\s+", " ", str(query or "").casefold()).strip()
    key = (
        f"{normalized_query}:{max_results}:{','.join(domains)}:{search_depth}:"
        f"{topic}:{time_range}:{start_date}:{end_date}"
    )
    cached = _TV_CACHE.get(key)
    if cached and time.time() - cached[0] < ttl:
        api_usage.record_tavily_event(scenario, "cache_hits")
        return cached[1]
    try:
        payload = {
            "api_key": config.TAVILY_API_KEY,
            "query": query,
            "max_results": max_results,
            "search_depth": search_depth,
            "include_answer": False,
            "include_raw_content": False,
            "include_images": False,
        }
        if topic in {"general", "finance"}:
            payload["topic"] = topic
        if time_range in {"day", "week", "month", "year", "d", "w", "m", "y"}:
            payload["time_range"] = time_range
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", start_date or ""):
            payload["start_date"] = start_date
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", end_date or ""):
            payload["end_date"] = end_date
        if domains:
            payload["include_domains"] = list(domains)
        try:
            r = requests.post("https://api.tavily.com/search", json=payload, timeout=tracking.bounded_timeout(15))
        except requests.ConnectionError as error:
            if isinstance(error, requests.Timeout):
                raise  # не дождались соединения — повтор только удвоит ожидание
            # Обрыв соединения (не таймаут) — один повтор: кредит списывается только за ответ.
            r = requests.post("https://api.tavily.com/search", json=payload, timeout=tracking.bounded_timeout(15))
        ok = 200 <= r.status_code < 300
        error = "" if ok else f"HTTP {r.status_code} {r.text[:240]}"
        api_usage.record_request("tavily", ok=ok, status_code=r.status_code,
                                 units={"credits": 1} if ok else {},
                                 error=error)
        if not ok:
            _log.warning("tavily_search failed: HTTP %s", r.status_code)
            return []
        results = r.json().get("results", [])
        _TV_CACHE[key] = (time.time(), results)
        api_usage.record_tavily_event(scenario, search_depth, credits=1)
        return results
    except Exception as e:
        api_usage.record_request("tavily", ok=False, error=type(e).__name__)
        _log.warning("tavily_search failed: %s", str(e)[:120])
        return []


def web_snippet(query: str, max_chars: int = 1200, *, scenario: str = "", allow_tavily=False,
                search_priority: str = "firecrawl") -> str:
    """Top snippets for an explicitly declared web-search scenario."""
    results = web_search(query, max_results=3, scenario=scenario, allow_tavily=allow_tavily,
                         search_priority=search_priority)
    parts, total = [], 0
    for r in results:
        chunk = (r.get("content") or "").strip()
        if chunk and total + len(chunk) < max_chars:
            parts.append(chunk)
            total += len(chunk)
    return "\n---\n".join(parts)


def firecrawl_search(query: str, max_results: int = 5, *, topic: str = "general",
                     time_range: str = "") -> list:
    """Основной внешний поиск; Tavily подключается выше только как резерв.
    Возвращает list[{title, url, content}] или [] при ошибке/нет ключа."""
    if not config.FIRECRAWL_API_KEY:
        return []
    try:
        payload = {"query": query, "limit": max_results}
        r = requests.post(
            "https://api.firecrawl.dev/v2/search",
            json=payload,
            headers={"Authorization": f"Bearer {config.FIRECRAWL_API_KEY}"},
            timeout=tracking.bounded_timeout(18),
        )
        ok = 200 <= r.status_code < 300
        api_usage.record_request("firecrawl", ok=ok, status_code=r.status_code,
                                 error="" if ok else f"HTTP {r.status_code}")
        if not ok:
            _log.warning("firecrawl_search failed: HTTP %s", r.status_code)
            return []
        data = r.json().get("data") or []
        if isinstance(data, dict):  # v2: {"web": [...], "news": [...], "images": [...]}
            data = [*(data.get("web") or []), *(data.get("news") or [])]
        return [{
            "title": row.get("title", ""),
            "url": row.get("url", ""),
            "content": (
                row.get("snippet") or row.get("description")
                or row.get("markdown") or ""
            ),
            "published_date": (
                row.get("date") or row.get("published_date")
                or row.get("publishedAt") or ""
            ),
        } for row in data if isinstance(row, dict)][:max_results]
    except Exception as e:
        api_usage.record_request("firecrawl", ok=False, error=type(e).__name__)
        _log.warning("firecrawl_search failed: %s", str(e)[:120])
        return []


def serpapi_search(query: str, max_results: int = 5, **_unused) -> list:
    """Последний резерв веб-поиска (Google через SerpAPI, ключ SERP_API_KEY): [{title, url, content}]."""
    if not config.SERP_API_KEY or not api_usage.has_budget("serpapi"):  # месячный лимит бережём до конца
        return []
    try:
        r = requests.get("https://serpapi.com/search.json", timeout=tracking.bounded_timeout(15), params={
            "engine": "google", "q": query, "num": max_results, "hl": "en", "api_key": config.SERP_API_KEY,
        })
        ok = 200 <= r.status_code < 300
        api_usage.record_request("serpapi", ok=ok, status_code=r.status_code,
                                 error="" if ok else f"HTTP {r.status_code}")
        if not ok:
            return []
        return [{"title": row.get("title", ""), "url": row.get("link", ""), "content": row.get("snippet", "")}
                for row in (r.json().get("organic_results") or [])[:max_results] if row.get("link")]
    except Exception as e:
        api_usage.record_request("serpapi", ok=False, error=type(e).__name__)
        _log.warning("serpapi_search failed: %s", str(e)[:120])
        return []


def serpapi_events(query: str, max_results: int = 10) -> list:
    """Афиша города из Google Events через SerpAPI (ярмарки, фестивали, рынки — по всей Европе): [{title, url,
    content}], content — «когда · место, адрес · описание»; нет ключа или бюджета, сбой — []."""
    if not config.SERP_API_KEY or not api_usage.has_budget("serpapi"):
        return []
    try:
        r = requests.get("https://serpapi.com/search.json", timeout=tracking.bounded_timeout(15), params={
            "engine": "google_events", "q": query, "hl": "en", "api_key": config.SERP_API_KEY,
        })
        ok = 200 <= r.status_code < 300
        api_usage.record_request("serpapi", ok=ok, status_code=r.status_code,
                                 error="" if ok else f"HTTP {r.status_code}")
        if not ok:
            return []
        rows = []
        for row in (r.json().get("events_results") or [])[:max_results]:
            if not isinstance(row, dict) or not row.get("link") or not row.get("title"):
                continue
            when = str((row.get("date") or {}).get("when") or "")
            venue = str((row.get("venue") or {}).get("name") or "")
            address = ", ".join(str(part) for part in row.get("address") or [] if part)
            place = address if venue and venue in address else ", ".join(part for part in (venue, address) if part)
            content = " · ".join(part for part in (when, place, str(row.get("description") or "")) if part)
            rows.append({"title": row["title"], "url": row["link"], "content": content})
        return rows
    except Exception as e:
        api_usage.record_request("serpapi", ok=False, error=type(e).__name__)
        _log.warning("serpapi_events failed: %s", str(e)[:120])
        return []


def serpapi_maps(query: str, max_results: int = 20) -> list:
    """Места из Google Maps через SerpAPI («best restaurants in Alkmaar Netherlands»): [{name, rating, reviews, price,
    type, address, description, thumbnail, place_id}]; нет ключа или бюджета — []; сбой — исключение (вызывающий
    ставит паузу)."""
    if not config.SERP_API_KEY or not api_usage.has_budget("serpapi"):
        return []
    r = requests.get("https://serpapi.com/search.json", timeout=tracking.bounded_timeout(15), params={
        "engine": "google_maps", "type": "search", "q": query, "hl": "en", "api_key": config.SERP_API_KEY,
    })
    ok = 200 <= r.status_code < 300
    api_usage.record_request("serpapi", ok=ok, status_code=r.status_code, error="" if ok else f"HTTP {r.status_code}")
    r.raise_for_status()
    rows = []
    for row in (r.json().get("local_results") or [])[:max_results]:
        if not isinstance(row, dict) or not row.get("title"):
            continue
        rows.append({"name": str(row["title"]), "rating": float(row.get("rating") or 0),
                     "reviews": int(row.get("reviews") or 0), "price": str(row.get("price") or ""),
                     "type": str(row.get("type") or ", ".join(row.get("types") or [])),
                     "address": str(row.get("address") or ""), "description": str(row.get("description") or ""),
                     "thumbnail": str(row.get("thumbnail") or ""), "place_id": str(row.get("place_id") or "")})
    return rows


_OVERPASS_SERVERS = ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
                     "https://overpass.kumi.systems/api/interpreter")


def osm_places(lat, lon, amenities="restaurant", cuisine="", radius=3000, limit=60, key="amenity") -> list:
    """Заведения из OpenStreetMap (Overpass API, бесплатно, без ключа) в радиусе от точки: [{name, type, cuisine,
    address, website, lat, lon}]; amenities — «restaurant|cafe», cuisine — регулярка тега cuisine («italian|pizza»).
    key="shop" — магазины («clothes|boutique»). Оценок в OSM нет. Сервер не ответил — запасной; оба упали — исключение (вызывающий ставит паузу)."""
    if lat is None or lon is None:
        return []
    cuisine_filter = f'["cuisine"~"{cuisine}",i]' if cuisine else ""
    import math
    dy, dx = radius / 111000, radius / (111000 * max(0.1, math.cos(math.radians(float(lat)))))
    bbox = f"{float(lat) - dy:.5f},{float(lon) - dx:.5f},{float(lat) + dy:.5f},{float(lon) + dx:.5f}"
    query = (f'[out:json][timeout:25][bbox:{bbox}];nwr["{key}"~"^({amenities})$"]["name"]{cuisine_filter};'
             f'out center tags {int(limit)};')  # bbox легче around: реже 504 у перегруженных серверов
    data = None
    for server in _OVERPASS_SERVERS:  # основной сервер часто отвечает 429/504 — тогда запасной
        try:
            r = requests.post(server, data={"data": query}, timeout=tracking.bounded_timeout(25),
                              headers={"User-Agent": "morning-bot", "Accept": "application/json"})
            r.raise_for_status()
            data = r.json()  # ошибка сервера приходит HTML со статусом 200 — тут исключение, и дальше запасной
            break
        except Exception:
            if server == _OVERPASS_SERVERS[-1]:
                raise
            _log.info("overpass: %s failed, trying next server", server, exc_info=True)
    rows = []
    for element in (data or {}).get("elements") or []:
        tags = element.get("tags") or {}
        center = element.get("center") or element
        if not tags.get("name") or center.get("lat") is None:
            continue
        kinds = [part.strip().replace("_", " ") for part in str(tags.get("cuisine") or "").split(";") if part.strip()]
        street = " ".join(part for part in (tags.get("addr:street"), tags.get("addr:housenumber")) if part)
        rows.append({"name": str(tags["name"]), "cuisine": ", ".join(kinds),
                     "type": f"{kinds[0].title()} {tags.get(key, 'restaurant')}" if kinds
                     else str(tags.get(key) or "restaurant").replace("_", " ").title(),
                     "address": street, "website": str(tags.get("website") or tags.get("contact:website") or ""),
                     "lat": float(center["lat"]), "lon": float(center["lon"])})
    return rows


def web_search(query: str, max_results: int = 5, include_domains=None, *, scenario: str = "",
               allow_tavily: bool = False, search_priority: str = "firecrawl",
               topic: str = "general", time_range: str = "",
               start_date: str = "", end_date: str = "",
               require_published_date: bool = False) -> list:
    """Search only through an explicitly chosen provider policy.

    Tavily is not a universal fallback: callers must opt in with one of the
    current-information scenarios above.
    """
    query = english_search_query(query, scenario)
    out, seen = [], set()
    domains = tuple(str(value).strip().casefold() for value in (include_domains or []) if str(value).strip())
    tavily_enabled = bool(allow_tavily and _tavily_allowed(scenario))
    providers = ((tavily_search, firecrawl_search) if search_priority == "tavily" and tavily_enabled
                 else ((firecrawl_search, tavily_search) if tavily_enabled else (firecrawl_search,)))
    if scenario:
        providers = (*providers, serpapi_search)  # оба основных молчат (лимит, сбой) — SerpAPI
    for provider in providers:
        rows = (provider(query, max_results=max_results, include_domains=domains,
                         scenario=scenario, topic=topic, time_range=time_range,
                         start_date=start_date, end_date=end_date)
                if provider is tavily_search else provider(
                    query, max_results=max_results, topic=topic, time_range=time_range,
                ))
        for item in rows:
            url = (item.get("url") or "").strip()
            if require_published_date and not (
                item.get("published_date") or item.get("publishedAt") or item.get("date")
            ):
                continue
            if domains:
                try:
                    from urllib.parse import urlparse
                    host = (urlparse(url).hostname or "").casefold()
                except Exception:
                    host = ""
                if not any(host == domain or host.endswith("." + domain) for domain in domains):
                    continue
            if not url or url in seen:
                continue
            seen.add(url)
            out.append(item)
            if len(out) >= max_results:
                return out
        if out:
            return out
    return out
