"""Personal movie recommendation flow extracted from the movie controller."""

import logging
import asyncio
from datetime import datetime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import config
import leisure_movies
import movie_engine
import recommendation_stoplist
import settings
import store
import tmdb
import tracking
import util
from leisure_collection import (
    canonical_movie_label,
    content_recommend,
    movie_title_for_lookup,
    normalize_movie_items,
)
from ui.navigation import nav_row
import rich_delivery

_log = logging.getLogger(__name__)


def _movie_prefs(cid):
    """Предпочтения кино из настроек → dict для движка (приоритеты, не запреты)."""
    # Тип (фильмы/сериалы) и новизна больше не выбираются — старые сохранённые значения не действуют.
    return {
        "type_pref": None,
        "recency": None,
        "min_rating": _as_float(settings.get(cid, "movie_min_rating", None)),
        "regions_off": regions_off(cid),
        "genres": favorite_genres(cid),
    }


# Любимые жанры «Моей фильмотеки» — строгий фильтр подбора: (подпись, id жанра фильма TMDb, id жанра сериала | None).
# У сериалов в TMDb свои жанры: ужасов, триллеров и мелодрам нет, фантастика — 10765, боевик — 10759.
FAVORITE_GENRES = [
    ("Комедия", 35, 35), ("Драма", 18, 18), ("Фантастика", 878, 10765), ("Триллер", 53, None),
    ("Ужасы", 27, None), ("Романтика", 10749, None), ("Детектив", 9648, 9648), ("Криминал", 80, 80),
    ("Боевик", 28, 10759), ("Анимация", 16, 16),
]


def favorite_genres(cid) -> list:
    """Выбранные любимые жанры (id жанров фильмов); старый профиль без ключа — пусто, неизвестные id не читаются."""
    known = {movie_id for _label, movie_id, _tv in FAVORITE_GENRES}
    raw = settings.get(cid, "movie_genres", None) or []
    picked = set()
    for value in raw if isinstance(raw, list) else []:
        try:
            picked.add(int(value))
        except (TypeError, ValueError):
            continue
    return sorted(picked & known)


def genre_ids_for(genres, kind="movie") -> list:
    """Id жанров TMDb своего типа; у сериала жанр без пары (Триллер, Ужасы, Романтика) не фильтрует."""
    tv = kind == "tv"
    return sorted({(tv_id if tv else movie_id) for _label, movie_id, tv_id in FAVORITE_GENRES
                   if movie_id in set(genres or []) and (tv_id if tv else movie_id)})


def genre_ok(tm, prefs) -> bool:
    """Строгий фильтр любимых жанров: без выбора — любой, иначе хотя бы один выбранный жанр (OR)."""
    wanted = set((prefs or {}).get("genre_ids") or [])
    return not wanted or bool(wanted & set((tm or {}).get("genre_ids") or []))


# С понедельника по четверг — короткий вечер: фильм до ~2 ч 10 мин, серия до ~50 мин; с пятницы — без ограничения.
WEEKDAY_MAX_MINUTES = {"movie": 130, "tv": 50}


def runtime_limit(kind, day=None):
    day = day or datetime.now(config.TZ).date()
    return WEEKDAY_MAX_MINUTES.get(kind) if day.weekday() < 4 else None


def minutes_of(tm) -> int:
    """Длительность фильма или серии в минутах из деталей TMDb; 0 — неизвестна."""
    return int((tm or {}).get("runtime") or (tm or {}).get("episode_runtime") or 0)


def fits_runtime(tm, limit) -> bool:
    """Неизвестная длительность не отсекает: лучше показать, чем остаться без варианта."""
    minutes = minutes_of(tm)
    return not limit or not minutes or minutes <= limit


def _kind_prefs(cid, kind="movie"):
    """Предпочтения подбора строго одного типа: «Фильмы» — только фильмы, «Сериалы» — только сериалы.

    max_runtime — будний вечер (пн–чт): длинный фильм или серия уступают более коротким.
    """
    kind = "tv" if kind == "tv" else "movie"
    base = _movie_prefs(cid)
    return {**base, "type_pref": kind, "only": kind, "max_runtime": runtime_limit(kind),
            "genre_ids": genre_ids_for(base.get("genres"), kind)}


