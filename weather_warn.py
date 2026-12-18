"""Погодное предупреждение: библиотека последствий.

Уведомление строится вокруг последствий для человека, а не пересказа прогноза:
заголовок со значком главного события → 1–3 самых важных события → Когда.

Каждое явление (hazard) описывается записью WeatherHazard: условие срабатывания,
текст события, приоритет. Тексты — детерминированные шаблоны (без LLM).
Отправлять только при наличии хотя бы одного значимого фактора (тихие дни — молчим).
"""
import logging
from dataclasses import dataclass
from typing import Callable

import config
import meteoalarm
import store
import util
import weather

_log = logging.getLogger(__name__)

# Максимумы по ТЗ: не перегружать уведомление.
MAX_EVENTS = 3

# --- weathercode-наборы ---
THUNDER_CODES = (95, 96, 99)
SNOW_CODES = (71, 73, 75, 77, 85, 86)
FOG_CODES = (45, 48)
FREEZING_CODES = (56, 57, 66, 67)  # переохлаждённая морось/дождь → гололёд
HEAVY_RAIN_CODES = (65, 81, 82)

# --- пороги ---
RAIN_PROB_WARN = 60       # «сильный дождь»: вероятность > 60% (по ТЗ)
STORM_GUST_MS = 15        # штормовой ветер по порывам
HEAT_TMAX = 28            # жара
COLD_TMAX = 0             # мороз (весь день ниже нуля)
UV_WARN = 6               # высокий UV
HUMIDITY_WARN = 85        # высокая влажность (%)
HUMIDITY_MIN_TEMP = 22    # душно только если при этом тепло


@dataclass(frozen=True)
class WeatherHazard:
    key: str
    priority: int                       # меньше = важнее
    triggers: Callable[["WarnContext"], bool]
    event: Callable[["WarnContext"], str]


@dataclass
class WarnContext:
    # погодные числа/флаги
    tmax: float | None = None
    tmin: float | None = None
    wind_ms: float | None = None
    gust_ms: float | None = None
    rain_prob: float = 0.0
    rain_mm: float | None = None
    weathercode: int | None = None
    fog: bool = False  # туман днём по часам (weather.fog_daytime), как в прогнозах
    uv: float | None = None
    humidity: float | None = None
    when_rain: str = ""
    when_wind: str = ""
    when_uv: str = ""
    when_heat: str = ""


# ---------- условия и тексты ----------
def _f(v, digits=0):
    return f"{v:.{digits}f}"


HAZARDS = [
    WeatherHazard(
        key="thunderstorm", priority=1,
        triggers=lambda c: c.weathercode in THUNDER_CODES,
        event=lambda c: "⛈️ Возможна гроза.",
    ),
    WeatherHazard(
        key="ice", priority=2,
        triggers=lambda c: (
            (c.weathercode in FREEZING_CODES)
            or (c.tmin is not None and c.tmin <= 0
                and ((c.rain_mm or 0) > 0 or (c.humidity or 0) >= 90))
        ),
        event=lambda c: "❄️ Возможен гололёд.",
    ),
    WeatherHazard(
        key="storm_wind", priority=3,
        triggers=lambda c: (c.gust_ms or c.wind_ms or 0) >= STORM_GUST_MS,
        event=lambda c: f"💨 Порывы ветра до {_f(c.gust_ms or c.wind_ms)} м/с.",
    ),
    WeatherHazard(
        key="heavy_rain", priority=4,
        triggers=lambda c: c.rain_prob > RAIN_PROB_WARN and (
            (c.rain_mm or 0) >= weather.HEAVY_RAIN_MM_DAY or c.weathercode in HEAVY_RAIN_CODES
            or c.rain_prob >= 70
        ),
        event=lambda c: f"🌧️ Сегодня ожидается дождь с вероятностью {_f(c.rain_prob)}%."
                        + (" Возможны сильные осадки." if (c.rain_mm or 0) >= weather.HEAVY_RAIN_MM_DAY else ""),
    ),
    WeatherHazard(
        key="heat", priority=5,
        triggers=lambda c: c.tmax is not None and c.tmax >= HEAT_TMAX,
        event=lambda c: f"🌡️ Жарко, до +{_f(c.tmax)}°C.",
    ),
    WeatherHazard(
        key="high_uv", priority=6,
        triggers=lambda c: c.uv is not None and c.uv >= UV_WARN,
        event=lambda c: f"☀️ Высокий UV-индекс — {_f(c.uv)}.",
    ),
    WeatherHazard(
        key="snow", priority=7,
        triggers=lambda c: c.weathercode in SNOW_CODES,
        event=lambda c: "❄️ Ожидается снег.",
    ),
    WeatherHazard(
        key="cold", priority=8,
        triggers=lambda c: c.tmax is not None and c.tmax <= COLD_TMAX,
        event=lambda c: f"❄️ Мороз, днём около {c.tmax:+.0f}°C.",
    ),
    WeatherHazard(
        key="fog", priority=9,
        triggers=lambda c: c.fog,
        event=lambda c: "☁️ Ожидается туман, видимость снижена.",
    ),
    WeatherHazard(
        key="high_humidity", priority=10,
        triggers=lambda c: (c.humidity is not None and c.humidity >= HUMIDITY_WARN
                            and c.tmax is not None and c.tmax >= HUMIDITY_MIN_TEMP),
        event=lambda c: "💧 Высокая влажность — может казаться жарче.",
    ),
]


