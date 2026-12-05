"""«Проверить поездку» под «Планом на завтра»: еду завтра в другой город — что там завтра. Погода, праздник страны,
кто выступает на неделе, праздники и фестивали, новые рестораны и кафе за месяц. События и открытия — веб-поиск на английском и ИИ
`local_events._extract`: только с датой, прямо написанной на найденной странице (цитата сверяется кодом). Сводка
кэшируется на город и день.
"""
import asyncio
import logging
import re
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
_OPENING_DAYS = 30  # «Новые рестораны и кафе»: открылись за последний месяц
_CONCERT_WORDS = "concerts live music gigs who is playing tickets"
_CONCERT_KINDS = ("концерты: кто выступает. name — имя артиста или группы (не название тура и не площадки). "
                  "Фестивали, спорт и выставки не нужны.")
_CONCERT_ABOUT = "по-русски, до 8 слов: жанр или чем известен артист и площадка («инди-рок из Лондона, Paradiso»)"
_FESTIVE_KINDS = ("праздники, фестивали, ярмарки, рождественские рынки, катки, парады, городские праздники. "
                  "Отдельные концерты и выставки не нужны.")
_FESTIVE_ABOUT = "по-русски, до 10 слов: что там будет и чем интересно («световые инсталляции над каналами, лодки»)"
_OPENING_WORDS = "new restaurants cafes bars opened opening"
_OPENING_KINDS = ("новые рестораны, кафе, бары и пекарни, которые открылись. name — название места; start и end — "
                  "дата открытия. Закрытия, события и концерты не нужны.")
_OPENING_ABOUT = "по-русски, до 10 слов: кухня или формат и чем интересно («неаполитанская пицца от шефа из Рима»)"
_ABOUT_CHARS = 90


def _cache_key(city, cc, day) -> str:
    return f"citycheck|v2|{str(city).casefold()}|{cc}|{day.isoformat()}"


def _weather(place, now) -> dict:
    import plan
    data = plan._weather_data(place)
    return plan.weather_day(plan._weather_periods(data, now), plan._tomorrow_summary(data)) if data else {}


def _found(city, country, start, days, words, kinds, about) -> list:
    import local_events
    rows = local_events._search(city, country, start, days, words) or []
    return local_events._extract(city, rows, start, days, kinds, about=about, about_chars=_ABOUT_CHARS)


def _concerts(city, country, cc, day) -> list:
    """Кто выступает с завтрашнего дня на неделю: веб-афиша (дата подтверждена) и крупные концерты Ticketmaster."""
    import local_events
    found = _found(city, country, day, _EVENT_DAYS, _CONCERT_WORDS, _CONCERT_KINDS, _CONCERT_ABOUT)
    names = {event["name"].casefold() for event in found}
    found += [{**event, "about": event.get("place") or ""}
              for event in local_events._ticketmaster_city(city, cc, day, day + timedelta(days=_EVENT_DAYS))
              if event["name"].casefold() not in names]
    return sorted(found, key=lambda event: event["start"])[:5]


def _festive(city, country, day) -> list:
    import local_events
    return _found(city, country, day, _EVENT_DAYS, f"{local_events._CITY_WORDS} christmas market ice rink",
                  _FESTIVE_KINDS, _FESTIVE_ABOUT)[:4]


def _openings(city, country, day) -> list:
    """Новые рестораны и кафе за последний месяц — дата открытия с цитатой со страницы."""
    start = day - timedelta(days=_OPENING_DAYS)
    return _found(city, country, start, _OPENING_DAYS, _OPENING_WORDS, _OPENING_KINDS, _OPENING_ABOUT)[:4]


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
    result = {"city": city, "city_to": to_city(city), "cc": cc, "flag": util.flag_from_cc(cc), "day": day}

    def safe(name, call, default):
        try:
            return call()
        except Exception:
            _log.warning("city check: %s unavailable city=%s", name, city, exc_info=True)
            return default

    result["weather"] = safe("weather", lambda: _weather({"lat": found["latitude"], "lon": found["longitude"]}, now),
                             {})
    result["holidays"] = safe("holidays", lambda: public_holidays.week_holidays(cc, day, day), [])
    result["concerts"] = safe("concerts", lambda: _concerts(city, country, cc, day), [])
    result["festive"] = safe("festive", lambda: _festive(city, country, day), [])
    result["openings"] = safe("openings", lambda: _openings(city, country, day), [])
    data = {key_: value for key_, value in result.items() if key_ != "day"}

    def mutate(stored):
        stored = stored if isinstance(stored, dict) else {}
        stored[key] = {"ts": time.time(), "data": data}
        return stored, None

    store.mutate_kv(config.LOCAL_EVENTS_KEY, mutate)
    return result


