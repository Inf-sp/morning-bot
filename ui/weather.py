"""Погодные сообщения: полный прогноз, неделя, предупреждения и смена города — на MessageBuilder."""

import re
from urllib.parse import quote_plus

from .builder import MessageBuilder, MessageSpec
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


def full_forecast(header, current, periods, sunrise_line="", advice=""):
    """Шапка одной строкой «Полный прогноз · Сб, 5 декабря · Alkmaar, NL 🇳🇱»; свет, части суток, совет курсивом
    внизу. Золотого часа здесь нет — он в «Моём дне»."""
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
    if advice:  # совет — последней строкой курсивом
        b.spacer()
        b.italic(advice)
        b.newline()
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
        date_short = str(day.get("date_short") or "")
        b.line(f"{day['abbrev']} · {date_short + ' · ' if date_short else ''}{day['icon']} {'0' if value == 0 else f'{value:+d}'}°"
               + (f" · {day['note']}" if day.get("note") else ""))
    b.spacer()
    b.line(_finish_sentence(cap_sentence(advice)))
    return b.build_stripped()


def _finish_sentence(text):
    text = (text or "").strip()
    if text and text[-1] not in ".!?…":
        return text + "."
    return text


def city_not_found(raw):
    return MessageSpec(text=f"Не нашёл город «{raw}». Проверь написание и напиши название ещё раз.")


def _country_suffix(country="", country_code=""):
    """«, NL 🇳🇱» — город и страна вместе: код страны заглавными и флаг после (AGENTS.md); кода нет — страна как есть."""
    country = str(country or "").strip()
    code = str(country_code or "").strip().upper()
    flag = flag_from_cc(code) or flag_from_cc(country.upper()) or country_flag(country)
    suffix = f", {code}" if len(code) == 2 else f", {country}" if country else ""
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


def city_changed_rows(waiting=""):
    """Кнопка под «✅ Город изменён…»: пока собирается карточка города — зелёная плашка waiting (noop), иначе
    «Главная»; «Мой день» и «Назад» здесь нет."""
    from telegram import InlineKeyboardButton
    top = (InlineKeyboardButton(waiting, callback_data="noop") if waiting
           else InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu"))
    return [[top]]


def city_changed(city, country="", country_code="", waiting=""):
    """«✅ Город изменён на Alkmaar, NL 🇳🇱» — и после ввода города, и после геолокации; waiting — плашка сборки
    «Моего дня» под ним (смена из Настроек), без неё — без кнопок (знакомство)."""
    from telegram import InlineKeyboardMarkup
    markup = InlineKeyboardMarkup(city_changed_rows(waiting)) if waiting else None
    return MessageSpec(text=f"✅ Город изменён на {city}{_country_suffix(country, country_code)}", reply_markup=markup)


# Значок вкуса города — по тому, что это: сыр, пиво, вино, кофе, сладкое, рыба; остальное — 🍽.
_TASTE_ICONS = ((r"сыр|kaas|cheese|käse|fromage|queso", "🧀"), (r"пив|bier|beer|ale\b", "🍺"),
                (r"вин[оа]|wijn|wine|wein|vin\b", "🍷"), (r"кофе|koffie|coffee|kaffee", "☕"),
                (r"шоколад|chocola|пирог|торт|вафл|печень|сладост|vlaai|wafel|stroopwafel|koek|taart", "🥧"),
                (r"рыб|сельд|селёдк|haring|herring|fish|vis\b|kibbeling|мид", "🐟"))


def _taste_icon(text) -> str:
    return next((icon for pattern, icon in _TASTE_ICONS if re.search(pattern, str(text or ""), re.IGNORECASE)), "🍽")


def _card_line(b, icon, label, value) -> None:
    """«🧀 **Вкус города:** Alkmaarse kaas — традиционный сыр.» — значок, подпись жирным, значение в той же строке."""
    if not str(value or "").strip():
        return
    b.spacer()
    b.text_line(f"{icon} ")
    b.bold(f"{label}:")
    b.line(" " + _finish_sentence(cap_sentence(str(value).strip())))


def city_card(city, country_code, intro):
    """Карточка нового города (подпись к фото): «📍 Alkmaar, NL 🇳🇱», одна выразительная характеристика, атмосфера
    коротким абзацем, «🧀 **Вкус города:** …», «🏛 **Интересный факт:** …», «🌿 **Что рядом:** …» — значок, подпись,
    значение в той же строке; внизу курсивом — что уже переключено; каждая строка — с точкой; до 1024 знаков. Кнопка —
    только «Главная»."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    code = str(country_code or "").upper()
    b = MessageBuilder()
    b.title(f"📍 {city}{_country_suffix(code, code)}")
    b.line(_finish_sentence(cap_sentence(intro.get("about") or "")))
    if intro.get("mood"):
        b.spacer()
        b.line(_finish_sentence(cap_sentence(intro["mood"])))
    _card_line(b, _taste_icon(intro.get("taste")), "Вкус города", intro.get("taste"))
    _card_line(b, "🏛", "Интересный факт", intro.get("fact"))
    _card_line(b, "🌿", "Что рядом", intro.get("nearby"))
    b.spacer()
    b.italic(f"Мой день, погода и события — {city}.")
    return b.build_stripped(reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")]]))


_MONTHS_RU = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь",
              "ноябрь", "декабрь")


def _news_month(value, year):
    """«2026-03» → «март»; другой год — «январь 2027»."""
    try:
        y, m = (int(part) for part in str(value)[:7].split("-"))
        return _MONTHS_RU[m - 1] + ("" if y == year else f" {y}")
    except (ValueError, IndexError):
        return ""


def _news_item(b, place, city, year, *, first):
    """«май · **KOMBU** — ресторан в подвале»: месяц — метаданные впереди, название — жирная ссылка на Google Maps."""
    month = _news_month(place.get("month"), year)
    if month:
        b.text_line(f"{cap_sentence(month) if first else month} · ")
    name = str(place.get("name") or "").strip()
    query = ", ".join(part for part in (name, city) if part)
    b.bold_link(name, "https://www.google.com/maps/search/?api=1&query=" + quote_plus(query))
    about = str(place.get("about") or "").strip().rstrip(".")
    b.line(f" — {about}" if about else "")


def city_news(city, flag, year, opened, soon):
    """«🆕 Новое в Maastricht · 2026 🇳🇱», «**Открылось:**» и «**Скоро откроется:**»: одно место — в той же строке
    («**Открылось:** май · **KOMBU** — ресторан в подвале»), несколько — пунктами «• Май · **KOMBU** — …»; название —
    ссылка на Google Maps; внизу курсивом — проверить даты."""
    b = MessageBuilder()
    b.title(f"🆕 Новое в {city} · {year}" + (f" {flag}" if flag else ""))
    for title, places in (("Открылось", opened), ("Скоро откроется", soon)):
        places = [place for place in places or () if str(place.get("name") or "").strip()]
        if not places:
            continue
        b.spacer()
        if len(places) == 1:
            b.bold(f"{title}:")
            b.text_line(" ")
            _news_item(b, places[0], city, year, first=False)
            continue
        b.bold(f"{title}:")
        b.newline()
        for place in places:
            b.text_line("• ")
            _news_item(b, place, city, year, first=True)
    b.spacer()
    b.italic("Даты открытия лучше проверить перед походом")
    return b.build_stripped()
