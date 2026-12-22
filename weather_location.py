"""City search and Telegram location handlers extracted from weather controller."""

import asyncio
import logging

import requests

import access
import ai
import config
import store
import verify
from ui import weather as weather_ui

_log = logging.getLogger(__name__)


async def geocode(name) -> dict | None:
    """Первый найденный город (см. geocode_options) или None."""
    options = await geocode_options(name)
    return options[0] if options else None


async def geocode_options(name) -> list:
    """Города по названию без смены настроек: [{latitude, longitude, name, country, country_code}] — до 5 разных
    «город, страна» у OpenWeather, один у Nominatim; ничего — [].

    Варианты написания — OpenWeather, затем Nominatim; ничего не нашлось — официальное название у AI
    (Питер → Санкт-Петербург) и поиск по нему.
    Нужен и смене города, и чемодану в поездку.
    """
    import re as _re
    raw = (name or "").strip()
    q = _re.sub(r"\s*-\s*", "-", raw)
    q = _re.sub(r"\s+", " ", q)
    variants = []
    for value in (q, q.replace("-", " "), raw):
        value = value.strip()
        if value and value not in variants:
            variants.append(value)
    result = await _lookup(variants)
    if result:
        return result
    # Не нашлось — может, прозвище или сокращение (Питер, Первопрестольная): официальное название у AI.
    try:
        official = await ai.allm(
            f"Какое официальное название у города «{raw}»? "
            "Если это прозвище или сокращение (Питер, Нью-Йорк, Первопрестольная…), "
            "верни официальное название. Если уже официальное — верни как есть. "
            "Только название, без пояснений.",
            40, 0.1, tier="cheap", route="gemini",
        )
        official = official.strip().strip("«»\"'.").split("\n")[0].strip()
    except Exception:
        _log.debug("geocode: ignored error", exc_info=True)
        official = ""
    if official and official.lower() not in {value.lower() for value in variants}:
        return await _lookup([official])
    return []


async def _lookup(variants) -> list:
    """OpenWeather (до 5 разных «город, страна»), затем Nominatim (один) по вариантам написания; ничего — []."""
    result = None
    for value in variants:
        if not config.WEATHER_API_KEY:
            break
        try:
            response = await asyncio.to_thread(
                requests.get,
                "https://api.openweathermap.org/geo/1.0/direct",
                params={"q": value, "limit": 5, "appid": config.WEATHER_API_KEY},
                timeout=20,
            )
            rows = response.json()
        except Exception:
            rows = []
        if rows:
            result, seen = [], set()
            for item in rows if isinstance(rows, list) else []:
                city_name = item.get("name") or value  # оригинальное название: Alkmaar, не «Алкмаар»
                country_code = (item.get("country") or "").upper()
                if (city_name.casefold(), country_code) in seen:
                    continue
                seen.add((city_name.casefold(), country_code))
                result.append({
                    "latitude": float(item["lat"]),
                    "longitude": float(item["lon"]),
                    "name": city_name,
                    "country": item.get("country") or "",
                    "country_code": country_code.lower(),
                })
            if result:
                break
    if not result:
        for value in variants:
            try:
                response = await asyncio.to_thread(
                    requests.get,
                    "https://nominatim.openstreetmap.org/search",
                    params={
                        "q": value, "format": "json", "limit": 1,
                        "accept-language": "en",  # латиницей: по названию ищут NS, CBS и афиши
                    },
                    headers={"User-Agent": "DM-bot"}, timeout=20,
                )
                rows = response.json()
            except Exception:
                rows = []
            if rows:
                item = rows[0]
                display = item.get("display_name", value).split(",")
                result = [{
                    "latitude": float(item["lat"]),
                    "longitude": float(item["lon"]),
                    "name": display[0].strip(),
                    "country": display[-1].strip(),
                    "country_code": "",
                }]
                break
    return result or []


_city_choices = {}  # cid -> [город] — варианты под кнопками «Alkmaar, NL 🇳🇱» (callback city_pick_<n>)
_city_prompt = {}  # cid -> message_id «📍 Напиши город», в которое встаёт «✅ Город изменён…»


