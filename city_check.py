"""«Проверить поездку» под «Планом на завтра»: еду завтра в другой город — что там завтра. Погода и световой день,
предупреждения KNMI и работы на ЖД (Нидерланды), время и курс (за границей), праздник страны, кто выступает на неделе,
праздники и фестивали, выставки, новые рестораны и кафе за месяц. События, выставки и открытия — веб-поиск на английском
и ИИ `local_events._extract`: только с датой, прямо написанной на найденной странице (цитата сверяется кодом). Сводка
кэшируется на город и день.
"""
import asyncio
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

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
_CONCERT_KINDS = ("концерты: кто выступает. name — имя артиста или группы точно как на странице, латиницей: не "
                  "переводить и не придумывать (не название тура и не площадки). Фестивали, спорт и выставки не нужны.")
_CONCERT_ABOUT = ("жанр по-русски 1–2 словами, строчными, слова через пробел; дефис — только в устойчивых "
                  "названиях («поп», «инди-рок», «классический джаз»)")
_FESTIVE_KINDS = ("праздники, фестивали, ярмарки, рождественские рынки, катки, парады, городские праздники. "
                  "Отдельные концерты и выставки не нужны.")
_FESTIVE_ABOUT = "по-русски 3–5 слов через запятую, без глаголов: что там («огни, шалаши, тёплые напитки»)"
_OPENING_WORDS = "new restaurants cafes bars opened opening"
_OPENING_KINDS = ("новые рестораны, кафе, бары и пекарни, которые открылись. name — название места; start и end — "
                  "дата открытия. Закрытия, события и концерты не нужны.")
_OPENING_ABOUT = "по-русски 3–5 слов через запятую, без глаголов: кухня или формат («кофейня у воды, выпечка»)"
_EXHIBITION_WORDS = "museum exhibitions now on"
_EXHIBITION_DAYS = 120  # выставки идут месяцами: окно до конца, затем оставляем открытые завтра
_EXHIBITION_KINDS = ("выставки в музеях и галереях. name — название выставки; start и end — даты работы выставки. "
                     "Постоянные экспозиции, концерты и ярмарки не нужны.")
_EXHIBITION_ABOUT = "по-русски 3–6 слов, без глаголов: о чём выставка и музей («ранний Ван Гог, Rijksmuseum»)"
_ABOUT_CHARS = 90
_WORKS_MAX = 2


def _cache_key(city, cc, day) -> str:
    return f"citycheck|v5|{str(city).casefold()}|{cc}|{day.isoformat()}"


def _weather(place, now) -> dict:
    import plan
    data = plan._weather_data(place)
    return plan.weather_day(plan._weather_periods(data, now), plan._tomorrow_summary(data)) if data else {}


def _found(city, country, start, days, words, kinds, about, max_days=31) -> list:
    """Название события должно быть на найденной странице: без переведённых («Кехлани») и выдуманных имён."""
    import local_events
    rows = local_events._search(city, country, start, days, words) or []
    return local_events._extract(city, rows, start, days, kinds, about=about, about_chars=_ABOUT_CHARS,
                                 name_on_page=True, max_days=max_days)