# ---------- сбор контекста ----------
def _day_str(data):
    try:
        return data["daily"]["time"][0]
    except (KeyError, IndexError, TypeError):
        return None


def collect_context(data, cid) -> WarnContext:
    """Собирает WarnContext из ответа fetch_weather."""
    d = data.get("daily", {})

    def _first(key, default=None):
        vals = d.get(key)
        return vals[0] if isinstance(vals, list) and vals else default

    day_str = _day_str(data)
    tmax = _first("temperature_2m_max")
    tmin = _first("temperature_2m_min")
    wind_ms = _first("windspeed_10m_max") or 0
    gust_ms = _first("windgusts_10m_max")
    rain_prob = _first("precipitation_probability_max") or 0
    rain_mm = _first("precipitation_sum")
    # Дождь — в окне 08–20, как в «Полном прогнозе»: суточный максимум ловит ночной дождь, и утром приходило
    # «дождь 100% · в течение дня» при сухом дне. Часов на всё окно нет — суточный агрегат провайдера.
    window = weather.DAYTIME_END_H - weather.DAYTIME_START_H
    probs = weather._daytime_values(data, day_str, "precipitation_probability") if day_str else []
    if len(probs) >= window:
        rain_prob = max(probs)
    amounts = weather._daytime_values(data, day_str, "precipitation") if day_str else []
    if len(amounts) >= window:
        rain_mm = sum(amounts)
    weathercode = _first("weathercode")
    uv = _first("uv_index_max")
    humidity = _daytime_max_hourly(data, day_str, "relativehumidity_2m")

    ctx = WarnContext(
        tmax=tmax, tmin=tmin, wind_ms=wind_ms, gust_ms=gust_ms,
        rain_prob=rain_prob, rain_mm=rain_mm, weathercode=weathercode,
        fog=bool(day_str) and weather.fog_daytime(data, day_str),
        uv=uv, humidity=humidity,
    )
    # интервалы «когда» из hourly в дневном окне
    ctx.when_rain = _rain_when(data, day_str)
    ctx.when_wind = _hourly_when(data, day_str, "windgusts_10m", STORM_GUST_MS)
    ctx.when_uv = _hourly_when(data, day_str, "uv_index", UV_WARN)
    ctx.when_heat = _hourly_when(data, day_str, "temperature_2m", HEAT_TMAX)
    return ctx


def _daytime_max_hourly(data, day_str, key):
    try:
        hours = data["hourly"]["time"]
        vals = data["hourly"][key]
    except (KeyError, TypeError):
        return None
    day_vals = [v for t, v in zip(hours, vals)
                if day_str and t.startswith(day_str)
                and weather.DAYTIME_START_H <= int(t[11:13]) < weather.DAYTIME_END_H
                and v is not None]
    return max(day_vals) if day_vals else None


