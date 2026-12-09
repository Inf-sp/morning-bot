"""Погодные сообщения.

`full_forecast`/`week_forecast`/`day_forecast` собраны на компонентном API
MessageBuilder (section/line/warning/embed) — единый визуальный язык бота.
Все три сохраняют исходный формат "заголовок, пустая строка, контент": после
`section(header)` идёт явный `newline()`, потому что сами компоненты не
добавляют отступ ПОСЛЕ себя (только ПЕРЕД следующим блоком) — без этого
`newline()` контент прилипал бы к заголовку.

`day_forecast` получает `alert` как уже готовую HTML-строку (её производит
`storm_alert_html()` в корневом weather.py) и сама конвертирует её через
`from_html()` в MessageSpec, чтобы встроить через `embed()` — так сигнатура
`day_forecast(header, main_lines, alert=...)` не меняется, а вызывающему коду
не нужно ничего знать про builder.

Остаются вне компонентов:
  - `storm_alert`/`storm_alert_html`: используют общий `_storm_alert_lines()`;
    `storm_alert_html` обязана возвращать сырой HTML-фрагмент (не MessageSpec) —
    это законтрактовано вызовом из `day_forecast` выше и прямым использованием
    в корневом weather.py.
  - `city_not_found`/`city_changed`/`location_changed`: однострочные сообщения
    без структуры заголовок+контент — это не "HTML в строгом смысле", просто
    f-строка в MessageSpec; компоненты (section/warning/tip) тут семантически
    не нужны, разбивать нечего.
"""

from .builder import MessageBuilder, MessageSpec, from_html
from util import cap_sentence, country_flag, flag_from_cc



def forecast_unavailable():
    b = MessageBuilder()
    b.line("🌦️ Прогноз сейчас недоступен — сервис погоды не ответил.")
    b.spacer()
    b.italic("Попробуй через несколько минут.")
    b.newline()
    return b.build_stripped()


_PERIOD_ICONS = (  # первое совпадение — значок строки интервала «Когда»
    (("гроз",), "⛈️"), (("снег",), "🌨️"), (("гололёд", "гололед", "мороз"), "❄️"), (("дожд", "ливен"), "🌧️"),
    (("ветер", "порыв"), "💨"), (("туман",), "☁️"), (("жар",), "🌡️"), (("uv", "ультрафиолет", "солн"), "☀️"),
)


def _period_icon(text, fallback="⚠️") -> str:
    """Значок погоды для строки интервала: «08:00–11:00 · дождь 80%» → 🌧️; не узнали — значок заголовка."""
    low = str(text or "").casefold()
    return next((icon for words, icon in _PERIOD_ICONS if any(word in low for word in words)), fallback)


def weather_warning(events, when="", icon="⚠️", country="", city="", tomorrow=False):
    """Погодное предупреждение в стиле уведомлений — подпись до двоеточия жирным:
    «❄️ Погодное предупреждение», «**Город:** Alkmaar», «Возможен гололёд.» (без подписи), «**Когда:** в течение
    дня». Событие — строка или (до, явление, после): явление KNMI жирным — «Код жёлтый KNMI — **туман**, с 00:00 до
    10:00.». Несколько явлений — пунктами «•» без подписи; несколько интервалов «Когда» — строками со значком погоды («🌧️ 08:00–11:00 · дождь 80%»). Накануне —
    «🌧️ Завтра · Погодное предупреждение». Страны в заголовке нет (country — для совместимости).
    Эмодзи только в заголовке; рекомендаций «Что сделать» нет."""
    b = MessageBuilder()
    title = "Завтра · Погодное предупреждение" if tomorrow else "Погодное предупреждение"
    b.section(f"{icon or '⚠️'} {title}")
    b.newline()
    if city:
        b.labeled_line("Город", city, lowercase=False)
    events = [ev if isinstance(ev, tuple) else str(ev).strip() for ev in events or ()
              if (any(ev) if isinstance(ev, tuple) else str(ev or "").strip())]

    def event_line(ev, bullet=""):
        if isinstance(ev, tuple):  # (до, явление, после): явление — жирным
            before, phenomenon, after = (str(part or "") for part in ev)
            b.text_line(bullet + cap_sentence(before) + (" " if before.endswith(" ") else ""))
            b.bold(phenomenon)
            b.line(_finish_sentence(after) if after else ".")
        else:
            b.line(bullet + _finish_sentence(cap_sentence(ev)))

    if city and events:
        b.spacer()
    for ev in events:  # без подписи «Причина:»: одно — строкой, несколько — пунктами
        event_line(ev, "• " if len(events) > 1 else "")
    periods = [line.strip() for line in str(when or "").splitlines() if line.strip()]
    if events:
        b.spacer()
    if periods:
        if len(periods) == 1:
            b.labeled_line("Когда", periods[0])
        else:  # «🌧️ 08:00–09:00 · дождь 100%», «🌧️ 10:00–15:00 · дождь 70–100%» — значок погоды вместо «•»
            if not events:
                b.spacer()
            b.labeled_line("Когда")
            for period in periods:
                b.line(f"{_period_icon(period, icon or '⚠️')} {period}")
    return b.build_stripped()


