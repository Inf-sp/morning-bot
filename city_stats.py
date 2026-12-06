"""Город и страна в цифрах не из CBS — для строки «📊» в «Моём дне», по теме на факт:

- cost — уровень цен страны против среднего по ЕС (Eurostat `prc_ppp_ind`, PLI);
- europe — место города по населению среди городов Европы (Eurostat Urban Audit `urb_cpop1`);
- economy — ВВП на человека и безработица (World Bank);
- air — сколько дней за последний месяц воздух был хорошим (Open-Meteo Air Quality, CAMS, без ключа).

Все источники без ключа. Кэш на неделю; сводка дня читает только кэш. Сбой одного источника не мешает другим:
его факты берутся из прежнего кэша.
"""
import logging
import re
import time

import requests

import air_quality
import api_usage
import config
import store
import util

_log = logging.getLogger(__name__)

_EUROSTAT = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/"
_WORLD_BANK = "https://api.worldbank.org/v2/country/{cc}/indicator/{indicator}"
_TIMEOUT = 25
_TTL = 7 * 86400
_VERSION = 1
_HEADERS = {"User-Agent": "morning-bot/1.0 (personal Telegram bot)"}
_GOOD_AQI = 40  # европейский индекс: до 20 — хороший, до 40 — удовлетворительный
# Страна в фразах: «в Нидерландах», «Нидерландов»; остальные — нейтрально.
_COUNTRY = {"NL": ("в Нидерландах", "Нидерландов")}
_CITY_CODE = re.compile(r"^[A-Z]{2}\d{3}C\d?$")  # город Urban Audit (не «greater city» и не страна)


def _country(cc):
    return _COUNTRY.get(str(cc or "").upper(), ("в стране", "страны"))


def _request(service, url, params=None):
    started = time.monotonic()
    try:
        response = requests.get(url, params=params, headers=_HEADERS, timeout=_TIMEOUT)
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as error:
        api_usage.record_request(service, ok=False, error=type(error).__name__, monitor_result=False)
        _log.info("%s unavailable: %s", service, type(error).__name__)
        return None
    api_usage.record_request(service, ok=True, latency_ms=int((time.monotonic() - started) * 1000),
                             monitor_result=False)
    return data


def _number(value) -> str:
    return f"{round(float(value)):,}".replace(",", " ")


def _days(n) -> str:
    """«1 день», «24 дня», «30 дней»."""
    n = int(n)
    word = "день" if n % 10 == 1 and n % 100 != 11 else "дня" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "дней"
    return f"{n} {word}"


def _fact(topic, text) -> dict:
    return {"topic": topic, "text": text}


def _cost(cc):
    """Уровень цен страны против среднего по ЕС (100); [] — нет данных, None — сбой."""
    data = _request("eurostat", _EUROSTAT + "prc_ppp_ind",
                    {"geo": str(cc).upper(), "na_item": "PLI_EU27_2020", "ppp_cat": "A01", "lastTimePeriod": 1})
    if data is None:
        return None
    values = data.get("value") or {}
    years = list(((data.get("dimension") or {}).get("time") or {}).get("category", {}).get("index", {}))
    if not values or not years:
        return []
    level = float(next(iter(values.values())))
    diff = round(level - 100)
    where, _of = _country(cc)
    if diff == 0:
        text = f"Цены {where} — на уровне среднего по ЕС — Eurostat, {years[-1]}."
    else:
        text = f"Цены {where} на {abs(diff)}% {'выше' if diff > 0 else 'ниже'} среднего по ЕС — Eurostat, {years[-1]}."
    return [_fact("cost", text)]


def _europe(city):
    """Место города по населению среди городов Европы (Urban Audit); [] — города нет, None — сбой."""
    data = _request("eurostat", _EUROSTAT + "urb_cpop1", {"indic_ur": "DE1001V", "lastTimePeriod": 3})
    if data is None:
        return None
    ids, sizes = data.get("id") or [], data.get("size") or []
    dims, values = data.get("dimension") or {}, data.get("value") or {}
    if "cities" not in ids or "time" not in ids or len(ids) != len(sizes):
        return []
    strides = [1] * len(ids)
    for position in range(len(ids) - 2, -1, -1):
        strides[position] = strides[position + 1] * sizes[position + 1]
    city_index = dims["cities"]["category"]["index"]
    labels = dims["cities"]["category"].get("label") or {}
    times = sorted(dims["time"]["category"]["index"].items(), key=lambda item: item[1], reverse=True)
    c_stride, t_stride = strides[ids.index("cities")], strides[ids.index("time")]
    population = {}
    for code, position in city_index.items():
        if not _CITY_CODE.match(code):
            continue
        for _year, t_position in times:  # последний заполненный год города
            value = values.get(str(position * c_stride + t_position * t_stride))
            if value is not None:
                population[code] = float(value)
                break
    name = " ".join(str(city or "").split()).casefold()
    match = next((code for code in population
                  if re.sub(r"\s*\(.*\)$", "", str(labels.get(code) or "")).strip().casefold() == name), "")
    if not match:
        return []
    rank = 1 + sum(1 for value in population.values() if value > population[match])
    title = " ".join(str(city).split())
    return [_fact("europe", f"{title} — {rank}-й по населению из {len(population)} городов Европы — Eurostat.")]