def _hourly_when(data, day_str, key, threshold):
    """Интервал 'HH:00–HH:00' в дневном окне, где фактор >= threshold."""
    try:
        hours = data["hourly"]["time"]
        vals = data["hourly"][key]
    except (KeyError, TypeError):
        return ""
    active = [int(t[11:13]) for t, v in zip(hours, vals)
              if day_str and t.startswith(day_str)
              and weather.DAYTIME_START_H <= int(t[11:13]) < weather.DAYTIME_END_H
              and v is not None and v >= threshold]
    if not active:
        return ""
    lo, hi = min(active), max(active)
    if lo == hi:
        return f"{lo:02d}:00"
    return f"{lo:02d}:00–{hi + 1:02d}:00"


def _rain_when(data, day_str):
    """Периоды дождя с вероятностью по каждому непрерывному окну."""
    try:
        hours = data["hourly"]["time"]
        probabilities = data["hourly"]["precipitation_probability"]
    except (KeyError, TypeError):
        return ""
    active = [
        (int(timestamp[11:13]), round(float(probability)))
        for timestamp, probability in zip(hours, probabilities)
        if (
            day_str and timestamp.startswith(day_str)
            and weather.DAYTIME_START_H <= int(timestamp[11:13]) < weather.DAYTIME_END_H
            and probability is not None and float(probability) >= RAIN_PROB_WARN
        )
    ]
    if not active:
        return ""

    periods = []
    start_hour, last_hour, values = active[0][0], active[0][0], [active[0][1]]
    for hour, probability in active[1:]:
        if hour != last_hour + 1:
            periods.append((start_hour, last_hour + 1, values))
            start_hour, values = hour, []
        last_hour = hour
        values.append(probability)
    periods.append((start_hour, last_hour + 1, values))

    lines = []
    for start, end, values in periods:
        low, high = min(values), max(values)
        probability = f"{low}%" if low == high else f"{low}–{high}%"
        lines.append(f"{start:02d}:00–{end:02d}:00 · дождь {probability}")
    return "\n".join(lines)


# ---------- сборка предупреждения ----------
def _when_for(ctx: WarnContext, keys) -> str:
    """Объединённый интервал 'когда' по вошедшим hazard-ключам."""
    mapping = {
        "heavy_rain": ctx.when_rain,
        "thunderstorm": ctx.when_rain,
        "storm_wind": ctx.when_wind,
        "high_uv": ctx.when_uv,
        "heat": ctx.when_heat or ctx.when_uv,
    }
    for k in keys:
        w = mapping.get(k)
        if w:
            return w
    return "в течение дня"


def evaluate(ctx: WarnContext):
    """Возвращает список сработавших hazards, отсортированный по приоритету."""
    fired = [h for h in HAZARDS if _safe_trigger(h, ctx)]
    fired.sort(key=lambda h: h.priority)
    return fired


def _safe_trigger(hazard, ctx) -> bool:
    try:
        return bool(hazard.triggers(ctx))
    except Exception:
        return False


def _local_when(when, cid):
    """«11:00–18:00» из прогноза (время Амстердама) — во время места: в отпуске сдвигаем на разницу поясов."""
    import re
    from datetime import datetime
    import vacation
    try:
        local = vacation.local_tz(cid)
        now = datetime.now(weather.TZ)
        shift = now.astimezone(local).utcoffset() - now.utcoffset()
    except Exception:
        return when
    if not shift:
        return when

    def move(match):
        moment = datetime(2000, 1, 1, int(match.group(1)), int(match.group(2))) + shift
        return moment.strftime("%H:%M")

    return re.sub(r"\b(\d{1,2}):(\d{2})\b", move, str(when or ""))


# Накануне — только то, к чему стоит готовиться заранее: гроза, гололёд, шторм, сильный дождь, снег, жара, мороз.
TOMORROW_KEYS = ("thunderstorm", "ice", "storm_wind", "heavy_rain", "snow", "heat", "cold")


