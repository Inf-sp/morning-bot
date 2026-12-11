"""Тексты режима «✈️ В отпуске»: вход, возвращение и блок «Страна»."""
from .builder import MessageBuilder, MessageSpec
from .text import ru_plural

ROUTE_EXAMPLE = "«Кейптаун до 27 октября, далее Йоханнесбург до 3 ноября»"


def weather_line(found) -> str:
    """«днём от +16° до +34°, 3 дождливых дня, ветер до 8 м/с» (без дождя — «без дождя») или "". Число дней прогноза
    не пишется: оно меньше дней поездки, если поездка дальше горизонта прогноза."""
    if "tmax" not in (found or {}):
        return ""
    rainy = int(found.get("rainy") or 0)
    rain = f"{rainy} {ru_plural(rainy, 'дождливый день', 'дождливых дня', 'дождливых дней')}" if rainy else "без дождя"
    return f"днём от {found['tmin']:+d}° до {found['tmax']:+d}°, {rain}, ветер до {int(found.get('wind') or 0)} м/с"


def ask_city():
    b = MessageBuilder()
    b.section("✈️ В отпуске")
    b.spacer()
    b.line("Напиши город и до какого дня, например «Кейптаун до 20 октября».")
    b.line("Несколько городов — через «далее».")
    b.spacer()
    b.italic("Погода, праздники, кухня, концерты и премьеры переключатся на эту страну, "
             "«Обучение» — на язык страны, а в «Моём дне» появятся факты о ней.")
    b.newline()
    return b.build_stripped()


def suitcase_trip_label(trip, route=""):
    """Кнопка поездки сохранённого чемодана на экране «В отпуске»: «🧳 Кейптаун · до 27 октября»; маршрут —
    «🧳 Кейптаун → Йоханнесбург · до 3 ноября»."""
    from datetime import date
    from util import _MONTHS
    end = date.fromisoformat(trip["end"])
    return f"🧳 {route or trip['city']} · до {end.day} {_MONTHS[end.month - 1]}"


def trip_period(trip, route="") -> str:
    """«Кейптаун · 20–27 октября», «Кейптаун → Йоханнесбург · 19 октября – 3 ноября»."""
    from datetime import date
    from util import _MONTHS
    start, end = date.fromisoformat(trip["start"]), date.fromisoformat(trip["end"])
    days = (f"{start.day}–{end.day} {_MONTHS[end.month - 1]}" if (start.year, start.month) == (end.year, end.month)
            else f"{start.day} {_MONTHS[start.month - 1]} – {end.day} {_MONTHS[end.month - 1]}")
    return f"{route or trip['city']} · {days}"


def vacation_screen(trip_line="", packed=False) -> MessageSpec:
    """«✈️ Отпуск» в Настройках: что такое чемодан и режим отпуска и чем они отличаются; trip_line — поездка
    сохранённого чемодана («Кейптаун · 20–27 октября»)."""
    b = MessageBuilder()
    b.title("✈️ Отпуск")
    b.bold("Чемодан:")
    b.newline()
    if trip_line:
        b.line(f"• Собран: {trip_line}.")
    b.line("• Вещи из твоего шкафа под погоду и даты поездки — удобно собрать заранее, дома."
           if not packed else "• Можно добавить или убрать вещи до поездки.")
    b.spacer()
    b.bold("Режим отпуска:")
    b.newline()
    b.line("• Погода, Мой день, Кухня, Обучение и Досуг переключаются на страну поездки.")
    b.line("• Гардероб подбирает образ дня из вещей чемодана.")
    b.line("• В день возвращения я сам верну домашний город.")
    b.spacer()
    b.italic("Собран чемодан с датами — утром в день поездки спрошу, включить ли режим отпуска.")
    b.newline()
    return b.build_stripped()


def trip_offer(trip_line) -> MessageSpec:
    """Утро дня поездки из чемодана: включить режим отпуска?"""
    b = MessageBuilder()
    b.title("✈️ Сегодня поездка")
    b.bold(f"{trip_line}:")
    b.newline()
    b.line("• Включить режим отпуска? Погода, Мой день, Кухня, Обучение и Досуг переключатся на страну поездки.")
    b.line("• Вернуть домашний город можно в любой момент в Настройках.")
    return b.build_stripped()


def return_ask(home_city="") -> MessageSpec:
    """Вечер накануне дня возвращения: ночью верну дом; поездка продлилась — продли."""
    b = MessageBuilder()
    b.title("🏠 Завтра домой")
    b.line(f"• Ночью верну {'домашний город — ' + home_city if home_city else 'домашний город'}: погода, Мой день "
           "и разделы снова будут по дому.")
    b.line("• Поездка продлилась — добавь дни.")
    return b.build_stripped()


def extended(until="") -> MessageSpec:
    b = MessageBuilder()
    b.title("✈️ Отпуск продлён" + (f" · {until}" if until else ""))
    b.line("• В день возвращения сам верну домашний город.")
    return b.build_stripped()


