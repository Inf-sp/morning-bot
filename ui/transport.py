import re
from datetime import datetime

from .builder import MessageBuilder, MessageSpec


def _time_label(value):
    """«2026-10-08T18:30:00+0200» → «18:30»; непонятное значение — пусто."""
    try:
        return datetime.strptime(str(value)[:16], "%Y-%m-%dT%H:%M").strftime("%H:%M")
    except ValueError:
        return ""


def _mentions(text, phrase, *, min_len) -> bool:
    """Упомянуто ли phrase в text: все значимые слова (по началу, чтобы падежи совпадали)."""
    text = str(text or "").casefold()
    words = [word for word in re.findall(r"\w+", str(phrase or "").casefold()) if len(word) >= min_len]
    return bool(words) and all(word[:min_len] in text for word in words)


def _route_line(b, route, text):
    """Участок жирным отдельной строкой («**Amsterdam Sloterdijk - Hoorn Kersenboogerd**»), через пустую строку —
    что случилось, с заглавной: длинное название участка не сливается с причиной."""
    b.bold(route)
    b.newline()
    b.spacer()
    text = str(text or "").strip()
    b.line(text[:1].upper() + text[1:])


def _cause_line(b, cause):
    """Отдельный блок «**Причина:** Неисправный мост.» — с заглавной и точкой."""
    cause = str(cause or "").strip().rstrip(".")
    b.spacer()
    b.labeled_line("Причина:", f"{cause[:1].upper()}{cause[1:]}.", lowercase=False)


def practical_lines(item, *, with_level=True) -> list:
    """Пункты для пассажира: «Поезда: Alkmaar – Hoorn — поездов нет или почти нет», «Вместо поездов: автобусы»,
    «Заложи: +30 мин», «Совет: …». Только то, что есть в данных NS."""
    lines = []
    sections = ", ".join(item.get("sections") or [])
    level = str(item.get("level") or "") if with_level else ""
    if sections and level:
        lines.append(f"Поезда: {sections} — {level}")
    elif sections:
        lines.append(f"Затронуты: {sections}")
    elif level:
        lines.append(level[:1].upper() + level[1:])
    if item.get("alternative"):
        lines.append(f"Вместо поездов: {_lower(item['alternative'])}")
    if item.get("extra_min"):
        lines.append(f"Заложи: {item['extra_min']} к дороге")
    if item.get("advice"):
        lines.append(f"Совет: {_lower(item['advice'])}")
    return [line.rstrip(".") + "." for line in lines]


def _lower(text) -> str:
    text = str(text or "").strip()
    return text[:1].lower() + text[1:] if text[:2] != text[:2].upper() else text


def route_label(titles, city) -> str:
    """Участки сбоя одной строкой к своему городу: «Amsterdam Centraal - Alkmaar», «Haarlem - Alkmaar» →
    «Amsterdam / Haarlem → Alkmaar». Город не найден в участке — участки как есть через « / »."""
    city_key = str(city or "").casefold()
    others, own = [], False
    for title in titles or ():
        for station in re.split(r"\s+[-–—]\s+", str(title or "")):
            station = re.sub(r"\s+(Centraal|CS)$", "", station.strip(), flags=re.I)
            if not station:
                continue
            if city_key and city_key in station.casefold():
                own = True
            elif station not in others:
                others.append(station)
    if own and others:
        return f"{' / '.join(others)} → {city}"
    return " / ".join(str(title).strip() for title in titles or () if str(title or "").strip())


def _sentence(text) -> str:
    text = str(text or "").strip().rstrip(".")
    return f"{text[:1].upper()}{text[1:]}." if text else ""


def _clock(moment) -> str:
    return moment.strftime("%H:%M") if hasattr(moment, "strftime") else ""


