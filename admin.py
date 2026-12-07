"""Логика админ-панели (§ docs/admin.md).

Собирает данные для каждого экрана из access/store/tracking/ai и отдаёт готовый
MessageSpec из ui.admin. Роутинг (settings.dispatch) делегирует сюда через send_*.

Все функции — async send_*(bot, cid); гард на владельца — в settings._admin_guard.
"""
import logging
import asyncio
import glob
import os
import shutil
import time
from datetime import datetime, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import access
import config
import deploy_report
import provider_runtime
import rich_delivery
import service_monitor
from ui.constants import delete_label, ui_label
import store
import tracking
from ui import admin as ui
from ui.navigation import nav_row

_log = logging.getLogger(__name__)

DAY = 86400
_MONTHS_RU = ("", "янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")

def _one_column(markup):
    """Админка — все кнопки в один столбец, включая «Назад» и «Главная» (по просьбе владельца)."""
    if markup is None:
        return None
    return InlineKeyboardMarkup([[button] for row in markup.inline_keyboard for button in row])


async def _show(bot, cid, msg, reply_markup=None, q=None):
    await rich_delivery.show(
        bot, cid, msg, reply_markup=_one_column(reply_markup), query=q,
    )


def _log_date_time(ts) -> str:
    """Календарная отметка инцидента: в журнале нельзя оставлять одно время."""
    try:
        moment = datetime.fromtimestamp(ts, config.TZ)
        return f"{moment.day} {_MONTHS_RU[moment.month]} · {moment:%H:%M}"
    except Exception:
        return "—"


def _updated_at(ts=None) -> str:
    moment = datetime.now(config.TZ) if ts is None else datetime.fromtimestamp(ts, config.TZ)
    return moment.strftime("%H:%M")


def _plural(n, one, few, many):
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return few
    return many


def _repeat_suffix(count):
    count = int(count or 0)
    return f" · повторилось {count} {_plural(count, 'раз', 'раза', 'раз')}" if count > 1 else ""


def _error_signature(entry):
    if str(entry.get("source") or "") == "llm":
        kind = str(entry.get("kind") or "")
        # Одна сорвавшаяся цепочка может содержать разные технические ответы
        # Groq, Cloudflare и OpenRouter. Для владельца это один инцидент, а не
        # несколько якобы разных ошибок ассистента.
        if kind == "all-providers-failed":
            return "llm", kind, str(entry.get("section") or "Система")
    return (
        str(entry.get("source") or ""), str(entry.get("kind") or ""),
        str(entry.get("file") or ""), str(entry.get("error") or entry.get("msg") or "")[:240],
    )


# ================= ДОМ =================

# «Инвайт» — зелёная кнопка (явный цвет, не по подписи).
_GREEN = {"style": "success"}


def activity_line() -> str:
    """«👥 Сегодня 2 из 3 · ИИ 146 запросов · 210 тыс. токенов» — кто был в боте и сколько ушло на ИИ за день."""
    import api_usage
    from ui.admin import _tokens_label
    cids = access.get_allowed_cids()
    parts = [f"👥 Сегодня {tracking.active_today_count(cids)} из {len(cids)}"]
    usage = api_usage.ai_module_usage(1)
    requests_today = sum(int(row.get("req") or 0) for row in usage.values())
    tokens_today = sum(int(row.get("in") or 0) + int(row.get("out") or 0) for row in usage.values())
    if requests_today:
        parts.append(f"ИИ {requests_today} {_plural(requests_today, 'запрос', 'запроса', 'запросов')}")
    if tokens_today:
        parts.append(f"{_tokens_label(tokens_today)} токенов")
    top = top_ai_sections(usage)
    if top:  # где уходит ИИ: «больше всего — Кухня 40, Досуг 31, Обучение 12»
        parts.append("больше всего — " + ", ".join(f"{label} {count}" for label, count in top))
    return " · ".join(parts)


_AI_SECTION_LABELS = (("food", "Кухня"), ("cooking", "Кухня"), ("recipe", "Кухня"), ("wardrobe", "Гардероб"),
                      ("leisure", "Досуг"), ("music", "Досуг"), ("movie", "Досуг"), ("learning", "Обучение"),
                      ("dictionary", "Обучение"), ("assistant", "Ассистент"), ("myday", "Мой день"),
                      ("weather", "Мой день"), ("concert", "Досуг"))


def top_ai_sections(usage, limit=3) -> list:
    """Три раздела с наибольшим числом запросов к ИИ за день: [(«Кухня», 40), …]; модули — по разделам бота."""
    totals = {}
    for module, row in (usage or {}).items():
        name = str(module or "").casefold()
        label = next((title for prefix, title in _AI_SECTION_LABELS if name.startswith(prefix)), "Прочее")
        totals[label] = totals.get(label, 0) + int((row or {}).get("req") or 0)
    ranked = sorted(((label, count) for label, count in totals.items() if count), key=lambda item: -item[1])
    return ranked[:limit]


