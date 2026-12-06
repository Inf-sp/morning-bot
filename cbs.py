"""CBS (opendata.cbs.nl, OData, без ключа) — город в цифрах для «Моего дня»: население, жильё и аренда, доходы,
безопасность (83648NED, преступления на 1000 жителей) и инфляция (83131NED, по стране). Каждый факт — с темой
(people, housing, income, safety, prices): сводка чередует темы по дням (`myday._city_fact`).

Таблица «Regionale kerncijfers Nederland» (70072ned): код муниципалитета — по названию города (RegioS), показатели —
по названию (DataProperties: ключи вроде TotaleBevolking_1 меняются между версиями таблицы), год — последний, где
показатель заполнен. Кэш на месяц; сводка дня читает только кэш.
"""
import logging
import re
import time
from urllib.parse import quote

import requests

import api_usage
import config
import store

_log = logging.getLogger(__name__)

_ROOT = "https://opendata.cbs.nl/ODataApi/odata/"
_KERN, _CRIME, _CPI = "70072ned", "83648NED", "83131NED"
_TIMEOUT = 25
_TTL = 30 * 86400
_VERSION = 2  # 2 — факты с темой: {"topic", "text"}
_HEADERS = {"User-Agent": "morning-bot/1.0 (personal Telegram bot)"}

# (тема, название показателя в CBS, шаблон факта): {v} — число, {year} — год, {city} — город; доля — от населения.
_FACTS = (
    ("people", "Totale bevolking", "В {city} живёт {v} человек — данные CBS за {year} год."),
    ("people", "Bevolkingsdichtheid", "Плотность населения {city} — {v} человек на км²."),
    ("people", "Levend geboren kinderen", "За {year} год в {city} родилось {v} детей."),
    ("housing", "Woningvoorraad", "В {city} {v} домов и квартир."),
    ("housing", "Gemiddelde WOZ-waarde van woningen", "Средняя оценочная стоимость жилья в {city} — {v} тыс. €."),
    ("people", "Personenauto's", "У жителей {city} {v} легковых машин."),
    ("people", "Bedrijfsvestigingen", "В {city} {v} компаний и предприятий."),
)
# Название показателя в разных версиях таблицы разное — ищется по началу названия.
_RENT_TITLES = ("huurwoningen totaal", "huurwoningen")
_INCOME_TITLES = ("gemiddeld besteedbaar inkomen per huishouden", "gemiddeld gestandaardiseerd inkomen",
                  "gemiddeld inkomen per inwoner", "gemiddeld persoonlijk inkomen")
_MONTHS_IN = ("январе", "феврале", "марте", "апреле", "мае", "июне", "июле", "августе", "сентябре", "октябре",
              "ноябре", "декабре")
_SHARES = (
    (("65 tot 80 jaar", "80 jaar of ouder"), "{p}% жителей {city} старше 65 лет."),
    (("0 tot 15 jaar",), "{p}% жителей {city} — дети до 15 лет."),
    (("25 tot 45 jaar",), "{p}% жителей {city} — от 25 до 45 лет."),
    (("Gehuwd",), "{p}% жителей {city} состоят в браке."),
)


def _get(path, table=_KERN):
    started = time.monotonic()
    try:
        response = requests.get(f"{_ROOT}{table}{path}", headers=_HEADERS, timeout=_TIMEOUT)
        response.raise_for_status()
        rows = response.json().get("value")
    except (requests.RequestException, ValueError) as error:
        api_usage.record_request("cbs", ok=False, error=type(error).__name__, monitor_result=False)
        _log.info("cbs unavailable: %s", type(error).__name__)
        return None
    api_usage.record_request("cbs", ok=True, latency_ms=int((time.monotonic() - started) * 1000),
                             monitor_result=False)
    return rows if isinstance(rows, list) else None


def _number(value) -> str:
    value = float(value)
    return f"{round(value):,}".replace(",", " ") if value >= 100 else f"{value:g}".replace(".", ",")


def _year(period) -> str:
    match = re.match(r"(\d{4})", str(period or ""))
    return match.group(1) if match else ""


def _keys(props) -> dict:
    return {str(prop.get("Title") or "").strip().casefold(): str(prop.get("Key") or "")
            for prop in props or [] if prop.get("Key")}


def _key_by_prefix(keys, prefixes) -> str:
    for prefix in prefixes:
        for title, key in keys.items():
            if title.startswith(prefix):
                return key
    return ""


def _fact(topic, text) -> dict:
    return {"topic": topic, "text": text}