def _rec_key(cid, kind="movie"):
    """Ключ last_recos и карточки дня: у сериалов свой, чтобы открытые карточки фильма и сериала не мешали."""
    return f"{cid}|tv" if kind == "tv" else str(cid)


def _of_kind(tm, kind) -> bool:
    return bool(tm) and (tm.get("kind") or "movie") == kind


def regions_off(cid) -> list:
    """Выключенные регионы кино: [asia, africa…]; по умолчанию включены все."""
    import countries
    saved = settings.get(cid, "movie_regions_off", []) or []
    return [key for key, _label in countries.REGIONS if key in saved]


_INCLUSIVE_MOVIE_TITLES = (
    "Moonlight", "Portrait of a Lady on Fire", "Nimona",
    "Heartstopper", "It's a Sin", "Pose",
)


async def _inclusive_movie_pick(cid, prefs):
    """Проверенный ЛГБТ-проект, подходящий типу и минимальному рейтингу."""
    excluded = movie_engine._excluded_norms(cid)
    type_pref = prefs.get("type_pref")
    min_rating = float(prefs.get("min_rating") or 0)
    for title in _INCLUSIVE_MOVIE_TITLES:
        try:
            tm = await asyncio.to_thread(tmdb.lookup_title, title)
        except Exception:
            continue
        if not tm or movie_engine._norm(tm.get("name")) in excluded:
            continue
        if type_pref and tm.get("kind") != type_pref:
            continue
        if float(tm.get("rating") or 0) < min_rating:
            continue
        tm = {**tm, "lgbt": True}
        it = {
            "title": tm.get("name") or title,
            "title_en": tm.get("name_en") or title,
            "hook": "ЛГБТ-история с сильными отзывами и близким тебе настроением.",
        }
        return it, tm
    return None


def _as_float(v):
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


async def _tmdb_engine_pick(cid, prefs=None, timeout=None):
    """Возвращает (it, tm) из TMDb-движка или (None, None), если данных мало.

    tm — нормализованный TMDb-dict кандидата (совместим с карточкой), дополненный
    деталями и полем because. it — лёгкий dict с title/hook для совместимости.
    """
    if prefs is None:
        prefs = _movie_prefs(cid)
    try:
        # С холодным кэшем движок делает десятки TMDb-запросов; без лимита он
        # съедает весь бюджет действия, и резерву уже нечем подобрать фильм.
        cands, taste = await asyncio.wait_for(
            asyncio.to_thread(movie_engine.recommend, cid, prefs), timeout=timeout,
        )
    except Exception:
        return None, None
    if prefs.get("only"):  # «Фильмы» / «Сериалы» — строго свой тип
        cands = [c for c in cands if (c.get("kind") or "movie") == prefs["only"]]
    if not cands:
        return None, None
    # Детали TMDb — сеть: не в потоке событий бота.
    return await asyncio.to_thread(_first_allowed_card, cid, cands, prefs)


_REGION_CHECKS = 5  # в списках TMDb у фильмов нет страны — проверяем по деталям первых кандидатов


def _first_allowed_card(cid, cands, prefs, reason=None):
    """Первый кандидат, чья страна производства (детали TMDb) не в выключенном регионе
    и длительность подходит будному вечеру (max_runtime)."""
    import countries
    off = (prefs or {}).get("regions_off")
    limit = (prefs or {}).get("max_runtime")
    for c in cands[:_REGION_CHECKS] if off or limit else cands[:1]:
        it, tm = _candidate_to_card(cid, c, reason=reason)
        if countries.allowed(tm, off) and fits_runtime(tm, limit):
            return it, tm
    return None, None


def _candidate_to_card(cid, c, reason=None):
    """Обогащает кандидата деталями и строит (it, tm) для карточки.

    reason — явный источник рекомендации, если не «обычная» (Recommendations/Similar
    по любимому): {"kind": "genre", "label": "Комедия"}.
    Если reason не передан, источник — anchor-поля кандидата (because/via/anchors).

    ВАЖНО: tmdb.detail() отдаёт объект из общего TTL-кэша (по ссылке, не копию) —
    его нельзя мутировать напрямую, иначе персональное поле «because» одного
    пользователя утечёт в карточку другого пользователя/другого запроса для того же
    тайтла (баг: «Потому что понравился Элита» у сериала, никак не связанного с Элитой).
    Поэтому здесь всегда делаем dict(det) перед добавлением полей.
    """
    tm = dict(c)
    try:
        det = tmdb.detail(c.get("id"), c.get("kind"))
        if det:
            det = dict(det)  # копия — не мутируем общий кэш tmdb.detail
            tm = det
    except Exception:
        _log.debug("_candidate_to_card: ignored error", exc_info=True)
    if reason is not None:
        tm["reason"] = reason
    else:
        tm["because"] = c.get("because")
        tm["via"] = c.get("via")
        tm["shared_genres"] = c.get("shared_genres") or []
        tm["anchors"] = c.get("anchors")
    it = {"title": tm.get("name", ""), "title_en": tm.get("name_en", ""),
          "hook": _reason_text(tm)}
    return it, tm


