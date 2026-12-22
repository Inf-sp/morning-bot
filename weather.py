import asyncio
import logging
import time
from datetime import datetime, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
import config
import store
import sun
import tracking
import util
from util import flag_from_cc, _MONTHS, _WEEKDAYS, _WEEKDAY_SHORT
from ui import weather as weather_ui
import weather_provider as _provider
from weather_weekly import (
    qualitative_outlook as _qualitative_outlook,
    week_story as _week_story,
    day_note as _day_note,
)

_log = logging.getLogger(__name__)

fetch_weather = _provider.fetch_weather
fetch_current_temp = _provider.fetch_current_temp
fetch_current_conditions = _provider.fetch_current_conditions
get_weather_usage = _provider.get_weather_usage
WeatherDailyLimitExceeded = _provider.WeatherDailyLimitExceeded
WEATHER_LIMIT_FALLBACK = _provider.WEATHER_LIMIT_FALLBACK
_WX_CACHE = _provider._WX_CACHE
_WX_TTL = _provider._WX_TTL
_WX_STALE_TTL = _provider._WX_STALE_TTL
_weather_cache_key = _provider._weather_cache_key
_onecall_get = _provider._onecall_get
_usage_key = _provider._usage_key
_usage_mutate = _provider._usage_mutate
_adapt_openweather = _provider._adapt_openweather
_first_data_item = _provider._first_data_item
_owm_iso = _provider._owm_iso

TZ = config.TZ

# Порог вероятности дождя: ниже - дождя нет (эмодзи и проценты не показываем)
RAIN_PROB_MIN = 50
# Минимум реальных осадков (мм) для подтверждения дождя при высокой вероятности
RAIN_MM_MIN = 0.1
# Сильный дождь/ливень: мм осадков за сутки (или пик за час в дневном окне)
HEAVY_RAIN_MM_DAY = 4.0
HEAVY_RAIN_MM_HOUR = 2.0
# Сильный ветер (м/с)
STRONG_WIND_MS = 8
# Дневное окно «когда пользователь обычно выходит из дома» (часы)
DAYTIME_START_H = 8
DAYTIME_END_H = 20
_MONTHS_SHORT = ("янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")

DESC = {0: "ясно", 1: "малооблачно", 2: "переменно облачно", 3: "пасмурно", 45: "туман", 48: "туман",
        51: "морось", 53: "морось", 55: "морось", 61: "дождь", 63: "дождь", 65: "сильный дождь",
        71: "снег", 73: "снег", 75: "сильный снег", 80: "ливень", 81: "ливень", 95: "гроза"}
RAIN_WEATHER_CODES = {51, 53, 55, 61, 63, 65, 80, 81, 82}


FOG_CODES = (45, 48)  # туман и изморозь
FOG_VISIBILITY_M = 1000  # видимость меньше километра — туман (как у метеослужб)
FOG_WARNING_KIND = 4  # MeteoAlarm awareness_type «Fog»


def fog_now(current) -> bool:
    """Туман сейчас по текущей погоде: код тумана или видимость меньше километра."""
    current = current or {}
    try:
        visibility = float(current.get("visibility"))
    except (TypeError, ValueError):
        visibility = None
    return current.get("weathercode") in FOG_CODES or (visibility is not None and visibility < FOG_VISIBILITY_M)


def fog_warning(place, now):
    """Официальное предупреждение KNMI о тумане для координат из Настроек (MeteoAlarm, кэш 15 мин): действующее —
    ("now", item), начинается сегодня позже — ("later", item), нет или сервис не ответил — (None, None)."""
    if str((place or {}).get("cc") or "").upper() != "NL" or (place or {}).get("lat") is None:
        return None, None
    import meteoalarm
    try:
        items = meteoalarm.warnings_for(float(place["lat"]), float(place["lon"]), "NL", now=now) or []
    except Exception:
        _log.warning("weather: meteoalarm fog check failed", exc_info=True)
        return None, None
    for item in items:
        if item.get("kind") != FOG_WARNING_KIND:
            continue
        onset = item.get("onset")
        if not onset or onset <= now:
            return "now", item
        if onset.date() == now.date():
            return "later", item
    return None, None


def fog_period_label(hour) -> str:
    """Часть суток полного прогноза для часа: «Утром» 08–12, «Днём» 12–18, «Вечером» 18–24, иначе «Ночью»."""
    return "Утром" if 8 <= hour < 12 else "Днём" if 12 <= hour < 18 else "Вечером" if hour >= 18 else "Ночью"


def mark_fog(periods, current, place, now, warning=None) -> dict:
    """Туман в частях суток не только по модели: видимость сейчас меньше километра или код тумана — в текущей части,
    предупреждение KNMI — в части, когда оно действует (модель туман часто не видит: «ясно» при видимости 200 м).
    Меняет periods на месте (fog, значок тучи без осадков); возвращает {"label": часть суток, "level": «жёлтый»}
    предупреждения KNMI или {}. warning — уже полученный ответ fog_warning: тогда без сети."""
    alert, item = fog_warning(place, now) if warning is None else warning
    current = current or {}
    labels = set()
    if periods and fog_now(current) and not current_precipitation_text(current.get("weathercode")):
        labels.add(periods[0]["label"])
    knmi = ""
    if alert == "now" and periods:
        knmi = periods[0]["label"]
    elif alert == "later" and item.get("onset"):
        knmi = fog_period_label(item["onset"].hour)
    if knmi:
        labels.add(knmi)
    for period in periods:
        if period["label"] in labels:
            period["fog"] = True
            if period.get("icon") not in PRECIPITATION_ICONS:
                period["icon"] = FOG_ICON
    return {"label": knmi, "level": item.get("level_ru") or "жёлтый"} if knmi else {}


