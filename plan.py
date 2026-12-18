"""«🗓️ План на завтра»: погода по частям суток и всё, что завтра стоит учесть — официальные предупреждения KNMI,
праздники, события города, концерты твоих артистов, премьеры, работы на ЖД. Рассылка вечером (вместо «Погоды на
завтра» и «Праздников и концертов» накануне) и кнопка в «Моём дне». Данные — из готовых кэшей разделов; сеть —
только погода и предупреждения KNMI.
"""
import asyncio
import logging
from dataclasses import replace
from datetime import datetime, timedelta

import config
import store
import util
from ui import myday as myday_ui

_log = logging.getLogger(__name__)


def _weather_data(place):
    """Прогноз Open-Meteo на 2 дня с почасовыми данными во времени места; сбой — {}."""
    import weather
    try:
        data = weather.fetch_weather(place["lat"], place["lon"], 2)
        return weather.with_local_hours(data, place["lat"], place["lon"], place.get("_cid"))
    except Exception:
        _log.warning("plan: tomorrow weather unavailable", exc_info=True)
        return {}


def _tomorrow_summary(data):
    """Погода завтра тем же расчётом, что у недели и прогноза на завтра (weather.day_summary); нет данных — None."""
    import weather
    try:
        return weather.day_summary(data, 1) if len((data.get("daily") or {}).get("time") or []) > 1 else None
    except Exception:
        _log.warning("plan: tomorrow summary failed", exc_info=True)
        return None


def _weather_periods(data, now):
    """Утро, день и вечер завтра (weather.forecast_periods); нет данных — []."""
    import weather
    try:
        return weather.forecast_periods(data, now, day=1) if data else []
    except Exception:
        _log.warning("plan: tomorrow periods failed", exc_info=True)
        return []


BIKE_HOURS = (7, 22)  # окно поездок: с 7 до 22
BIKE_RAIN_MAX = 30  # %: вероятность дождя выше — час «мокрый»
BIKE_RAIN_MM = 0.2  # мм за час: больше — мокрый
BIKE_WIND_MAX = 8  # м/с: от него — «сильный ветер», как значок 💨 и план (weather.STRONG_WIND_MS)
BIKE_WINDOW_MIN = 2  # часов: короче — не окно


def bike_window(hourly, day, from_hour=None) -> str:
    """Самое длинное сухое и не ветреное окно дня: «сухо 08:00–13:00, потом дождь»; from_hour — сегодня, только
    оставшиеся часы («Мой день»). Весь день хорошо или весь день плохо — "" (это и так видно по строке погоды)."""
    times = list((hourly or {}).get("time") or [])
    if not times:
        return ""

    def value(key, index):
        values = hourly.get(key) or []
        return float(values[index] or 0) if index < len(values) and values[index] is not None else 0.0

    hours = []
    for index, stamp in enumerate(times):
        hour = int(str(stamp)[11:13])
        if (not str(stamp).startswith(day.isoformat()) or not BIKE_HOURS[0] <= hour < BIKE_HOURS[1]
                or (from_hour is not None and hour < from_hour)):
            continue
        wet = value("precipitation_probability", index) > BIKE_RAIN_MAX or value("precipitation", index) > BIKE_RAIN_MM
        windy = value("windspeed_10m", index) >= BIKE_WIND_MAX
        hours.append((hour, "rain" if wet else "wind" if windy else ""))
    if not hours or all(bad for _hour, bad in hours) or not any(bad for _hour, bad in hours):
        return ""
    best, run = [], []
    for hour, bad in hours:
        run = [] if bad else [*run, hour]
        best = run if len(run) > len(best) else best
    if len(best) < BIKE_WINDOW_MIN:
        return ""
    after = next((bad for hour, bad in hours if hour > best[-1] and bad), "")
    before = next((bad for hour, bad in reversed(hours) if hour < best[0] and bad), "")
    span = f"{best[0]:02d}:00–{best[-1] + 1:02d}:00"
    words = {"rain": "дождь", "wind": "сильный ветер"}
    kinds = {bad for _hour, bad in hours if bad}
    good = "сухо" if kinds == {"rain"} else "тихо" if kinds == {"wind"} else "сухо и тихо"
    if after:
        return f"{good} {span}, потом {words[after]}"
    return f"{good} {span}, до этого {words[before]}" if before else f"{good} {span}"


