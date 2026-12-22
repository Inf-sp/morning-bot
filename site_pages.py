"""Страницы сайта «DM | Daily Manager» (docs/site.md): Гардероб, Кухня, Обучение, Досуг — только то, что уже собрано ботом.

Без сети, ИИ и фоновых сборок; картинки ищет только warm_pictures. Образ, блюдо, фраза, фильм и сериал приходят на сайт с днём (daily_site.snapshot), здесь — остальное."""
import logging
import time
from datetime import datetime, timedelta

import config
import store
from ui import site as site_ui

_log = logging.getLogger(__name__)
WORDS_MAX, LIBRARY_MAX, CONCERTS_MAX = 2000, 400, 12  # весь пакет — до 512 КБ (MAX_BODY в web/worker.js)
PICTURES_SECONDS = 120  # сколько искать постеры и фото за один раз; что не успели — в следующую ночь
_KINDS = {"сериал": "tv", "фильм": "movie"}


def _wardrobe(cid) -> dict:
    import style_journal
    import wardrobe
    import wardrobe_model as model
    history = store.get_wardrobe_history(cid)
    zones = {zone: [] for zone in model.ZONE_ORDER}
    for zone, _subcategory, item in model.flat_items(store.load_wardrobe(cid)):
        zones[zone if zone in zones else "Другое"].append(
            {"name": model.public_item_name(item), "last": wardrobe.last_look_date(item, history)})
    stats = ((wardrobe._get_cached_look(cid) or {}).get("look_data") or {}).get("stats") or {}
    return {"closet": [{"name": model.public_zone_name(zone), "items": items} for zone, items in zones.items() if items],
            "forgotten": stats.get("forgotten") or {},
            "article": style_journal._load(style_journal._key(cid)).get("url")}


def _kitchen(cid) -> dict:
    import day_menu
    import fridge
    import fridge_model as model
    import restaurants
    import vacation
    menu = day_menu.get_cached_day_menu(cid) or {}
    found = {"article": restaurants.article_url(cid)}
    if menu and not vacation.active(cid):
        import settings
        dish = (menu.get("dishes") or {}).get(day_menu.home_meals(settings.food_meals(cid))[0]) or {}
        tomorrow = datetime.now(config.TZ).date() + timedelta(days=1)
        found |= {"fact": day_menu.dish_fact(menu.get("cuisine"), dish),
                  "cuisine": day_menu.cuisine_label(menu.get("cuisine")),
                  "tomorrow": day_menu.cuisine_label(day_menu.planned_cuisine(cid, tomorrow, menu.get("cuisine")))}
    marked = set(model.favorite_ids(fridge._load_products(cid)))
    found["products"] = [{"name": model._CAT_BTN_LABEL[category], "items": names} for category in model._CAT_ORDER
                         if (names := [name for gid, name, _examples, _keys in model.GROUPS[category] if gid in marked])]
    return found


def _learning(cid) -> dict:
    import dictionary_views
    import language_journal
    import learning
    import live_language
    import srs
    from dictionary_model import display_term, entry_term, entry_translation
    if not store.learning_is_enabled(cid):
        return {}
    code = learning._active_language_code(cid)
    topic = live_language.grammar_of_day(cid, code)
    words = [[display_term(entry_term(entry), entry.get("article") or ""), entry_translation(entry),
              dictionary_views._dictionary_category(entry), int(srs.is_due(srs.normalize_state(entry)))]
             for entry in dictionary_views._dict_lang_entries(cid, code)]
    return {"lang": code, "topic": site_ui.topic(topic, live_language.lesson_card(topic.get("id"))) if topic else {},
            "words": words[:WORDS_MAX], "article": language_journal._load(cid).get("url") if code == "nl" else ""}


def pick_poster(pick, fetch=False) -> str:
    """Постер карточки дня: из самой карточки, у старой — по названию."""
    import countries
    year = next(iter(pick.get("meta") or ()), "")
    return pick.get("poster") or countries.title_poster(pick["name"], pick.get("kind") or "", year, fetch)


def _premiere_poster(kind, item, fetch=False) -> str:
    """Постер премьеры или обложка альбома; у сезона из фильмотеки своего постера нет — берём постер сериала."""
    import countries
    if kind == "music":
        return item.get("cover") or ""
    return item.get("poster_vertical") or countries.title_poster(
        item.get("title") or item.get("name") or "", "tv" if kind == "series" else "movie", "", fetch)


def _library(cid) -> list:
    """Записи «Моей фильмотеки»: (название, «фильм» или «сериал», год); вида и года может не быть."""
    import leisure_collection
    items = map(leisure_collection._movie_parts, store.get_list(config.FAVORITE_MOVIES_KEY, cid) or [])
    return [item for item in items if item[0]][:LIBRARY_MAX]


def warm_pictures(cid) -> None:
    """Ищет постеры и фото артистов: сначала те, которых нет, потом обновляет старые (раз в месяц)."""
    import countries
    import leisure_concerts
    import leisure_hub
    wanted = [lambda fetch, pick=pick: pick_poster(pick, fetch) for pick in leisure_hub.today_data(cid)["picks"]]
    wanted += [lambda fetch, kind=kind, item=item: _premiere_poster(kind, item, fetch)
               for kind, items in leisure_hub.hub_premieres(cid, datetime.now(config.TZ).date()).items() for item in items]
    wanted += [lambda fetch, name=item["artist"]: countries.artist_photo(name, fetch=fetch)
               for item in leisure_concerts.cached_favorite_concerts(cid, CONCERTS_MAX)]
    wanted += [lambda fetch, name=name, kind=_KINDS.get(kind, ""), year=year: countries.title_poster(name, kind, year, fetch)
               for name, kind, year in _library(cid)]
    deadline = time.monotonic() + PICTURES_SECONDS
    for find in sorted(wanted, key=lambda find: bool(find(False))):
        if time.monotonic() > deadline:
            break
        find(True)


def _leisure(cid) -> dict:
    import countries
    import leisure_article
    import leisure_concerts
    import leisure_hub
    from ui import leisure as leisure_ui
    today = datetime.now(config.TZ).date()
    premieres = [site_ui.premiere(leisure_ui.today_week_premiere(kind, item), item, _premiere_poster(kind, item))
                 for kind, items in leisure_hub.hub_premieres(cid, today).items() for item in items]
    concerts = [site_ui.concert(item, countries.artist_photo(item["artist"], fetch=False))
                for item in leisure_concerts.cached_favorite_concerts(cid, CONCERTS_MAX)]
    library = [site_ui.title(name, kind, year, countries.title_poster(name, _KINDS.get(kind, ""), year, False))
               for name, kind, year in _library(cid)]
    saved = leisure_article._saved(cid)
    return {"premieres": premieres, "concerts": concerts, "library": library,
            "article": saved.get("url") if saved.get("week") == leisure_article._week(cid).isoformat() else ""}


def build(cid) -> dict:
    """{раздел: данные}. Раздел не собрался — на сайте его нет, остальные на месте."""
    pages = {}
    for name, section in (("wardrobe", _wardrobe), ("kitchen", _kitchen), ("learning", _learning), ("leisure", _leisure)):
        try:
            pages[name] = {key: value for key, value in section(cid).items() if value}
        except Exception:
            _log.warning("site: page %s unavailable", name, exc_info=True)
    return pages