def current_precipitation_text(code):
    if code in (51, 53, 55):
        return "Морось сейчас"
    if code in (61, 63):
        return "Дождь сейчас"
    if code == 65:
        return "Сильный дождь сейчас"
    if code in (80, 81, 82):
        return "Ливень сейчас"
    if code in (95, 96, 99):
        return "Гроза сейчас"
    if code in (71, 73, 75, 77, 85, 86):
        return "Снег сейчас"
    return ""


# Кеш прогноза: один общий ответ OpenWeatherMap на myday/wardrobe/weather в пределах TTL.
# Каждое обновление - это 3 вызова One Call API (current/hourly/daily), но реальный
# расход всё равно на порядок ниже бесплатного потолка 1000/день - есть запас на более
# частое обновление ради точности текущих условий.
# ---------- ветер ----------


def _rain_real(rain, rain_mm=None):
    """True, если дождь стоит показывать: вероятность >= порога и (мм неизвестны или >= минимума)."""
    if rain < RAIN_PROB_MIN:
        return False
    if rain_mm is not None and rain_mm < RAIN_MM_MIN:
        return False
    return True


def _finish_sentence(text):
    text = (text or "").strip()
    if text and text[-1] not in ".!?…":
        return text + "."
    return text


# ---------- иконка ----------
# Средняя облачность (%) по часам: ниже SUNNY — солнечно, ниже PARTLY — малооблачно.
SUNNY_CLOUDS_MAX = 30
PARTLY_CLOUDS_MAX = 70
_SKY_WORDS = {"sunny": "солнечно", "partly": "малооблачно", "cloudy": "облачно"}


def _sky(clouds, code):
    """Небо по почасовой облачности; без неё — по коду погоды."""
    if clouds is not None:
        return "sunny" if clouds < SUNNY_CLOUDS_MAX else "partly" if clouds < PARTLY_CLOUDS_MAX else "cloudy"
    return "sunny" if code in (0, 1) else "partly" if code == 2 else "cloudy"


def sky_word(clouds, code, label=None):
    """Небо словом; вечером и ночью солнца нет — «ясно» вместо «солнечно»."""
    sky = _sky(clouds, code)
    return "ясно" if sky == "sunny" and label in ("Вечером", "Ночью") else _SKY_WORDS[sky]


SNOW_CODE_TMAX = 3  # °C: снежный код дня при максимуме выше — днём уже дождь (снег был ночью или в горах)


def _snow_icon(code, temp, wet) -> bool:
    """❄️ дня: снег реален (снежный код и не теплее +3°, или осадки не выше +1°) или мороз весь день (не выше 0°);
    в плюс без снега — обычный знак."""
    if temp is None:
        return wet and code in SNOW_CODES
    if wet and ((code in SNOW_CODES and temp <= SNOW_CODE_TMAX) or temp <= 1):
        return True
    return round(temp) <= 0


def weather_icon(code, temp, rain, wind_ms=0, rain_mm=None, clouds=None, fog=False):
    # Суточный код «дождь/гроза/снег» ставится, даже если капнет только ночью:
    # осадочные значки — только когда осадки реальны в показанном окне.
    wet = _rain_real(rain, rain_mm)
    if wet and code in (95, 96, 99):
        return "🌩️"
    if _snow_icon(code, temp, wet):
        return "❄️"
    if temp is not None and temp > 30 and wet:
        return "☀️🌧️"
    if wet:
        return "🌧️"
    if fog:  # туман днём по часам (fog_daytime) — после осадков, перед ветром; значок тучи
        return FOG_ICON
    if wind_ms >= STRONG_WIND_MS:
        return "💨"
    if temp is not None and temp >= 30:
        return "🥵"
    sky = _sky(clouds, code)
    if sky == "sunny" or (clouds is None and temp is not None and temp >= 28):
        return "☀️"
    return "🌤️" if sky == "partly" else "☁️"


_SINGLE_ICON = {"☀️🌧️": "🌧️", "🥵": "☀️"}  # неделя и план — одиночные значки


def day_summary(data, idx) -> dict:
    """Погода дня одним расчётом для всех «завтра» и недели: day_conditions (окно 08–20), туман днём по часам и
    значок той же функцией weather_icon — неделя, прогноз и уведомление на завтра и «План на завтра» совпадают."""
    day = day_conditions(data, idx)
    fog_share = fog_pct(data, day["day_str"])
    fog = fog_share > 0
    icon = weather_icon(day["code"], day["tmax"], day["rain"], day["wind"] or 0, day["rain_mm"], day["clouds"], fog=fog)
    return {**day, "fog": fog, "fog_pct": fog_share, "icon": icon, "single_icon": _SINGLE_ICON.get(icon, icon)}