def _degrees(value) -> str:
    import weather
    return weather.degrees(value)


def _labels(names) -> str:
    """«утром», «утром и вечером», «утром, днём и вечером»."""
    names = [name.lower() for name in names]
    return " и ".join(names) if len(names) <= 2 else ", ".join(names[:-1]) + " и " + names[-1]


ICE_TMAX = 3  # °C: в эту часть суток не теплее — при минусе ночью возможна наледь


def weather_day(periods, summary=None) -> dict:
    """Завтрашняя погода одной строкой вместо трёх частей суток: значок, небо или дождь, от и до, ветер, наледь;
    Без AI; частей суток нет — {}."""
    import weather
    if not periods:
        return {}
    wet = [period for period in periods if weather._rain_real(period["rain"], period["rain_mm"])]
    frost = [period for period in periods if period.get("tmin", period["tmax"]) <= 0]
    ice = [period["label"] for period in frost if wet and period in wet or period["tmax"] <= ICE_TMAX]
    clouds = [period["clouds"] for period in periods if period.get("clouds") is not None]
    main = next((period for period in periods if period["label"] == "Днём"), periods[0])
    sky = weather.sky_word(sum(clouds) / len(clouds) if clouds else None, main.get("code"))
    low = min(period.get("tmin", period["tmax"]) for period in periods)
    high = max(period["tmax"] for period in periods)
    wind = max((value for period in periods for value in period.get("winds") or []), default=0)
    if summary and summary.get("tmax") is not None:  # числа — как у прогноза на завтра и недели: окно 08–20
        low, high, wind = summary["tmin"], summary["tmax"], float(summary.get("wind") or 0)
    temps = f"около {_degrees(high)}" if _degrees(low) == _degrees(high) else f"от {_degrees(low)} до {_degrees(high)}"
    fog = [period["label"] for period in periods if period.get("fog")]
    lead = ("дождь " + _labels([p["label"] for p in wet]) if wet
            else "туман " + _labels(fog) if fog else sky)  # туман — вместо неба: «туман утром»
    parts = [f"{lead}, {temps}",
             f"{'сильный ветер' if wind >= weather.STRONG_WIND_MS else 'ветер'} до {wind:.0f} м/с"]
    if ice:
        parts.append(f"{'гололёд' if wet else 'наледь'} {_labels(ice)}")
    # ❄️ — только снег или мороз весь день (не выше 0°); в плюс без снега — знак дождя или неба.
    snowy = any(weather.snowfall(period) for period in periods) or round(high) <= 0
    icon = ("❄️" if snowy else max(wet, key=lambda period: period["rain"])["icon"] if wet
            else weather.FOG_ICON if fog else summary["single_icon"] if summary else main["icon"])
    return {"icon": icon, "line": " · ".join(parts)}


_SERVICE_WORDS = {"и", "на", "сильный"}


def _named_in(kind, line) -> bool:
    """Явление KNMI («туман», «сильный дождь», «снег и гололёд») уже названо в строке погоды."""
    low = str(line or "").casefold()
    return any(word in low for word in str(kind or "").casefold().split() if word not in _SERVICE_WORDS)