def ask_city_in_country(country, flag=""):
    """Написана страна, а не город: какой город? Погода и всё остальное — по городу."""
    b = MessageBuilder()
    b.section(f"✈️ {country} {flag}".strip())
    b.spacer()
    b.line("Какой город? Напиши, например «Барселона» или «Барселона до 20 октября».")
    b.spacer()
    b.italic("Погода, кухня, концерты и праздники подбираются по городу.")
    b.newline()
    return b.build_stripped()


def ask_days(city, flag="", facts=()):
    """«✈️ Кейптаун 🇿🇦», коротко о стране, внизу курсивом — вопрос о дате возвращения."""
    b = MessageBuilder()
    b.section(f"✈️ {city} {flag}".strip())
    b.spacer()
    for label, value in facts:
        b.labeled_list(label, value if isinstance(value, list) else [value])
    if facts:
        b.spacer()
    b.italic("До какого дня отпуск? В этот день я сам верну домашний город. "
             "Можно написать дату в чат, например «20 октября» или «20.10».")
    b.newline()
    return b.build_stripped()


def route_not_understood():
    b = MessageBuilder()
    b.line(f"Не понял маршрут. Напиши города с датами переезда, например {ROUTE_EXAMPLE}.")
    return b.build_stripped()


def route_city_not_found(city):
    b = MessageBuilder()
    b.line(f"Не нашёл город «{city}». Напиши маршрут ещё раз, например {ROUTE_EXAMPLE}.")
    return b.build_stripped()


def until_not_understood():
    b = MessageBuilder()
    b.line("Не понял дату. Напиши, например, «20 октября», «20.10» или «на неделю» — или выбери кнопку выше.")
    return b.build_stripped()


def started(city, until="", home="", holidays=None):
    """holidays — [(«24 сентября», «Heritage Day — День наследия»)] в дни отпуска; None — источник недоступен."""
    b = MessageBuilder()
    b.section(f"✈️ Хорошего отпуска · {city}".rstrip(" ·"))
    b.spacer()
    parts = [f"Отпуск {until}" if until else "Отпуск без даты возвращения"]
    if home:
        parts.append(f"дома — {home}")
    b.line(" · ".join(parts) + ".")
    if holidays is not None:
        b.spacer()
        if holidays:
            b.bold("Праздники в эти дни:" if until else "Праздники в ближайший месяц:")
            b.newline()
            for day, name in holidays:
                b.bullet(f"{day} · {name}")
        else:
            b.line("Государственных праздников в эти дни нет." if until
                   else "В ближайший месяц государственных праздников нет.")
    b.spacer()
    b.italic("Вернуться раньше — кнопкой «Вернуться из отпуска» под «Моим днём» или в Настройках.")
    b.newline()
    return b.build_stripped()


def returned(home, automatic=False):
    b = MessageBuilder()
    b.section("🏠 С возвращением!")
    b.spacer()
    start = "Отпуск закончился, снова" if automatic else "Снова"
    b.line(f"{start} {home}: погода, кухня, концерты и обучение — как раньше.")
    return b.build_stripped()


def _number(value) -> str:
    return f"{int(value):,}".replace(",", " ")


def _population(value) -> str:
    value = float(value)
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}".replace(".", ",").replace(",0", "") + " млн"
    if value >= 1000:
        return f"{value / 1000:.0f} тыс."
    return _number(value)


def _hours(diff) -> str:
    if diff is None:
        return ""
    if not diff:
        return "как в Амстердаме"
    value = f"{abs(diff):g}".replace(".", ",")
    return f"на {value} ч {'больше' if diff > 0 else 'меньше'}, чем в Амстердаме"


def country_lines(facts, guide=None) -> list:
    """[(подпись, значение)] для блока «Страна»; пустые факты пропускаются. «Языки» — список (пунктами)."""
    country = facts.get("country") or {}
    guide = guide or {}
    lines = []
    if country.get("capital"):
        lines.append(("Столица", country["capital"]))
    population = facts.get("population") or {}
    if population.get("value"):
        year = f" ({population['year']})" if population.get("year") else ""
        lines.append(("Население", _population(population["value"]) + year))
    if country.get("area"):
        lines.append(("Площадь", f"{_number(country['area'])} км²"))
    languages = [guide.get("languages_ru", {}).get(name, name) for name in country.get("languages") or []]
    if languages:  # все языки страны: у ЮАР их 11 — «и ещё 9» ничего не говорит
        lines.append(("Языки", languages))  # список — пунктами под подписью
    if country.get("currency"):
        currency = country["currency"] + (f" ({country['symbol']})" if country.get("symbol") else "")
        rate = facts.get("rate")
        if rate:
            symbol = country.get("symbol") or country["currency"]
            currency += f" · 1 € = {rate:.2f}".replace(".", ",") + f" {symbol}"
        lines.append(("Валюта", currency))
    if _hours(facts.get("hours")):
        lines.append(("Время", _hours(facts.get("hours"))))
    if country.get("calling"):
        lines.append(("Телефонный код", country["calling"]))
    tips = guide.get("tips") or {}  # памятка путешественника — только то, что AI знает наверняка
    for label, key in (("Экстренный номер", "emergency"), ("Розетки", "plugs"), ("Чаевые", "tipping"),
                       ("Вода из-под крана", "water")):
        if str(tips.get(key) or "").strip():
            lines.append((label, tips[key]))
    return lines