def with_local_hours(data, lat, lon, cid):
    """Часы Open-Meteo во времени места (в отпуске — поездки) вместо часов основного провайдера (у него ~48 ч):
    один источник часов для «завтра», недели и плана; нет ответа — данные как есть."""
    import vacation
    import weather_provider
    hours = weather_provider.week_hourly(lat, lon, str(vacation.local_tz(cid)))
    return {**data, "hourly": hours} if hours else data


# ---------- периоды по часам ----------
def _periods(data, day_str, key, threshold):
    try:
        hours = data["hourly"]["time"]
        vals = data["hourly"][key]
    except Exception:
        return []
    buckets = {"утром": (DAYTIME_START_H, 12), "днём": (12, 18), "вечером": (18, DAYTIME_END_H)}
    hit = []
    for name, (h1, h2) in buckets.items():
        for t, v in zip(hours, vals):
            if t.startswith(day_str) and h1 <= int(t[11:13]) < h2 and (v or 0) >= threshold:
                hit.append(name)
                break
    return [p for p in ["утром", "днём", "вечером"] if p in hit]


FOG_ICON = "☁️"  # туман — значком тучи, а «туман N%» — словами в строке, как дождь


def _fog_share(hourly, rows) -> int:
    """Доля часов с туманом среди rows, % (код тумана или видимость меньше километра); часов нет — 0."""
    codes, visibility = hourly.get("weathercode") or [], hourly.get("visibility") or []

    def foggy(index):
        code = codes[index] if index < len(codes) else None
        seen = visibility[index] if index < len(visibility) else None
        return code in FOG_CODES or (seen is not None and float(seen) < FOG_VISIBILITY_M)
    return round(100 * sum(foggy(index) for index in rows) / len(rows)) if rows else 0


def fog_pct(data, day_str) -> int:
    """Туман днём (окно DAYTIME_START_H..DAYTIME_END_H) — доля часов, %: «туман 42%» в строке дня. Не вероятность:
    вероятности тумана у сервиса нет. Суточный код (туман и в 3 ночи) — не в счёт."""
    hourly = (data or {}).get("hourly") or {}
    rows = [index for index, stamp in enumerate(hourly.get("time") or [])
            if str(stamp).startswith(day_str) and DAYTIME_START_H <= int(str(stamp)[11:13]) < DAYTIME_END_H]
    return _fog_share(hourly, rows)


def fog_text(period) -> str:
    """«туман 42%» — доля часов с туманом; туман только по видимости сейчас или по KNMI (часов нет) — «туман»."""
    share = int(period.get("fog_pct") or 0)
    return f"туман {share}%" if share else "туман"


def fog_daytime(data, day_str) -> bool:
    """Туман днём по часам (fog_pct > 0) — тот же признак, что у частей суток в прогнозах."""
    return fog_pct(data, day_str) > 0


def _daytime_values(data, day_str, key):
    """Значения hourly-показателя в дневном окне DAYTIME_START_H..DAYTIME_END_H."""
    try:
        hours = data["hourly"]["time"]
        vals = data["hourly"][key]
    except (KeyError, TypeError):
        return []
    return [v for t, v in zip(hours, vals)
            if t.startswith(day_str)
            and DAYTIME_START_H <= int(t[11:13]) < DAYTIME_END_H
            and v is not None]


def _daytime_max(data, day_str, key):
    """Максимум hourly-показателя в дневном окне DAYTIME_START_H..DAYTIME_END_H."""
    day_vals = _daytime_values(data, day_str, key)
    return max(day_vals) if day_vals else None


def _mean(values):
    return sum(values) / len(values) if values else None


def day_conditions(data, idx):
    """Погода дня d["time"][idx] для недели и «Завтра…» — по окну 08–20, как и температура.

    Почасовые данные берутся, только если покрывают всё окно (у OpenWeather часы есть
    на ~48 ч); иначе — суточный агрегат провайдера целиком, без смешивания источников.
    """
    d = data["daily"]
    day_str = d["time"][idx]
    code = d["weathercode"][idx]
    temps = _daytime_values(data, day_str, "temperature_2m")
    if len(temps) >= DAYTIME_END_H - DAYTIME_START_H:
        tmin, tmax = min(temps), max(temps)
        rain = max(_daytime_values(data, day_str, "precipitation_probability"), default=0)
        rain_mm = sum(_daytime_values(data, day_str, "precipitation"))
        wind = max(_daytime_values(data, day_str, "windspeed_10m"), default=0)
        clouds = _mean(_daytime_values(data, day_str, "cloudcover"))
    else:
        tmin, tmax = d["temperature_2m_min"][idx], d["temperature_2m_max"][idx]
        rain = d["precipitation_probability_max"][idx] or 0
        rain_mm = (d.get("precipitation_sum") or [None] * (idx + 1))[idx]
        wind = d["windspeed_10m_max"][idx] or 0
        clouds = None
    return {
        "day_str": day_str, "code": code, "tmin": tmin, "tmax": tmax,
        "rain": rain, "rain_mm": rain_mm, "rain_real": _rain_real(rain, rain_mm),
        "wind": wind, "clouds": clouds, "sky": _sky(clouds, code),
    }