def full_forecast(header, current, periods, sunrise_line="", sunset_line="", advice=""):
    """Шапка одной строкой «Полный прогноз · Сб, 5 декабря · Alkmaar, NL 🇳🇱»; свет, части суток, «Золотой час…»,
    совет курсивом внизу."""
    b = MessageBuilder()
    b.bold(header)
    b.newline()
    b.spacer()
    if sunrise_line:
        b.line(sunrise_line)
    if current:
        if sunrise_line:
            b.spacer()
        b.section(current.get("title") or "Сейчас")
        for line in current.get("lines") or []:
            b.bullet(line)
    if periods and "value" in periods[0]:  # части суток строками подряд: «❄️ **Утром** -1° · ветер 5–6 м/с»
        b.spacer()
        for period in periods:  # без двоеточия и без пустых строк между частями суток
            b.text_line(f"{period['icon']} ")
            b.bold(period["label"])
            b.line(f" {period['value']}")
    for period in periods if not periods or "value" not in periods[0] else ():
        b.spacer()
        b.section(period.get("title") or period.get("label") or "Прогноз")
        for line in period.get("lines") or []:
            b.bullet(line)
    if sunset_line:  # «Золотой час с 15:35 по 16:59»; строки «Без дождя» нет — дождь видно по частям суток
        b.spacer()
        b.line(sunset_line)
    if advice:  # совет — последней строкой курсивом
        b.spacer()
        b.italic(advice)
        b.newline()
    return b.build_stripped()


def day_forecast(header, main_lines, alert="", fact_title="", fact=""):
    b = MessageBuilder()
    b.section(header)
    b.newline()
    for line in main_lines or []:
        if isinstance(line, tuple):  # («Температура», «до +6°C») — подпись жирным, как во всех уведомлениях
            label, value = line
            b.labeled_line(label, value, lowercase=False)
        elif line:
            b.line(line)
        else:
            b.spacer()  # пустая строка между частями суток
    if alert:
        b.embed(from_html(alert))
    elif fact:
        if fact_title:
            b.warning(fact_title, emoji="🌡️")
            b.line(fact)
        else:
            b.spacer()
            b.line(fact)
    return b.build_stripped()


def week_forecast(rng, city, overview, days, advice, country="", country_code=""):
    b = MessageBuilder()
    place = f"{str(city or '').strip()}{_country_suffix(country, country_code)}".strip(", ")
    b.bold(f"Неделя · {rng}" + (f" · {place}" if place else ""))
    b.newline()
    b.spacer()
    b.line(overview)
    b.spacer()
    for day in days:  # «Вс · 🌧️ +4° · дождь 80%»; около нуля — «0°», не «-0°»
        value = round(float(day["tmax"]))
        b.line(f"{day['abbrev']} · {day['icon']} {'0' if value == 0 else f'{value:+d}'}°"
               + (f" · {day['note']}" if day.get("note") else ""))
    b.spacer()
    b.line(_finish_sentence(cap_sentence(advice)))
    return b.build_stripped()


def _finish_sentence(text):
    text = (text or "").strip()
    if text and text[-1] not in ".!?…":
        return text + "."
    return text