def remember_prompt(cid, message):
    """Запомнить сообщение «📍 Напиши город — переключу.»: подтверждение смены встанет на его место."""
    message_id = getattr(message, "message_id", None)
    if message_id is not None:
        _city_prompt[str(cid)] = message_id


# Пока собирается карточка нового города — фразы на зелёной кнопке под подтверждением (только то, что в ней есть).
_CARD_STAGES = ("🏙️ Узнаю, чем интересен {city}...", "📸 Ищу фото {city}...", "📝 Собираю карточку города...")
_STAGE_SECONDS = 3
_CARD_LIMIT = 30  # сек: дольше — без карточки, под подтверждением кнопка «Главная»


async def _announce(bot, cid, city_name, country, country_code):
    """«✅ Город изменён на Alkmaar, NL 🇳🇱» на месте «📍 Напиши город» (его нет — новым сообщением), под ним — зелёная
    плашка «🏙️ Узнаю, чем интересен Alkmaar...»; id сообщения — для `_build_day_later`."""
    message_id = _city_prompt.pop(str(cid), None)
    msg = weather_ui.city_changed(city_name, country, country_code, waiting=_CARD_STAGES[0].format(city=city_name))
    if message_id is not None:
        try:
            edited = await bot.edit_message_text(chat_id=cid, message_id=message_id, text=msg.text,
                                                 reply_markup=msg.reply_markup)
            return getattr(edited, "message_id", None) or message_id  # под шапкой — новое сообщение вместо прежнего
        except Exception:
            _log.debug("city prompt edit failed", exc_info=True)
    sent = await getattr(bot, "raw_bot", bot).send_message(chat_id=cid, text=msg.text, reply_markup=msg.reply_markup)
    return getattr(sent, "message_id", None)


def _build_day_later(bot, cid, message_id, city_name):
    """После смены города: карточка города (фото, о городе, что посмотреть и попробовать) и заранее собранный фоном
    «Мой день» — он не присылается сам; под карточкой только «Главная»."""
    import util
    util.background(_card_after_city(getattr(bot, "raw_bot", bot), cid, message_id, city_name),
                    name="city-card-after-change")


def _city_intro(cid):
    """Сводка о городе из Настроек для карточки (city_intro, кэш 90 дней); сбой — {}."""
    import city_intro
    import countries
    data = store.get_settings(cid)
    cc = str(data.get("cc") or "").upper()
    return city_intro.intro(data.get("city") or "", cc, countries.name_en(cc, data.get("country") or ""))


async def _send_city_card(bot, cid, intro) -> bool:
    """Карточка нового города с кнопкой «Главная»: фото с подписью; Telegram фото не взял (или его нет) — тематическое
    фото города; и его нет — текстом; нет сводки — ничего (False)."""
    if not intro.get("about"):
        return False
    data = store.get_settings(cid)
    city = data.get("city") or ""
    msg = weather_ui.city_card(city, str(data.get("cc") or "").upper(), intro)

    async def stock():
        import countries
        try:
            return await asyncio.to_thread(countries.stock_photo, f"{city} city")
        except Exception:
            _log.debug("city card stock photo failed", exc_info=True)
            return ""

    tried = set()
    for photo in (intro.get("photo") or "", None):
        photo = photo if photo is not None else await stock()
        if not photo or photo in tried:
            continue
        tried.add(photo)
        try:
            await bot.send_photo(chat_id=cid, photo=photo, caption=msg.text, caption_entities=msg.entities,
                                 reply_markup=msg.reply_markup)
            return True
        except Exception:
            _log.warning("city card photo rejected city=%s", city, exc_info=True)
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=msg.reply_markup)
    return True