async def send_home(bot, cid, q=None):
    monitor_rows = service_monitor.rows(compact=True)
    errors_today = len(_active_error_rows(limit=200, include_hidden=False, summaries=False))
    kb = InlineKeyboardMarkup([
        # Ошибки за сутки — кнопкой с числом, только когда они есть; сами строки — на экране ошибок.
        *([[InlineKeyboardButton(f"⚠️ Ошибки · {errors_today}", callback_data="adm_logs")]] if errors_today else []),
        [InlineKeyboardButton("🩺 Проверить API", callback_data="adm_api_check")],
        [InlineKeyboardButton("🔄 Запустить сборку", callback_data="adm_refresh_cards")],
        [InlineKeyboardButton("👥 Пользователи", callback_data="adm_users")],
        [InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")],
    ])
    msg = ui.home(
        system_rows=monitor_rows,
        version_line=deploy_report.version_line(),
        server_line=server_line(),
        night_line=night_line(cid),
        idle_line=service_monitor.idle_line(),
        activity_line=activity_line(),
        attention=service_monitor.attention(),
    )
    await _show(bot, cid, msg, kb, q)


# ================= СЕРВЕР =================

_MB = 1024 * 1024


def _disk_part():
    usage = shutil.disk_usage(os.path.dirname(config.DATABASE_PATH) or "/")
    return f"Диск {round(usage.used * 100 / usage.total)}%"


def _memory_part():
    with open("/proc/meminfo", encoding="utf-8") as file:  # только Linux; на другой ОС строка без памяти
        info = {line.split(":")[0]: int(line.split()[1]) for line in file if ":" in line}
    return f"память {round(100 - info['MemAvailable'] * 100 / info['MemTotal'])}%"


def _database_part():
    path = config.DATABASE_PATH
    size = os.path.getsize(path) + (os.path.getsize(f"{path}-wal") if os.path.exists(f"{path}-wal") else 0)
    return f"база {max(1, round(size / _MB))} МБ"


def _day_and_time(moment):
    today = datetime.now(config.TZ).date()
    day = ("сегодня" if moment.date() == today else "вчера" if moment.date() == today - timedelta(days=1)
           else f"{moment.day} {_MONTHS_RU[moment.month]}")
    return f"{day} {moment:%H:%M}"


def _backup_part():
    newest = max(glob.glob(os.path.join(config.BACKUP_DIR, "*")), key=os.path.getmtime)
    return f"копия базы {_day_and_time(datetime.fromtimestamp(os.path.getmtime(newest), config.TZ))}"


def _uptime_part():
    minutes = int((datetime.now(config.TZ) - deploy_report._STARTED_AT).total_seconds() // 60)
    days, hours = minutes // 1440, minutes % 1440 // 60
    if days:
        return f"работает {days} дн. {hours} ч"
    return f"работает {hours} ч {minutes % 60} мин" if hours else f"работает {minutes % 60} мин"


def server_line():
    """🖥 Диск 41% · память 63% · база 18 МБ · копия базы сегодня 03:00 · работает 2 дн. 4 ч.

    Недоступный показатель (не Linux, нет базы или копий) пропускается."""
    parts = []
    for part in (_disk_part, _memory_part, _database_part, _backup_part, _uptime_part):
        try:
            parts.append(part())
        except Exception:
            _log.debug("server line: %s unavailable", part.__name__, exc_info=True)
    return "🖥 " + " · ".join(parts) if parts else None


_NIGHT_SECTIONS = (
    ("wardrobe", "Гардероб"), ("cooking", "Кухня"), ("learning", "Обучение"),
    ("leisure", "Досуг"), ("myday", "Мой день"),
)
_ARTIST_SOURCES = {"local": "артист дня — из запасного списка",
                   "related": "артист дня — похожий на артистов твоих жанров, без AI"}


def night_line(cid):
    """🌙 Ночь: всё собралось / не собралось — Досуг (концерты), Кухня; артист дня из резерва — отдельно."""
    night = store._load(config.NIGHT_WARM_KEY) or {}
    cutoff = time.time() - DAY
    fresh = {name: entry for name, entry in night.items()
             if isinstance(entry, dict) and float(entry.get("ts") or 0) >= cutoff}
    failed = [f"{label} ({', '.join(fresh[name]['steps'])})" if fresh[name].get("steps") else label
              for name, label in _NIGHT_SECTIONS if name in fresh and not fresh[name].get("ok")]
    parts = []
    if fresh:
        parts.append(f"не собралось — {', '.join(failed)}" if failed else "всё собралось")
    artist = ((store._load(config.MUSIC_RECO_CACHE_KEY) or {}).get(str(cid)) or {}).get("item") or {}
    if source := _ARTIST_SOURCES.get(str(artist.get("source") or "")):
        parts.append(source)
    return "🌙 Ночь: " + " · ".join(parts) if parts else None


async def send_api_check(bot, cid, q=None):
    """Живая проверка всех API: статус ожидания → одна строка на сервис."""
    import util
    status = None
    if q is not None:
        status = await util.StatusManager.start_inline(
            q, bot=bot, cid=cid, stages=((0, "🩺 Проверяю API..."),), preserve_message=True,
        )
    try:
        results = await service_monitor.live_check_all()
    finally:
        if status is not None:
            await status.stop(delete=True)
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🩺 Проверить снова", callback_data="adm_api_check")],
        nav_row("adm_home"),
    ])
    await _show(bot, cid, ui.api_check(results), kb, q)


_REFRESH_CARDS = (
    ("myday", "☀️ Мой день"),
    ("wardrobe", "👔 Гардероб"),
    ("cooking", "🥣 Кухня"),
    ("learning", "🧠 Обучение"),
    ("leisure", "🍿 Досуг"),
)


# Досуг по экранам: «Весь Досуг» и что видит пользователь (leisure_hub.WARM_PARTS). Категории премьер
# (prem_movie / prem_series / prem_music) кнопками не показываются, но старые кнопки работают.
_LEISURE_PARTS = (
    ("hub", "Главный экран Досуга"),
    ("premieres", "Премьеры"),
    ("cards", "Фильм, сериал и артист дня"),
    ("reads", "Статьи"),
    ("concerts", "Концерты"),
    ("events", "События города"),
)
_LEISURE_OLD_PARTS = (("prem_movie", "Премьеры фильмов"), ("prem_series", "Новые сериалы"), ("prem_music", "Новые альбомы"))


