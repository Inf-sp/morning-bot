"""Сайт «DM | Daily Manager» (web/, docs/site.md): собирает день из готовых кэшей, подписывает и отправляет на сервер сайта.

Без сети и ИИ при сборке: «Мой день» (`myday.day_fields`), образ дня, блюдо дня, карточки Досуга. Отправляется только день
того, кто сам открыл сайт из бота; вместо Telegram id — код, по которому id не восстановить. Без SITE_SECRET модуль молчит."""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import threading
import time
from datetime import datetime

import requests
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import config
import store
import util
from ui import site as site_ui
from ui.navigation import nav_row

_log = logging.getLogger(__name__)

LINK_SECONDS = 600  # ссылка входа
RESEND_SECONDS = 12 * 3600  # без изменений — всё равно раз в полдня: на сайте день живёт двое суток
_TIMEOUT = 10
_sent = {}  # cid -> (хеш дня, когда отправлен)
_locks = {}  # cid -> замок: прогрев и кнопка одновременно — одна отправка, старый день не ляжет поверх нового


def enabled() -> bool:
    return bool(config.SITE_SECRET and config.SITE_URL)


def sign(purpose, data) -> str:
    """Подпись с назначением — та же, что sign() в web/worker.js: ссылка входа не подойдёт для отправки дня."""
    digest = hmac.new(config.SITE_SECRET.encode(), f"{purpose}\n{data}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def user_code(cid) -> str:
    """Код пользователя для сайта: одинаковый каждый раз, без ключа к id не ведёт."""
    return sign("user", cid)[:22]


def login_url(cid, now=None) -> str:
    """Ссылка входа на 10 минут. Ключ — после «#»: в журналы серверов он не попадает."""
    token = f"{user_code(cid)}.{int(now or time.time()) + LINK_SECONDS}"
    return f"{config.SITE_URL}/#k={token}.{sign('login', token)}"


def _state(cid) -> dict:
    saved = (store.get_profile(cid) or {}).get("site")
    return saved if isinstance(saved, dict) else {}


def _hours(cid, today, city, hourly, tz) -> list:
    """Часы ленты [{h, t, rain}] по времени места tz. Прогноз отдаёт часы только с текущего — прошедшие помним с утра
    (профиль, поле site); другой день или город — с чистого листа."""
    state, day = _state(cid), f"{today} {city}"
    known = dict(state.get("hours") or {}) if state.get("day") == day else {}
    before = dict(known)
    temperatures, chances = hourly.get("temperature_2m") or [], hourly.get("precipitation_probability") or []
    for stamp, temperature, chance in zip(hourly.get("time") or [], temperatures, chances):
        moment = datetime.fromisoformat(str(stamp)).replace(tzinfo=config.TZ).astimezone(tz)  # прогноз — по Амстердаму
        if (moment.date().isoformat() == today and site_ui.FIRST_HOUR <= moment.hour <= site_ui.LAST_HOUR
                and temperature is not None):
            known[str(moment.hour)] = [round(float(temperature)), round(float(chance or 0))]
    if known != before:
        store.mutate_profile(cid, lambda profile: (
            {**profile, "site": {**(profile.get("site") or {}), "day": day, "hours": known}}, None))
    return [{"h": int(hour), "t": value[0], "rain": value[1]} for hour, value in sorted(known.items(), key=lambda x: int(x[0]))]


def _safe(name, build, empty):
    """Один раздел не собрался — на сайте нет его блока, остальной день на месте."""
    try:
        return build()
    except Exception:
        _log.warning("site: %s unavailable", name, exc_info=True)
        return empty


def _look(cid) -> dict:
    import wardrobe
    from ui import wardrobe as wardrobe_ui
    data = (wardrobe._get_cached_look(cid) or {}).get("look_data") or {}
    return {"items": wardrobe_ui.outfit_item_names(data), "tip": str(data.get("style_tip") or "")} if data else {}


def _dish(cid) -> dict:
    import day_menu
    import settings
    menu = day_menu.get_cached_day_menu(cid) or {}
    if "top" in menu:  # отпуск — что попробовать в стране
        return site_ui.dish(day_menu.trip_dish(menu))
    return site_ui.dish((menu.get("dishes") or {}).get(day_menu.home_meals(settings.food_meals(cid))[0]))


def _films(cid) -> list:
    import leisure_hub
    return [site_ui.film(pick) for pick in leisure_hub.today_data(cid)["picks"]]


def _reads(cid) -> str:
    import reads_journal
    return reads_journal.article_url(cid)


def snapshot(cid) -> dict | None:
    """День для сайта или None, пока «Мой день» сегодня не собран (после рестарта — до первой пересборки)."""
    import myday
    import vacation
    today = datetime.now(config.TZ).date().isoformat()
    built = myday.day_fields(cid, today)
    if not built:
        return None
    fields, tz = built["fields"], vacation.local_tz(cid)  # в отпуске часы — по времени поездки
    day = {
        "lang": "ru", "tz": str(tz), "date": today,
        "place": ", ".join(part for part in (fields.get("city"), fields.get("country")) if part),
        "weather": {**site_ui.weather(fields.get("weather_line")),
                    "hours": _safe("hours", lambda: _hours(cid, today, fields.get("city"), built["hourly"], tz), [])
                    if fields.get("weather_line") else []},
        "spans": _safe("spans", lambda: site_ui.spans(fields), []),
        "look": _safe("look", lambda: _look(cid), {}),
        "dish": _safe("dish", lambda: _dish(cid), {}),
        "phrase": site_ui.phrase(fields),
        "watch": _safe("films", lambda: _films(cid), []),
        "more": _safe("rows", lambda: site_ui.rows(fields), []),
        "quote": {"text": fields["quote_text"], "author": fields.get("quote_author") or ""} if fields.get("quote_text") else {},
        "reads": _safe("reads", lambda: _reads(cid), ""),
    }
    return {key: value for key, value in day.items() if value}


def _push(cid) -> bool:
    """Собирает и отправляет день; без изменений и сразу после сбоя сайта — ничего."""
    day = snapshot(cid)
    if not day or util.failed_recently("site", "push"):
        return False
    digest = hashlib.sha256(json.dumps(day, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    now = int(time.time())
    last_digest, last_time = _sent.get(str(cid), ("", 0))
    if digest == last_digest and now - last_time < RESEND_SECONDS:
        return False
    body = json.dumps({**day, "updated": now}, ensure_ascii=False)
    user = user_code(cid)
    try:
        answer = requests.put(f"{config.SITE_URL}/api/day", data=body.encode(), timeout=_TIMEOUT, headers={
            "Content-Type": "application/json", "X-DM-User": user, "X-DM-Time": str(now),
            "X-DM-Sign": sign("day", f"{user}.{now}\n{body}"),
        })
        answer.raise_for_status()
    except requests.RequestException as error:
        util.mark_failed("site", "push")
        _log.warning("site: day not sent: %s", type(error).__name__ if error.response is None else error.response.status_code)
        return False
    _sent[str(cid)] = (digest, now)
    return True


async def sync(cid) -> bool:
    """Отправка дня на сайт — только у того, кто открыл сайт из бота."""
    if not enabled() or not _state(cid).get("on"):
        return False

    def push():
        with _locks.setdefault(str(cid), threading.Lock()):
            return _push(cid)

    return await asyncio.to_thread(push)


def settings_row(cid) -> list:
    """Строка «Открыть сайт» в Настройках: первый раз — экран с пояснением, дальше — сразу ссылка входа. Нет ключа — []."""
    if not enabled():
        return []
    if _state(cid).get("on"):
        return [[InlineKeyboardButton("🖥 Открыть сайт", url=login_url(cid))]]
    return [[InlineKeyboardButton("🖥 Открыть сайт", callback_data="set_site")]]


async def _first_push(cid):
    """После «Открыть сайт»: сводки нет (бот только что перезапущен) — собрать её и отправить."""
    import myday
    today = datetime.now(config.TZ).strftime("%Y-%m-%d")
    if myday.day_fields(cid, today) is None:
        await myday._rebuild_day_cache(cid, today)
    await sync(cid)


async def send_screen(bot, cid, q=None):
    """«Открыть сайт» в первый раз: что уходит на сайт и свежая ссылка входа; день уходит на сайт фоном, кнопка сеть не ждёт."""
    import rich_delivery
    if not enabled():  # кнопка из истории чата, сайт отключён
        import settings
        return await settings.send_home(bot, cid, q)
    if not _state(cid).get("on"):
        store.mutate_profile(cid, lambda profile: ({**profile, "site": {**(profile.get("site") or {}), "on": True}}, None))
    util.background(_first_push(cid), "site first push")
    rows = [[InlineKeyboardButton("Открыть сайт", url=login_url(cid))], nav_row("m_settings")]
    await rich_delivery.show(bot, cid, site_ui.screen(), reply_markup=InlineKeyboardMarkup(rows), query=q)
