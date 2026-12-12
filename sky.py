"""Небо ночью для съёмки: полнолуние, пик метеорного потока и полярное сияние (индекс Kp NOAA).

Луна и метеоры считаются без сети: долгота Луны и Солнца по коротким формулам (точность — пара часов, для дня
полнолуния достаточно), даты потоков — таблица IMO. Kp — прогноз NOAA SWPC, бесплатно и без ключа: сеть только в
фоновом прогреве «Моего дня» (`fetch_kp`), сводка читает кэш.
"""
import logging
import math
from datetime import date, datetime, time, timedelta, timezone

import requests

import api_usage
import util

_log = logging.getLogger(__name__)

_KP_URL = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index-forecast.json"
_KP_TTL = 12 * 3600  # прогноз на 3 дня; прогрев обновляет раньше
_TIMEOUT = 8

# Пик потока — в ночь с этой даты на следующую (IMO); ZHR — метеоров в час в идеальных условиях. Потоки, которые
# в Нидерландах почти не видно (Эта-Аквариды — радиант низко перед рассветом), не берём.
METEOR_SHOWERS = (
    ((1, 3), "Квадрантиды", 110),
    ((4, 22), "Лириды", 18),
    ((8, 12), "Персеиды", 100),
    ((10, 21), "Ориониды", 20),
    ((11, 17), "Леониды", 15),
    ((12, 13), "Геминиды", 150),
)

NIGHT_HOURS = (22, 3)  # облачность ночи: с 22:00 до 03:00
CLEAR_MAX, PARTLY_MAX = 30, 70  # % облачности


def aurora_kp(lat) -> float | None:
    """С какого Kp сияние можно снять на этой широте: 52° (Нидерланды) — от 6; ближе к экватору 45° — не бывает."""
    lat = abs(float(lat or 0))
    return 4 if lat >= 60 else 5 if lat >= 55 else 6 if lat >= 50 else 7 if lat >= 45 else None


def _days(moment) -> float:
    """Дней от J2000.0 (2000-01-01 12:00 UTC)."""
    return (moment - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400


def elongation(moment) -> float:
    """Угол Луна − Солнце по эклиптической долготе, 0–360°: 0 — новолуние, 180 — полнолуние."""
    d = _days(moment)
    rad = math.radians
    g = rad(357.529 + 0.98560028 * d)  # средняя аномалия Солнца
    sun = 280.459 + 0.98564736 * d + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g)
    mean = 218.316 + 13.176396 * d
    anomaly = rad(134.963 + 13.064993 * d)
    phase = rad(297.850 + 12.190749 * d)  # средняя элонгация D
    moon = (mean + 6.289 * math.sin(anomaly) + 1.274 * math.sin(2 * phase - anomaly)
            + 0.658 * math.sin(2 * phase) - 0.186 * math.sin(g))
    return (moon - sun) % 360


def illumination(moment) -> float:
    """Освещённая доля диска Луны, 0–1."""
    return (1 - math.cos(math.radians(elongation(moment)))) / 2


def _night(day: date, tz):
    """Ночь с day на следующий день: с 12:00 до 12:00, и её середина — полночь."""
    start = datetime.combine(day, time(12), tzinfo=tz)
    return start, start + timedelta(days=1), datetime.combine(day + timedelta(days=1), time(0), tzinfo=tz)


def full_moon(day: date, tz) -> bool:
    """Полнолуние в эту ночь: элонгация проходит 180° между полуднем дня и полуднем следующего."""
    start, end, _midnight = _night(day, tz)
    return elongation(start) < 180 <= elongation(end)


def meteor_shower(day: date):
    """(название, ZHR) — пик потока в ночь с day; нет — None."""
    return next(((name, zhr) for (month, mday), name, zhr in METEOR_SHOWERS if (day.month, day.day) == (month, mday)),
                None)