async def send_card_refresh_menu(bot, cid, q=None, *, status=""):
    rows = [
        [InlineKeyboardButton(label, callback_data="adm_refresh_leisure" if key == "leisure"
                              else f"adm_refresh_card_{key}")]
        for key, label in _REFRESH_CARDS
    ]
    rows.append(nav_row("adm_home"))
    await _show(
        bot, cid, ui.card_refresh_menu(status), InlineKeyboardMarkup(rows), q,
    )


async def send_leisure_refresh_menu(bot, cid, q=None, *, status=""):
    """«Запустить сборку → Досуг»: весь Досуг или одна часть — статьи, премьеры недели и т. п."""
    rows = [[InlineKeyboardButton("Весь Досуг", callback_data="adm_refresh_card_leisure")]]
    rows += [[InlineKeyboardButton(label, callback_data=f"adm_refresh_card_lz_{key}")] for key, label in _LEISURE_PARTS]
    rows.append(nav_row("adm_refresh_cards"))
    await _show(bot, cid, ui.card_refresh_menu(status, title="🍿 Сборка Досуга",
                                               hint="Главный экран Досуга — премьеры хаба: фильм по вкусу, новые сезоны "
                                                    "фильмотеки, альбомы любимых артистов. Остальное — свои экраны. "
                                                    "Собирается заново прямо сейчас."),
                InlineKeyboardMarkup(rows), q)


async def _refresh_leisure_part(cid, part, progress=None):
    """Часть Досуга — по-настоящему заново: кэш части сбрасывается до прогрева (иначе прогрев отдал бы дневной).
    Категория премьер (prem_*) — только свои источники и описания."""
    import leisure_hub
    if part == "hub":
        return await _refresh_leisure_hub(cid, progress)
    if part == "cards":
        leisure_hub.retire_day_cards(cid)  # фильм, сериал и артист дня — по-настоящему новые, не те же
    elif part == "concerts":
        import leisure_concerts
        leisure_concerts.invalidate_user_concerts_cache(cid)
        result = await leisure_concerts.refresh_concerts_cache(cid, force=True)  # все артисты — сейчас
        if result.get("status") == "unavailable":
            leisure_hub.failed_steps[str(cid)] = ["концерты"]
            return False
        return True
    elif part in ("premieres", "prem_movie"):
        import leisure_movies
        if progress is not None:
            await progress("премьеры кино", None)
        await leisure_movies.warm_movie_premieres_cache(cid)  # кэш кино — заново, шаг прогрева его уже не тронет
        if progress is not None:
            await progress("премьеры кино", True)
    leisure_hub.expire_part(cid, part)
    ok = await leisure_hub.warm_hub_cache(cid, only=leisure_hub.WARM_PARTS[part],
                                          kinds=leisure_hub.PART_KINDS.get(part), progress=progress)
    if ok and not await asyncio.to_thread(_leisure_part_built, cid, part):
        # Прогрев прошёл без ошибок, но показать нечего (источники или ИИ не ответили) — не «✅ собрано».
        leisure_hub.failed_steps[str(cid)] = ["ничего не собралось, источники не ответили"]
        return False
    return ok


async def _refresh_leisure_hub(cid, progress=None):
    """«Главный экран» Досуга: только его премьеры — фильм по вкусу, новые сезоны фильмотеки (все заново), релизы
    любимых артистов. Итог — что увидит пользователь: «фильм 1 · сезонов 2 · альбомов 3»."""
    import leisure_hub
    import leisure_movies
    leisure_hub.expire_hub(cid)
    await _step(progress, "фильм по вкусу", lambda: leisure_hub._warm_hub_movie(cid))
    await _step(progress, "новые сезоны", lambda: asyncio.to_thread(
        leisure_movies.favorite_new_seasons_report, cid, force=True))
    await _step(progress, "релизы любимых артистов", lambda: leisure_hub._warm_favorite_releases(cid))
    shown = await asyncio.to_thread(leisure_hub.hub_premieres, cid, leisure_hub._today_and_cc(cid)[0])
    if not shown:
        leisure_hub.failed_steps[str(cid)] = ["ничего не собралось", await asyncio.to_thread(_seasons_check_line, cid)]
        return False
    note = " · ".join(f"{label} {len(shown[kind])}" for kind, label in (
        ("movie", "фильм"), ("series", "сезонов"), ("music", "альбомов")) if shown.get(kind))
    _BUILT_NOTES[str(cid)] = f"{note}; {_seasons_check_line(cid)}"
    return True


def _seasons_check_line(cid) -> str:
    """Как прошла проверка новых сезонов: «записей 63 · сериалов найдено 14 · сезонов с датой 3 · сбоев TMDb 0»."""
    import leisure_movies
    saved = (store.get_profile(cid) or {}).get(leisure_movies.NEW_SEASONS_KEY) or {}
    items, _pending, checked = leisure_movies.favorite_new_seasons_report(cid, fetch=False)
    return (f"записей {int(saved.get('records') or 0)} · сериалов найдено {checked} · сезонов с датой {len(items)} · "
            f"сбоев TMDb {int(saved.get('errors') or 0)}")


_BUILT_NOTES = {}  # итог сборки для админа: «фильмов 5 · сериалов 3 · альбомов 2»
_PREMIERE_COUNTS = (("movie", "фильмов"), ("series", "сериалов"), ("music", "альбомов"))