def ns_alert(city, disruption, titles=None, _buses=None) -> MessageSpec:
    """Сбой NS коротко: «🔴 Сбой NS», участки к городу жирной строкой без подписи, причина, ожидаемое восстановление —
    через пустую строку."""
    title = "Авария NS" if disruption.get("type") == "CALAMITY" else "Сбой NS"
    b = MessageBuilder()
    b.section(f"🔴 {title}")  # город — в строке участка, как у восстановления
    b.spacer()
    route = route_label(titles or [disruption.get("title") or ""], city)
    if route:  # «**Haarlem → Alkmaar**» — без подписи «Маршрут:»
        b.bold(route)
        b.newline()
        b.spacer()
    cause = _sentence(disruption.get("cause"))
    if cause:
        b.labeled_line("Причина", cause)  # после подписи — со строчной: «неисправность сигнализации.»
    until = _time_label(disruption.get("until"))
    if until:
        b.labeled_line("Ожидаемое восстановление", f"{until}.", lowercase=False)
    if not cause and not until and disruption.get("situation"):  # причины и срока нет — что пишет NS
        b.line(_sentence(disruption["situation"]))
    return b.build_stripped()


def ns_restored(title, *, since="", until="", cause="", city="", titles=None) -> MessageSpec:
    """«🟢 Движение поездов NS восстановлено» (без города — он в строке участка), участки жирной строкой без подписи и
    сколько длился сбой."""
    b = MessageBuilder()
    b.section("🟢 Движение поездов NS восстановлено")  # город — уже в строке участка
    b.spacer()
    route = route_label(titles or ([title] if title else []), city)
    if route:
        b.bold(route)
        b.newline()
        b.spacer()
    else:
        b.line("Поезда снова ходят.")
    start, end = _time_label(since), _time_label(until)
    if start and end and start != end:
        b.labeled_line("Сбой длился", f"{start} - {end}.", lowercase=False)
    return b.build_stripped()


def _flag(cc) -> str:
    cc = str(cc or "").upper()
    return "".join(chr(0x1F1E6 + ord(char) - ord("A")) for char in cc) if len(cc) == 2 and cc.isalpha() else ""


def _places(info) -> str:
    """«Ресифи, Бразилия 🇧🇷»; несколько мест — «Кабо-Верде и Ресифи 🇨🇻 🇧🇷»; без разбора — как в заголовке."""
    places = info.get("places") or []
    if not places:
        return str(info.get("destination") or "").strip()
    if len(places) == 1:
        place = places[0]
        same = place["city"].casefold() == str(place.get("country") or "").casefold()
        name = place["city"] if same or not place.get("country") else f"{place['city']}, {place['country']}"
        return " ".join(part for part in (name, _flag(place.get("cc"))) if part)
    names = [place["city"] for place in places]
    flags = " ".join(dict.fromkeys(flag for flag in (_flag(place.get("cc")) for place in places) if flag))
    joined = " и ".join(names) if len(names) == 2 else ", ".join(names[:-1]) + " и " + names[-1]
    return " ".join(part for part in (joined, flags) if part)


def _hours(value) -> str:
    """~2 ч / ~6 ч; меньше полутора — «~1 ч»."""
    return f"~{max(1, round(float(value)))} ч"


def flight_deal(item, info) -> MessageSpec:
    """«✈️ Амстердам → Ресифи, Бразилия 🇧🇷», ниже «**Цена:** от €526 · туда-обратно», «**Когда:**», «**В полёте:**»,
    «**Источник:**»; без разбора места — исходный заголовок. Английского заголовка публикации в карточке нет."""
    b = MessageBuilder()
    where = _places(info)
    b.section(f"✈️ Амстердам → {where}" if where else "✈️ Дешёвый билет из Амстердама")
    b.spacer()
    if not where:
        b.line(item.get("title") or "")
    symbol = {"EUR": "€", "USD": "$", "GBP": "£"}.get(info.get("currency"), "€")
    price = f"от {symbol}{info['price']}" if info.get("price") else ""
    trip = {"return": "туда-обратно", "oneway": "в одну сторону"}.get(info.get("trip"), "")
    value = " · ".join(part for part in (price, trip, "ошибочный тариф" if info.get("error_fare") else "") if part)
    if value:
        b.labeled_line("Цена", value, lowercase=False)
    if info.get("dates"):
        b.labeled_line("Когда", info["dates"], lowercase=False)
    if info.get("hours"):
        b.labeled_line("В полёте", _hours(info["hours"]), lowercase=False)  # оценка по расстоянию, без пересадок
    if item.get("source"):
        b.labeled_line("Источник", item["source"], lowercase=False)
    b.spacer()
    b.italic("Такие цены держатся недолго — даты и наличие проверь в публикации.")
    b.newline()
    return b.build_stripped()