async def _card_after_city(bot, cid, message_id, city_name):
    """Карточка города — как только готова (меняющиеся фразы на плашке под подтверждением, до _CARD_LIMIT); пришла —
    кнопки под подтверждением убираются; нет — там кнопка «Главная». После этого фоном собирается «Мой день» — сам
    не приходит, из меню открывается без ожидания."""
    import myday
    import util
    from telegram import InlineKeyboardMarkup
    intro = asyncio.ensure_future(asyncio.to_thread(_city_intro, cid))

    async def markup(rows):
        if message_id is None:
            return
        try:
            await bot.edit_message_reply_markup(chat_id=cid, message_id=message_id,
                                                reply_markup=InlineKeyboardMarkup(rows))
        except Exception:
            _log.debug("city confirmation markup edit skipped", exc_info=True)

    loop = asyncio.get_running_loop()
    started, stage = loop.time(), 0
    while not intro.done() and loop.time() - started < _CARD_LIMIT:
        await asyncio.wait({intro}, timeout=_STAGE_SECONDS)
        if not intro.done() and stage + 1 < len(_CARD_STAGES):
            stage += 1
            await markup(weather_ui.city_changed_rows(_CARD_STAGES[stage].format(city=city_name)))
    sent = False
    try:
        sent = await _send_city_card(bot, cid, intro.result() if intro.done() and intro.exception() is None else {})
    except Exception:
        _log.debug("city card skipped", exc_info=True)
    await markup([] if sent else weather_ui.city_changed_rows())  # без карточки — «Главная» под подтверждением
    # Карточка показана — теперь фоном «Мой день»: не мешает карточке прийти быстрее, из меню откроется сразу.
    util.background(myday.warm_day_cache(cid), name="myday-after-city")


async def set_city_text(bot, cid, name, show_brief=True, announce=True, retry_kind="setcity", confirm=False):
    """Город по названию; True — сохранён. retry_kind — что ждать после «не нашёл». confirm — смена города из
    Настроек: если написано не так, как город называется («Алкмаар»), — кнопки «Alkmaar, NL 🇳🇱» на выбор."""
    raw = (name or "").strip()
    try:
        options = await geocode_options(raw)
        if not options:
            store.pending_input[str(cid)] = retry_kind
            msg = weather_ui.city_not_found(raw)
            await bot.send_message(chat_id=cid, text=msg.text)
            return False
        if confirm and (len(options) > 1 or options[0]["name"].casefold() != raw.casefold()):
            _city_choices[str(cid)] = options
            store.pending_input[str(cid)] = retry_kind  # можно и просто написать город ещё раз
            msg = weather_ui.city_choice([(city["name"], city.get("country_code") or city.get("country") or "")
                                          for city in options])
            await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=msg.reply_markup)
            return False
        return await _save_city(bot, cid, options[0], show_brief, announce)
    except Exception as error:
        await verify.safe_error(bot, cid, error, back="m_myday")
        return False


async def pick_city(bot, cid, index, q=None):
    """Кнопка «Alkmaar, NL 🇳🇱» под выбором города: сохраняет этот город; варианты потерялись — просит написать снова."""
    options = _city_choices.get(str(cid)) or []
    if not 0 <= index < len(options):
        store.pending_input[str(cid)] = "setcity"
        await bot.send_message(chat_id=cid, text="📍 Напиши название города ещё раз — переключу на него.")
        return
    _city_choices.pop(str(cid), None)
    store.pending_input.pop(str(cid), None)
    if q is not None:
        try:
            await q.message.delete()  # выбор сделан — кнопки больше не нужны
        except Exception:
            _log.debug("pick_city: ignored error", exc_info=True)
    import vacation
    vacation.forget(cid)  # обычная смена города заканчивает отпуск: новый город — дом
    await _save_city(bot, cid, options[index], True, True)


def recent_cities(cid) -> list:
    """Последние города до текущего (store.set_settings → «recent», у старых записей — «prev»), самый свежий
    первым; нет — []."""
    data = store.get_settings(cid)
    places = data.get("recent") or ([data["prev"]] if isinstance(data.get("prev"), dict) else [])
    return [place for place in places if isinstance(place, dict) and place.get("city") and place.get("lat") is not None]


def previous_city(cid) -> dict:
    """Город до последней смены; нет — {}."""
    return next(iter(recent_cities(cid)), {})