def premieres_summary(cid, day=None, kinds=None) -> tuple[bool, str]:
    """Сколько премьер недели увидит пользователь (premieres_feed — с фильтром текущей недели): (все три вида есть,
    «23–29 ноября: фильмов 5 · сериалов 3 · альбомов 2» или «нет сериалов»)."""
    import leisure_hub
    from datetime import timedelta
    from ui.leisure import _format_date_label
    today = day or leisure_hub._today_and_cc(cid)[0]
    feed = leisure_hub.premieres_feed(cid, today)
    counts = {kind: sum(1 for entry_kind, _item in feed if entry_kind == kind) for kind, _label in _PREMIERE_COUNTS}
    monday = leisure_hub._week_start(today)
    sunday = monday + timedelta(days=6)
    week = (f"{monday.day}–{_format_date_label(sunday)}" if monday.month == sunday.month
            else f"{_format_date_label(monday)} – {_format_date_label(sunday)}")
    shown = [(kind, label) for kind, label in _PREMIERE_COUNTS if not kinds or kind in kinds]
    missing = [label for kind, label in shown if not counts[kind]]
    if missing:
        return False, f"нет {', '.join(missing)} — источник не ответил"
    return True, f"{week}: " + " · ".join(f"{label} {counts[kind]}" for kind, label in shown)


def _leisure_part_built(cid, part) -> bool:
    """После обновления части в Досуге есть что показать: карточки дня, готовые статьи, премьеры, события."""
    import leisure_hub
    if part == "cards":
        return bool(leisure_hub.today_data(cid)["picks"])
    if part == "reads":
        import leisure_reads
        return bool(leisure_reads.ranked(cid))
    if part == "premieres" or part in leisure_hub.PART_KINDS:
        ok, text = premieres_summary(cid, kinds=leisure_hub.PART_KINDS.get(part))
        _BUILT_NOTES[str(cid)] = text
        if not ok:
            leisure_hub.failed_steps[str(cid)] = [text]
        return ok
    if part == "events":
        import leisure_events
        return bool(leisure_events.feed(cid))
    return True


async def _step(progress, name, call):
    """Шаг сборки с живым ходом в черновике: «… образ дня» → «✓ образ дня» (или «✗»)."""
    if progress is not None:
        await progress(name, None)
    try:
        result = await call()
    except Exception:
        if progress is not None:
            await progress(name, False)
        raise
    if progress is not None:
        await progress(name, result is not False)
    return result


async def _refresh_card_cache(cid, key, bot=None, progress=None):
    if key == "wardrobe":
        import wardrobe
        store.clear_wardrobe_daylook(cid)
        return await _step(progress, "образ дня", lambda: wardrobe.warm_home_cache(cid))
    if key == "cooking":
        import day_menu
        return await _step(progress, "меню дня",
                           lambda: asyncio.to_thread(day_menu.get_day_menu, cid, None, True))
    if key == "learning":
        import learning
        learning.reset_daily_material_cache(cid)
        return await _step(progress, "материал дня и карточки тем",
                           lambda: asyncio.to_thread(learning.warm_home_cache, cid))
    if key == "leisure":
        import leisure_concerts
        import leisure_hub
        import leisure_movies
        leisure_concerts.invalidate_user_concerts_cache(cid)
        leisure_hub.retire_day_cards(cid)  # фильм, сериал и артист дня — по-настоящему новые, не те же
        await _step(progress, "премьеры кино", lambda: leisure_movies.warm_movie_premieres_cache(cid))
        import leisure_reads  # статьи дня — заново (набор без переводов иначе стоял бы до завтра)
        await _step(progress, "статьи дня", lambda: asyncio.to_thread(leisure_reads.build, cid, None, True))
        for part in ("premieres", "events"):  # сериалы, релизы любимых и афиша города — тоже заново
            leisure_hub.expire_part(cid, part)
        await _step(progress, "концерты", lambda: leisure_concerts.refresh_concerts_cache(cid, force=True))
        return await leisure_hub.warm_hub_cache(cid, progress=progress, force=True)
    if key.startswith("lz_"):
        return await _refresh_leisure_part(cid, key[3:], progress)
    if key == "myday":
        # Только «Мой день»: сводка читает кэши соседних разделов, но не пересобирает их — иначе сборка Досуга
        # (концерты всех артистов) шла минутами и экран «висел». Разделы собираются своими кнопками.
        import myday
        myday.reset_day_cache(cid)
        # Всё содержимое «Моего дня» — заново: события города и город в цифрах мимо кэшей, текущая погода.
        return await _step(progress, "погода, события и город в цифрах",
                           lambda: myday.warm_day_cache(cid, bot, force=True))
    raise ValueError("unknown admin card")