def _daytime_temperature_range(data, day_str, fallback_min=None, fallback_max=None):
    """Температуры, которые видит пользователь с 08:00 до 20:00.

    Почасовой горизонт короче недельного, поэтому для дальних дней остаётся
    дневной прогноз провайдера, но ночной минимум нигде не показывается.
    """
    try:
        hours = data["hourly"]["time"]
        temperatures = data["hourly"].get("temperature_2m") or []
    except (KeyError, TypeError):
        hours = temperatures = []
    values = [value for stamp, value in zip(hours, temperatures)
              if stamp.startswith(day_str)
              and DAYTIME_START_H <= int(stamp[11:13]) < DAYTIME_END_H
              and value is not None]
    if values:
        return min(values), max(values)
    return fallback_min, fallback_max


def daytime_outfit_weather(data, day_str, tmax, wind_ms, rain_prob_day, rain_mm_day, weathercode):
    """Погодные флаги для подбора образа с учётом дневного окна 8–22.

    Возвращает dict с числами и булевыми флагами. Дождь оценивается по максимуму
    в дневном окне (когда человек выходит из дома), с фолбэком на суточный агрегат.
    """
    prob_win = _daytime_max(data, day_str, "precipitation_probability")
    mm_win = _daytime_max(data, day_str, "precipitation")
    wind_win = _daytime_max(data, day_str, "windspeed_10m")

    rain_prob = prob_win if prob_win is not None else (rain_prob_day or 0)
    rain_mm = mm_win if mm_win is not None else rain_mm_day
    wind = wind_win if wind_win is not None else wind_ms

    rain_daytime = _rain_real(rain_prob, rain_mm)
    # Суточные миллиметры и код погоды — и про ночь: днём сухо по часам — ливня для образа нет.
    dry_day = (prob_win is not None or mm_win is not None) and not rain_daytime
    heavy_rain = not dry_day and bool(
        (rain_mm_day is not None and rain_mm_day >= HEAVY_RAIN_MM_DAY)
        or (mm_win is not None and mm_win >= HEAVY_RAIN_MM_HOUR)
        or (weathercode in (65, 80, 81, 82, 95, 96, 99))
    )
    strong_wind = wind is not None and wind >= STRONG_WIND_MS
    sunny = (weathercode in (0, 1)) and (tmax is not None and tmax >= 24) and not rain_daytime

    return {
        "rain_prob": round(rain_prob) if rain_prob is not None else 0,
        "rain_mm": round(rain_mm, 1) if rain_mm is not None else None,
        "wind_ms": round(wind) if wind is not None else wind_ms,
        "rain_daytime": rain_daytime,
        "heavy_rain": heavy_rain,
        "strong_wind": strong_wind,
        "sunny": sunny,
    }


# ---------- снег ----------
SNOW_CODES = (71, 73, 75, 77, 85, 86)


def _speed_range(values):
    rounded = [int(round(float(value or 0))) for value in values]
    if not rounded:
        return "0"
    low, high = min(rounded), max(rounded)
    return str(high) if low == high else f"{low}–{high}"


def _clock(value, tz=None):
    """«07:12» в часовом поясе tz (в отпуске — места поездки); без tz — TZ."""
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return ""
    # Провайдер отдаёт наивное время уже в TZ; astimezone() считал бы его временем сервера (UTC на VM).
    parsed = parsed if parsed.tzinfo else parsed.replace(tzinfo=TZ)
    return parsed.astimezone(tz or TZ).strftime("%H:%M")


PRECIPITATION_ICONS = ("🌧️", "☀️🌧️", "❄️", "🌩️")  # дождь, ливень в жару, снег, гроза — их вечером не заменяем


_DARK_ICONS = {"☀️": "☁️", "🌤️": "☁️"}  # вечером и ночью солнца нет: без осадков — ☁️ (без луны)


def evening_icon(icon, label):
    """Вечером и ночью — знак погоды без солнца (без осадков — ☁️, ветер, осадки и туман — как есть; без луны)."""
    return _DARK_ICONS.get(icon, icon) if label in ("Вечером", "Ночью") else icon


def _period_weather_icon(label, code, temp, rain, wind_ms=0, rain_mm=None, clouds=None):
    return evening_icon(weather_icon(code, temp, rain, wind_ms, rain_mm, clouds), label)


SNOW_TMAX = 1  # °C: осадки при такой температуре — снег или мокрый снег


def snowfall(period) -> bool:
    """В эту часть суток пойдёт снег: реальные осадки и снежный код дня или температура не выше +1°."""
    wet = _rain_real(period.get("rain") or 0, period.get("rain_mm"))
    return wet and ((period.get("code") in SNOW_CODES and period["tmax"] <= SNOW_CODE_TMAX)
                    or period["tmax"] <= SNOW_TMAX)


def snowflake(period) -> bool:
    """❄️ — только снег или мороз всю часть суток (максимум не выше 0°); в плюс без снега — обычный знак погоды."""
    return snowfall(period) or round(period["tmax"]) <= 0


def period_title(period) -> str:
    """Заголовок части суток одним знаком погоды: снег или мороз всю часть суток — ❄️, иначе знак погоды периода
    (в плюс без снега снежинки нет): «❄️ Ночью», «🌧️ Днём», «☁️ Вечером»."""
    icon = period["icon"]
    if snowflake(period):
        icon = icon if icon == "🌩️" else "❄️"
    return f"{icon} {period['label']}"