def tomorrow_view(data):
    """Ответ fetch_weather, сдвинутый на завтра: дневные ряды с завтрашнего дня (часовые фильтруются по дате)."""
    daily = data.get("daily") or {}
    if len(daily.get("time") or []) < 2:
        return None
    return {**data, "daily": {key: (values[1:] if isinstance(values, list) else values)
                              for key, values in daily.items()}}


def _official(place, tomorrow=False) -> list:
    """Официальные предупреждения KNMI (MeteoAlarm) для координат из Настроек: сегодня — действующие и
    начинающиеся сегодня, накануне — на завтра; только Нидерланды; сервис не ответил — []."""
    if str(place.get("cc") or "").upper() != "NL" or place.get("lat") is None:
        return []
    from datetime import datetime, timedelta
    try:
        items = meteoalarm.warnings_for(float(place["lat"]), float(place["lon"]), "NL") or []
    except Exception:
        _log.warning("weather warn: meteoalarm failed", exc_info=True)
        return []
    today = datetime.now(config.TZ).date()
    day = today + timedelta(days=1) if tomorrow else today

    def covers(item):
        start = item["onset"].date() if item["onset"] else today
        end = item["expires"].date() if item["expires"] else start
        return start <= day <= end

    return [item for item in items if covers(item)]


# Явление прогноза → группа в «Предупреждать о» (notif_options): гроза, лёд, ветер, дождь, жара, туман.
WARN_GROUPS = {"thunderstorm": "storm", "ice": "ice", "snow": "ice", "cold": "ice", "storm_wind": "wind",
               "heavy_rain": "rain", "heat": "heat", "high_uv": "heat", "fog": "fog", "high_humidity": "fog"}


def _air_events(place):
    """Воздух и пыльца для утреннего предупреждения (air_quality); сбой — []."""
    try:
        import air_quality
        return air_quality.warning_events(place, util.local_today())
    except Exception:
        _log.warning("weather warn: air quality failed", exc_info=True)
        return []


def build_warning(data, cid, tomorrow=False):
    """Собирает MessageSpec погодного предупреждения или None (тихий день). tomorrow — накануне: прогноз на завтра
    и только важные явления (TOMORROW_KEYS)."""
    from ui import weather as weather_ui
    if tomorrow:
        data = tomorrow_view(data)
        if data is None:
            return None
    ctx = collect_context(data, cid)
    import notif_options  # «Предупреждать о» в настройках рассылки; KNMI — всегда
    wanted = set(notif_options.get(cid, "weather_warn", "kinds") or ())
    fired = [h for h in evaluate(ctx) if (not tomorrow or h.key in TOMORROW_KEYS)
             and WARN_GROUPS.get(h.key, h.key) in wanted]
    place = store.get_settings(cid) or {}
    official = _official(place, tomorrow)
    if any(item.get("kind") == weather.FOG_WARNING_KIND for item in official):
        fired = [h for h in fired if h.key != "fog"]  # предупреждение KNMI о тумане — уже первой строкой
    air = [] if tomorrow else _air_events(place)  # очень плохой воздух — всем, высокая пыльца — при аллергии
    if not fired and not official and not air:
        return None
    top = fired[:MAX_EVENTS]
    # Официальное предупреждение KNMI — первым пунктом и значком; затем свой расчёт по прогнозу, без эмодзи.
    icon = official[0]["emoji"] if official else ""
    from datetime import datetime, timedelta
    day = datetime.now(config.TZ).date() + timedelta(days=1 if tomorrow else 0)
    # Явление KNMI — жирным; накануне время без «завтра» — оно уже в заголовке.
    events = [meteoalarm.line_parts(item, day=day) for item in official[:2]]
    for h in top:
        mark, _sep, text = h.event(ctx).partition(" ")
        icon = icon or mark
        events.append(text.replace("Сегодня ожидается", "Ожидается") if tomorrow else text)
    for mark, text in air[:max(0, MAX_EVENTS + 1 - len(events))]:
        icon = icon or mark
        events.append(text)
    when = _local_when(_when_for(ctx, [h.key for h in top]), cid) if top else ""
    return weather_ui.weather_warning(events, when, icon, city=str(place.get("city") or ""), tomorrow=tomorrow)