async def refresh_card(bot, cid, key, q=None):
    labels = {**dict(_REFRESH_CARDS),
              **{f"lz_{part}": f"🍿 {name}" for part, name in (*_LEISURE_PARTS, *_LEISURE_OLD_PARTS)}}
    label = labels.get(key)
    if not label:
        await send_card_refresh_menu(bot, cid, q, status="⚠️ Карточка не найдена.")
        return
    import tracking
    import util
    # Сборка из админки — долгая по смыслу (идёт с плашкой): без лимита нажатия в 10 с, иначе запросы к TMDb
    # и другим источникам через 10 с перестают уходить, и сборка «успешно» сохраняет пустоту.
    tracking.detach_action()
    status = None
    if q is not None:
        # Зелёная плашка ожидания под меню, как в разделах, пока карточка собирается.
        status = await util.StatusManager.start_inline(
            q, bot=bot, cid=cid, stages=((0, f"Собираю «{label.split(' ', 1)[-1]}»..."),),
            preserve_message=True,
        )
    refreshed = False
    try:
        result = await _refresh_card_cache(cid, key, bot)
        if result is False:
            raise RuntimeError("card cache is incomplete")
        note = _BUILT_NOTES.pop(str(cid), "")
        outcome = f"✅ {label} — собрано" + (f": {note}" if note else ".")
        refreshed = True
    except Exception:
        _log.exception("admin card refresh failed cid=%s card=%s", cid, key)
        import leisure_hub
        failed = leisure_hub.failed_steps.get(str(cid)) if key in ("leisure", "myday") or key.startswith("lz_") \
            else None
        _BUILT_NOTES.pop(str(cid), None)
        outcome = f"⚠️ {label}: не собралось — {', '.join(failed)}" if failed else f"⚠️ {label}: не собралось."
    if status is not None:
        await status.stop(delete=True)
    if key == "leisure" or key.startswith("lz_"):
        await send_leisure_refresh_menu(bot, cid, q, status=outcome)
    else:
        await send_card_refresh_menu(bot, cid, q, status=outcome)
    if key == "myday" and refreshed:
        # Кэш пересобран, но прежнее сообщение «Мой день» в чате не меняется — присылаем свежую карточку.
        import myday
        await myday.send_plany(bot, cid)


# ================= ПОЛЬЗОВАТЕЛИ =================

def _user_stats():
    from settings import notif_on, NOTIF_TYPES
    cids = access.get_allowed_cids()
    with_notifications = sum(1 for c in cids if any(notif_on(c, k) for k, _ in NOTIF_TYPES))
    now = datetime.now(config.TZ)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    activities = tracking._all()
    allowed = {str(cid) for cid in cids}
    new_today = sum(
        1 for user_cid, record in activities.items()
        if str(user_cid) in allowed and float(record.get("first_ts") or 0) >= today_start
    )
    return {
        "total": len(cids),
        "new_today": new_today,
        "active_today": tracking.active_today_count(cids),
        "new_7d": sum(1 for r in activities.values() if r.get("first_ts", 0) >= time.time() - 7 * DAY),
        "active_7d": tracking.active_count(7),
        "with_notifications": with_notifications,
        "admins": sum(1 for c in cids if access.is_owner(c)),
        "active_invites": len(access.pending_invites()),
    }


_USERS_LIST_LIMIT = 15


def _users_list():
    """Все пользователи, отсортированные по свежести активности -> [(dot, name, last_seen)]."""
    cids = access.get_allowed_cids()
    rows = []
    for c in cids:
        ts = tracking.get_activity(c).get("last_ts", 0)
        prof = store.get_profile(c)
        name = prof.get("name") or f"ID {str(c)[:4]}…"
        rows.append((ts, tracking.churn_dot(c), name, tracking.human_last_seen(c)))
    rows.sort(key=lambda r: r[0], reverse=True)
    return [(dot, name, last_seen) for _ts, dot, name, last_seen in rows]


def _removable_users():
    """Пользователи, которых можно удалить из allowlist (без owner) -> [(cid, name, last_seen)]."""
    cids = [c for c in access.get_allowed_cids() if not access.is_owner(c)]
    rows = []
    for c in cids:
        ts = tracking.get_activity(c).get("last_ts", 0)
        prof = store.get_profile(c)
        name = prof.get("name") or f"ID {str(c)[:4]}…"
        rows.append((ts, c, name, tracking.human_last_seen(c)))
    rows.sort(key=lambda r: r[0], reverse=True)
    return [(cid, name, last_seen) for _ts, cid, name, last_seen in rows]


async def send_users(bot, cid, q=None):
    stats = _user_stats()
    users_list = _users_list()
    rows = [
        [InlineKeyboardButton(ui_label("invite", "Инвайт"), callback_data="adm_invite", api_kwargs=_GREEN)],
    ]
    if _removable_users():
        rows.append([InlineKeyboardButton(delete_label("Удалить пользователя"), callback_data="adm_user_del")])
    rows.append(nav_row("adm_home"))
    msg = ui.users(stats, users_list[:_USERS_LIST_LIMIT], len(users_list), _updated_at())
    await _show(bot, cid, msg, InlineKeyboardMarkup(rows), q)


async def send_user_delete_list(bot, cid, q=None):
    removable = _removable_users()
    rows = [
        [InlineKeyboardButton(f"{name} · {last_seen}", callback_data=f"adm_user_delconfirm_{u_cid}")]
        for u_cid, name, last_seen in removable
    ]
    rows.append(nav_row("adm_users"))
    msg = ui.user_delete_list(removable)
    await _show(bot, cid, msg, InlineKeyboardMarkup(rows), q)


async def send_user_delete_confirm(bot, cid, target_cid, q=None):
    prof = store.get_profile(target_cid)
    name = prof.get("name") or f"ID {str(target_cid)[:4]}…"
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(delete_label("Удалить"), callback_data=f"adm_user_delok_{target_cid}"),
         InlineKeyboardButton("Отмена", callback_data="adm_user_del")],
    ])
    msg = ui.user_delete_confirm(name)
    await _show(bot, cid, msg, kb, q)


async def do_user_delete(bot, cid, target_cid, q=None):
    if access.is_owner(target_cid):
        await send_user_delete_list(bot, cid, q)
        return
    access.revoke_user(target_cid)
    store.purge_user(target_cid)  # вместе с доступом — все данные: шкаф, словарь, настройки, история
    await send_user_delete_list(bot, cid, q)