def collect(cid, now=None, live=True) -> dict:
    """Всё о завтрашнем дне для плана — из кэшей; каждый источник по отдельности: сбой одного не мешает остальным.
    live=False (кнопка) — описания событий только из кэша, новые дописываются фоном к следующему открытию."""
    now = now or datetime.now(config.TZ)
    tomorrow = now.date() + timedelta(days=1)
    place = {**(store.get_settings(cid) or {}), "_cid": cid}
    iso = tomorrow.isoformat()
    import util
    plan = {"day": tomorrow, "city": place.get("city") or "", "cc": str(place.get("cc") or "").upper(),
            "flag": util.flag_from_cc(place.get("cc") or ""),
            "official": [], "holidays": [], "events": [], "premieres": [], "works": [], "works_end": [],
            "concerts_soon": [], "releases": []}
    data = _weather_data(place)
    plan.update(weather=weather_day(_weather_periods(data, now), _tomorrow_summary(data)),
                bike=bike_window(data.get("hourly"), tomorrow))

    def safe(name, call):
        try:
            return call()
        except Exception:
            _log.warning("plan: %s unavailable cid=%s", name, cid, exc_info=True)
            return []

    import weather_warn
    import meteoalarm
    for item in safe("knmi", lambda: weather_warn._official(place, tomorrow=True)):
        _, _kind, span = meteoalarm.line_parts(item, now, day=tomorrow)  # план и так про завтра — без «завтра»
        if _named_in(item.get("type_ru"), (plan.get("weather") or {}).get("line")):
            # Явление уже в погоде («туман утром») — код хвостом, как в «Моём дне»: «· жёлтый код KNMI с 00:00 до 10:00»
            plan["weather"]["line"] += " ".join(("", "·", f"{item.get('level_ru') or 'жёлтый'} код KNMI",
                                                 span.removeprefix(", "))).rstrip()
        else:
            plan["official"].append(meteoalarm.line(item, now, day=tomorrow))
    import public_holidays
    plan["holidays"] = safe("holidays", lambda: public_holidays.week_holidays(place.get("cc"), tomorrow, tomorrow))
    import leisure_events
    cards = safe("events", lambda: leisure_events.feed(cid, parts=("concerts", "city", "premieres")))
    plan["events"] = [card for card in cards if card["kind"] not in ("premiere", "read", "holiday")
                      and card["date"] <= iso <= card["end"]][:4]
    # Премьеры завтра — из той же ленты, что в Досуге (фильм, сериал, альбом — по одному виду, только кэш);
    # лента пустая — прежние премьеры «Событий».
    plan["week_premieres"] = safe("premieres", lambda: _with_trailers(_tomorrow_premieres(cid, tomorrow), live))
    plan["premieres"] = [] if plan["week_premieres"] else [
        card for card in cards if card["kind"] == "premiere" and card["date"] == iso][:2]
    # Каждому событию и премьере — короткое описание «чем интересно» (общий кэш описаний, один ИИ-запрос на новые).
    if live:
        safe("describe", lambda: leisure_events.describe(plan["events"] + plan["premieres"], plan["city"]) and [])
    else:
        util.build_off_loop(f"plan_describe|{cid}", leisure_events.describe,
                            [dict(card) for card in plan["events"] + plan["premieres"]], plan["city"])
    if plan["cc"] == "NL":
        import ns_alerts
        plan["works"] = safe("works", lambda: ns_alerts.todays_works(cid, tomorrow))
        # Работы заканчиваются сегодня — завтра поезда снова как обычно.
        ongoing = {item.get("id") for item in plan["works"]}
        plan["works_end"] = [item for item in safe("works today", lambda: ns_alerts.todays_works(cid, now.date()))
                             if item.get("end") == now.date() and item.get("id") not in ongoing]
    import leisure_concerts  # концерт твоего артиста через 2–3 дня — успеть с билетами и дорогой
    soon = safe("concerts", lambda: leisure_concerts.cached_favorite_concerts(cid, 10))
    plan["concerts_soon"] = [item for item in soon
                             if (tomorrow + timedelta(days=1)).isoformat() <= str(item.get("date") or "")
                             <= (tomorrow + timedelta(days=2)).isoformat()][:2]
    saved = (store.get_profile(cid) or {}).get("hub_music_fav") or {}  # релизы любимых артистов (Deezer, прогрев)
    plan["releases"] = [item for item in saved.get("items") or [] if str(item.get("date") or "") == iso][:2]
    favorite = {str(item.get("title") or "").casefold() for item in plan["releases"]}
    plan["week_premieres"] = [(kind, item) for kind, item in plan.get("week_premieres") or []
                              if not (kind == "music" and str(item.get("title") or "").casefold() in favorite)]
    if plan["week_premieres"]:  # показанное в плане статья «Премьеры» следующих недель не повторит
        import leisure_hub
        leisure_hub.mark_premieres_shown(cid, plan["week_premieres"], now.date())
    return _only_chosen(cid, plan)


