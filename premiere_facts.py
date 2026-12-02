"""Факты о премьере недели (альбом, фильм, сериал) для живого описания: свой источник → Википедия → веб-поиск.

Описание без фактов превращается в жанровое клише («Мечтательный инди-поп с шумными гитарами»). Цепочка находит
2–4 предложения о премьере: обзор TMDb у фильма и сериала, первую часть статьи английской Википедии, иначе сниппеты
рецензий из общего поиска (`research.web_search`, сценарий `premiere_facts`). Найденное хранится полгода, пустой
результат — неделю: поиск не повторяется на каждом открытии. Текст — на языке источника; по-русски его пишет AI.
"""
import logging
import re
import time

import config
import store

_log = logging.getLogger(__name__)

_TTL = 183 * 86400  # найденные факты
_EMPTY_TTL = 7 * 86400  # «ничего не нашлось» — повторить не раньше
_MAX_CHARS = 900
_KIND_WORDS = {"music": ("album", "ep", "mixtape", "record"), "movie": ("film", "movie", "documentary"),
               "series": ("series", "show", "miniseries", "season", "sitcom", "drama")}


def _clean(text) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(text or "")).split())[:_MAX_CHARS]


def _title(kind, item) -> str:
    return " ".join(str(item.get("title") or item.get("name") or "").split())


def _year(item) -> str:
    for key in ("release_date", "first_air_date", "air_date", "date"):
        value = str(item.get(key) or "")
        if value[:4].isdigit():
            return value[:4]
    return ""


def _own(kind, item) -> str:
    """Фильм и сериал — обзор TMDb (русский или английский резерв); у альбома своего текста нет."""
    if kind == "music":
        return ""
    overview = _clean(item.get("overview"))
    if overview:
        return overview
    import tmdb
    return _clean(tmdb.english_overview(item.get("id"), "tv" if kind == "series" else "movie"))


def _about_this(kind, item, intro) -> bool:
    """Статья про эту премьеру: в начале — вид (album / film / series) и артист или год выхода."""
    head = intro[:300].casefold()
    if not any(re.search(rf"\b{word}\b", head) for word in _KIND_WORDS[kind]):
        return False
    artist = str(item.get("artist") or "").casefold()
    year = _year(item)
    return bool((artist and artist in head) or (year and year in head))


def _wikipedia(kind, item) -> str:
    import wikidata_books
    title = _title(kind, item)
    if not title:
        return ""
    query = (f'"{title}" {item.get("artist") or ""} album' if kind == "music"
             else f'"{title}" {_year(item)} {"TV series" if kind == "series" else "film"}')
    for found in wikidata_books.search_titles(query.strip(), "en", 3):
        intro = wikidata_books.article_intro("en", found, 3)
        if intro and _about_this(kind, item, intro):
            return _clean(intro)
    return ""


def _web(kind, item) -> str:
    import research
    title = _title(kind, item)
    if not title:
        return ""
    if kind == "music":
        query = f'"{title}" {item.get("artist") or ""} album review'
    elif kind == "series":
        season = int(item.get("season_number") or 0)
        query = f'"{title}" {"season " + str(season) if season > 1 else "series"} {_year(item)} review'
    else:
        query = f'"{title}" {_year(item)} film plot review'
    rows = research.web_search(" ".join(query.split()), max_results=3, scenario="premiere_facts", allow_tavily=True)
    key_words = [word for word in re.findall(r"\w+", title.casefold()) if len(word) > 2] or [title.casefold()]
    parts = [_clean(row.get("content") or row.get("description")) for row in rows or ()]
    parts = [part for part in parts if part and any(word in part.casefold() for word in key_words)]
    return _clean(" ".join(parts))


def facts(kind, key, item) -> str:
    """2–4 предложения о премьере для описания; key — ключ премьеры (leisure_hub._premiere_key или артист|альбом).
    Свой источник → Википедия → веб-поиск; сбой источника — следующий; ничего — "" (повтор через неделю)."""
    saved = (store._load(config.PREMIERE_FACTS_KEY) or {}).get(key)
    now = time.time()
    if isinstance(saved, dict):
        age = now - float(saved.get("ts") or 0)
        if saved.get("text") and age < _TTL:
            return str(saved["text"])
        if not saved.get("text") and age < _EMPTY_TTL:
            return ""
    text, source = "", ""
    for name, finder in (("own", _own), ("wikipedia", _wikipedia), ("web", _web)):
        try:
            text = finder(kind, item)
        except Exception as error:
            _log.info("premiere facts: %s unavailable for %s: %r", name, key, error)
            text = ""
        if text:
            source = name
            break
    entry = {"ts": now, "text": text, "source": source}
    store.mutate_kv(config.PREMIERE_FACTS_KEY, lambda data: (
        {**(data if isinstance(data, dict) else {}), key: entry}, None))
    return text
