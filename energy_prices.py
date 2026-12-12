"""Биржевые цены электричества в Нидерландах на сегодня (EnergyZero, EPEX day-ahead, с НДС) — для строки «Моего дня»
«🔌 Дешевле всего 13:00–15:00 · 0,08 €/кВт·ч на бирже».

Бесплатно и без ключа. Цены на завтра публикуются около 13:00, поэтому ночной прогрев уже знает весь сегодняшний
день; сеть — только в прогреве и фоновом подогреве сводки (`fetch`), сводка читает кэш.
"""
import logging
from datetime import date, datetime, time, timedelta, timezone

import requests

import api_usage
import config
import util

_log = logging.getLogger(__name__)

_URL = "https://api.energyzero.nl/v1/energyprices"
_TTL = 12 * 3600
_TIMEOUT = 8
WINDOW_HOURS = 2  # стирка или сушка — около двух часов


def _download(day: date):
    """JSON цен EnergyZero за местные сутки day (в тестах подменяется — сети нет)."""
    start = datetime.combine(day, time(0), tzinfo=config.TZ).astimezone(timezone.utc)
    end = start + timedelta(days=1) - timedelta(milliseconds=1)
    params = {"fromDate": start.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "tillDate": end.strftime("%Y-%m-%dT%H:%M:%S.999Z"),
              "interval": 4, "usageType": 1, "inclBtw": "true"}
    response = requests.get(_URL, params=params, timeout=_TIMEOUT)
    response.raise_for_status()
    return response.json()


def _hourly(data) -> dict:
    """{час местного времени: средняя цена €/кВт·ч} — EPEX отдаёт и часы, и 15-минутки: усредняем по часу."""
    sums = {}
    for row in (data or {}).get("Prices") or []:
        try:
            moment = datetime.fromisoformat(str(row["readingDate"]).replace("Z", "+00:00")).astimezone(config.TZ)
            price = float(row["price"])
        except (KeyError, TypeError, ValueError):
            continue
        total, count = sums.get(moment.hour, (0.0, 0))
        sums[moment.hour] = (total + price, count + 1)
    return {hour: total / count for hour, (total, count) in sums.items()}


def fetch(day: date, network=True) -> dict | None:
    """{час: цена} на местные сутки day (кэш 12 ч); network=False — только кэш; сбой — None."""
    key = day.isoformat()
    cached = util.ttl_get("energy_prices", key, _TTL)
    if cached is not None or not network or util.failed_recently("energy_prices", key):
        return cached
    try:
        prices = _hourly(_download(day))
        api_usage.record_request("energyzero", ok=True)
    except Exception as error:
        api_usage.record_request("energyzero", ok=False, error=type(error).__name__)
        _log.warning("energy prices unavailable: %r", error)
        util.mark_failed("energy_prices", key)
        return None
    if not prices:  # цены дня ещё не опубликованы — не запоминаем пустоту на 12 часов
        return None
    return util.ttl_set("energy_prices", key, prices)


def cheapest_window(prices, from_hour=0, hours=WINDOW_HOURS):
    """{"from": "13:00", "to": "15:00", "price": 0.08} — самые дешёвые hours часов подряд с from_hour до конца суток
    (средняя цена); осталось меньше hours часов или нет цен — None."""
    prices = prices or {}
    best = None
    for start in range(int(from_hour), 24 - hours + 1):
        window = [prices.get(hour) for hour in range(start, start + hours)]
        if any(value is None for value in window):
            continue
        average = sum(window) / hours
        if best is None or average < best[1]:
            best = (start, average)
    if best is None:
        return None
    start, average = best
    return {"from": f"{start:02d}:00", "to": f"{(start + hours) % 24:02d}:00", "price": round(average, 3)}