def _full_forecast_parts(now):
    """Текущий (по оставшимся часам) и следующие дневные периоды без ночного блока."""
    parts = [("Утром", 8, 12), ("Днём", 12, 18), ("Вечером", 18, 24)]
    return [(label, start, end) for label, start, end in parts if end > now.hour]


def forecast_periods(data, now, day=0):
    """Периоды полного прогноза — единый источник для экрана прогноза, строки «Моего дня» и прогноза на завтра.

    Сегодня (day=0) периоды считаются только по часам с текущего (Open-Meteo отдаёт и прошедшие),
    плюс «Ночью» — 00–08 следующего дня. Другой день — утро, день и вечер целиком.
    """
    d = data.get("daily") or {}
    days = d.get("time") or []
    hourly = data.get("hourly") or {}
    hours = hourly.get("time") or []
    if len(days) <= day:
        return []
    if day:
        parts = [(label, start, end, days[day], day) for label, start, end in _full_forecast_parts(now.replace(hour=0))]
    else:
        parts = [(label, max(start, now.hour), end, days[0], 0) for label, start, end in _full_forecast_parts(now)]
        if len(days) > 1:
            parts.append(("Ночью", 0, 8, days[1], 1))

    def column(key, rows):
        values = hourly.get(key) or []
        return [values[i] for i in rows if i < len(values) and values[i] is not None]

    periods = []
    for label, start, end, day, index in parts:
        rows = [i for i, ts in enumerate(hours) if ts.startswith(day) and start <= int(ts[11:13]) < end]
        temps = column("temperature_2m", rows)
        if not temps:
            continue
        winds = column("windspeed_10m", rows)
        feels = column("apparent_temperature", rows)  # «ощущается» — для строки света полного прогноза
        rain = max(column("precipitation_probability", rows), default=0)
        rain_mm = sum(float(value) for value in column("precipitation", rows))
        clouds = _mean(column("cloudcover", rows))
        code = (d.get("weathercode") or [None] * (index + 1))[index]
        tmax = max(temps)
        # Туман в части суток: код тумана хотя бы в один час или видимость меньше километра.
        fog_share = _fog_share(hourly, rows)
        fog = fog_share > 0
        icon = _period_weather_icon(label, code, tmax, rain, max(winds, default=0), rain_mm, clouds)
        if fog and icon not in PRECIPITATION_ICONS:
            icon = FOG_ICON  # туман — тучей, «туман N%» — словами; осадки главнее
        periods.append({
            "label": label, "tmax": tmax, "tmin": min(temps), "rain": rain, "rain_mm": rain_mm,
            "winds": winds, "clouds": clouds, "code": code, "fog": fog, "fog_pct": fog_share, "icon": icon, "feels": feels,
        })
    return periods


def degrees(value) -> str:
    """«+2°», «-3°», около нуля — «0°» (не «-0°»)."""
    value = round(float(value))
    return "0°" if value == 0 else f"{value:+d}°"


def _period_lines(period) -> list:
    """Блок части суток в прогнозе на завтра в стиле уведомлений — «**🌧️ Днём:**», ниже «**Температура:** до
    +18°C», «**Осадки:** 🌧️ дождь 70%», «**Ветер:** 3–5 м/с»: пары (подпись, значение), подпись жирным."""
    wet = _rain_real(period["rain"], period["rain_mm"])
    rain = f"🌧️ дождь {period['rain']:.0f}%" if wet else "без дождя"  # дождь — заметно, значком
    if period.get("fog"):
        rain += f" · {fog_text(period)}"
    strong = max(period["winds"], default=0) >= STRONG_WIND_MS
    frost = period.get("tmin", period["tmax"]) <= 0  # минус хотя бы в часть периода — лёд на дорогах
    temp = f"до {period['tmax']:+.0f}°C" + (" · гололёд" if frost and wet else "")
    title = period_title(period)  # мороз — снежинкой: «❄️ Ночью»
    wind = f"{_speed_range(period['winds'])} м/с" + (", сильный" if strong else "")
    return [(title, None), ("Температура", temp), ("Осадки", rain), ("Ветер", wind)]


