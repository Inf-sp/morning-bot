"""Сайт «DM | Daily Manager» (web/, docs/site.md): собирает день из готовых кэшей, подписывает и отправляет на сервер сайта;
разделы собирает site_pages.py.

Без сети и ИИ при сборке: «Мой день» (`myday.day_fields`), образ дня, блюдо дня, карточки Досуга. Отправляются только данные
того, кто сам открыл сайт из бота; вместо Telegram id — код, по которому id не восстановить. Без SITE_SECRET модуль молчит."""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import threading
import time
from datetime import datetime, timedelta

import requests
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

import config
import store
import util
from ui import site as site_ui

_log = logging.getLogger(__name__)

LINK_SECONDS = 600  # ссылка входа
RESEND_SECONDS = 12 * 3600  # без изменений — всё равно раз в полдня: на сайте день живёт двое суток
_TIMEOUT = 10
CONSENT = 2  # что назвал экран «Сайт», когда его открыли: True — только день, 2 — ещё шкаф, продукты, словарь и Досуг
_sent = {}  # (cid, day или pages) -> (хеш, когда отправлено)
_warming = set()  # чьи картинки собираются сейчас: два нажатия «Открыть сайт» не ищут их дважды
_locks = {}  # cid -> замок: прогрев и кнопка одновременно — одна отправка, старый день не ляжет поверх нового
_OFF_ROW = [InlineKeyboardButton("❌ Отключить сайт", callback_data="set_siteoff")]
_HOME_ROW = [InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")]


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


def _agreed(cid) -> bool:
    return int(_state(cid).get("on") or 0) >= CONSENT


def _local(built, tz) -> dict:
    """Прогноз во времени места: часы провайдера — по Амстердаму, в отпуске сутки и части дня — по поездке."""
    hourly, today = built.get("hourly") or {}, datetime.now(tz).date()
    times = [datetime.fromisoformat(str(stamp)).replace(tzinfo=config.TZ).astimezone(tz).strftime("%Y-%m-%dT%H:%M")
             for stamp in hourly.get("time") or []]
    return {"hourly": {**hourly, "time": times},
            "daily": {**(built.get("daily") or {}), "time": [(today + timedelta(days=k)).isoformat() for k in (0, 1)]}}


def _hours(data, tz) -> list:
    """Температура по часам сегодня [{h, t}]: из них страница берёт «сейчас»."""
    hourly, today = data["hourly"], datetime.now(tz).date().isoformat()
    return [{"h": int(stamp[11:13]), "t": round(float(value))}
            for stamp, value in zip(hourly["time"], hourly.get("temperature_2m") or [])
            if stamp.startswith(today) and value is not None]


def _parts(cid, city, data, tz) -> list:
    """Утро, день, вечер и ночь — те же части дня, что в «Полном прогнозе». Прошедшее прогноз не отдаёт: часть дня помним
    такой, какой она была до начала (профиль, поле site); другой день или город — с чистого листа."""
    import weather
    now = datetime.now(tz)
    state, day = _state(cid), f"{now.date().isoformat()} {city}"
    fresh = {period["label"]: site_ui.part(period, weather._rain_real(period["rain"], period["rain_mm"]),
                                           weather._sky(period["clouds"], period["code"]))
             for period in weather.forecast_periods(data, now)}
    known = dict(state.get("parts") or {}) if state.get("day") == day else {}
    kept = {**known, **{label: part for label, part in fresh.items()
                        if label not in known or now.hour <= site_ui.PARTS[label][1]}}
    if kept != known:
        def save(profile):
            site = {key: value for key, value in (profile.get("site") or {}).items() if key != "hours"}  # hours — прежняя лента
            return {**profile, "site": {**site, "day": day, "parts": kept}}, None
        store.mutate_profile(cid, save)
    return [part for part in (fresh.get(label) or kept.get(label) for label in site_ui.PARTS) if part]


def _weather(cid, built, tz) -> dict:
    fields = built["fields"]
    found = site_ui.weather(fields.get("weather_line"))
    if not found["lead"]:  # погода отключена или недоступна — только строка сводки
        return {"note": found["note"]} if found["note"] else {}
    data = _local(built, tz)
    return {**found, "hours": _hours(data, tz), "parts": _parts(cid, fields.get("city"), data, tz)}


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
    dish = (menu.get("dishes") or {}).get(day_menu.home_meals(settings.food_meals(cid))[0]) or {}
    return site_ui.dish({**dish, "ingredients": day_menu.dish_ingredients(menu.get("cuisine"), dish)})


def _films(cid) -> list:
    import leisure_hub
    import site_pages
    return [site_ui.film(pick, site_pages.pick_poster(pick)) for pick in leisure_hub.today_data(cid)["picks"]]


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
        "weather": _safe("weather", lambda: _weather(cid, built, tz), {}),
        "facts": _safe("facts", lambda: site_ui.facts(fields), []),
        "look": _safe("look", lambda: _look(cid), {}),
        "dish": _safe("dish", lambda: _dish(cid), {}),
        "phrase": site_ui.phrase(fields),
        "watch": _safe("films", lambda: _films(cid), []),
        "more": _safe("rows", lambda: site_ui.rows(fields), []),
        "quote": {"text": fields["quote_text"], "author": fields.get("quote_author") or ""} if fields.get("quote_text") else {},
        "reads": _safe("reads", lambda: _reads(cid), ""),
    }
    return {key: value for key, value in day.items() if value}