_LATIN = re.compile(r"[A-Za-z]")


def in_city(name) -> str:
    """«в Амстердаме», «в Москве», «в Казани», «в Валенсии»; латиница и несклоняемые (Осло, Токио) — как есть."""
    name = str(name or "").strip()
    if not name or _LATIN.search(name) or " " in name or "-" in name:
        return name
    low = name[-1].lower()
    if name.lower().endswith("ия"):
        return name[:-1] + "и"
    if low in "ая":
        return name[:-1] + "е"
    if low == "ь":
        return name[:-1] + "и"
    if low == "й":
        return name[:-1] + "е"
    if low in "оеиуюэы":
        return name
    return name + "е"


def to_city(name) -> str:
    """«Поездка в Амстердам», «в Москву», «в Казань», «в Валенсию»: винительный падеж; латиница — как есть."""
    name = str(name or "").strip()
    if not name or _LATIN.search(name) or " " in name or "-" in name:
        return name
    if name[-1].lower() == "а":
        return name[:-1] + "у"
    if name[-1].lower() == "я":
        return name[:-1] + "ю"
    return name


def _kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("✨ Проверить другую поездку", callback_data="city_check")],
                                 nav_row("plan_tomorrow")])


async def ask(bot, cid, q=None):
    """«Проверить поездку»: ждём название города одним сообщением."""
    store.pending_input[str(cid)] = PENDING
    msg = myday_ui.city_check_prompt()
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities,
                           reply_markup=InlineKeyboardMarkup([nav_row("plan_tomorrow")]))


async def check(bot, cid, text):
    """Название из чата → сводка «Amsterdam, NL 🇳🇱 · завтра»; город не нашёлся — просим уточнить и ждём снова."""
    import weather_location
    import util
    name = " ".join(str(text or "").split())[:80]
    # Ожидание — зелёной кнопкой с меняющимися фразами, как в Кухне и Гардеробе (noop + «...» — зелёная).
    stages = ((0, f"🔍 Смотрю, что завтра в {in_city(name)}..."), (4, "🎸 Ищу концерты..."),
              (9, "🎉 Проверяю праздники и фестивали..."), (14, "🍽️ Ищу новые рестораны и кафе..."))
    status = await bot.send_message(chat_id=cid, text=f"Поездка в {to_city(name)}",
                                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(stages[0][1],
                                                                                            callback_data="noop")]]))
    waiting = util.StatusManager(bot, cid=cid, message=status, mode="inline", stages=stages)
    waiting._task = asyncio.create_task(waiting._run())
    try:
        found = await weather_location.geocode(name) if name else None
    except Exception:
        found = None
    if not found:
        await waiting._cancel()
        store.pending_input[str(cid)] = PENDING
        await status.edit_text("Не нашёл такой город. Напиши название точнее: «Amsterdam» или «Утрехт».",
                               reply_markup=InlineKeyboardMarkup([nav_row("plan_tomorrow")]))
        return
    try:
        summary = await asyncio.to_thread(collect, found)
    finally:
        await waiting._cancel()  # плашка ожидания уходит вместе с заменой сообщения на сводку
    msg = myday_ui.city_check(summary)
    try:
        await status.edit_text(msg.text, entities=msg.entities, reply_markup=_kb(), disable_web_page_preview=True)
    except Exception:
        _log.debug("city check: edit failed, sending new", exc_info=True)
        await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=_kb(),
                               disable_web_page_preview=True)