def _low(text) -> str:
    """Значение памятки внутри строки — со строчной: «Тип C/F, 230 В» → «тип C/F, 230 В»."""
    text = " ".join(str(text or "").split()).rstrip(".")
    return text[:1].lower() + text[1:] if text[:2] != text[:2].upper() else text


def country_summary(facts, guide=None, name="") -> list:
    """Справка о стране для «Моего дня» — две-три строки без подписей, детали через «·»:
    «🌍 ЮАР · столица Pretoria · ZAR (R) · время на 1 ч больше, чем в Амстердаме», «🆘 10111 · код +27 · розетки
    тип M», «💧 Вода из-под крана питьевая · чаевые 10 %». Население, площадь и языки — в Досуге отпуска."""
    country = facts.get("country") or {}
    tips = (guide or {}).get("tips") or {}
    tip = {key: _low(tips.get(key)) for key in ("emergency", "plugs", "tipping", "water")}
    hours = _hours(facts.get("hours"))
    currency = country.get("currency", "") + (f" ({country['symbol']})" if country.get("currency") and
                                              country.get("symbol") else "")
    rows = [
        ("🌍", [name, f"столица {country['capital']}" if country.get("capital") else "", currency,
                f"время {hours}" if hours else ""]),
        ("🆘", [tip["emergency"], f"код {country['calling']}" if country.get("calling") else "",
                f"розетки {tip['plugs']}" if tip["plugs"] else ""]),
        ("💧", [tip["water"], f"чаевые {tip['tipping']}" if tip["tipping"] else ""]),
    ]
    lines = []
    for emoji, parts in rows:
        parts = [part for part in parts if part]
        if parts and not (emoji == "🌍" and parts == [name]):
            text = " · ".join(parts)
            lines.append(f"{emoji} {text[:1].upper()}{text[1:]}")
    return lines


def _hours_phrase(diff) -> str:
    """«на 1 час больше, чем в Амстердаме» / «как в Амстердаме»; нет данных — ""."""
    if diff is None:
        return ""
    if not diff:
        return "как в Амстердаме"
    value = abs(diff)
    number = f"{value:g}".replace(".", ",")
    if value != int(value):
        word = "часа"
    else:
        n = int(value)
        word = "час" if n % 10 == 1 and n % 100 != 11 else "часа" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) \
            else "часов"
    return f"на {number} {word} {'больше' if diff > 0 else 'меньше'}, чем в Амстердаме"


def trip_brief(facts, guide=None, brief=None):
    """Досуг в отпуске: («Коротко о стране» [строки], «Полезно знать» [строки]) — «Столица - Претория»,
    «Валюта - ранд (ZAR) · 1 € ≈ 18,58 R», «Полиция: 10111»…; пустые факты пропускаются."""
    country = facts.get("country") or {}
    guide, brief = guide or {}, brief or {}
    about = []
    capital = brief.get("capital_ru") or country.get("capital")
    if capital:
        about.append(f"Столица - {capital}")
    population = facts.get("population") or {}
    if population.get("value"):
        year = f" ({population['year']})" if population.get("year") else ""
        about.append(f"Население {_population(population['value'])}{year}")
    if country.get("area"):
        about.append(f"Площадь {_number(country['area'])} км²")
    if country.get("currency"):
        code = country["currency"]
        currency = f"{brief['currency_ru']} ({code})" if brief.get("currency_ru") else code
        rate = facts.get("rate")
        if rate:
            symbol = country.get("symbol") or code
            currency += f" · 1 € ≈ {rate:.2f}".replace(".", ",") + f" {symbol}"
        about.append(f"Валюта - {currency}")
    hours = _hours_phrase(facts.get("hours"))
    if hours:
        about.append(f"Время {hours}")
    if country.get("calling"):
        about.append(f"Телефонный код {country['calling']}")
    useful = []
    numbers = [(label, brief.get(key)) for label, key in (("Экстренный номер", "emergency"), ("Полиция", "police"),
                                                          ("Скорая помощь", "ambulance")) if brief.get(key)]
    if numbers:
        useful.extend(f"{label}: {value}" for label, value in numbers)
    elif str((guide.get("tips") or {}).get("emergency") or "").strip():  # без разбора по службам — строкой гида
        useful.append(f"Экстренный номер: {guide['tips']['emergency']}")
    plugs = str((guide.get("tips") or {}).get("plugs") or "").strip()
    if plugs:
        useful.append(f"Розетки: {plugs.replace(', ', ' · ')}")
    return about, useful