def _concerts(city, country, cc, day) -> list:
    """Кто выступает с завтрашнего дня на неделю: веб-афиша (дата подтверждена) и крупные концерты Ticketmaster."""
    import local_events
    found = _found(city, country, day, _EVENT_DAYS, _CONCERT_WORDS, _CONCERT_KINDS, _CONCERT_ABOUT)
    names = {event["name"].casefold() for event in found}
    found += [{**event, "about": str(event.get("genre") or "").lower()}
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


def _exhibitions(city, country, day) -> list:
    """Выставки, открытые завтра: дата работы — с цитатой со страницы."""
    found = _found(city, country, day, _EXHIBITION_DAYS, _EXHIBITION_WORDS, _EXHIBITION_KINDS, _EXHIBITION_ABOUT,
                   max_days=None)
    iso = day.isoformat()
    return [event for event in found if event["start"] <= iso <= (event.get("end") or event["start"])][:3]


def _hours_diff(found, cc):
    """Разница с Амстердамом в часах; Нидерланды — 0. Справочник поездок (vacation), кэш на сутки."""
    if cc == "NL":
        return 0
    import vacation
    lat, lon = found["latitude"], found["longitude"]
    return vacation._cached(config.COUNTRY_FACTS_KEY, f"hours:{lat},{lon}",
                            lambda: vacation._hours_from_amsterdam(lat, lon), ttl=86400)


def _light(found, day, diff) -> dict:
    """Световой день по местному времени (sun.py, без сети): {rise: "08:34", set: "16:29", minutes: 475};
    нет разницы часов — {}."""
    import sun
    if diff is None:
        return {}
    home = datetime.now(config.TZ).utcoffset()
    tz = timezone(home + timedelta(hours=diff))
    lat, lon = float(found["latitude"]), float(found["longitude"])
    rise = sun.crossing(lat, lon, day, -0.833, tz, rising=True)
    sunset = sun.crossing(lat, lon, day, -0.833, tz, rising=False)
    if not rise or not sunset:
        return {}
    return {"rise": f"{rise:%H:%M}", "set": f"{sunset:%H:%M}", "minutes": round((sunset - rise).total_seconds() / 60)}


def _warnings(found, day, now) -> list:
    """Официальные предупреждения KNMI на завтра: «Код жёлтый KNMI — ветер, завтра с 10:00 до 18:00»."""
    import meteoalarm
    items = meteoalarm.warnings_for(float(found["latitude"]), float(found["longitude"]), "NL", now) or []

    def covers(item):
        start = item["onset"].date() if item["onset"] else now.date()
        return start <= day <= (item["expires"].date() if item["expires"] else start)

    return [meteoalarm.line(item, now) for item in items if covers(item)][:2]


def _works(city, day) -> list:
    """Плановые работы NS на станциях города завтра; без ключа NS — []."""
    import ns_api
    if not config.NS_API_KEY:
        return []
    works = {}
    for code in ns_api.station_codes(city):
        for item in ns_api.planned_works(code, day):
            works.setdefault(item["id"], item)
    return sorted(works.values(), key=lambda item: (item["end"], item["title"]))[:_WORKS_MAX]


def _money(cc) -> dict:
    """Валюта страны и курс к евро: {code, symbol, rate}; евро — {}."""
    import vacation
    country = vacation._cached(config.COUNTRY_FACTS_KEY, cc, lambda: vacation._country_record(cc)) or {}
    code = country.get("currency") or ""
    if not code or code == "EUR":
        return {}
    return {"code": code, "symbol": country.get("symbol") or code, "rate": vacation._eur_rate(code)}


def collect(found, now=None) -> dict:
    """Сводка по найденному городу (geocode): {city, cc, flag, day, weather, light, warnings, works, hours, money,
    holidays, concerts, festive, exhibitions, openings}; каждый источник по отдельности — сбой одного не мешает
    остальным. Веб-поиски идут параллельно."""
    import public_holidays
    import util
    now = now or datetime.now(config.TZ)
    day = now.date() + timedelta(days=1)
    city = str(found.get("name") or "").strip()
    cc = str(found.get("country_code") or "").upper()
    key = _cache_key(city, cc, day)
    saved = (store._load(config.LOCAL_EVENTS_KEY) or {}).get(key) or {}
    if saved and time.time() - float(saved.get("ts") or 0) < _TTL:
        works = [{**item, "start": datetime.fromisoformat(item["start"]).date(),
                  "end": datetime.fromisoformat(item["end"]).date()} for item in saved["data"].get("works") or []]
        return {**saved["data"], "works": works, "day": day}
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
    diff = safe("hours", lambda: _hours_diff(found, cc), None)
    result["light"] = safe("light", lambda: _light(found, day, diff), {})
    if cc == "NL":
        result["warnings"] = safe("warnings", lambda: _warnings(found, day, now), [])
        result["works"] = safe("works", lambda: _works(city, day), [])
    else:
        result["hours"] = diff
        result["money"] = safe("money", lambda: _money(cc), {})
    result["holidays"] = safe("holidays", lambda: public_holidays.week_holidays(cc, day, day), [])
    web = {"concerts": lambda: _concerts(city, country, cc, day), "festive": lambda: _festive(city, country, day),
           "exhibitions": lambda: _exhibitions(city, country, day), "openings": lambda: _openings(city, country, day)}
    with ThreadPoolExecutor(max_workers=len(web)) as pool:
        futures = {name: pool.submit(safe, name, call, []) for name, call in web.items()}
    result.update({name: future.result() for name, future in futures.items()})
    data = {key_: value for key_, value in result.items() if key_ != "day"}
    data["works"] = [{**item, "start": item["start"].isoformat(), "end": item["end"].isoformat()}
                     for item in result.get("works") or []]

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


_prompts = {}  # cid → сообщение «Напиши город…»: под ним — зелёная плашка ожидания


async def ask(bot, cid, q=None):
    """«Проверить поездку»: ждём название города одним сообщением."""
    store.pending_input[str(cid)] = PENDING
    msg = myday_ui.city_check_prompt()
    _prompts[str(cid)] = await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities,
                                                reply_markup=InlineKeyboardMarkup([nav_row("plan_tomorrow")]))


async def check(bot, cid, text):
    """Название из чата → сводка «🇳🇱 Амстердам · Вс, 6 декабря». Прежний вопрос «Напиши город…» сверху удаляется,
    под сообщением владельца — тот же вопрос с зелёной плашкой ожидания и меняющимися фразами (как в Кухне и
    Гардеробе); готовая сводка встаёт на его место. Город не нашёлся — просим уточнить и ждём снова."""
    import weather_location
    import util
    name = " ".join(str(text or "").split())[:80]
    stages = ((0, f"🔍 Смотрю, что завтра в {in_city(name)}..."), (4, "🎸 Ищу концерты..."),
              (9, "🎉 Проверяю праздники и фестивали..."), (14, "🖼️ Ищу выставки..."),
              (19, "🍽️ Ищу новые рестораны и кафе..."))
    old = _prompts.pop(str(cid), None)
    if old is not None:
        try:
            await old.delete()
        except Exception:
            _log.debug("city check: old prompt delete failed", exc_info=True)
    prompt = myday_ui.city_check_prompt()
    status = await bot.send_message(chat_id=cid, text=prompt.text, entities=prompt.entities,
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
        _prompts[str(cid)] = status
        await status.edit_text("Не нашёл такой город. Напиши название точнее: «Amsterdam» или «Утрехт».",
                               reply_markup=InlineKeyboardMarkup([nav_row("plan_tomorrow")]))
        return
    try:
        summary = await asyncio.to_thread(collect, found)
    finally:
        await waiting._cancel()
    msg = myday_ui.city_check(summary)
    try:
        await status.edit_text(msg.text, entities=msg.entities, reply_markup=_kb(), disable_web_page_preview=True)
    except Exception:
        _log.debug("city check: edit failed, sending new", exc_info=True)
        await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=_kb(),
                               disable_web_page_preview=True)