async def send_invite(bot, cid, q=None):
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Создать инвайт", callback_data="adm_invite_create")],
        nav_row("adm_users"),
    ])
    msg = ui.invite_prompt()
    await _show(bot, cid, msg, kb, q)


async def create_invite(bot, cid, q=None):
    code = access.create_invite()
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start={code}"
    kb = _one_column(InlineKeyboardMarkup([
        nav_row("adm_users"),
    ]))
    msg = ui.invite_created(link)
    if q is not None and getattr(q, "message", None) is not None:
        try:
            await q.message.edit_text(
                text=msg.text,
                entities=msg.entities,
                disable_web_page_preview=True,
                reply_markup=kb,
            )
            return
        except Exception:
            _log.debug("create_invite: ignored error", exc_info=True)
    await bot.send_message(
        chat_id=cid,
        text=msg.text,
        entities=msg.entities,
        disable_web_page_preview=True,
        reply_markup=kb,
    )


async def send_welcome(bot, cid, q=None):
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ Изменить", callback_data="adm_welcome_edit"),
         InlineKeyboardButton("Предпросмотр", callback_data="adm_welcome_preview")],
        nav_row("adm_users"),
    ])
    msg = ui.welcome_admin()
    await _show(bot, cid, msg, kb, q)


# ================= API И AI (единый экран, § docs/admin.md) =================

async def send_api_ai(bot, cid, q=None):
    """Compat redirect for buttons in already-sent admin messages."""
    await send_home(bot, cid, q)


def _log_error_text(entry):
    if entry.get("error"):
        return str(entry["error"])
    kind = str(entry.get("kind") or "Ошибка")
    msg = str(entry.get("msg") or "")
    if ":" in kind and kind.rsplit(":", 1)[-1].strip().endswith("Error"):
        kind = kind.rsplit(":", 1)[-1].strip()
    return f"{kind}: {msg}" if msg and not msg.startswith(f"{kind}:") else (msg or kind)


def _log_location(entry):
    file_name = str(entry.get("file") or "")
    line = int(entry.get("line") or 0)
    if not file_name:
        kind = str(entry.get("kind") or "")
        candidate = kind.split(":", 1)[0].strip()
        if candidate and candidate not in ("app", "llm", "service"):
            file_name = candidate if candidate.endswith(".py") else f"{candidate}.py"
    return file_name or "—", line


def _compact_log_row(entry):
    file_name, line = _log_location(entry)
    section = str(entry.get("section") or tracking._section_for(file_name, entry.get("source")))
    action = str(entry.get("action") or tracking._action_for(entry.get("function"), entry.get("source")))
    if str(entry.get("source") or "") == "llm":
        if str(entry.get("kind") or "") == "json-parse":
            action = "не удалось обработать ответ"
        else:
            action = "не удалось подготовить ответ"
        reason = _llm_failure_reason(entry)
        suffix = f" · причина: {reason}" if reason else ""
        return f"{_log_date_time(entry.get('ts', 0))} · {section} · {action}{suffix}"
    error = " ".join(_log_error_text(entry).split())[:170]
    location = f"{file_name}:{line}" if line else file_name
    return f"{_log_date_time(entry.get('ts', 0))} · {section} · {action} · {error} · {location}"


def _llm_failure_reason(entry):
    """Сводит технические ответы AI-цепочки к безопасной причине для админки."""
    raw_values = list(entry.get("_reason_messages") or [])
    raw_values.append(str(entry.get("error") or entry.get("msg") or ""))
    raw = " ; ".join(raw_values).casefold()
    providers = (
        ("groq", "Groq"), ("gemini", "Gemini"), ("github", "GitHub Models"),
        ("cloudflare", "Cloudflare AI"), ("cf:", "Cloudflare AI"),
        ("openrouter", "OpenRouter"),
    )
    reasons = []
    seen = set()
    for marker, label in providers:
        parts = [part.strip() for part in raw.split(";") if marker in part]
        if not parts or label in seen:
            continue
        seen.add(label)
        provider_text = " ".join(parts)
        if any(token in provider_text for token in ("429", "rate limit", "quota", "лимит")):
            detail = "лимит"
        elif any(token in provider_text for token in ("timeout", "503", "502", "504", "network", "сервис не ответил")):
            detail = "сервис не ответил"
        else:
            detail = "не ответил"
        reasons.append(f"{label} — {detail}")
    return "; ".join(reasons[:4]) or "резервы не дали ответ"


def _monitor_error_message(message, status_code):
    code = int(status_code or 0)
    if code == 429:
        return "слишком много запросов"
    if code == 400:
        return "ошибка запроса"
    if code in (408, 502, 503, 504):
        return "временно недоступен"
    if message in provider_runtime._LEGACY_ERRORS:
        return provider_runtime._LEGACY_ERRORS[message]
    return message


def _monitor_error_row(entry):
    service = str(entry.get("service") or "")
    spec = provider_runtime.SPEC_BY_KEY.get(service)
    label = spec.label if spec else service or "Сервис"
    message = str(entry.get("text") or entry.get("message") or "Ошибка").strip().rstrip(".")
    if message.startswith(f"{label}:"):
        message = message.split(":", 1)[1].strip()
    status_code = entry.get("status_code")
    message = _monitor_error_message(message, status_code)
    details = []
    fallback = str(entry.get("fallback_target") or "")
    fallback_spec = provider_runtime.SPEC_BY_KEY.get(fallback)
    if fallback_spec:
        details.append(f"резерв {fallback_spec.label}")
    recovered_at = int(entry.get("recovered_at") or 0)
    started_at = int(entry.get("started_at") or entry.get("ts") or 0)
    if recovered_at:
        duration = max(0, recovered_at - started_at)
        details.append(f"восстановлен за {max(1, round(duration / 60))} мин")
    suffix = f" · {' · '.join(details)}" if details else ""
    return f"{_log_date_time(entry.get('ts', 0))} · Система · {label} · {message}{suffix}"


