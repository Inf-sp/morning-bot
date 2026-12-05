"""«Проверить город» под «Планом на завтра»: еду завтра в другой город — что там завтра. Погода, праздник страны,
события ближайшей недели и что открылось в этом месяце. События и открытия — веб-поиск на английском и ИИ
`local_events._extract`: только с датой, прямо написанной на найденной странице (цитата сверяется кодом). Сводка
кэшируется на город и день.
"""
import asyncio
import logging
import time
from datetime import datetime, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import config
import store
from ui import myday as myday_ui
from ui.navigation import nav_row

_log = logging.getLogger(__name__)

PENDING = "city_check"
_TTL = 12 * 3600
_EVENT_DAYS = 7
_OPENINGS_WORDS = "new openings opened this month restaurants cafes shops museums"
_OPENINGS_KINDS = ("новые места, которые открылись в этом месяце: рестораны, кафе, бары, магазины, музеи, выставки, "
                   "отели. start — дата открытия. Регулярные события и концерты не нужны.")


def _cache_key(city, cc, day) -> str:
    return f"citycheck|{str(city).casefold()}|{cc}|{day.isoformat()}"


def _weather(place, now) -> dict:
    import plan
    data = plan._weather_data(place)
    return plan.weather_day(plan._weather_periods(data, now), plan._tomorrow_summary(data)) if data else {}


def _events(city, country, day) -> list:
    """Что в городе с завтрашнего дня на неделю: концерты, фестивали, выставки, маркеты — дата подтверждена."""
    import local_events
    rows = local_events._search(city, country, day, _EVENT_DAYS, local_events._AFISHA_WORDS) or []
    return local_events._extract(city, rows, day, _EVENT_DAYS, local_events._AFISHA_KINDS)[:5]


def _openings(city, country, day) -> list:
    """Что открылось в этом месяце: дата открытия — с начала месяца по завтра, тоже с цитатой со страницы."""
    import local_events
    start = day.replace(day=1)
    rows = local_events._search(city, country, start, (day - start).days, _OPENINGS_WORDS) or []
    return local_events._extract(city, rows, start, (day - start).days, _OPENINGS_KINDS)[:4]


def collect(found, now=None) -> dict:
    """Сводка по найденному городу (geocode): {city, cc, flag, day, weather, holidays, events, openings};
    каждый источник по отдельности — сбой одного не мешает остальным."""
    import public_holidays
    import util
    now = now or datetime.now(config.TZ)
    day = now.date() + timedelta(days=1)
    city = str(found.get("name") or "").strip()
    cc = str(found.get("country_code") or "").upper()
    key = _cache_key(city, cc, day)
    saved = (store._load(config.LOCAL_EVENTS_KEY) or {}).get(key) or {}
    if saved and time.time() - float(saved.get("ts") or 0) < _TTL:
        return {**saved["data"], "day": day}
    country = str(found.get("country") or cc)
    result = {"city": city, "cc": cc, "flag": util.flag_from_cc(cc), "day": day}

    def safe(name, call, default):
        try:
            return call()
        except Exception:
            _log.warning("city check: %s unavailable city=%s", name, city, exc_info=True)
            return default

    result["weather"] = safe("weather", lambda: _weather({"lat": found["latitude"], "lon": found["longitude"]}, now),
                             {})
    result["holidays"] = safe("holidays", lambda: public_holidays.week_holidays(cc, day, day), [])
    result["events"] = safe("events", lambda: _events(city, country, day), [])
    result["openings"] = safe("openings", lambda: _openings(city, country, day), [])
    data = {key_: value for key_, value in result.items() if key_ != "day"}

    def mutate(stored):
        stored = stored if isinstance(stored, dict) else {}
        stored[key] = {"ts": time.time(), "data": data}
        return stored, None

    store.mutate_kv(config.LOCAL_EVENTS_KEY, mutate)
    return result


def _kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("✨ Проверить другой город", callback_data="city_check")],
                                 nav_row("plan_tomorrow")])


async def ask(bot, cid, q=None):
    """«Проверить город»: ждём название города одним сообщением."""
    store.pending_input[str(cid)] = PENDING
    msg = myday_ui.city_check_prompt()
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities,
                           reply_markup=InlineKeyboardMarkup([nav_row("plan_tomorrow")]))


async def check(bot, cid, text):
    """Название из чата → сводка «Amsterdam, NL 🇳🇱 · завтра»; город не нашёлся — просим уточнить и ждём снова."""
    import weather_location
    name = " ".join(str(text or "").split())[:80]
    status = await bot.send_message(chat_id=cid, text=f"🏙️ Смотрю, что завтра в {name}...")
    try:
        found = await weather_location.geocode(name) if name else None
    except Exception:
        found = None
    if not found:
        store.pending_input[str(cid)] = PENDING
        await status.edit_text("Не нашёл такой город. Напиши название точнее: «Amsterdam» или «Утрехт».",
                               reply_markup=InlineKeyboardMarkup([nav_row("plan_tomorrow")]))
        return
    summary = await asyncio.to_thread(collect, found)
    msg = myday_ui.city_check(summary)
    try:
        await status.edit_text(msg.text, entities=msg.entities, reply_markup=_kb(), disable_web_page_preview=True)
    except Exception:
        _log.debug("city check: edit failed, sending new", exc_info=True)
        await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=_kb(),
                               disable_web_page_preview=True)