def today_conditions(data, now):
    """Погода сегодняшнего дня ровно как в «Моём дне»: дневное окно, оставшаяся часть дня, осадки сейчас —
    {tmax, tmin, rain (реальный дождь), wind, code, clouds, icon}; нет данных — None."""
    d = (data or {}).get("daily") or {}
    if not d.get("time"):
        return None
    day_str, code = d["time"][0], d["weathercode"][0]
    tmin, tmax = _daytime_temperature_range(data, day_str, d["temperature_2m_min"][0], d["temperature_2m_max"][0])
    rain_mm_day = (d.get("precipitation_sum") or [None])[0] if d.get("precipitation_sum") else None
    wind_ms = d["windspeed_10m_max"][0] or 0
    daytime = daytime_outfit_weather(data, day_str, tmax, wind_ms, d["precipitation_probability_max"][0] or 0,
                                     rain_mm_day, code)
    rain, rain_mm = daytime["rain_prob"], daytime["rain_mm"]
    wind = daytime.get("wind_ms") or wind_ms
    clouds = _mean(_daytime_values(data, day_str, "cloudcover"))
    rain_periods = _periods(data, day_str, "precipitation_probability", RAIN_PROB_MIN)
    outlook = today_outlook(data, now)
    if outlook:
        tmax, rain, rain_mm = outlook["tmax"], outlook["rain"], outlook["rain_mm"]
        wind, clouds, rain_periods = outlook["wind_ms"], outlook["clouds"], outlook["rain_periods"]
    current_code = (data.get("current") or {}).get("weathercode")
    raining_now = bool(current_precipitation_text(current_code))
    icon = (weather_icon(current_code, tmax, 100, wind) if raining_now
            else weather_icon(code, tmax, rain, wind, rain_mm, clouds))
    icon = evening_icon(icon, current_period_label(now))  # как в «Моём дне»
    return {"tmax": tmax, "tmin": tmin, "rain": raining_now or _rain_real(rain, rain_mm), "wind": wind,
            "code": code, "clouds": clouds, "icon": icon, "rain_periods": list(rain_periods or [])}


def today_outlook(data, now):
    """Оставшаяся часть сегодняшнего дня из тех же периодов, что и «Полный прогноз»; None — нет часов."""
    periods = [p for p in forecast_periods(data, now) if p["label"] != "Ночью"]
    if not periods:
        return None
    wet = [p for p in periods if _rain_real(p["rain"], p["rain_mm"])]
    current = periods[0]
    return {
        "tmax": max(p["tmax"] for p in periods),
        # Небо и ветер — текущего периода: строка совпадает с его блоком в «Полном прогнозе».
        "wind_ms": max(current["winds"], default=0),
        # Дождь — по всем оставшимся периодам, где он реален: иконка и текст не расходятся.
        "rain": max((p["rain"] for p in wet), default=0),
        "rain_mm": sum(p["rain_mm"] for p in wet),
        "rain_periods": [p["label"].lower() for p in wet],
        "fog_periods": [p["label"].lower() for p in periods if p.get("fog")],
        "clouds": current["clouds"],
    }


def current_period_label(now):
    """Текущий период дня («Утром / Днём / Вечером»), с которым сверяется строка погоды «Моего дня»."""
    parts = _full_forecast_parts(now)
    return parts[0][0] if parts else "Ночью"


def feels_text(periods) -> str:
    """Будет ли холодно — словами, без цифр (температуры — в частях суток ниже): «🥶 На улице холодно». По «ощущается»
    оставшихся частей дня без ночи: самый холодный час — 🥶 мороз (до −5°), 🥶 холодно (до +5°), 🧣 прохладно (до +12°);
    самый тёплый — 🥵 жарко (от +28°), 😎 тепло (от +23°); иначе 🙂 комфортно. «… из-за ветра» — только если по
    термометру было бы другое слово (прохладно, а ощущается холодно). Данных нет — ""."""
    day = [p for p in periods or () if p.get("label") != "Ночью"]
    values = [float(v) for p in day for v in p.get("feels") or ()]
    if not values:
        return ""
    real = min((float(p["tmin"]) for p in day if p.get("tmin") is not None), default=None)
    return feels_phrase(min(values), max(values), real)


_SUNNY = ("☀️", "🌤️")


def _when_list(labels, total) -> str:
    """[«Утром», «Днём»] → «утром и днём»; все части дня — «весь день»."""
    words = [label.lower() for label in labels]
    if len(words) == total and total > 1:
        return "весь день"
    return " и ".join(words) if len(words) <= 2 else f"{', '.join(words[:-1])} и {words[-1]}"


def day_outlook(periods) -> str:
    """Небо и осадки оставшихся частей дня словами, к «На улице холодно»: «днём солнечно, без дождя до ночи»,
    «весь день пасмурно, без дождя», «утром дождь, днём солнечно», «вечером снег». Ночь — только «до ночи», если
    ночью дождь. Нет частей дня — ""."""
    day = [p for p in periods or () if p.get("label") != "Ночью"]
    if not day:
        return ""
    wet = [p for p in day if _rain_real(p.get("rain") or 0, p.get("rain_mm"))]
    parts = []
    if wet:
        kinds = {}
        for p in wet:
            kind = "снег" if snowfall(p) else "гроза" if p.get("icon") == "🌩️" else "дождь"
            kinds.setdefault(kind, []).append(p["label"])
        parts += [f"{_when_list(labels, len(day))} {kind}" for kind, labels in kinds.items()]
    dry = [p for p in day if p not in wet]
    sunny = [p["label"] for p in dry if p.get("icon") in _SUNNY]
    if sunny:
        parts.append(f"{_when_list(sunny, len(day))} солнечно")
    elif dry and not wet:
        parts.append(f"{_when_list([p['label'] for p in dry], len(day))} пасмурно")
    if not wet:
        night = [p for p in periods if p.get("label") == "Ночью"]
        rain_at_night = any(_rain_real(p.get("rain") or 0, p.get("rain_mm")) for p in night)
        parts.append("без дождя до ночи" if rain_at_night else "без дождя")
    return ", ".join(parts)