def _reason_text(tm):
    """Причина рекомендации — плоский текст (для it["hook"], фолбэков без карточки-TMDb)."""
    reason = tm.get("reason")
    if reason:
        return _reason_label(reason)
    # Строку «Потому что вам понравился …» в карточке не пишем; «Подходит по жанрам» —
    # тоже: жанры уже в строке рейтинга. Связь с любимым остаётся только в ранжировании.
    return ""


def _reason_label(reason):
    # Подборку по жанру (единственный явный reason) на карточке не подписываем.
    return ""


async def _llm_movie_pick(cid, used):
    """Старый LLM-путь как фолбэк движка. Времени на проверку нет — только не скрытый, не любимый и не показанный
    вариант (раньше уходил первый как есть)."""
    def quick(candidates):
        excluded = movie_engine._excluded_norms(cid)
        item = next((item for item in candidates
                     if movie_engine._norm(item.get("title")) not in excluded), None)
        return (item, None) if item else (None, None)

    items = []
    for _ in range(2):
        try:
            data = await asyncio.to_thread(content_recommend, "movie", str(cid))
            items = leisure_movies._normalize_movie_items(data.get("items", []) if isinstance(data, dict) else [])
        except Exception:
            items = []
        if items:
            break
    if not items:
        items = leisure_movies._fallback_movie_items(cid)
    if not items:
        return None, None
    remaining = tracking.remaining_action_seconds()
    timeout = min(5.0, remaining - 0.5) if remaining is not None else 5.0
    if timeout <= 0.2:
        return quick(items)
    try:
        picked = await asyncio.wait_for(
            asyncio.to_thread(leisure_movies._pick_good_movie, items, used, _movie_prefs(cid)), timeout=timeout)
    except Exception:
        return quick(items)
    if picked[0] is not None:
        return picked
    fallbacks = leisure_movies._fallback_movie_items(cid)
    if fallbacks and fallbacks != items:
        remaining = tracking.remaining_action_seconds()
        timeout = min(5.0, remaining - 0.5) if remaining is not None else 5.0
        if timeout <= 0.2:
            return quick(fallbacks)
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(leisure_movies._pick_good_movie, fallbacks, used, _movie_prefs(cid)), timeout=timeout)
        except Exception:
            return quick(fallbacks)
    return None, None

async def _stale_card(bot, cid, kind):
    """Кнопка старой карточки (по позиции или забытый ключ): данные не трогаем — подсказка и актуальная карточка."""
    import ack
    await ack.notice(bot, cid, "Эта карточка устарела — вот актуальная.")
    await leisure_movies.send_current_movie(bot, cid, kind)


async def movie_dislike(bot, cid, ref, kind="movie"):
    title = leisure_movies.card_title(cid, ref)
    if not title:
        await _stale_card(bot, cid, kind)
        return
    recommendation_stoplist.add(cid, "movie", title, "hidden")
    import ack
    await ack.notice(bot, cid, f"Больше не предложу «{title}».")  # видно только нажавшему, исчезает само
    await _advance_movie(bot, cid, kind)