def night_clouds(hourly, day: date) -> float | None:
    """Средняя облачность ночи (22:00–03:00) по почасовому прогнозу; нет данных — None."""
    hourly = hourly or {}
    tonight, after = day.isoformat(), (day + timedelta(days=1)).isoformat()
    values = []
    for index, stamp in enumerate(hourly.get("time") or []):
        stamp = str(stamp)
        hour = int(stamp[11:13] or 0)
        if (stamp.startswith(tonight) and hour >= NIGHT_HOURS[0]) or (stamp.startswith(after) and hour < NIGHT_HOURS[1]):
            clouds = (hourly.get("cloudcover") or [])[index] if index < len(hourly.get("cloudcover") or []) else None
            if isinstance(clouds, (int, float)):
                values.append(float(clouds))
    return sum(values) / len(values) if values else None


def _clouds_word(clouds, hopeless="облачно, вряд ли увидишь") -> str:
    if clouds is None:
        return ""
    return "ясно" if clouds < CLEAR_MAX else "переменная облачность" if clouds < PARTLY_MAX else hopeless


def fetch_kp(network=True) -> list | None:
    """[(начало 3-часового интервала UTC, Kp)] прогноза NOAA (кэш 12 ч); network=False — только кэш; сбой — None."""
    cached = util.ttl_get("sky_kp", "forecast", _KP_TTL)
    if cached is not None or not network or util.failed_recently("sky_kp", "forecast"):
        return cached
    try:
        rows = _parse_kp(_download())
        api_usage.record_request("noaa_kp", ok=True)
    except Exception as error:
        api_usage.record_request("noaa_kp", ok=False, error=type(error).__name__)
        _log.warning("sky: kp forecast unavailable: %r", error)
        util.mark_failed("sky_kp", "forecast")
        return None
    return util.ttl_set("sky_kp", "forecast", rows)


def _download():
    """JSON прогноза Kp NOAA (в тестах подменяется — сети нет)."""
    response = requests.get(_KP_URL, timeout=_TIMEOUT)
    response.raise_for_status()
    return response.json()


def _parse_kp(data) -> list:
    """Старый формат NOAA — список строк с заголовком ["time_tag", "kp", …], новый — список словарей."""
    rows = []
    for row in data or []:
        stamp, value = (row.get("time_tag"), row.get("kp")) if isinstance(row, dict) else (row[0], row[1]) \
            if isinstance(row, (list, tuple)) and len(row) >= 2 else (None, None)
        try:
            moment = datetime.fromisoformat(str(stamp).replace(" ", "T")).replace(tzinfo=timezone.utc)
            rows.append((moment, float(value)))
        except (TypeError, ValueError):
            continue  # заголовок и мусор
    return rows


def kp_tonight(rows, day: date, tz) -> float | None:
    """Наибольший Kp прогноза с 18:00 дня до 06:00 следующего (местное время); нет данных — None."""
    start = datetime.combine(day, time(18), tzinfo=tz)
    end = start + timedelta(hours=12)
    values = [kp for moment, kp in rows or [] if start - timedelta(hours=3) < moment < end]
    return max(values) if values else None


def tonight(lat, day: date, tz, hourly=None, kp_rows=None) -> list:
    """Строки «Моего дня» о небе этой ночью — [(значок, текст)], только когда есть что снять, до двух:
    сияние «Возможно северное сияние · Kp 7 · ясно», пик метеоров «Сегодня ночью Геминиды · до 150 метеоров в час ·
    луна не мешает · ясно», полнолуние «Полнолуние · ясно» (с метеорами — в их строке)."""
    if lat is None:
        return []
    clouds = night_clouds(hourly, day)
    lines = []
    need, kp = aurora_kp(lat), kp_tonight(kp_rows, day, tz)
    if need is not None and kp is not None and kp >= need:
        side = "северное" if float(lat) >= 0 else "южное"
        lines.append(("🌌", " · ".join(part for part in (f"Возможно {side} сияние", f"Kp {kp:.0f}",
                                                          _clouds_word(clouds)) if part)))
    shower = meteor_shower(day)
    if shower:
        light = illumination(_night(day, tz)[2])
        moon = "луна не мешает" if light < 0.35 else "мешает луна" if light > 0.65 else ""
        lines.append(("🌠", " · ".join(part for part in (f"Сегодня ночью {shower[0]}", f"до {shower[1]} метеоров в час",
                                                          moon, _clouds_word(clouds)) if part)))
    elif full_moon(day, tz):
        lines.append(("🌕", " · ".join(part for part in ("Полнолуние", _clouds_word(clouds, "облачно")) if part)))
    return lines[:2]