def _send(cid, kind, data) -> bool:
    """Отправляет день («day») или разделы («pages»); без изменений и сразу после сбоя сайта — ничего."""
    if not data or util.failed_recently("site", "push"):
        return False
    digest = hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    now, key = int(time.time()), (str(cid), kind)
    last_digest, last_time = _sent.get(key, ("", 0))
    if digest == last_digest and now - last_time < RESEND_SECONDS:
        return False
    body = json.dumps({**data, "updated": now}, ensure_ascii=False, separators=(",", ":"))
    if not _call(requests.put, kind, cid, now, body):
        return False
    _sent[key] = (digest, now)
    return True


def _call(method, kind, cid, now, body="") -> bool:
    """Подписанный запрос к сайту: kind — и адрес, и назначение подписи. Сайт не ответил — пауза и False."""
    user = user_code(cid)
    try:
        method(f"{config.SITE_URL}/api/{kind}", data=body.encode(), timeout=_TIMEOUT, headers={
            "Content-Type": "application/json", "X-DM-User": user, "X-DM-Time": str(now),
            "X-DM-Sign": sign(kind, f"{user}.{now}\n{body}"),
        }).raise_for_status()
    except requests.RequestException as error:
        util.mark_failed("site", "push")
        _log.warning("site: %s not sent: %s", kind,
                     type(error).__name__ if error.response is None else error.response.status_code)
        return False
    return True


async def sync(cid) -> bool:
    """Отправка на сайт — только у того, кто открыл сайт из бота; разделы — у кого экран «Сайт» назвал их (site.on = 2)."""
    if not enabled():
        return False

    def push():
        with _locks.setdefault(str(cid), threading.Lock()):
            if not _state(cid).get("on"):  # согласие — под замком: пока ждали очереди, сайт могли отключить
                return False
            sent = [_send(cid, "day", snapshot(cid))]
            if _agreed(cid):
                import site_pages
                sent.append(_send(cid, "pages", site_pages.build(cid)))
            return any(sent)

    return await asyncio.to_thread(push)


async def switch_off(cid) -> bool:
    """Согласие снято, данные с сайта стёрты, входы закончены на всех устройствах. False — сайт не ответил: новое туда уже не
    уходит, прежнее сотрётся само за двое суток."""
    def stop():
        with _locks.setdefault(str(cid), threading.Lock()):
            if _state(cid):  # у удалённого человека профиля уже нет — не создаём его заново
                store.mutate_profile(cid, lambda profile: ({key: value for key, value in profile.items() if key != "site"}, None))
            for kind in ("day", "pages"):  # включит снова — уйдёт и тот же самый день
                _sent.pop((str(cid), kind), None)
            return _call(requests.post, "off", cid, int(time.time()))

    return await asyncio.to_thread(stop)


async def _first_push(cid):
    """После «Открыть сайт»: сводки нет (бот только что перезапущен) — собрать её и отправить, потом собрать картинки."""
    import myday
    today = datetime.now(config.TZ).strftime("%Y-%m-%d")
    if myday.day_fields(cid, today) is None:
        await myday._rebuild_day_cache(cid, today)
    await sync(cid)
    await warm(cid)


async def warm(cid):
    """Постеры и фото для сайта — ночью и после «Открыть сайт»; нашлись новые — данные уходят ещё раз."""
    if not enabled() or not _agreed(cid) or cid in _warming:
        return
    import site_pages
    _warming.add(cid)
    try:
        await asyncio.to_thread(site_pages.warm_pictures, cid)
    finally:
        _warming.discard(cid)
    await sync(cid)


async def send_screen(bot, cid, q=None):
    """«Открыть сайт» из меню команд: свежая ссылка входа, в первый раз (и когда на сайт стало уходить больше) — и что уходит
    на сайт; данные уходят фоном, кнопка сеть не ждёт."""
    import rich_delivery
    if not enabled():  # кнопка из истории чата, сайт отключён
        import settings
        return await settings.send_home(bot, cid, q)
    first = not _agreed(cid)
    if first:
        store.mutate_profile(cid, lambda profile: ({**profile, "site": {**(profile.get("site") or {}), "on": CONSENT}}, None))
    util.background(_first_push(cid), "site first push")
    url = login_url(cid)
    rows = [[InlineKeyboardButton("Открыть в Telegram", web_app=WebAppInfo(url))],  # окном, не выходя из чата
            [InlineKeyboardButton("Открыть в браузере", url=url)], _OFF_ROW, _HOME_ROW]
    await rich_delivery.show(bot, cid, site_ui.screen(first), reply_markup=InlineKeyboardMarkup(rows), query=q)


async def send_off(bot, cid, q=None):
    """«Отключить сайт» на экране «Сайт»."""
    import rich_delivery
    done = not enabled() or await switch_off(cid)
    rows = [_HOME_ROW] if done else [_OFF_ROW, _HOME_ROW]
    await rich_delivery.show(bot, cid, site_ui.switched_off(done), reply_markup=InlineKeyboardMarkup(rows), query=q)
