"""События по теме для статей журнала: мода (выставки, винтажные рынки), язык (языковые кафе, книги) и еда (фестивали).

Сначала — городская афиша, которую бот уже собрал (`local_events.agenda`, без сети), затем один поиск в неделю на
страну: общий для всех пользователей. Дата каждого события подтверждена цитатой со страницы (`_agenda_extract`)."""
import logging
import re
from datetime import datetime, timedelta

import config
import countries
import local_events
import research
import store
import util

_log = logging.getLogger(__name__)
_LIMIT = 4
_FAIL = "journal_events"

KINDS = {
    "fashion": {
        "words": "fashion exhibition vintage clothing market", "days": 60, "span": 300,
        "only": "Нужны только события о моде: выставки моды и дизайна одежды, винтажные рынки, показы, обмен одеждой.",
        "re": re.compile(r"fashion|mode(?:museum|\b)|vintage|textiel|textile|kleding|clothing|\bмод[аеуы]\b|модн|"
                         r"винтаж|одежд|текстил", re.IGNORECASE)},
    "language": {
        "words": "taalcafe conversation language cafe book festival boekenmarkt lezing", "days": 60, "span": 62,
        "only": "Нужны только события о языке и книгах: языковые кафе (taalcafé), разговорные встречи для изучающих "
                "нидерландский, книжные ярмарки, встречи с писателями, литературные фестивали.",
        "re": re.compile(r"taalcaf|language|\bboek|\bbook|liter|lezing|schrijver|po[eë]zie|библиотек|\bкниг|\bкнижн|литератур|"
                         r"писател|\bязык|поэзи", re.IGNORECASE)},
    "food": {
        "words": "food festival street food truck festival", "days": 30, "span": 62,
        "only": "Нужны только события о еде: фестивали еды, фудтраки, ярмарки и рынки с едой, дегустации, праздники с "
                "традиционной едой.",
        "re": re.compile(r"food|culinair|culinary|\bwine|\bwijn|\bbeer|\bbier|cheese|kaas|foodtruck|\bproef|"
                         r"christmas market|kerstmarkt|\bеда\b|\bед[уыо]й?\b|гастроном|фудтрак|дегустац|\bвин[оа]\b|\bпив[оа]\b|"
                         r"\bсыр|сладост|oliebollen|рождественск\w+ (?:ярмарк|рын)", re.IGNORECASE)},
}


def _today():
    return datetime.now(config.TZ).date()


def week_of(day) -> str:
    return (day - timedelta(days=day.weekday())).isoformat()


def _country_events(cid, kind, today) -> tuple:
    """(события страны недели, готово ли) — сеть раз в неделю; сбой — прежние события и False, повтор позже."""
    rule = KINDS[kind]
    place = store.get_settings(cid) or {}
    cc = str(place.get("cc") or "").upper()
    if not cc:
        return [], True
    key = f"events|{kind}|{cc}"
    saved = (store._load(config.JOURNAL_KEY) or {}).get(key) or {}
    if saved.get("week") == week_of(today):
        return list(saved.get("events") or []), True
    if util.failed_recently(_FAIL, key):
        return list(saved.get("events") or []), False
    country, end = countries.name_en(cc, place.get("country") or ""), today + timedelta(days=rule["days"])
    try:
        months = " ".join(dict.fromkeys((today.strftime("%B %Y"), (today + timedelta(days=30)).strftime("%B %Y"))))
        rows = research.web_search(f"{rule['words']} {country} {months}", max_results=6, scenario="journal",
                                   allow_tavily=True, search_priority="tavily") or []
        if not rows:
            raise ConnectionError("no search results")
        found = local_events._agenda_extract(country, rows, today, end, where=f"стране {country}", only=rule["only"],
                                             max_span=rule["span"])
    except Exception:
        _log.warning("journal events: %s failed cc=%s", kind, cc, exc_info=True)
        util.mark_failed(_FAIL, key)
        return list(saved.get("events") or []), False

    def change(data):
        return {**(data if isinstance(data, dict) else {}), key: {"week": week_of(today), "events": found}}, None

    store.mutate_kv(config.JOURNAL_KEY, change)
    return found, True


def find(cid, kind, today=None) -> tuple:
    """([{name, about, start, end, url, place, time, free}] — до четырёх, свой город первым; готово ли)."""
    today = today or _today()
    end = today + timedelta(days=KINDS[kind]["days"])
    try:
        local = [event for event in local_events.agenda(cid, today, end, fetch=False)
                 if KINDS[kind]["re"].search(f"{event.get('name')} {event.get('about')}")]
    except Exception:
        _log.warning("journal events: city agenda unavailable", exc_info=True)
        local = []
    country, ready = _country_events(cid, kind, today)
    city = (store.get_settings(cid) or {}).get("city") or ""
    found = local_events._dedupe([*local, *country], city)
    found = [event for event in found if event["end"] >= today.isoformat() and event["start"] <= end.isoformat()]
    return found[:_LIMIT], ready


def food_holidays(cid, today=None) -> list:
    """Праздники ближайших двух недель, у которых есть своя еда: «Oudejaarsavond — oliebollen и фейерверки»."""
    import public_holidays
    today = today or _today()
    try:
        rows = public_holidays.week_holidays((store.get_settings(cid) or {}).get("cc"), today, today + timedelta(days=14))
    except Exception:
        _log.warning("journal events: holidays unavailable", exc_info=True)
        return []
    return [{"name": row["name"], "about": row["about"], "start": row["date"], "end": row["date"]}
            for row in rows if KINDS["food"]["re"].search(str(row.get("about") or ""))]