def _relaxed_pick(cid, kind="movie", avoid=()):
    """Строгий подбор пуст — смягчаем по ступеням, только свой тип: без порога рейтинга, длительности
    и года, ниже ступени качества (выключенные регионы и любимые жанры — никогда) → то же, но и показанные раньше → тренд недели TMDb. Любимые, «Пропустить»
    и текущая карточка (avoid) не возвращаются. Ничего — (None, None)."""
    avoid = {movie_engine._norm(title) for title in avoid}
    import countries
    prefs = {**_kind_prefs(cid, kind), "min_rating": 0, "max_runtime": None}
    off = regions_off(cid)
    for allow_shown in (False, True):
        try:
            cands, _taste = movie_engine.recommend(cid, prefs, relaxed=True, allow_shown=allow_shown)
        except Exception:
            _log.info("relaxed movie pick failed", exc_info=True)
            cands = []
        cands = [c for c in cands if (c.get("kind") or "movie") == kind and movie_engine._norm(c.get("name")) not in avoid
                 and genre_ok(c, prefs)]
        if cands:
            return _candidate_to_card(cid, cands[0])
    excluded = movie_engine._excluded_norms(cid, include_shown=False) | avoid
    try:
        trend = tmdb.trending(kind) or []
    except Exception:
        trend = []
    for c in trend:
        if ((c.get("kind") or kind) == kind and movie_engine._norm(c.get("name")) not in excluded
                and countries.allowed(c, off) and genre_ok(c, prefs)):
            return _candidate_to_card(cid, c)
    return None, None


async def _advance_movie(bot, cid, kind="movie"):
    """Загрузить следующую рекомендацию кино и показать карточку (Recommendations/Similar по любимым).

    Подбор не уложился в лимит действия — короткое «пришлю позже», карточка приходит из фона.
    """
    rec = store.last_recos.get(_rec_key(cid, kind), {"kind": kind, "items": []})
    rec.pop("category", None)  # старая сессия «Выбрать жанр» — обычный подбор
    remaining = tracking.remaining_action_seconds()
    task = asyncio.ensure_future(_next_pick(cid, kind, rec, remaining))
    try:
        if remaining is None:
            it, tm = await task
        else:
            it, tm = await asyncio.wait_for(asyncio.shield(task), max(1.0, remaining - 1.0))
    except asyncio.TimeoutError:
        await bot.send_message(
            chat_id=cid, text="Подбираю дольше обычного — пришлю карточку, как только найду.",
            reply_markup=leisure_movies._movie_home_only_kb())

        async def finish():
            it, tm = await task
            await _show_next(bot, cid, kind, rec, it, tm)

        util.background(finish(), "movie advance later")
        return
    await _show_next(bot, cid, kind, rec, it, tm)


async def _next_pick(cid, kind, rec, remaining=None):
    prefs = _kind_prefs(cid, kind)
    engine_timeout = max(1.0, remaining - leisure_movies._RESERVE_SECONDS) if remaining is not None else None
    it, tm = await _tmdb_engine_pick(cid, prefs, timeout=engine_timeout)
    if it is None:
        used = leisure_movies._movie_used(cid) | {str(x).lower() for x in rec["items"]}
        it, tm = await _llm_movie_pick(cid, used)
        if not _of_kind(tm, kind) or not genre_ok(tm, prefs):  # резерв AI не знает о типе и жанрах — чужое не показываем
            it, tm = None, None
    if it is None:  # всё отфильтровано — смягчаем рейтинг и фильтры, а не ошибка
        it, tm = await asyncio.to_thread(_relaxed_pick, cid, kind, rec["items"])
    return it, tm


async def _show_next(bot, cid, kind, rec, it, tm):
    if not it:
        await send_nothing_found(bot, cid, kind)
        return
    disp = leisure_movies._display_title(it, tm)
    movie_engine.mark_shown(cid, disp)
    rec["items"].append(disp)
    store.last_recos[_rec_key(cid, kind)] = rec
    ni = len(rec["items"]) - 1
    await leisure_movies._send_movie_card(bot, cid, it, ni, tm=tm, kind=kind)


async def send_nothing_found(bot, cid, kind="movie"):
    """Ничего не подобралось. С любимыми жанрами — честное «не нашёл» и путь в предпочтения, а не чужой жанр."""
    if _kind_prefs(cid, kind)["genre_ids"]:
        text = "В любимых жанрах пока не нашёл нового — добавь жанры в предпочтениях."
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("📝 Выбрать предпочтения", callback_data="movie_prefs")],
                                   nav_row("m_leisure")])
    else:
        text, kb = "Не получилось подобрать. Попробуй ещё раз.", leisure_movies._movie_home_only_kb()
    await bot.send_message(chat_id=cid, text=text, reply_markup=kb)


