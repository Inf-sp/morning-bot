"""City search and Telegram location handlers extracted from weather controller."""

import asyncio
import logging

import requests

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
_city_prompt = {}  # cid -> (message_id, back) — «📍 Напиши город», в которое встаёт «✅ Город изменён…»


def remember_prompt(cid, message, back="m_settings"):
    """Запомнить сообщение «📍 Напиши город — переключу.»: подтверждение смены встанет на его место."""
    message_id = getattr(message, "message_id", None)
    if message_id is not None:
        _city_prompt[str(cid)] = (message_id, back)


async def _announce(bot, cid, city_name, country, country_code):
    """«✅ Город изменён на Alkmaar, NL 🇳🇱» с кнопками «Мой день» и «Назад | Главная» — на месте «📍 Напиши город»;
    его нет (геолокация, старая кнопка, рестарт) или правка не удалась — новым сообщением."""
    message_id, back = _city_prompt.pop(str(cid), (None, "m_settings"))
    msg = weather_ui.city_changed(city_name, country, country_code, back=back)
    if message_id is not None:
        try:
            await bot.edit_message_text(chat_id=cid, message_id=message_id, text=msg.text,
                                        reply_markup=msg.reply_markup)
            return
        except Exception:
            _log.debug("city prompt edit failed", exc_info=True)
    await getattr(bot, "raw_bot", bot).send_message(chat_id=cid, text=msg.text, reply_markup=msg.reply_markup)


def _build_day_later(cid):
    """«Мой день» нового города — фоном (погода, события, воздух): по кнопке «Мой день» он уже готов, а не
    10–30 с сборки сразу после смены."""
    import myday
    import util
    try:
        util.background(myday.warm_day_cache(cid), name="myday-after-city")
    except Exception:
        _log.debug("myday background build failed to start", exc_info=True)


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


def previous_city(cid) -> dict:
    """Город до последней смены (store.set_settings → «prev»); нет — {}."""
    prev = store.get_settings(cid).get("prev")
    return prev if isinstance(prev, dict) and prev.get("city") and prev.get("lat") is not None else {}


async def return_previous(bot, cid):
    """«Вернуть Alkmaar» на экране смены города: прежний город снова текущий (а текущий — прежним), как обычная смена.
    Прежнего нет (старая кнопка) — снова просим написать город."""
    store.pending_input.pop(str(cid), None)
    prev = previous_city(cid)
    if not prev:
        store.pending_input[str(cid)] = "setcity"
        await bot.send_message(chat_id=cid, text="📍 Напиши название города ещё раз — переключу на него.")
        return False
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
        if announce and show_brief:  # смена из Настроек: подтверждение с кнопками, «Мой день» — фоном
            await _announce(bot, cid, city_name, country, country_code)
            _build_day_later(cid)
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


async def location_handler(update, context):
    cid = update.effective_chat.id
    location = update.message.location
    city, country = "твой город", ""
    try:
        response = await asyncio.to_thread(
            requests.get,
            "https://api.bigdatacloud.net/data/reverse-geocode-client",
            params={
                "latitude": location.latitude, "longitude": location.longitude,
                "localityLanguage": "en",  # город — оригинальным названием, как при вводе текстом
            },
            timeout=15,
        )
        payload = response.json()
        city = (
            payload.get("city") or payload.get("locality")
            or payload.get("principalSubdivision") or "твой город"
        )
        country = payload.get("countryName", "")
        country_code = payload.get("countryCode", "")
    except Exception as error:
        _log.warning("location_handler: reverse geocode failed: %s", error)
        country_code = ""
    store.set_settings(
        cid, location.latitude, location.longitude, city, country, country_code, remember_previous=True,
    )
    try:
        import myday
        myday.reset_day_cache(cid)
    except Exception:
        _log.debug("location_handler: ignored error", exc_info=True)
    await _announce(context.bot, cid, city, country, country_code)  # как после ввода города
    _build_day_later(cid)
    import city_news
    city_news.kick_off(context.bot, cid)