async def return_previous(bot, cid, index=0):
    """Кнопка «Alkmaar, NL 🇳🇱» на экране смены города: этот город снова текущий (а текущий — первым в недавних), как
    обычная смена. Города нет (старая кнопка) — снова просим написать город."""
    store.pending_input.pop(str(cid), None)
    places = recent_cities(cid)
    if not 0 <= index < len(places):
        store.pending_input[str(cid)] = "setcity"
        await bot.send_message(chat_id=cid, text="📍 Напиши название города ещё раз — переключу на него.")
        return False
    prev = places[index]
    import vacation
    vacation.forget(cid)  # обычная смена города заканчивает отпуск
    return await _save_city(bot, cid, {
        "name": prev["city"], "latitude": prev["lat"], "longitude": prev["lon"],
        "country": prev.get("country") or "", "country_code": prev.get("cc") or ""}, True, True)


async def _save_city(bot, cid, city, show_brief=True, announce=True):
    try:
        country = city.get("country", "")
        country_code = city.get("country_code", "")
        # Название — оригинальное, без перевода: по нему ищутся станции NS, факты CBS и афиша города.
        city_name = city["name"]
        store.set_settings(
            cid, city["latitude"], city["longitude"], city_name, country, country_code, remember_previous=True,
        )
        try:
            import myday
            myday.reset_day_cache(cid)
        except Exception:
            _log.debug("set_city_text: ignored error", exc_info=True)
        if announce and show_brief:  # смена из Настроек: подтверждение, карточка города, «Мой день» — фоном
            message_id = await _announce(bot, cid, city_name, country, country_code)
            _build_day_later(bot, cid, message_id, city_name)
        elif announce:  # знакомство: дальше вопрос о языке — без кнопок
            msg = weather_ui.city_changed(city_name, country, country_code)
            await bot.send_message(chat_id=cid, text=msg.text)
        if announce:  # новый дом: «🆕 Новое в городе» — отдельным сообщением, когда готово (отпуск — в vacation._start)
            import city_news
            city_news.kick_off(bot, cid)
        return True
    except Exception as error:
        await verify.safe_error(bot, cid, error, back="m_myday")
        return False


async def _city_by_point(latitude, longitude) -> dict | None:
    """Город по координатам в формате geocode; не определился — None."""
    try:
        response = await asyncio.to_thread(
            requests.get,
            "https://api.bigdatacloud.net/data/reverse-geocode-client",
            params={
                "latitude": latitude, "longitude": longitude,
                "localityLanguage": "en",  # город — оригинальным названием, как при вводе текстом
            },
            timeout=15,
        )
        payload = response.json()
        name = payload.get("city") or payload.get("locality") or payload.get("principalSubdivision")
    except Exception as error:
        _log.warning("location_handler: reverse geocode failed: %s", error)
        return None
    return {"name": name, "latitude": latitude, "longitude": longitude, "country": payload.get("countryName") or "",
            "country_code": payload.get("countryCode") or ""} if name else None


async def location_handler(update, context):
    """Геолокация — как ввод города: сохраняет его и заканчивает отпуск; на знакомстве — следующий вопрос. Город не
    определился — настройки не трогаем, просим написать его. Посторонним бот не отвечает."""
    cid = str(update.effective_chat.id)
    if not access.is_allowed(cid):
        return
    pending = store.pending_input.get(cid)
    location = update.message.location
    city = await _city_by_point(location.latitude, location.longitude)
    if city is None:
        if pending is None:
            store.pending_input[cid] = "setcity"
        await context.bot.send_message(
            chat_id=cid, text="Не получилось определить город. Напиши его одним сообщением.")
        return
    onboarding = pending == "onboard_city"
    if pending in ("setcity", "vacation_city"):  # город уже есть — следующий текст не город
        store.pending_input.pop(cid, None)
    import vacation
    vacation.forget(cid)  # обычная смена города заканчивает отпуск: новый город — дом
    saved = await _save_city(context.bot, cid, city, show_brief=not onboarding)
    if saved and onboarding:
        import onboard
        await onboard.ask_language(context.bot, cid)