def _storm_alert_lines(reasons, wind_ms, is_nl=False):
    lines = ["⚠️ <b>Штормовое предупреждение</b>" + (" (Code Geel)" if is_nl else ""), ""]
    if "wind" in reasons:
        lines.append(f"Ожидаются шквалы до {wind_ms:.0f} м/с. Закрепи велосипед, убери лёгкие предметы с балкона.")
        if is_nl:
            lines.append("Высокий риск задержек и отмен поездов NS - ветки на путях парализуют движение. Проверь приложение NS.")
        else:
            lines.append("Возможны задержки транспорта из-за ветра. Заложи время на дорогу.")
    if "rain" in reasons:
        if is_nl:
            lines.append("Сильный дождь и риск подтоплений. Сверься с Buienradar перед выходом.")
        else:
            lines.append("Сильный дождь и риск подтоплений. Проверь прогноз осадков перед выходом.")
    if "snow" in reasons:
        lines.append("Снег и гололёд. Осторожно на дорогах, заложи время на дорогу.")
    return lines


def storm_alert(reasons, wind_ms, is_nl=False):
    return from_html("\n".join(_storm_alert_lines(reasons, wind_ms, is_nl)))


def storm_alert_html(reasons, wind_ms, is_nl=False):
    """HTML-фрагмент штормового предупреждения — для встраивания внутрь day_forecast()."""
    return "\n".join(_storm_alert_lines(reasons, wind_ms, is_nl))


def city_not_found(raw):
    return MessageSpec(text=f"Не нашёл город: {raw}.\n\nПроверь написание и пришли название ещё раз.")


def _country_suffix(country="", country_code=""):
    country = str(country or "").strip()
    code = str(country_code or "").strip().upper()
    flag = flag_from_cc(code) or flag_from_cc(country.upper()) or country_flag(country)
    suffix = f", {country}" if country else ""
    return f"{suffix} {flag}".rstrip() if flag else suffix


def city_choice(options):
    """Выбор города после ввода «Алкмаар»: кнопки «Alkmaar, NL 🇳🇱» (city_pick_<n>) — правильное написание."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    b = MessageBuilder()
    b.title("📍 Выбери город")
    b.line("Нашёл такие варианты — нажми свой. Или напиши название ещё раз.")
    rows = []
    for index, (name, code) in enumerate(options):
        code = str(code or "").strip().upper()
        flag = flag_from_cc(code) if len(code) == 2 else ""
        label = " ".join(part for part in (", ".join(part for part in (name, code) if part), flag) if part)
        rows.append([InlineKeyboardButton(label, callback_data=f"city_pick_{index}")])
    rows.append([InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")])
    return b.build_stripped(reply_markup=InlineKeyboardMarkup(rows))


def city_changed(city, country="", country_code=""):
    return MessageSpec(text=f"✅ Готово. Город переключён на {city}{_country_suffix(country, country_code)}.")


def location_changed(city, country="", country_code=""):
    return MessageSpec(text=f"Готово. Ты находишься в городе {city}{_country_suffix(country, country_code)}.")


_MONTHS_RU = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь",
              "ноябрь", "декабрь")


def _news_month(value, year):
    """«2026-03» → «март»; другой год — «январь 2027»."""
    try:
        y, m = (int(part) for part in str(value)[:7].split("-"))
        return _MONTHS_RU[m - 1] + ("" if y == year else f" {y}")
    except (ValueError, IndexError):
        return ""


def city_news(city, flag, year, opened, soon, personal=False):
    """«🆕 Новое в Maastricht · 2026 🇳🇱», «**Открылось:**» и «**Скоро откроется:**» пунктами «• Name — что это ·
    месяц» (название — ссылка на источник), внизу курсивом подсказка; personal — первыми места по интересам."""
    from ui.builder import MessageBuilder

    b = MessageBuilder()
    b.title(f"🆕 Новое в {city} · {year}" + (f" {flag}" if flag else ""))
    for title, places in (("Открылось", opened), ("Скоро откроется", soon)):
        if not places:
            continue
        b.section(f"{title}:")
        for place in places:
            b.add("• ")
            if place.get("url"):
                b.link(place["name"], place["url"])
            else:
                b.add(place["name"])
            tail = " · ".join(part for part in (place.get("about"), _news_month(place.get("month"), year)) if part)
            b.add(f" — {tail}" if place.get("about") else (f" · {tail}" if tail else ""))
            b.newline()
    b.spacer()
    b.italic("Сначала — по твоим кухням и интересам · даты лучше проверить перед походом" if personal
             else "Нашёл в новостях города — даты лучше проверить перед походом")
    return b.build_stripped()