# ---------- экран «Предпочтения кино» ----------
_PREF_RATING = [("6.5", "6.5"), ("7.0", "7.0"), ("7.5", "7.5"), ("8.0", "8.0")]


def _movie_prefs_kb(cid):
    rating = str(settings.get(cid, "movie_min_rating", "") or "")
    genres = set(favorite_genres(cid))
    # Любимые жанры — первыми, по одному в строке: строгий фильтр подбора Фильмов и Сериалов.
    rows = [[InlineKeyboardButton(("✅ " if movie_id in genres else "□ ") + label,
                                  callback_data=f"mpref_genre_{movie_id}")]
            for label, movie_id, _tv in FAVORITE_GENRES]
    rows.extend([[InlineKeyboardButton(("✅ " if rating == value else "□ ") + f"⭐️ {label}",
                                      callback_data=f"mpref_rating_{value}")]
                 for label, value in _PREF_RATING])
    import countries
    off = regions_off(cid)
    # Регионы — как остальные переключатели, по одному в строке: выключенный не попадает в рекомендации.
    rows.extend([[InlineKeyboardButton(("□ " if key in off else "✅ ") + label,
                                       callback_data=f"mpref_region_{key}")]
                 for key, label in countries.REGIONS])
    rows.append(nav_row("movie_favorites"))
    return InlineKeyboardMarkup(rows)


async def send_movie_prefs(bot, cid, q=None):
    text = ("🎬 Кино\n\n"
            "Любимые жанры — строгий фильтр: подбираю только выбранные. Ничего не выбрано — любые.\n\n"
            "Минимальная оценка — приоритет: я учитываю её при подборе. Регионы — строгий "
            "фильтр: из выключенного региона фильмы и сериалы не предлагаются.")
    kb = _movie_prefs_kb(cid)
    await rich_delivery.show(bot, cid, text, reply_markup=kb, query=q)


async def toggle_movie_pref(bot, cid, data, q=None):
    """Обработка mpref_* переключателей (старые mpref_type_/mpref_recency_ из истории — просто экран)."""
    if data.startswith("mpref_genre_"):
        value = data[len("mpref_genre_"):]
        known = {str(movie_id): movie_id for _label, movie_id, _tv in FAVORITE_GENRES}
        if value in known:
            current = favorite_genres(cid)
            genre = known[value]
            settings.set_(cid, "movie_genres", [g for g in current if g != genre] if genre in current
                          else sorted([*current, genre]))
    elif data.startswith("mpref_region_"):
        import countries
        key = data[len("mpref_region_"):]
        if key in dict(countries.REGIONS):
            off = regions_off(cid)
            settings.set_(cid, "movie_regions_off", [k for k in off if k != key] if key in off else [*off, key])
    elif data.startswith("mpref_rating_"):
        v = data[len("mpref_rating_"):]
        if v in {value for _label, value in _PREF_RATING}:
            current = str(settings.get(cid, "movie_min_rating", "") or "")
            settings.set_(cid, "movie_min_rating", "" if current == v else v)
    await send_movie_prefs(bot, cid, q)


async def movie_seen(bot, cid, ref, kind="movie"):
    """«Не рекомендовать»: в стоп-лист и сразу следующая рекомендация (как прежнее «Пропустить»)."""
    await movie_dislike(bot, cid, ref, kind)


async def movie_love(bot, cid, ref, q=None, kind="movie"):
    """Добавляет фильм карточки (по ключу кнопки, movie_ref) в любимые без дублей."""
    title = leisure_movies.card_title(cid, ref)
    if not title:
        await _stale_card(bot, cid, kind)
        return
    try:
        normalized = await asyncio.wait_for(
            asyncio.to_thread(normalize_movie_items, [title]), timeout=4.0,
        )
    except asyncio.TimeoutError:
        normalized = [canonical_movie_label(title)]
    if normalized:
        title = normalized[0]
    existing = {
        movie_title_for_lookup(item).casefold()
        for item in store.get_list(config.FAVORITE_MOVIES_KEY, cid)
    }
    if movie_title_for_lookup(title).casefold() not in existing:
        store.add_to_list(config.FAVORITE_MOVIES_KEY, cid, title)
    import ack
    await ack.notice(bot, cid, f"✅ «{title}» — в фильмотеке")  # видно только нажавшему, исчезает само
    await _advance_movie(bot, cid, kind)