def _collapse_monitor_errors(entries, window_seconds=600):
    """Сворачивает одинаковые сбои фоновой проверки в один видимый инцидент."""
    groups = []
    for entry in sorted(entries, key=lambda item: int(item.get("ts") or 0), reverse=True):
        key = (
            str(entry.get("service") or ""),
            str(entry.get("text") or entry.get("message") or "").strip().casefold(),
            int(entry.get("status_code") or 0),
            str(entry.get("exception_type") or ""),
            str(entry.get("fallback_target") or ""),
        )
        ts = int(entry.get("ts") or 0)
        match = next((group for group in groups
                      if group["key"] == key and group["latest_ts"] - ts <= window_seconds), None)
        if match is None:
            groups.append({"key": key, "latest_ts": ts, "entry": entry, "count": 1})
        else:
            match["count"] += 1
    return [(group["entry"], group["count"]) for group in groups]


def _collapse_app_errors(entries):
    """Группирует одинаковые ошибки за TTL, сохраняя последнюю точную запись."""
    groups = {}
    for entry in sorted(entries, key=lambda item: int(item.get("ts") or 0), reverse=True):
        key = _error_signature(entry)
        if key not in groups:
            groups[key] = [entry, 1, [str(entry.get("error") or entry.get("msg") or "")]]
        else:
            groups[key][1] += 1
            groups[key][2].append(str(entry.get("error") or entry.get("msg") or ""))
    result = []
    for entry, count, reasons in groups.values():
        if str(entry.get("source") or "") == "llm":
            entry = {**entry, "_reason_messages": reasons}
        result.append((entry, count))
    return result


async def clear_logs(bot, cid, q=None):
    tracking.clear_errors()
    provider_runtime.clear_history()
    await send_logs(bot, cid, q)


def _active_monitor_errors(cutoff):
    # A recovered provider incident or a request completed by a reserve did not
    # break the user-facing feature. It remains in the runtime history for
    # diagnosis, but must not spam Errors.
    return [
        entry for entry in provider_runtime.history(limit=200)
        if (
            entry.get("ts", 0) >= cutoff
            and entry.get("event_type") == "error"
            and not entry.get("recovered_at")
            and not entry.get("fallback_target")
        )
    ]


_RATE_LIMIT_TEXT = "слишком много запросов"


def _is_ai_rate_limit(entry) -> bool:
    """429 провайдера ИИ: цепочка сразу берёт резерв, пользователь получает ответ."""
    return (str(entry.get("service") or "") in provider_runtime.AI_PROVIDERS
            and (_RATE_LIMIT_TEXT in str(entry.get("text") or entry.get("message") or "")
                 or entry.get("status_code") == 429))


_TRANSIENT_TEXTS = ("сервис не ответил", "временно недоступен", "временная ошибка", "ошибка сети")


def _is_ai_transient(entry) -> bool:
    """Таймаут, 5xx или обрыв у провайдера ИИ: цепочка сразу берёт резерв — не ошибка бота, а одна строка-сводка."""
    text = str(entry.get("text") or entry.get("message") or "")
    return (str(entry.get("service") or "") in provider_runtime.AI_PROVIDERS
            and (any(marker in text for marker in _TRANSIENT_TEXTS)
                 or int(entry.get("status_code") or 0) in (408, 500, 502, 503, 504)))


_BURST_WINDOW_S = 180
_BURST_SERVICES = 3


def _network_bursts(monitor_errors):
    """Сразу несколько сервисов не ответили в одни 3 минуты — это сеть сервера или общий срок ответа, а не каждый
    сервис по отдельности: одна строка «Сеть сервера · 10:33–10:35 · не ответили 7 сервисов: …»."""
    timeouts = sorted((entry for entry in monitor_errors
                       if any(marker in str(entry.get("text") or "") for marker in (*_TRANSIENT_TEXTS, "нет соединения"))),
                      key=lambda entry: int(entry.get("ts") or 0))
    bursts, used, group = [], set(), []
    for entry in timeouts + [None]:
        if entry is not None and (not group or int(entry["ts"]) - int(group[0]["ts"]) <= _BURST_WINDOW_S):
            group.append(entry)
            continue
        services = list(dict.fromkeys(str(item.get("service") or "") for item in group))
        if len(services) >= _BURST_SERVICES:
            labels = [(provider_runtime.SPEC_BY_KEY.get(name).label if provider_runtime.SPEC_BY_KEY.get(name)
                       else name) for name in services]
            start, end = (datetime.fromtimestamp(int(group[k]["ts"]), config.TZ).strftime("%H:%M") for k in (0, -1))
            span = start if start == end else f"{start}–{end}"
            bursts.append((int(group[-1]["ts"]), f"Сеть сервера · {span} · не ответили {len(services)} "
                                                  f"{_plural(len(services), 'сервис', 'сервиса', 'сервисов')}: "
                                                  f"{', '.join(labels)} — похоже на сбой связи, не на сами сервисы"))
            used.update(id(item) for item in group)
        group = [entry] if entry is not None else []
    return bursts, used