def feels_phrase(low, high, real=None) -> str:
    """«🥶 На улице холодно из-за ветра» по «ощущается» (low — самый холодный час, high — самый тёплый) и термометру
    (real — его минимум). Общая строка «Полного прогноза» и Гардероба."""
    low, high = float(low), float(high)
    icon, word = _feel_word(low, high)
    # «Из-за ветра» — только когда ветер меняет слово: по термометру прохладно, а ощущается холодно. В +4° с ветром
    # и так холодно — ветер тут не причина.
    windy = (word in ("мороз", "холодно", "прохладно") and real is not None
             and _feel_word(max(float(real), low), high)[1] != word)
    return f"{icon} На улице {word}" + (" из-за ветра" if windy else "")


def _feel_word(low, high) -> tuple:
    return (("🥵", "жарко") if high >= 28 else ("🥶", "мороз") if low <= -5 else ("🥶", "холодно") if low <= 5
            else ("🧣", "прохладно") if low <= 12 else ("😎", "тепло") if high >= 23 else ("🙂", "комфортно"))


def _daylight_line(sunrise, sunset) -> str:
    """«Восход 08:34 · закат 16:28 · светло 7 ч 54 мин»; одного времени нет — только то, что есть."""
    if not (sunrise and sunset):
        return f"Восход {sunrise}" if sunrise else f"Закат {sunset}" if sunset else ""
    try:
        (h1, m1), (h2, m2) = (map(int, str(sunrise).split(":")[:2]), map(int, str(sunset).split(":")[:2]))
        minutes = (h2 * 60 + m2) - (h1 * 60 + m1)
    except ValueError:
        minutes = 0
    length = f" · светло {minutes // 60} ч {minutes % 60:02d} мин" if minutes > 0 else ""
    return f"Восход {sunrise} · закат {sunset}{length}"


# ---------- отправка ----------
def _forecast_kb():
    """Под «Полным прогнозом» и «Погодой на неделю» — синяя «Настроить день» (как под сводкой), ниже «Назад | Главная»."""
    return InlineKeyboardMarkup([[InlineKeyboardButton("🎚️ Настроить день", callback_data="set_myday")],
                                 nav_row("m_myday")])


SCREEN_WAIT_SECONDS = 1.5  # столько экран прогноза ждёт свежие данные; дольше — сохранённые, свежие доходят фоном
_FORECAST_MAX_WAIT = 20.0


async def _screen_result(task, deadline, default=None):
    """Ответ фоновой задачи, если успела к deadline; нет или сбой — default (задача сама дойдёт до кэша)."""
    done, _pending = await asyncio.wait({task}, timeout=max(0.0, deadline - time.monotonic()))
    return task.result() if done and task.exception() is None else default


async def _screen_forecast(task, lat, lon, deadline):
    """Свежий прогноз; не успел — сегодняшний сохранённый. Сохранённого нет — ждём в пределах времени нажатия."""
    done, _pending = await asyncio.wait({task}, timeout=max(0.0, deadline - time.monotonic()))
    if not done:
        saved = await asyncio.to_thread(_provider.saved_forecast, lat, lon)
        if saved is not None:
            return saved
        remaining = tracking.remaining_action_seconds()
        wait = _FORECAST_MAX_WAIT if remaining is None else max(0.5, min(_FORECAST_MAX_WAIT, remaining - 1))
        done, _pending = await asyncio.wait({task}, timeout=wait)
        if not done:
            raise TimeoutError("forecast is still loading")
    return task.result()