def _economy(cc):
    """ВВП на человека и безработица (World Bank); [] — нет данных, None — сбой."""
    found = {}
    for indicator in ("NY.GDP.PCAP.CD", "SL.UEM.TOTL.ZS"):
        data = _request("worldbank", _WORLD_BANK.format(cc=str(cc).upper(), indicator=indicator),
                        {"format": "json", "mrnev": 1})
        if data is None:
            return None
        rows = data[1] if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list) else []
        if rows and rows[0].get("value") is not None:
            found[indicator] = (float(rows[0]["value"]), str(rows[0].get("date") or ""))
    _where, of = _country(cc)
    parts, years = [], []
    if "NY.GDP.PCAP.CD" in found:
        value, year = found["NY.GDP.PCAP.CD"]
        parts.append(f"ВВП {of} на человека — {_number(round(value, -3))} $")
        years.append(year)
    if "SL.UEM.TOTL.ZS" in found:
        value, year = found["SL.UEM.TOTL.ZS"]
        parts.append(f"безработица {value:.1f}%".replace(".", ","))
        years.append(year)
    if not parts:
        return []
    return [_fact("economy", ", ".join(parts) + f" — World Bank, {max(years)}.")]


def _air(city, lat, lon, today=None):
    """Сколько дней за последний месяц воздух был хорошим (максимум индекса за день ≤ 40); None — сбой."""
    if lat is None or lon is None:
        return []
    data = _request("open_meteo_air", air_quality._URL,
                    {"latitude": lat, "longitude": lon, "timezone": "auto", "past_days": 30, "forecast_days": 1,
                     "hourly": "european_aqi"})
    if data is None:
        return None
    hourly = data.get("hourly") or {}
    today = (today or util.local_today()).isoformat()
    worst = {}
    for moment, value in zip(hourly.get("time") or [], hourly.get("european_aqi") or []):
        day = str(moment)[:10]
        if value is None or day >= today:
            continue
        worst[day] = max(worst.get(day, 0), float(value))
    if len(worst) < 7:
        return []
    good = sum(1 for value in worst.values() if value <= _GOOD_AQI)
    title = " ".join(str(city).split())
    return [_fact("air", f"В {title} за последний месяц воздух был хорошим {_days(good)} из {len(worst)}.")]


def build(city, cc, lat=None, lon=None, previous=None) -> list:
    """Факты всех источников ([{topic, text}]); источник не ответил — его прежние факты из previous."""
    previous = previous or []
    found = []
    for topics, facts in (({"cost"}, lambda: _cost(cc)), ({"europe"}, lambda: _europe(city)),
                          ({"economy"}, lambda: _economy(cc)), ({"air"}, lambda: _air(city, lat, lon))):
        try:
            result = facts()
        except Exception:
            _log.warning("city_stats: source failed", exc_info=True)
            result = None
        found.extend(result if result is not None else [item for item in previous if item.get("topic") in topics])
    return found


def facts(city, cc, lat=None, lon=None, fetch=True, force=False) -> list:
    """Факты из кэша (неделя); fetch=False — без сети; force — «Запустить сборку»: заново, мимо кэша."""
    key = f"{' '.join(str(city or '').split()).casefold()}|{str(cc or '').upper()}"
    if key.startswith("|"):
        return []
    saved = (store._load(config.CITY_STATS_KEY) or {}).get(key) or {}
    previous = [item for item in saved.get("facts") or [] if isinstance(item, dict)]
    if (not force and saved.get("v") == _VERSION and time.time() - float(saved.get("ts") or 0) < _TTL) or not fetch:
        return previous
    found = build(city, cc, lat, lon, previous)

    def mutate(data):
        data = data if isinstance(data, dict) else {}
        data[key] = {"v": _VERSION, "ts": time.time(), "facts": found}
        return data, None

    store.mutate_kv(config.CITY_STATS_KEY, mutate)
    return found