def _tomorrow_premieres(cid, tomorrow) -> list:
    """[(вид, пункт)] премьер с датой выхода завтра из ленты Досуга — по одной на вид (фильм, сериал, альбом)."""
    import leisure_hub
    iso, found = tomorrow.isoformat(), {}
    for kind, item in leisure_hub.premieres_feed(cid, tomorrow):
        if leisure_hub._release_day(item) == iso and kind not in found:
            found[kind] = item
    return [(kind, found[kind]) for kind in leisure_hub.TODAY_SECTIONS if kind in found]


_TMDB_KIND = {"movie": "movie", "series": "tv"}


def _with_trailers(premieres, live=True) -> list:
    """Фильм и сериал — с прямой ссылкой на трейлер (`tmdb.trailer_url`, кэш неделю), а не на поиск YouTube.
    Уведомление (live) ищет трейлер сразу; кнопка — только из кэша, недостающий ищется фоном к следующему открытию."""
    import tmdb
    out = []
    for kind, item in premieres:
        tmdb_kind = _TMDB_KIND.get(kind)
        if tmdb_kind and item.get("id") and not item.get("trailer_url"):
            url = (tmdb.trailer_url(item["id"], tmdb_kind) if live
                   else tmdb.cached_trailer_url(item["id"], tmdb_kind))
            if not url and not live:
                util.build_off_loop(("plan_trailer", tmdb_kind, item["id"]), tmdb.trailer_url, item["id"], tmdb_kind)
            item = {**item, "trailer_url": url} if url else item
        out.append((kind, item))
    return out


_BLOCK_FIELDS = {"bike": ("bike",), "events": ("events", "concerts_soon"),
                 "premieres": ("premieres", "week_premieres", "releases"), "works": ("works", "works_end")}


def _only_chosen(cid, plan) -> dict:
    """«Что показывать» в настройках рассылки: выключенные блоки убираем; погода, KNMI и праздники — всегда."""
    import notif_options
    wanted = set(notif_options.get(cid, "evening_weather", "blocks") or ())
    for block, fields in _BLOCK_FIELDS.items():
        if block not in wanted:
            for field in fields:
                plan[field] = "" if field == "bike" else []
    return plan


async def build(cid, reply_markup=None, live=True):
    plan = await asyncio.to_thread(collect, cid, None, live)
    return myday_ui.tomorrow_plan(plan, reply_markup=reply_markup)


_BUTTON_WAIT = 30  # сек: «План на завтра» по кнопке ждёт источники не дольше; рассылка ждёт сколько нужно


async def send(bot, cid, reply_markup=None, q=None):
    """Рассылка или экран из «Моего дня»: из кнопки — на месте прежнего сообщения. Кнопка ждёт сборку не дольше
    _BUTTON_WAIT: дальше — честное «ещё собирается», а не бесконечная плашка."""
    if q is None:
        msg = await build(cid, reply_markup)
    else:
        try:
            # Сборка доделывается фоном: кэши погоды, NS и афиши к следующему открытию уже прогреты.
            msg = await asyncio.wait_for(asyncio.shield(util.background(build(cid, reply_markup, live=False), "tomorrow plan")),
                                         _BUTTON_WAIT)
        except asyncio.TimeoutError:
            _log.info("plan: build slower than %ss cid=%s", _BUTTON_WAIT, cid)
            msg = replace(myday_ui.still_building("План на завтра", "План"), reply_markup=reply_markup)
    if q is not None:
        try:
            await q.message.edit_text(msg.text, entities=msg.entities, reply_markup=msg.reply_markup,
                                      disable_web_page_preview=True)
            return
        except Exception as error:
            if util.not_modified(error):
                return
            _log.debug("plan: edit failed, sending new", exc_info=True)
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=msg.reply_markup,
                           disable_web_page_preview=True)