async def send_weather(bot, cid, mode="full", status=None, reply_markup=None):
    """«Полный прогноз» (full) и «Погода на неделю» (week)."""
    s = store.get_settings(cid)
    now = datetime.now(TZ)
    # Прогноз, погода сейчас и предупреждение KNMI — одновременно и в фоне: по очереди экран ждал сумму трёх ответов.
    deadline = time.monotonic() + SCREEN_WAIT_SECONDS
    forecast = util.background(asyncio.to_thread(fetch_weather, s["lat"], s["lon"], 9), "screen forecast")
    if mode == "full":
        conditions = util.background(
            asyncio.to_thread(fetch_current_conditions, s["lat"], s["lon"]), "screen current conditions")
        fog = util.background(asyncio.to_thread(fog_warning, s, now), "screen fog warning")
    else:  # часы недели — тоже сразу, а не после прогноза
        hours = util.background(asyncio.to_thread(with_local_hours, {}, s["lat"], s["lon"], cid), "screen week hours")
    try:
        data = await _screen_forecast(forecast, s["lat"], s["lon"], deadline)
    except Exception as error:  # и дневной лимит: тот же экран с навигацией, без тупика
        # API погоды недоступен и свежего кэша нет: понятный текст вместо общей ошибки.
        _log.warning("send_weather: forecast unavailable mode=%s cid=%s: %r", mode, cid, error, exc_info=True)
        msg = weather_ui.forecast_unavailable()
        await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities,
                               reply_markup=_forecast_kb())
        return
    d = data["daily"]

    if mode == "full":
        dt = now
        cc = str(s.get("cc") or "").upper()
        flag = flag_from_cc(cc) or ""
        # Шапка одной строкой, как у «Моего дня»: «Полный прогноз · Сб, 5 декабря · Alkmaar, NL 🇳🇱».
        place = f"{s['city']}{f', {cc}' if cc else ''}{f' {flag}' if flag else ''}"
        header = f"Полный прогноз · {_WEEKDAY_SHORT[dt.weekday()]}, {dt.day} {_MONTHS[dt.month-1]} · {place}"
        raw_periods = forecast_periods(data, dt)
        # Туман — как в «Моём дне»: и текущая видимость, и предупреждение KNMI, а не только почасовая модель.
        current = await _screen_result(conditions, deadline)
        warning = await _screen_result(fog, deadline, (None, None))
        fog_item = mark_fog(raw_periods, {**(data.get("current") or {}), **(current or {})}, s, now, warning)
        # Часть суток — одной строкой: «❄️ Утром: -1° · ветер 5–6 м/с»; дождь — только реальный
        # («· 🌧️ дождь 70%»), с минусом ещё «· гололёд»; без дождя весь день — одной фразой внизу.
        periods = []
        for p in raw_periods:
            wet = _rain_real(p["rain"], p["rain_mm"])
            icon, _sp, label = period_title(p).partition(" ")
            parts = [degrees(p["tmax"]), f"ветер {_speed_range(p['winds'])} м/с"]
            if wet:
                parts.append(f"дождь {p['rain']:.0f}%")  # значок дождя — уже в начале строки
            if wet and p.get("tmin", p["tmax"]) <= 0:
                parts.append("гололёд")
            if p.get("fog"):
                parts.append(fog_text(p))
                if fog_item.get("label") == p["label"]:  # официальное предупреждение — в его части суток
                    parts.append(f"{fog_item['level']} код KNMI")
            periods.append({"icon": icon, "label": label, "value": " · ".join(parts)})
        import vacation
        local = await asyncio.to_thread(vacation.local_tz, cid)  # в отпуске — время места, не Амстердама
        sunrise = _clock((d.get("sunrise") or [""])[0], local)
        sunset = _clock((d.get("sunset") or [""])[0], local)
        sunrise_line = _daylight_line(sunrise, sunset)  # «Восход 08:34 · закат 16:28 · светло 7 ч 54 мин»
        feels = feels_text(raw_periods)  # будет ли холодно — первым в той же строке: «🥶 На улице холодно · восход …»
        outlook = day_outlook(raw_periods)  # «🥶 На улице холодно, днём солнечно, без дождя до ночи · восход …»
        feels = f"{feels}, {outlook}" if feels and outlook else feels
        if feels:
            sunrise_line = f"{feels} · {sunrise_line[:1].lower()}{sunrise_line[1:]}" if sunrise_line else feels
        advice = _qualitative_outlook([day_conditions(data, 1)], "Завтра")
        kb = _forecast_kb()  # «Погода на неделю» — под «Полным прогнозом» в «Моём дне»
        msg = weather_ui.full_forecast(
            header, None, periods, sunrise_line, advice,
        )
        await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=kb)
        return

    # week: семь фактических дневных строк без группировки и повторов
    _SKIP = 1
    # Дневное окно 08–20 — по местному времени и на все 7 дней: часы Open-Meteo в поясе места (в отпуске — поездки).
    # У основного провайдера часы только на ~48 ч, дальше суточный итог с ночью — ночной дождь давал 🌧️ на весь день.
    week_data = {**data, **await hours}

    # Сбор данных для 7 дней
    day_data = []
    for i in range(7):
        idx = _SKIP + i
        if idx >= len(d["weathercode"]):
            break
        day = day_summary(week_data, idx)  # тот же расчёт, что у «завтра» и плана
        if day["tmax"] is None or day["tmin"] is None:
            continue
        dt_i = datetime.fromisoformat(day["day_str"])
        day_data.append({
            **day,
            "index": i,
            "abbrev": _WEEKDAY_SHORT[dt_i.weekday()],
            "name": _WEEKDAYS[dt_i.weekday()].lower(),
            "date": dt_i,
            "icon": day["single_icon"],
        })

    if len(day_data) != 7:
        raise ValueError("weather API returned incomplete weekly forecast")
    d1, d2 = day_data[0]["date"], day_data[-1]["date"]
    if d1.month == d2.month:
        rng = f"{d1.day}–{d2.day} {_MONTHS_SHORT[d1.month-1]}"
    else:
        rng = f"{d1.day} {_MONTHS_SHORT[d1.month-1]} – {d2.day} {_MONTHS_SHORT[d2.month-1]}"
    # Вместо общих фраз («переменная облачность…», «на следующей неделе…») — конкретно: тренд, дни дождя,
    # лучший день и выходные; у дня — пометка дождя или ветра.
    overview, advice = _week_story(day_data)
    for day in day_data:
        day["note"] = _day_note(day)

    kb = _forecast_kb()  # «Назад» — в «Мой день»
    msg = weather_ui.week_forecast(
        rng, s["city"], overview, day_data, advice,
        country=s.get("country", ""), country_code=s.get("cc", ""),
    )
    if status is not None:
        await status.replace(msg.text, entities=msg.entities, reply_markup=kb)
        return
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=kb)


from weather_location import (  # noqa: E402 — after definitions weather_location uses
    set_city_text,
    pick_city,
    location_handler,
)
from ui.navigation import nav_row