def _rate_limit_summary(monitor_errors) -> list:
    """Лимит запросов бесплатного тарифа (429) — ожидаемо, бот отвечает через резерв: не десятки строк, а одна на
    сервис — «Gemini · лимит запросов · 18 раз за сутки, последний 22:57 · ответы через резерв»."""
    counts, last = {}, {}
    for entry in monitor_errors:
        kind = "лимит запросов" if _is_ai_rate_limit(entry) else "не отвечал" if _is_ai_transient(entry) else ""
        if kind:
            key = (str(entry.get("service") or ""), kind)
            counts[key] = counts.get(key, 0) + 1
            last[key] = max(last.get(key, 0), int(entry.get("ts") or 0))
    rows = []
    for (service, kind), count in counts.items():
        spec = provider_runtime.SPEC_BY_KEY.get(service)
        label = spec.label if spec else service
        when = datetime.fromtimestamp(last[(service, kind)], config.TZ).strftime("%H:%M")
        rows.append((last[(service, kind)], f"{label} · {kind} · {count} {_plural(count, 'раз', 'раза', 'раз')} "
                                            f"за сутки, последний {when} · ответы через резерв"))
    return rows


def _active_error_rows(*, limit=40, include_hidden=True, summaries=True):
    cutoff = time.time() - DAY
    errors = [e for e in tracking.get_errors(limit=200) if e.get("ts", 0) >= cutoff]
    all_monitor_errors = _active_monitor_errors(cutoff)
    bursts, in_burst = _network_bursts(all_monitor_errors)
    rate_limits = _rate_limit_summary([entry for entry in all_monitor_errors if id(entry) not in in_burst]) + bursts
    monitor_errors = [entry for entry in all_monitor_errors if id(entry) not in in_burst
                      and not _is_ai_rate_limit(entry) and not _is_ai_transient(entry)]
    combined = [
        (int(entry.get("ts") or 0), _compact_log_row(entry) + _repeat_suffix(count))
        for entry, count in _collapse_app_errors(errors)
    ] + [
        (int(entry.get("ts") or 0), _monitor_error_row(entry) + _repeat_suffix(count))
        for entry, count in _collapse_monitor_errors(monitor_errors)
    ]
    combined.sort(key=lambda item: item[0], reverse=True)
    # Сводки «лимит / не отвечал · ответы через резерв» — справка, а не ошибки: в счётчик кнопки не входят.
    rows = ([row for _ts, row in sorted(rate_limits, reverse=True)] if summaries else []) + \
        [row for _ts, row in combined[:limit]]
    hidden_count = max(0, len(combined) - len(rows))
    if hidden_count and include_hidden:
        rows.append(f"… ещё {hidden_count} ошибок скрыто")
    return rows


def errors_detail(now=None) -> dict:
    """Ошибки за сутки как есть: сбои сервисов с кодом ответа и текстом (секреты уже вырезаны при записи) и ошибки
    действий бота — чтобы по файлу понять причину, а не только «ошибка запроса»."""
    now = float(now or time.time())
    cutoff = now - DAY
    services = [{"time": _log_date_time(entry.get("ts")), "service": entry.get("service"),
                 "status_code": entry.get("status_code"), "text": entry.get("text"), "message": entry.get("message"),
                 "exception": entry.get("exception_type"), "fallback": entry.get("fallback_target"),
                 "recovered": bool(entry.get("recovered_at"))}
                for entry in provider_runtime.history(limit=300)
                if entry.get("ts", 0) >= cutoff and entry.get("event_type") == "error"]
    actions = [{"time": _log_date_time(entry.get("ts")), **{key: entry.get(key) for key in (
                   "section", "action", "status_code", "exception_type", "msg", "error", "file", "line", "function")
                   if entry.get(key)}}
               for entry in tracking.get_errors(limit=200) if entry.get("ts", 0) >= cutoff]
    return {"services": services, "actions": actions}


async def send_logs_file(bot, cid, q=None):
    import io
    import json
    data = await asyncio.to_thread(errors_detail)
    body = json.dumps(data, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    await bot.send_document(chat_id=cid, document=io.BytesIO(body), filename="errors_24h.json",
                            caption=f"⚠️ Ошибки за сутки: сервисы {len(data['services'])} · действия "
                                    f"{len(data['actions'])} — код ответа и текст, без ключей")


async def send_logs(bot, cid, q=None):
    cutoff = time.time() - DAY
    errors = [e for e in tracking.get_errors(limit=200) if e.get("ts", 0) >= cutoff]
    monitor_errors = _active_monitor_errors(cutoff)
    combined_count = len(_collapse_app_errors(errors)) + len(_collapse_monitor_errors(monitor_errors))
    rows = _active_error_rows(limit=40, include_hidden=False)
    text_size = 0
    visible_rows = []
    for row in rows:
        next_size = text_size + len(row) + 1
        if visible_rows and next_size > 3500:
            break
        visible_rows.append(row)
        text_size = next_size
    hidden_count = max(0, combined_count - len(visible_rows))
    if hidden_count:
        visible_rows.append(f"… ещё {hidden_count} ошибок скрыто")
    buttons = []
    if combined_count:
        buttons.append([InlineKeyboardButton("📄 Подробно файлом", callback_data="adm_logs_file")])
        buttons.append([InlineKeyboardButton(delete_label("Очистить ошибки"), callback_data="adm_logs_clear")])
    buttons.append(nav_row("adm_home"))
    kb = InlineKeyboardMarkup(buttons)
    now = int(time.time())
    msg = ui.logs(visible_rows, len(visible_rows), _updated_at(now), now)
    await _show(bot, cid, msg, kb, q)