def build(city) -> list:
    """Факты о городе по-русски из последних заполненных данных ([{topic, text}]); сбой — None, нет города в CBS —
    []. Безопасность и инфляция — из своих таблиц: их сбой не мешает остальным фактам."""
    name = " ".join(str(city or "").split())
    regions = _get(f"/RegioS?$filter=Title%20eq%20'{quote(name)}'&$select=Key,Title")
    if regions is None:
        return None
    code = next((str(row.get("Key") or "").strip() for row in regions if str(row.get("Key") or "").startswith("GM")), "")
    if not code:
        return []
    props = _get("/DataProperties?$select=Key,Title")
    rows = _get(f"/TypedDataSet?$filter=substringof('{code}',RegioS)")
    if props is None or rows is None:
        return None
    keys = _keys(props)
    rows = sorted(rows, key=lambda row: str(row.get("Perioden") or ""), reverse=True)

    def latest_key(key):
        for row in rows:
            if key and row.get(key) is not None:
                return float(row[key]), _year(row.get("Perioden"))
        return None, ""

    def latest(title):
        return latest_key(keys.get(title.casefold()))

    facts = []
    for topic, title, template in _FACTS:
        value, year = latest(title)
        if value:
            facts.append(_fact(topic, template.format(city=name, v=_number(value), year=year)))
    population, _year_total = latest("Totale bevolking")
    for titles, template in _SHARES:
        parts = [latest(title)[0] for title in titles]
        if population and all(parts):
            facts.append(_fact("people", template.format(city=name, p=round(sum(parts) / population * 100))))
    rent, year = latest_key(_key_by_prefix(keys, _RENT_TITLES))
    homes, _homes_year = latest("Woningvoorraad")
    if rent and rent > 100 and homes:  # в старых версиях — число квартир, а не доля
        rent = rent / homes * 100
    if rent and 0 < rent <= 100:
        facts.append(_fact("housing", f"В {name} {round(rent)}% домов и квартир сдаются в аренду — CBS, {year}."))
    income, year = latest_key(_key_by_prefix(keys, _INCOME_TITLES))
    if income:
        income = income * 1000 if income < 1000 else income  # в таблице — тыс. €
        facts.append(_fact("income", f"Средний доход домохозяйства в {name} — {_number(round(income, -2))} € в год, "
                                     f"данные CBS за {year} год."))
    crime = _crime(code, name)
    if crime:
        facts.append(crime)
    cpi = _cpi()
    if cpi:
        facts.append(cpi)
    return facts


def _crime(code, name):
    """Зарегистрированные преступления на 1000 жителей за последний год (83648NED); нет — None."""
    kinds = _get("/SoortMisdrijf?$select=Key,Title", _CRIME)
    props = _get("/DataProperties?$select=Key,Title", _CRIME)
    rows = _get(f"/TypedDataSet?$filter=substringof('{code}',RegioS)", _CRIME)
    if not kinds or not props or not rows:
        return None
    total = next((str(kind.get("Key")) for kind in kinds
                  if str(kind.get("Title") or "").strip().casefold().startswith("totaal")), "")
    key = next((key for title, key in _keys(props).items() if "per 1000" in title), "")
    rows = sorted((row for row in rows if str(row.get("SoortMisdrijf")) == total and row.get(key) is not None),
                  key=lambda row: str(row.get("Perioden") or ""), reverse=True)
    if not total or not key or not rows:
        return None
    value, year = float(rows[0][key]), _year(rows[0].get("Perioden"))
    return _fact("safety", f"В {name} {_number(round(value))} преступлений на 1000 жителей за год — CBS, {year}.")


def _cpi():
    """Годовая инфляция по стране за последний месяц (83131NED, «Alle bestedingen»); нет — None."""
    groups = _get("/Bestedingscategorieen?$select=Key,Title", _CPI)
    props = _get("/DataProperties?$select=Key,Title", _CPI)
    if not groups or not props:
        return None
    group = next((str(item.get("Key")) for item in groups
                  if "alle bestedingen" in str(item.get("Title") or "").casefold()), "")
    key = _key_by_prefix(_keys(props), ("jaarmutatie cpi",))
    if not group or not key:
        return None
    rows = _get(f"/TypedDataSet?$filter=Bestedingscategorieen%20eq%20'{quote(group)}'", _CPI)
    rows = sorted((row for row in rows or [] if "MM" in str(row.get("Perioden")) and row.get(key) is not None),
                  key=lambda row: str(row.get("Perioden")), reverse=True)
    if not rows:
        return None
    period = str(rows[0]["Perioden"])
    value = f"{float(rows[0][key]):g}".replace(".", ",")
    month = _MONTHS_IN[int(period[-2:]) - 1] if period[-2:].isdigit() and 1 <= int(period[-2:]) <= 12 else ""
    return _fact("prices", f"Инфляция в Нидерландах — {value}%" + (f" в {month}" if month else "") + ", данные CBS.")


def _as_facts(items) -> list:
    """[{topic, text}]; старый кэш — строки — тема people."""
    return [item if isinstance(item, dict) else _fact("people", str(item)) for item in items or [] if item]


def topic_facts(city, fetch=True, force=False) -> list:
    """Факты о городе с темой из кэша (месяц); fetch=False — без сети; force — «Запустить сборку»: заново, мимо кэша."""
    key = " ".join(str(city or "").split()).casefold()
    if not key:
        return []
    saved = (store._load(config.CBS_FACTS_KEY) or {}).get(key) or {}
    if (not force and saved.get("v") == _VERSION and time.time() - float(saved.get("ts") or 0) < _TTL) or not fetch:
        return _as_facts(saved.get("facts"))
    found = build(city)
    if found is None:
        return _as_facts(saved.get("facts"))  # сбой — прежние факты

    def mutate(data):
        data = data if isinstance(data, dict) else {}
        data[key] = {"v": _VERSION, "ts": time.time(), "facts": found}
        return data, None

    store.mutate_kv(config.CBS_FACTS_KEY, mutate)
    return found


def facts(city, fetch=True, force=False) -> list:
    """Тексты фактов о городе (см. topic_facts)."""
    return [item["text"] for item in topic_facts(city, fetch, force)]


def fact_of_day(city, day) -> str:
    """Факт дня о городе — по кругу по датам, без сети; фактов нет — ""."""
    found = facts(city, fetch=False)
    return found[day.toordinal() % len(found)] if found else ""
