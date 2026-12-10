import asyncio
import logging
from datetime import datetime
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
import re
import config
import store
import weather
import util
import settings as _settings
import wardrobe_occasions
import wardrobe_rules
import wardrobe_stylist
import wardrobe_weather
from ui import wardrobe as wardrobe_ui
from ui.constants import delete_label, ui_label
from wardrobe_model import (
    CLOTHING_ZONES,
    ZONE_SUBCATS,
    flat_items as _flat_wardrobe_items,
    has_rain_outerwear as _has_rain_outerwear,
    public_zone_name,
    public_item_name,
    wardrobe_stats,
)
from wardrobe_outfit import (
    build_how_to_wear,
    build_style_tip,
    choose_outfit_style,
    fresh_outfits,
    outfit_display_order,
    save_outfit_feedback,
    top_outfits,
    _temp_conflicts,
)
from wardrobe_migration import migrate_item_attrs

_log = logging.getLogger(__name__)

WARDROBE_WIND_LAYER_MS = 6
COPY_VALIDATOR_VERSION = 16  # 16 — верхняя одежда и кофта по диапазонам «ощущается», образ в мороз собирается
WARDROBE_CATEGORY_PAGE_SIZE = 8
CLOSET_ZONE_ORDER = ("Верх", "Кофты", "Низ", "Верхняя одежда", "Обувь")
def _kb(rows):
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=c) for t, c in row] for row in rows])

def closet_kb():
    return _kb([
        [("✅ Добавить вещь", "w_add")],
        [("⬅️ Назад", "m_wardrobe"), ("#️⃣ Главная", "m_menu")],
    ])

def _back_kb():
    return _kb([[("⬅️ Назад", "m_wardrobe"), ("#️⃣ Главная", "m_menu")]])

def _day_key():
    return datetime.now(config.TZ).date().isoformat()


def build_weather_context(wdata, day_str, tmax, tmin, wind_ms, rain_prob_day, rain_mm_day, weathercode):
    """Сжимает сырой прогноз в то немногое, что реально нужно для строки погоды и
    подбора образа (см. select_outfit_candidates/score_outfit) — пользователю не
    показываем промежуточные метео-поля, только tags и готовую строку."""
    flags = weather.daytime_outfit_weather(wdata, day_str, tmax, wind_ms, rain_prob_day, rain_mm_day, weathercode)
    has_rain = flags["rain_daytime"]
    hot = tmax is not None and tmax >= 24
    warm = tmax is not None and 17 <= tmax < 24
    tags = []
    if has_rain:
        tags.append("rain")
    if flags["strong_wind"]:
        tags.append("strong_wind")
    if hot:
        tags.append("hot")
    elif warm:
        tags.append("warm")
    else:
        tags.append("cool")
    if flags["sunny"]:
        tags.append("sunny")
    return {
        "tmin": tmin, "tmax": tmax, "has_rain": has_rain, "heavy_rain": bool(flags.get("heavy_rain")),
        "wind_ms": flags["wind_ms"], "strong_wind": flags["strong_wind"],
        "sunny": flags["sunny"], "hot": hot, "warm": warm, "tags": tags,
    }


_NO_WEATHER = {"tmin": None, "tmax": None, "has_rain": False, "heavy_rain": False, "wind_ms": None,
               "strong_wind": False, "sunny": False, "hot": False, "warm": False, "tags": []}


def personal_weather(ctx, offset) -> dict:
    """Погода «как ощущает пользователь» для подбора: «Мёрзну» — на 3° холоднее, «Жарко» — на 3° теплее; реальная —
    в `real` (по ней пишется строка о погоде). Без сдвига или без погоды — как есть."""
    if not offset or ctx.get("tmax") is None:
        return ctx
    shifted = {key: (ctx[key] + offset if isinstance(ctx.get(key), (int, float)) else ctx.get(key))
               for key in ("tmin", "tmax", "feels_min", "feels_max") if key in ctx}
    tmax = shifted["tmax"]
    hot, warm = tmax >= 24, 17 <= tmax < 24
    tags = [tag for tag in ctx.get("tags") or [] if tag not in ("hot", "warm", "cool")]
    tags.append("hot" if hot else "warm" if warm else "cool")
    return {**ctx, **shifted, "hot": hot, "warm": warm, "tags": tags, "real": ctx.get("real") or ctx}


def _wear_weather(settings_data, cid=None):
    """(weather_ctx, flags) на часы, когда образ носят; без погоды — (_NO_WEATHER, None). cid — с поправкой
    «Мёрзну / Жарко» из предпочтений стиля."""
    ctx, flags = _real_wear_weather(settings_data)
    return (personal_weather(ctx, _settings.temp_offset(cid)) if cid is not None else ctx), flags


def _real_wear_weather(settings_data):
    try:
        wdata = weather.fetch_weather(settings_data["lat"], settings_data["lon"], 2)
        wd = wdata["daily"]
        day_str = (wd.get("time") or [None])[0] or _day_key()
        daytime_min, daytime_max = weather._daytime_temperature_range(
            wdata, day_str, wd["temperature_2m_min"][0], wd["temperature_2m_max"][0],
        )
        tmax, tmin = round(daytime_max), round(daytime_min)
        wind_ms = round(wd["windspeed_10m_max"][0])
        rain_prob_day = wd["precipitation_probability_max"][0] or 0
        rain_mm_day = (wd.get("precipitation_sum") or [None])[0]
        weathercode = (wd.get("weathercode") or [None])[0]
        flags = weather.daytime_outfit_weather(
            wdata, day_str, tmax, wind_ms, rain_prob_day, rain_mm_day, weathercode)
        weather_ctx = build_weather_context(wdata, day_str, tmax, tmin, wind_ms, rain_prob_day, rain_mm_day, weathercode)
        # Точная погода на часы, когда образ будут носить: от сейчас до 22:00.
        window = wardrobe_weather.wear_window(
            wdata, datetime.now(config.TZ).replace(tzinfo=None), sunny=flags["sunny"])
        if window:
            weather_ctx = {**weather_ctx, **window}
        return weather_ctx, flags
    except Exception as error:
        _log.warning("wardrobe: weather unavailable, look built without weather: %r", error)
        return dict(_NO_WEATHER), None


def weather_signature(weather_ctx, flags):
    """Под какую погоду собран образ: дождь, сильный ветер, холод, лето; None — погоды не было."""
    if flags is None:
        return None
    low = wardrobe_rules.feels_low(weather_ctx)
    return {
        "rain": bool(weather_ctx.get("has_rain")),
        "wind": bool(weather_ctx.get("strong_wind")),
        "cold": low is not None and low < wardrobe_rules.SWEATER_FEELS_MAX,
        "summer": wardrobe_rules.summer_weather(weather_ctx),
    }


_GENITIVE = {"шапку": "шапки", "перчатки": "перчаток", "шарф": "шарфа", "солнечные очки": "солнечных очков"}
FORGOTTEN_DAYS = 21  # вещь не была в образах три недели — напомнить


def wardrobe_gap(w, weather_ctx) -> str:
    """Чего нет в шкафу под сегодняшнюю погоду: «Для мороза нет шапки и перчаток»; всё есть — ""."""
    flat = list(_flat_wardrobe_items(w))
    accessories = [{**item, "zone": zone} for zone, _sub, item in flat if zone == "Аксессуары"]
    missing = wardrobe_rules.accessory_advice(weather_ctx, accessories)
    low = wardrobe_rules.feels_low(weather_ctx)
    frost = low is not None and low <= wardrobe_rules.FROST_FEELS
    warm_outer = any(zone == "Верхняя одежда" and item.get("warmth") == "тёплые" for zone, _sub, item in flat)
    if frost and not warm_outer:
        missing = ["тёплую куртку", *missing]
    if not missing:
        return ""
    names = [_GENITIVE.get(kind, "тёплой куртки" if kind == "тёплую куртку" else kind) for kind in missing]
    why = ("Для мороза" if frost else "Для солнца" if missing == ["солнечные очки"] else "Для холода")
    return f"{why} нет {' и '.join(names) if len(names) <= 2 else ', '.join(names[:-1]) + ' и ' + names[-1]}"


def forgotten_item(w, weather_ctx, today=None) -> dict:
    """Вещь под сегодняшнюю погоду, которой давно не было в образах: {"name", "days"}; нет — {}."""
    today = today or datetime.now(config.TZ).date()
    best = {}
    for zone, _sub, item in _flat_wardrobe_items(w):
        if zone == "Аксессуары" or not item.get("last_used"):
            continue
        try:
            days = (today - datetime.fromisoformat(str(item["last_used"])[:10]).date()).days
        except ValueError:
            continue
        candidate = {**item, "zone": zone}
        if (days >= FORGOTTEN_DAYS and days > best.get("days", 0) and wardrobe_rules.allowed(candidate, weather_ctx)
                and not _temp_conflicts(candidate, weather_ctx)):
            best = {"name": public_item_name(item), "days": days}
    return best


def wardrobe_counts(w, weather_ctx=None, today=None) -> dict:
    """Низ карточки образа: пробел в шкафу под погоду, иначе «Твой шкаф · 12 рубашек и футболок» — каждый день
    другая непустая категория (day_zone). forgotten — давно не надетая вещь для экрана «Пересобрать»."""
    total, counts = wardrobe_stats(w)
    zones = {zone: counts.get(zone, 0) for zone in CLOTHING_ZONES if counts.get(zone)}
    today = today or datetime.now(config.TZ).date()
    stats = {"items": total, "zones": zones,
             "day_zone": list(zones)[today.toordinal() % len(zones)] if zones else ""}
    if weather_ctx:
        stats["gap"] = wardrobe_gap(w, weather_ctx)
        stats["forgotten"] = forgotten_item(w, weather_ctx, today)
    return stats


def _build_look_message(look_data):
    msg = wardrobe_ui.render_wardrobe_message(look_data)
    return msg.text, msg.entities


def _clean_text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _get_cached_look(cid):
    cached = store.get_valid_wardrobe_daylook(cid)   # ссылочная целостность (version+id)
    if not cached or cached.get("date") != _day_key():   # день — бизнес-правило «раз в день»
        return None
    if cached.get("copy_validator_version") != COPY_VALIDATOR_VERSION:
        return None
    if (cached.get("look_data") or {}).get("occasion_key"):
        return None  # образ дня, собранный раньше под повод «Создать образ», — снова обычный образ дня
    return cached


def _with_trip_flag(cid, look_data):
    """В отпуске заголовок образа — «🇿🇦 Гардероб в отпуске»: флаг страны поездки; дома — без него."""
    import util
    import vacation
    flag = (util.flag_from_cc(vacation.trip_cc(cid)) or "✈️") if vacation.active(cid) else ""
    look_data = {key: value for key, value in look_data.items() if key != "trip_flag"}  # вернулся домой — без флага
    city = str((store.get_settings(cid) or {}).get("city") or "").strip()  # «Alkmaar:» над вещами
    look_data = {**look_data, "city": city} if city else look_data
    return {**look_data, "trip_flag": flag} if flag else look_data


def _item_name(it):
    return it.get("name") if isinstance(it, dict) else it

def _save_cached_look(cid, item_ids, look_data):
    text, _ = _build_look_message(look_data)
    w = store.load_wardrobe(cid)
    store.set_wardrobe_daylook(cid, {
        "date": _day_key(),
        "version": w.get("_v", 0),
        "copy_validator_version": COPY_VALIDATOR_VERSION,
        "item_ids": list(item_ids or []),
        "look_data": look_data,
        "text": text,
    })
    try:
        import myday
        myday.reset_day_cache(cid)
    except Exception as e:
        _log.warning("wardrobe: myday cache reset failed: %s", e)


# ---------- главный экран раздела (панель состояния) ----------
def build_wardrobe_keyboard(cid=None):
    import vacation
    if cid is not None and vacation.active(cid):
        # В отпуске: «Другой образ» — новый образ дня из вещей чемодана по погоде поездки; без стилей и покупок.
        # «Мой чемодан» — синяя (telegram_runtime._BLUE_RE): чемодан поездки уже есть или соберётся под неё.
        return _kb([
            [("✨ Другой образ", "w_look")],
            [("🧳 Мой чемодан", "w_pack")],
            [("🎚️ Настроить шкаф", "w_closet"), ("#️⃣ Главная", "m_menu")],
        ])
    # Чемодан дома — в «Настройки → ✈️ Отпуск»; в Гардеробе он только в отпуске («Мой чемодан»).
    # «Новый образ» — весь образ заново (стандартного цвета). Кнопок отдельных вещей нет; старые w_sw_<n> из
    # истории чата по-прежнему меняют одну вещь.
    # «Пропустить» — красная, первой строкой: образ не подошёл — сразу новый (тот же w_look, что «Новый образ»).
    # «Пересобрать» (стандартного цвета, w_create; раньше «Другие образы») — экран-объяснение с поводами. «Пропустить»
    # нет; старая w_look из истории чата по-прежнему даёт новый образ.
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Пересобрать", callback_data="w_create")],
        *_kb([[("🎚️ Настроить шкаф", "w_closet"), ("#️⃣ Главная", "m_menu")]]).inline_keyboard,
    ])


# «Другие образы»: поводы — wardrobe_occasions (Каждый день, Работа, Прогулка, Встреча, Особый случай);
# повод меняет подбор вещей и стили, предпочтения не меняются (w_lookst_occ_<повод>).
OCCASIONS = tuple((key, wardrobe_occasions.PROFILES[key]["label"], wardrobe_occasions.PROFILES[key]["emoji"],
                   wardrobe_occasions.PROFILES[key]["styles"] or ()) for key in wardrobe_occasions.ORDER)


def occasion_styles(key):
    """Стили повода; «Каждый день» и неизвестный — None (стили из предпочтений). Старые ключи — через алиасы."""
    return wardrobe_occasions.styles(key)


def occasion_title(key) -> dict:
    """Повод → {"occasion": «Работа», "occasion_emoji": «💼», "occasion_key": «work»} для заголовка; неизвестный — {}."""
    return wardrobe_occasions.title(key)


def _closet_row():
    """«Настроить шкаф» — на каждом экране Гардероба над «Назад | Главная»."""
    return [InlineKeyboardButton("🎚️ Настроить шкаф", callback_data="w_closet")]


def occasion_kb():
    """Поводы «Пересобрать» в один столбец (w_lookst_occ_<повод>), «Настроить шкаф»; «Назад» — снова образ дня."""
    return InlineKeyboardMarkup([
        *([InlineKeyboardButton(label, callback_data=f"w_lookst_occ_{key}")] for key, label, _emoji, _styles in OCCASIONS),
        _closet_row(),
        nav_row("w_card"),
    ])


def occasion_look_kb(occasion, index=0, total=1):
    """Под пересобранным образом — «Настроить шкаф» и «Назад | Главная»: «Назад» — снова выбор повода (w_create), там и другой
    образ. Старые кнопки «Другой образ» (w_occ_p_<повод>_<n>) из истории чата работают."""
    return InlineKeyboardMarkup([_closet_row(), nav_row("w_create")])


_OCCASION_POOL = 12  # комплектов-кандидатов для «Других образов»
_STUDIO_KEY = "wardrobe_studio"  # профиль: {повод: {date, looks: [{ids, name, notes, about}], details}} — набор дня




def style_picker_kb():
    """Старая кнопка «Новый образ» из истории чата: те же две группы стиля."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Повседневный", callback_data="w_lookst_casual"),
         InlineKeyboardButton("Классический", callback_data="w_lookst_classic")],
        nav_row("w_card"),
    ])


def _cancel_wardrobe_input(cid):
    cid = str(cid)
    if str(store.pending_input.get(cid, "")).startswith("wardrobe_"):
        store.pending_input.pop(cid, None)
    store.wardrobe_add_queue.pop(cid, None)
    store.wardrobe_edit_item.pop(cid, None)


async def send_home(bot, cid, q=None, status=None):
    """Главный экран раздела «Гардероб» — сразу образ на сегодня. В отпуске с сохранённым чемоданом этой страны —
    образ на сегодня из плана поездки с листанием дней (wardrobe_suitcase.show_day)."""
    _cancel_wardrobe_input(cid)
    import wardrobe_suitcase
    if wardrobe_suitcase.trip_suitcase(cid):
        await wardrobe_suitcase.show_day(bot, cid, q=q, trip=True, status=status)
        return
    await send_looks(bot, cid, status=status, q=q)


class _WarmCacheStatus:
    """Минимальный status для фоновой сборки без Telegram-сообщений."""
    async def replace(self, _text, **_kwargs):
        return True


async def warm_home_cache(cid):
    """Собирает образ дня в кэш без отправки пользователю; в отпуске с чемоданом — план образов поездки."""
    import wardrobe_suitcase
    if wardrobe_suitcase.trip_suitcase(cid):
        return bool(await asyncio.to_thread(wardrobe_suitcase.plan, cid))
    if not _get_cached_look(cid):
        await send_looks(None, cid, status=_WarmCacheStatus())
    # Для пустого шкафа постоянная карточка не нужна; сам прогрев всё равно успешен.
    return bool(_get_cached_look(cid) or not store.wardrobe_to_text(store.load_wardrobe(cid)).strip())


_PRIORITY_BLOCK = (
    "ПОРЯДОК ВАЖНОСТИ рекомендаций (сверху вниз, при конфликте — компромисс, "
    "не ориентируйся только на температуру):\n"
    "1. Защита от дождя\n2. Комфорт по температуре\n3. Защита от ветра\n"
    "4. Соответствие стилю пользователя\n5. Не повторять недавние образы\n"
    "Порядок анализа погоды: осадки → температура → ветер → солнце/облачность.\n"
    "Практичность важнее красоты: не предлагай промокнуть ради образа.\n"
    "Примеры компромисса: +23 и дождь → футболка + лёгкая ветровка/дождевик; "
    "+18 и дождь → кофта + дождевик; +28 и дождь → футболка + дождевик (не толстовка); "
    "+12 и ветер → слои + ветровка/куртка."
)


def _resync_wardrobe_gaps(cid, w):
    """Снимает персистентные пробелы, которые уже закрыты вещами в шкафу (симметрично
    add_wardrobe_gap, который их только добавляет). Вызывается при каждой генерации
    образа — «пробел снова появляется при следующей проверке», если вещь удалена."""
    if not _has_rain_outerwear(w):
        return
    gaps = get_wardrobe_gaps(cid)
    kept = [g for g in gaps if g.get("item", "").lower() != "непромокаемая верхняя одежда"]
    if len(kept) != len(gaps):
        store.set_list(config.WARDROBE_GAPS_KEY, cid, kept)


def _build_weather_rules(cid, w, flags):
    """Формирует блок погодных правил для промпта и фиксирует пробелы гардероба.

    Возвращает (rules_text, gap_note). gap_note — честная фраза для ответа, если
    под погоду нужной одежды нет; иначе пустая строка.
    """
    _resync_wardrobe_gaps(cid, w)
    if not flags:
        return "", ""
    rules = []
    gap_note = ""
    has_rain_outer = _has_rain_outerwear(w)
    if flags["rain_daytime"]:
        if has_rain_outer:
            rules.append(
                "ДОЖДЬ: приоритет верхней одежды — дождевик > лёгкая непромокаемая ветровка > "
                "непромокаемая куртка (в прохладу) > обычная ветровка. Бери защиту от дождя из гардероба."
            )
        else:
            rules.append(
                "ДОЖДЬ ожидается, но в гардеробе НЕТ дождевика/ветровки/непромокаемой верхней одежды. "
                "Не выдумывай такие вещи — честно напиши, что подходящей защиты от дождя в шкафу нет."
            )
            gap_note = ("Сегодня пригодились бы дождевик или лёгкая ветровка. "
                        "В гардеробе таких вещей пока нет.")
            add_wardrobe_gap(cid, "непромокаемая верхняя одежда", "дождливая погода", priority=True)
    if flags["heavy_rain"]:
        rules.append(
            "ЛИВЕНЬ: предпочти непромокаемую обувь и кроссовки вместо замши, куртку с капюшоном/дождевик. "
            "Если таких вещей нет — предупреди пользователя."
        )
    if flags["strong_wind"]:
        rules.append(
            "СИЛЬНЫЙ ВЕТЕР: избегай лёгких льняных рубашек как верхнего слоя, очень свободных вещей и "
            "открытой обуви в прохладу; ветровка получает приоритет."
        )
    elif flags.get("wind_ms") is not None and flags["wind_ms"] >= WARDROBE_WIND_LAYER_MS:
        rules.append(
            "ВЕТЕР ОТ 6 М/С: если в гардеробе есть лёгкая ветровка, особенно чёрная, добавь её как "
            "практичный слой. Не называй ветер сильным, просто учти, что без лёгкой верхней одежды "
            "может быть некомфортно."
        )
    if flags["sunny"]:
        rules.append(
            "СОЛНЦЕ/ЖАРА: можно порекомендовать кепку, солнцезащитные очки, лёгкие натуральные ткани — "
            "ТОЛЬКО если они реально есть в гардеробе."
        )
    if not rules:
        return "", ""
    return _PRIORITY_BLOCK + "\n" + "\n".join(rules), gap_note


# ---------- генерация лука по погоде ----------
def _empty_wardrobe_screen():
    kb = _kb([
        [("✅ Добавить вещи", "w_fill")],
        [("#️⃣ Главная", "m_menu")],
    ])
    return wardrobe_ui.empty_wardrobe().text, kb


def has_wardrobe_items(cid) -> bool:
    return bool(store.wardrobe_to_text(store.load_wardrobe(cid)).strip())


_MISSING_NAMES = {"Верх": "футболка или рубашка", "Низ": "брюки или джинсы", "Обувь": "обувь"}


def _weather_reason(ctx) -> str:
    """«для дождя», «для мороза», «для жары», «для холода»; обычная погода — «на сегодняшнюю погоду»."""
    low = wardrobe_rules.feels_low(ctx)
    if ctx.get("has_rain"):
        return "для дождя"
    if low is not None and low <= wardrobe_rules.FROST_FEELS:
        return "для мороза"
    if ctx.get("hot"):
        return "для жары"
    if low is not None and low < 10:
        return "для холода"
    return "на сегодняшнюю погоду"


def missing_for_outfit(w, weather_ctx, occasion="") -> list:
    """Чего не хватает для образа: обязательные зоны (верх, низ, обувь), где после правил погоды не осталось вещей —
    «обувь для дождя» (вещи есть, но не по погоде) или «брюки или джинсы» (в шкафу их нет вовсе)."""
    from wardrobe_outfit import select_outfit_candidates
    candidates = select_outfit_candidates(w, weather_ctx, occasion)
    reason = _weather_reason(weather_ctx or {})
    missing = []
    for zone, name in _MISSING_NAMES.items():
        if candidates.get(zone):
            continue
        has_any = any((w.get("zones", {}).get(zone, {}) or {}).values())
        missing.append(f"{name} {reason}" if has_any else name)
    return missing


def _no_outfit_screen(result_kb, alternative=False, anchored=False, missing=None):
    if anchored:
        return (
            "С этой вещью полный образ пока не собрать: в шкафу не хватает подходящих к ней верха, низа или обуви.",
            result_kb,
        )
    if alternative:
        return (
            "Другого полноценного комплекта для этих условий сейчас нет.",
            result_kb,
        )
    title = f"<b>{ui_label('no_outfit', 'Не нашлось подходящего образа')}</b>\n\n"
    if missing:  # что именно: «Не хватает: обувь для дождя» (два и больше — пунктами)
        import html
        items = [html.escape(item) for item in missing]
        body = (f"<b>Не хватает:</b> {items[0]}" if len(items) == 1
                else "<b>Не хватает:</b>\n" + "\n".join(f"• {item}" for item in items))
        return title + body + "\n\n<i>Добавь в шкаф — и образ соберётся.</i>", result_kb
    # Обязательные вещи есть, но вместе не сочетаются (цвет, стиль, повод).
    return title + "Вещи в шкафу пока не складываются в цельный образ. Добавь ещё немного одежды.", result_kb


def _look_data(cid, w, best_sorted, weather_ctx, flags, selected_styles, previous_style_tip=None) -> dict:
    """Данные карточки образа: вещи, совет, строка о погоде, заголовок стиля, статистика шкафа."""
    fallback_tip = build_style_tip(
        best_sorted,
        weather_ctx,
        avoid_tips={previous_style_tip} if previous_style_tip else None,
    )
    real = weather_ctx.get("real") or weather_ctx
    # Шапка, перчатки, шарф или очки по погоде (с поправкой «Мёрзну / Жарко») — вещами из шкафа в списке, а не только
    # советом в строке о погоде.
    accessories = [{**item, "zone": zone} for zone, _sub, item in _flat_wardrobe_items(w) if zone == "Аксессуары"]
    bottoms = [{**item, "zone": zone} for zone, _sub, item in _flat_wardrobe_items(w) if zone == "Низ"]
    shown = [*best_sorted, *wardrobe_rules.weather_rain_pants(real, bottoms),  # сильный дождь — поверх брюк
             *(item for item in wardrobe_rules.weather_accessories(weather_ctx, accessories)
               if not any(item.get("name") == it.get("name") for it in best_sorted))]
    look_data = {
        "primary_style": choose_outfit_style(best_sorted, selected_styles),
        "items": [
            {"name": public_item_name(it), "zone": it.get("zone")}
            for it in shown
        ],
        "style_tip": fallback_tip,
        "how_to_wear": build_how_to_wear(best_sorted, fallback_tip),
        "weather_reason": wardrobe_rules.weather_reason(real, shown),
        "weather": weather_signature(weather_ctx, flags),
    }
    # Заголовок — группа стиля: нажатая кнопка, иначе стиль самого образа.
    groups = _settings.style_groups_of(selected_styles)
    look_data["style_group"] = (_settings.style_group_labels(groups)[0] if len(groups) == 1
                                else wardrobe_ui.outfit_group(look_data))
    look_data["stats"] = wardrobe_counts(w, weather_ctx)  # низ: чего нет под погоду / давно не надевал / «Твой шкаф · 36 вещей»
    return _with_trip_flag(cid, look_data)


def swap_choice(w, current, index, weather_ctx, history, prefs, styles, tried=()):
    """Замена одной вещи образа: та же зона, проходит погоду, без конфликтов с остальными вещами; из подходящих —
    лучший по оценке всего образа; уже показанные сегодня на этом месте (tried) — после остальных. Нет — None."""
    from wardrobe_outfit import outfit_conflicts, score_outfit, select_outfit_candidates
    old = current[index]
    rest = [item for number, item in enumerate(current) if number != index]
    pool = [item for item in (select_outfit_candidates(w, weather_ctx).get(old.get("zone")) or [])
            if item.get("id") != old.get("id") and not outfit_conflicts([*rest, item])]
    if not pool:
        return None
    tried = set(tried)
    return max(pool, key=lambda item: (item.get("id") not in tried,
                                       score_outfit([*rest, item], weather_ctx, history, prefs, styles)))


async def swap_item(bot, cid, index, q=None):
    """Кнопка вещи под образом («Футболка»): эта вещь меняется на другую, остальной образ — тот же; в том же
    сообщении. Другой подходящей нет — короткий ответ на кнопке, образ не меняется."""
    cached = _get_cached_look(cid)
    w = store.load_wardrobe(cid)
    by_id = {item.get("id"): {**item, "zone": zone} for zone, _sub, item in _flat_wardrobe_items(w)}
    current = [by_id[item_id] for item_id in (cached or {}).get("item_ids") or [] if item_id in by_id]
    if not cached or not 0 <= index < len(current):
        await send_looks(bot, cid, q=q)
        return
    weather_ctx, flags = await asyncio.to_thread(_wear_weather, store.get_settings(cid), cid)
    styles = _settings.wardrobe_styles(cid)
    tried = (cached.get("swapped") or {}).get(str(current[index].get("zone")), [])
    new = await asyncio.to_thread(swap_choice, w, current, index, weather_ctx, store.get_wardrobe_history(cid),
                                  _settings.wardrobe_prefs_context(cid), styles, tried)
    if new is None:
        import ack
        await ack.notice(bot, cid, "Другой подходящей вещи под эту погоду нет.")
        return
    best_sorted = sorted([*current[:index], new, *current[index + 1:]], key=outfit_display_order)
    look_data = _look_data(cid, w, best_sorted, weather_ctx, flags, styles)
    item_ids = [item.get("id") for item in best_sorted]
    zone = str(current[index].get("zone"))
    swapped = {**(cached.get("swapped") or {})}
    swapped[zone] = [*swapped.get(zone, []), current[index].get("id")]
    _save_cached_look(cid, item_ids, look_data=look_data)
    saved = store.get_wardrobe_daylook(cid)
    if isinstance(saved, dict):
        store.set_wardrobe_daylook(cid, {**saved, "swapped": swapped})
    text, entities = _build_look_message(look_data)
    store.last_answer[str(cid)] = text
    kb = build_wardrobe_keyboard(cid)
    if q is not None:
        try:
            await q.message.edit_text(text, entities=entities, reply_markup=kb, disable_web_page_preview=True)
            return
        except Exception:
            _log.debug("wardrobe: swap edit failed", exc_info=True)
    await bot.send_message(chat_id=cid, text=text, entities=entities, reply_markup=kb, disable_web_page_preview=True)


def _studio_saved(cid, occasion):
    """Набор «Других образов» повода на сегодня из профиля; нет или вчерашний — None."""
    entry = ((store.get_profile(cid) or {}).get(_STUDIO_KEY) or {}).get(occasion) or {}
    return entry if entry.get("date") == _day_key() and entry.get("looks") else None


async def _build_studio(cid, occasion):
    """Набор «Других образов» на день: до шести образов разного настроения (wardrobe_occasions.studio_sequence), на
    каждый — подпись гаммы и одно предложение о стиле с идеей для гардероба (AI одним запросом, проверка — правила
    кода), общие «Детали образа». Сохраняется в профиле; образов нет — None."""
    w = await migrate_item_attrs(cid, store.load_wardrobe(cid))
    import wardrobe_suitcase
    w = wardrobe_suitcase.packed_wardrobe(cid, w)
    weather_ctx, _flags = await asyncio.to_thread(_wear_weather, store.get_settings(cid), cid)
    style_block = _settings.wardrobe_prefs_context(cid)
    selected_styles = occasion_styles(occasion) or _settings.wardrobe_styles(cid)
    history = store.get_wardrobe_history(cid)
    day_ids = (_get_cached_look(cid) or {}).get("item_ids") or []
    # Кандидатов вдвое больше, чем для образа дня: образам есть из чего быть по-настоящему разными.
    # Перебор сочетаний — CPU: в потоке, чтобы кнопки других не ждали.
    outfits = await asyncio.to_thread(
        top_outfits, w, weather_ctx, history, style_block, selected_styles=selected_styles, occasion=occasion,
        previous_item_ids=day_ids if occasion == "daily" else None, limit=_OCCASION_POOL)
    if not outfits and occasion == "daily" and day_ids:
        outfits = await asyncio.to_thread(
            top_outfits, w, weather_ctx, history, style_block, selected_styles=selected_styles, occasion=occasion,
            limit=_OCCASION_POOL)
    if not outfits:
        return None
    looks = wardrobe_occasions.studio_sequence(outfits[0], outfits)
    names = wardrobe_occasions.studio_names(looks)  # одно настроение на набор не повторяется
    closet = [{**item, "zone": zone} for zone, _sub, item in _flat_wardrobe_items(w)]
    texts = await asyncio.to_thread(
        wardrobe_stylist.describe_studio, looks, names, weather_ctx, selected_styles, style_block, occasion, closet,
        wardrobe_stylist.INTERACTIVE_BUDGET_S + 2) or {}
    about = list(texts.get("about") or [""] * len(looks))
    notes = wardrobe_occasions.checked_notes({"accessories": texts.get("accessories", "")}, w, occasion,
                                             weather_ctx.get("real") or weather_ctx)
    entry = {"date": _day_key(), "details": notes.get("accessories", ""),
             "looks": [{"ids": [item.get("id") for item in look], "name": name,
                        "notes": wardrobe_occasions.gamut_notes(look),
                        "about": wardrobe_occasions.checked_look_about(about[index] if index < len(about) else "",
                                                                       name, w, occasion)}
                       for index, (look, name) in enumerate(zip(looks, names))]}
    store.mutate_profile(cid, lambda profile: (
        {**profile, _STUDIO_KEY: {**(profile.get(_STUDIO_KEY) or {}), occasion: entry}}, None))
    return entry


def _studio_next(cid, occasion) -> int:
    """Номер образа повода для этого входа и сдвиг счётчика на следующий (в наборе дня в профиле)."""
    def mutate(profile):
        studio = dict(profile.get(_STUDIO_KEY) or {})
        entry = dict(studio.get(occasion) or {})
        index = int(entry.get("next") or 0)
        studio[occasion] = {**entry, "next": index + 1}
        return {**profile, _STUDIO_KEY: studio}, index
    return store.mutate_profile(cid, mutate) or 0


def _studio_page(cid, occasion, entry, index):
    """(сообщение, кнопки) образа index набора: вещи — по id из шкафа, образ с удалённой вещью пропускается."""
    by_id = {item.get("id"): {**item, "zone": zone} for zone, _sub, item in _flat_wardrobe_items(store.load_wardrobe(cid))}
    looks = [look for look in entry.get("looks") or () if look.get("ids") and all(i in by_id for i in look["ids"])]
    if not looks:
        return None, None
    index %= len(looks)
    look = looks[index]
    items = [{"name": public_item_name(by_id[i]), "zone": by_id[i].get("zone")}
             for i in sorted(look["ids"], key=lambda i: outfit_display_order(by_id[i]))]
    msg = wardrobe_ui.outfit_studio_screen(occasion_title(occasion), {**look, "items": items}, entry.get("details", ""))
    return msg, occasion_look_kb(occasion, index, len(looks))


async def send_occasion_intro(bot, cid, q=None):
    """«Пересобрать» (w_create): экран целиком меняется на объяснение и поводы (occasion_kb); «Назад» (w_card) —
    снова образ дня на этом месте. Править не вышло — тот же экран новым сообщением."""
    forgotten = ((_get_cached_look(cid) or {}).get("look_data") or {}).get("stats", {}).get("forgotten")
    msg = wardrobe_ui.occasion_intro_screen(forgotten)  # «Давно не было в образах» — здесь, не на образе дня
    kb = occasion_kb()
    message = getattr(q, "message", None)
    if message is not None:
        try:
            await message.edit_text(msg.text, entities=msg.entities, reply_markup=kb)
            return
        except Exception:
            _log.debug("wardrobe: occasion intro not edited", exc_info=True)
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=kb)


async def send_occasion(bot, cid, occasion, status=None, q=None):
    """«Пересобрать» → повод: экран «💼 Гардероб · Работа» — один образ, «✨ Другой образ» — следующий того же повода;
    набор дня собирается один раз (_build_studio), повторный вход — из профиля. Образ дня не меняется: он остаётся
    своим экраном. Экран-объяснение «Пересобрать» заменяется образом повода на месте."""
    occasion = wardrobe_occasions.key(occasion) or "daily"
    if not store.wardrobe_to_text(store.load_wardrobe(cid)).strip():
        empty_text, empty_kb = _empty_wardrobe_screen()
        await bot.send_message(chat_id=cid, text=empty_text, parse_mode="HTML", reply_markup=empty_kb)
        return
    entry = _studio_saved(cid, occasion)
    entry = entry or await _build_studio(cid, occasion)
    # Повторный выбор того же повода — следующий образ набора по кругу, а не всегда первый.
    msg, kb = _studio_page(cid, occasion, entry, _studio_next(cid, occasion)) if entry else (None, None)
    if msg is None:
        kb = occasion_look_kb(occasion)
        w = await migrate_item_attrs(cid, store.load_wardrobe(cid))
        import wardrobe_suitcase
        w = wardrobe_suitcase.packed_wardrobe(cid, w)
        weather_ctx, _flags = await asyncio.to_thread(_wear_weather, store.get_settings(cid), cid)
        text, _kb_unused = _no_outfit_screen(kb, missing=missing_for_outfit(w, weather_ctx, occasion))
        if status is not None:
            await status.replace(text, parse_mode="HTML", reply_markup=kb)
        else:
            await bot.send_message(chat_id=cid, text=text, parse_mode="HTML", reply_markup=kb)
        return
    store.last_source[str(cid)] = "Гардероб · Пересобрать"
    store.last_answer[str(cid)] = msg.text
    if status is not None:
        await status.replace(msg.text, entities=msg.entities, reply_markup=kb, disable_web_page_preview=True)
    else:
        await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=kb,
                               disable_web_page_preview=True)


async def studio_page(bot, cid, data, q=None):
    """Листание «Других образов» (w_occ_p_<повод>_<n>): тот же экран на месте, образ n из набора дня, без AI; набора
    нет (новый день, перезапуск) — собираем."""
    occasion_part, _sep, number = data[len("w_occ_p_"):].rpartition("_")
    occasion = wardrobe_occasions.key(occasion_part) or "daily"
    entry = _studio_saved(cid, occasion) or await _build_studio(cid, occasion)
    msg, kb = _studio_page(cid, occasion, entry, int(number) if number.isdigit() else 0) if entry else (None, None)
    if msg is None:
        await send_home(bot, cid, q=q)
        return
    try:
        await q.message.edit_text(msg.text, entities=msg.entities, reply_markup=kb, disable_web_page_preview=True)
    except Exception:
        await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=kb,
                               disable_web_page_preview=True)


async def send_looks(bot, cid, status=None, kb=None, previous_item_ids=None,
                     previous_style_tip=None, previous_weather_intro=None,
                     previous_style=None, q=None, silent=False,
                     style=None, anchor_id=None):
    result_kb = kb or build_wardrobe_keyboard(cid)
    cached = None if previous_item_ids or anchor_id else _get_cached_look(cid)
    weather_now = (None, None)
    if cached:
        # Погода поменялась (дождь, ветер, холод) или образ собран без неё — пересобираем.
        weather_now = await asyncio.to_thread(_wear_weather, store.get_settings(cid), cid)
        current = weather_signature(*weather_now)
        saved = (cached.get("look_data") or {}).get("weather")
        if current is not None and current != saved:
            cached = None
    if cached:
        if silent:
            return
        cached_names = [_item_name(it) for it in (cached.get("look_data") or {}).get("items", [])]
        store.last_source[str(cid)] = "Гардероб · Образ"
        store.last_answer[str(cid)] = cached.get("text", "")
        store.last_look[str(cid)] = ", ".join(str(it) for it in cached_names)[:120]
        original_look_data = cached.get("look_data", {})
        look_data = dict(original_look_data)
        if "zones" not in (look_data.get("stats") or {}):  # образ, сохранённый до строки «категория дня»
            old = look_data.get("stats") or {}
            look_data = {**look_data, "stats": {**wardrobe_counts(store.load_wardrobe(cid)),
                                                **{key: old[key] for key in ("gap", "forgotten") if key in old}}}
        if not look_data.get("weather_reason") and weather_now[1] is not None:
            # Образ собран раньше, чем строка о погоде стала обязательной: дописываем её сверху.
            reason = wardrobe_rules.weather_reason(weather_now[0].get("real") or weather_now[0],
                                                   look_data.get("items") or [])
            look_data = {**look_data, "weather_reason": reason} if reason else look_data
        look_data = _with_trip_flag(cid, look_data)
        text, entities = _build_look_message(look_data)
        store.last_answer[str(cid)] = text
        if look_data != original_look_data:
            cached["look_data"] = look_data
            cached["text"] = text
            store.set_wardrobe_daylook(cid, cached)
        if kb is None:
            result_kb = build_wardrobe_keyboard(cid)
        if status is not None:
            await status.replace(
                text, entities=entities, reply_markup=result_kb,
                disable_web_page_preview=True,
            )
        elif q is not None:
            try:
                await q.message.edit_text(
                    text, entities=entities, reply_markup=result_kb,
                    disable_web_page_preview=True,
                )
            except Exception:
                await bot.send_message(
                    chat_id=cid, text=text, entities=entities, reply_markup=result_kb,
                    disable_web_page_preview=True,
                )
        else:
            await bot.send_message(
                chat_id=cid, text=text, entities=entities, reply_markup=result_kb,
                disable_web_page_preview=True,
            )
        return
    w = store.load_wardrobe(cid)
    if not store.wardrobe_to_text(w).strip():
        if silent:
            return
        empty_text, empty_kb = _empty_wardrobe_screen()
        if status is not None:
            await status.replace(empty_text, parse_mode="HTML", reply_markup=empty_kb)
        elif q is not None:
            try:
                await q.message.edit_text(empty_text, parse_mode="HTML", reply_markup=empty_kb)
            except Exception:
                await bot.send_message(chat_id=cid, text=empty_text, parse_mode="HTML", reply_markup=empty_kb)
        else:
            await bot.send_message(chat_id=cid, text=empty_text, parse_mode="HTML", reply_markup=empty_kb)
        return
    s = store.get_settings(cid)
    if status is None and not silent:
        if q is not None:
            status = await util.StatusManager.start_inline(
                q,
                bot=bot,
                cid=cid,
                stages=util.StatusManager.TOPIC_STAGES["wardrobe"],
                preserve_message=True,
            )
        else:
            status = await util.StatusManager.start(
                bot, cid, message=None, stages=util.StatusManager.TOPIC_STAGES["wardrobe"])
    weather_ctx, flags = await asyncio.to_thread(_wear_weather, s, cid)
    _rules, gap_note = _build_weather_rules(cid, w, flags)

    w = await migrate_item_attrs(cid, w)
    import wardrobe_suitcase
    w = wardrobe_suitcase.packed_wardrobe(cid, w)  # в отпуске — только вещи из чемодана, если он собран
    style_block = _settings.wardrobe_prefs_context(cid)
    # style — разовый выбор группы («Повседневный / Классический») или старого стиля; предпочтения не меняются.
    selected_styles = (list(style) if isinstance(style, (list, tuple)) else [style]) if style \
        else _settings.wardrobe_styles(cid)
    if not style and previous_item_ids and len(selected_styles) > 1 and previous_style in selected_styles:
        next_index = (selected_styles.index(previous_style) + 1) % len(selected_styles)
        selected_styles = [selected_styles[next_index]]
    wardrobe_history = store.get_wardrobe_history(cid)
    outfits = await asyncio.to_thread(  # перебор сочетаний — CPU, не в event loop
        top_outfits,
        w, weather_ctx, wardrobe_history, style_block,
        previous_item_ids=previous_item_ids,
        selected_styles=selected_styles,
        anchor_id=anchor_id,
    )
    if not outfits:
        if silent:
            return
        no_text, no_kb = _no_outfit_screen(
            result_kb, alternative=bool(previous_item_ids), anchored=bool(anchor_id),
            missing=missing_for_outfit(w, weather_ctx))
        if status is not None:
            await status.replace(no_text, parse_mode="HTML", reply_markup=no_kb)
        else:
            await bot.send_message(chat_id=cid, text=no_text, parse_mode="HTML", reply_markup=no_kb)
        return

    # ИИ-стилист выбирает из уже проверенных кодом комплектов; без ИИ — лучший по коду.
    if not anchor_id:
        outfits = fresh_outfits(outfits, wardrobe_history)
    # «Новый образ» (есть прежний образ) — лучший свежий комплект по оценке кода, без ИИ: стилист выбирает только
    # образ дня (утренний прогрев, смена погоды, первое открытие, «Собрать образ»).
    pick = None
    if not previous_item_ids:
        # Пользователь ждёт экран (открыл Гардероб, погода сменилась) — тренды только из кэша, стилист не дольше
        # INTERACTIVE_BUDGET_S; ночной прогрев ждёт ИИ дольше и обновляет тренды.
        interactive = bot is not None and not silent and not isinstance(status, _WarmCacheStatus)
        trends = await asyncio.to_thread(wardrobe_stylist.weekly_trends, tuple(selected_styles), None,
                                         not interactive)
        pick = await asyncio.to_thread(
            wardrobe_stylist.choose, outfits, weather_ctx, selected_styles, style_block, trends,
            wardrobe_stylist.INTERACTIVE_BUDGET_S if interactive else 20)
    best = outfits[pick["index"]] if pick else outfits[0]
    best_sorted = sorted(best, key=outfit_display_order)
    item_ids = [it.get("id") for it in best_sorted]
    look_data = _look_data(cid, w, best_sorted, weather_ctx, flags, selected_styles, previous_style_tip)
    text, entities = _build_look_message(look_data)
    # Порядок важен: save_outfit_feedback мутирует гардероб (use_count/last_used) и
    # бампает версию через mutate_wardrobe — кэш дня должен сохраняться ПОСЛЕ, иначе
    # он окажется привязан к устаревшей версии и станет невалидным сразу же.
    save_outfit_feedback(cid, item_ids, weather_ctx.get("tags", []))
    _save_cached_look(cid, item_ids, look_data=look_data)
    if kb is None:  # кнопки вещей — по только что сохранённому образу
        result_kb = build_wardrobe_keyboard(cid)
    store.recent_looks[str(cid)] = (store.recent_looks.get(str(cid), []) + [", ".join(it.get("name", "") for it in best_sorted)[:80]])[-3:]
    store.last_look[str(cid)] = ", ".join(it.get("name", "") for it in best_sorted)[:120]
    store.last_source[str(cid)] = "Гардероб · Образ"
    store.last_answer[str(cid)] = text
    if silent:
        return
    if status:
        await status.replace(
            text, entities=entities, reply_markup=result_kb,
            disable_web_page_preview=True,
        )
    else:
        await bot.send_message(
            chat_id=cid, text=text, entities=entities, reply_markup=result_kb,
            disable_web_page_preview=True,
        )
# Extracted to wardrobe_management.py: def get_wardrobe_gaps.

_ZONES_DESC = "; ".join(f"{z}: {', '.join(subs)}" for z, subs in ZONE_SUBCATS.items()
                        if z in CLOTHING_ZONES)


# Extracted to wardrobe_management.py: def _local_text_item.

ZONE_SLUG = {"Верх": "top", "Кофты": "sw", "Низ": "bot", "Верхняя одежда": "out",
             "Обувь": "shoe", "Аксессуары": "acc", "Другое": "oth"}
ZONE_BY_SLUG = {slug: zone for zone, slug in ZONE_SLUG.items()}


async def send_wardrobe_zones(bot, cid, q=None):
    """«Мой шкаф»: заголовок с числом вещей и кнопки категорий."""
    _cancel_wardrobe_input(cid)
    w = store.load_wardrobe(cid)
    total, counts = wardrobe_stats(w)
    rows = [[InlineKeyboardButton("✅ Добавить вещь", callback_data="w_add")],
            # Синяя, над «Назад | Главная» (telegram_runtime._PREFS_RE): стиль и «Рубашка поверх футболки».
            [InlineKeyboardButton("📝 Выбрать предпочтения", callback_data="set_pref_style")],
            # Вещь из магазина: фото, ссылка или описание → «подходит / похожая уже есть / не подходит». Зелёная, под
            # «Добавить вещь» (действие — telegram_runtime._CHECK_RE).
            [InlineKeyboardButton("🛍️ Надо ли оно мне?", callback_data="w_fitask")]]
    for zone in CLOSET_ZONE_ORDER:
        count = counts.get(zone, 0)
        if not count:  # пустая категория не показывается: добавить вещь — кнопкой сверху
            continue
        rows.append([InlineKeyboardButton(
            f"{public_zone_name(zone)} · {count}",
            callback_data=f"w_cat_{ZONE_SLUG[zone]}",
        )])
    rows.append(nav_row("m_wardrobe"))
    msg = wardrobe_ui.wardrobe_home_screen(total)
    kb = InlineKeyboardMarkup(rows)
    # Экран шкафа служебный. Отправляем его отдельно, чтобы карточка образа,
    # из которой пользователь пришёл, осталась в истории как полезный результат.
    await bot.send_message(
        chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=kb, transient=True)


async def send_category(bot, cid, zone_slug, page=0, q=None):
    zone = ZONE_BY_SLUG.get(zone_slug)
    if not zone:
        await send_wardrobe_zones(bot, cid, q=q)
        return
    items = [item for item_zone, _subcat, item in _flat_wardrobe_items(store.load_wardrobe(cid))
             if item_zone == zone]
    # Что давно не было в образах — первым: не было за последние образы истории, затем самые давние.
    last_look = {}
    for entry in store.get_wardrobe_history(cid):
        for item_id in entry.get("item_ids") or []:
            last_look[item_id] = max(last_look.get(item_id, ""), str(entry.get("date") or ""))
    items = [item for _index, item in sorted(enumerate(items), key=lambda pair: (
        last_look.get(pair[1].get("id"), ""), pair[0]))]
    total = len(items)
    pages = max(1, (total + WARDROBE_CATEGORY_PAGE_SIZE - 1) // WARDROBE_CATEGORY_PAGE_SIZE)
    page = max(0, min(int(page), pages - 1))
    chunk = items[
        page * WARDROBE_CATEGORY_PAGE_SIZE:(page + 1) * WARDROBE_CATEGORY_PAGE_SIZE
    ]
    msg = wardrobe_ui.category_screen(public_zone_name(zone), chunk, total=total)
    rows = [[InlineKeyboardButton("✅ Добавить вещь", callback_data="w_add")]]
    rows.extend([[InlineKeyboardButton(str(item.get("name") or "Вещь")[:48], callback_data=f"w_item_{item.get('id')}")]
                 for item in chunk])
    if pages > 1:
        rows.append([
            InlineKeyboardButton("◀️", callback_data=f"w_cat_{zone_slug}_{(page - 1) % pages}"),
            InlineKeyboardButton(f"{page + 1}/{pages}", callback_data="noop"),
            InlineKeyboardButton("▶️", callback_data=f"w_cat_{zone_slug}_{(page + 1) % pages}"),
        ])
    rows.append(nav_row("w_closet"))
    kb = InlineKeyboardMarkup(rows)
    await rich_delivery.show(bot, cid, msg, reply_markup=kb, query=q)


def _oversize_toggle_fits(zone, item) -> bool:
    """Переключатель «Оверсайз» — у верха, кроме рубашек (их посадка на правило не влияет)."""
    import wardrobe_outfit
    item = {**(item or {}), "zone": zone}
    return zone == "Верх" and wardrobe_outfit.outfit_role(item) == "base_top" and "рубаш" not in (
        f"{item.get('name') or ''} {item.get('subcategory') or ''}".casefold())


def toggle_oversize(cid, item_id) -> bool:
    """«Оверсайз» в карточке: посадка «оверсайз» ставится или снимается; образ дня пересобирается."""
    import wardrobe_outfit
    zone, subcat, item = _find_item(cid, item_id)
    if not item:
        return False
    if wardrobe_outfit.is_oversized({"fit": item.get("fit")}):
        fit = ""
    elif wardrobe_outfit.is_oversized({"name": item.get("name")}):
        return False  # «оверсайз» в названии — снимается через «Изменить»
    else:
        fit = "оверсайз"
    changed = {"ok": False}

    def mutate(w):  # на месте: вещь не переезжает в конец категории
        for _zone, subcats in (w.get("zones") or {}).items():
            for items in subcats.values():
                for stored in items:
                    if stored.get("id") == item_id:
                        stored["fit"] = fit
                        changed["ok"] = True
                        return

    store.mutate_wardrobe(cid, mutate)
    ok = changed["ok"]
    if ok:
        store.clear_wardrobe_daylook(cid)
    return ok


def item_rating(cid, item, today=None) -> dict:
    """Для карточки вещи: для какой погоды (wardrobe_rules.weather_status), сколько раз её советовали в образе дня за
    ROTATION_DAYS и сколько дней назад последний раз (по истории образов и last_used)."""
    from datetime import date as _date, timedelta as _timedelta
    import wardrobe_outfit
    today = today or _date.fromisoformat(_day_key())
    since = (today - _timedelta(days=wardrobe_outfit.ROTATION_DAYS)).isoformat()
    history = store.get_wardrobe_history(cid)
    shown = wardrobe_outfit.recommendation_counts(history, since).get(item.get("id"), 0)
    dates = [str(entry.get("date") or "") for entry in history if item.get("id") in (entry.get("item_ids") or ())]
    last = max([*dates, str(item.get("last_used") or "")], default="")
    try:
        last_days = (today - _date.fromisoformat(last[:10])).days if last else None
    except ValueError:
        last_days = None
    return {"weather": wardrobe_rules.weather_status(item), "shown": shown, "last_days": last_days,
            "temperature": wardrobe_rules.temperature_mode(item),
            "worn": max(int(item.get("use_count") or 0), shown)}


async def send_item_card(bot, cid, item_id, q=None):
    _cancel_wardrobe_input(cid)
    zone, _subcat, item = _find_item(cid, item_id)
    if not item:
        await bot.send_message(chat_id=cid, text="Этой вещи уже нет в шкафу.", reply_markup=closet_kb())
        return
    msg = wardrobe_ui.item_card(item, **item_rating(cid, {**item, "zone": zone}))
    zone_slug = ZONE_SLUG.get(zone, "oth")
    rows = [
        [(delete_label("Удалить"), f"w_delete_{item_id}")],
        [("Хочу надеть", f"w_wear_{item_id}")],  # что из шкафа подходит к этой вещи
    ]
    if _oversize_toggle_fits(zone, item):  # футболка, лонгслив, поло: «Оверсайз» — носить отдельно, без рубашки
        import wardrobe_outfit
        rows.append([(("✅ " if wardrobe_outfit.is_oversized(item) else "□ ") + "Оверсайз", f"w_ovs_{item_id}")])
    kb = _kb([*rows, [("⬅️ Назад", f"w_cat_{zone_slug}"), ("#️⃣ Главная", "m_menu")]])
    # «Изменить» — экран кнопок: температура, дождь, ветер, стиль; синяя, прямо над «Назад | Главная».
    edit = [InlineKeyboardButton("✏️ Изменить", callback_data=f"w_edit_{item_id}", api_kwargs={"style": "primary"})]
    kb = InlineKeyboardMarkup([*kb.inline_keyboard[:-1], edit, kb.inline_keyboard[-1]])
    await rich_delivery.show(bot, cid, msg, reply_markup=kb, query=q)


# «Изменить» вещь кнопками: ключ → подпись и диапазон °C (как в wardrobe_rules.temperature_mode).
EDIT_TEMPS = (("cold", "Холод", -15, 5), ("cool", "Прохладно", 5, 15), ("warm", "Тепло", 15, 30))
EDIT_STYLES = (("casual", "Повседневный", "Casual"), ("smart", "Смарт-кэжуал", "Smart casual"),
               ("classic", "Классический", "Formal"), ("sport", "Спортивный", "Sport"),
               ("street", "Городской", "Streetwear"))
_TEMP_LABELS = {"холод": "cold", "прохладно": "cool", "тепло": "warm"}


def _item_temps(item) -> set:
    return {_TEMP_LABELS[part.strip()] for part in wardrobe_rules.temperature_mode(item).split("·")
            if part.strip() in _TEMP_LABELS}


def _item_styles(item) -> list:
    """Стили вещи как ключи EDIT_STYLES; незнакомые (винтажный, вечерний…) — как есть."""
    out = []
    for part in str(item.get("style") or "").replace(",", "/").split("/"):
        word = wardrobe_ui.style_word(part)
        key = next((key for key, label, _value in EDIT_STYLES if label.casefold() == word), part.strip())
        if key and key not in out:
            out.append(key)
    return out


def _edited(item, kind, value) -> dict:
    """Новое значение вещи после нажатия переключателя в «Изменить»; пустой выбор температуры не допускается."""
    item = dict(item)
    if kind == "t":
        chosen = _item_temps(item) ^ {value}
        if not chosen:
            return item
        spans = [(low, high) for key, _label, low, high in EDIT_TEMPS if key in chosen]
        item["temp_range"] = [min(low for low, _ in spans), max(high for _, high in spans)]
        item["warmth"] = ("тёплые" if "cold" in chosen and "warm" not in chosen
                          else "лёгкие" if chosen == {"warm"} else "обычные")
    elif kind == "r":
        item["rain_ok"] = not item.get("rain_ok")
    elif kind == "w":
        item["wind_ok"] = not item.get("wind_ok")
    elif kind == "s":
        styles = _item_styles(item)
        styles = [key for key in styles if key != value] if value in styles else [*styles, value]
        names = {key: name for key, _label, name in EDIT_STYLES}
        item["style"] = " / ".join(names.get(key, key) for key in styles)
    return item


def edit_item_attr(cid, item_id, kind, value="") -> bool:
    """Переключатель в «Изменить» (t — температура, r — дождь, w — ветер, s — стиль) — сразу в шкаф."""
    changed = {"ok": False}

    def _mut(w):
        for _zone, _sub, item in _flat_wardrobe_items(w):
            if item.get("id") == item_id:
                item.update(_edited(item, kind, value))
                changed["ok"] = True
                return

    store.mutate_wardrobe(cid, _mut)
    return changed["ok"]


def item_edit_kb(item_id, item) -> InlineKeyboardMarkup:
    """Кнопки «Изменить»: температура, дождь и ветер, стиль — переключатели ✅/□; «Описать заново» — текстом."""
    temps, styles = _item_temps(item), _item_styles(item)

    def mark(on, label):
        return ("✅ " if on else "□ ") + label

    rows = [[(mark(key in temps, label), f"w_et_{key}_{item_id}") for key, label, _low, _high in EDIT_TEMPS],
            [(mark(item.get("rain_ok"), "От дождя"), f"w_er_{item_id}"),
             (mark(item.get("wind_ok"), "От ветра"), f"w_ew_{item_id}")]]
    buttons = [(mark(key in styles, label), f"w_es_{key}_{item_id}") for key, label, _name in EDIT_STYLES]
    rows += [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
    rows.append([("Описать заново", f"w_etx_{item_id}")])
    rows.append([("⬅️ Назад", f"w_item_{item_id}"), ("#️⃣ Главная", "m_menu")])
    return _kb(rows)


async def send_item_edit(bot, cid, item_id, q=None):
    """«Изменить» вещь: карточка как есть и кнопки-переключатели — нажатие сразу сохраняется, экран обновляется."""
    _cancel_wardrobe_input(cid)
    zone, _subcat, item = _find_item(cid, item_id)
    if not item:
        await send_wardrobe_zones(bot, cid, q=q)
        return
    msg = wardrobe_ui.item_edit_screen(item, **item_rating(cid, {**item, "zone": zone}))
    await rich_delivery.show(bot, cid, msg, reply_markup=item_edit_kb(item_id, item), query=q)


_WEAR_WITH_LIMIT = {"Верх": 2, "Кофты": 1, "Низ": 2, "Обувь": 2, "Верхняя одежда": 1}  # вещей зоны в «Хочу надеть»
_MILD_DAY = {"tmax": 15, "tmin": 10, "feels_min": 10, "feels_max": 15}  # под погоду не собралось — обычный день


def _anchor_combos(w, item_id, weather_ctx, history=(), prefs="", styles=()) -> list:
    """Комплекты с вещью (top_outfits с anchor_id — те же правила сочетаний, слоёв и «худи не поверх рубашки») под
    погоду; не собралось — под обычный день."""
    return (top_outfits(w, weather_ctx, list(history), prefs, selected_styles=list(styles), limit=12, anchor_id=item_id)
            or top_outfits(w, _MILD_DAY, list(history), prefs, selected_styles=list(styles), limit=12,
                           anchor_id=item_id))


def wear_with(w, item_id, weather_ctx, history=(), prefs="", styles=(), combos=None) -> list:
    """Вещи шкафа, которые лучше всего сочетаются с этой: из комплектов с ней (_anchor_combos) — чем выше комплект, тем
    больше вес; по зонам в порядке образа, до _WEAR_WITH_LIMIT в зоне."""
    combos = _anchor_combos(w, item_id, weather_ctx, history, prefs, styles) if combos is None else combos
    zones = {item.get("id"): zone for zone, _sub, item in _flat_wardrobe_items(w)}
    weight, found = {}, {}
    for rank, combo in enumerate(combos):
        for item in combo:
            if item.get("id") != item_id:
                weight[item.get("id")] = weight.get(item.get("id"), 0) + len(combos) - rank
                found[item.get("id")] = {**item, "zone": item.get("zone") or zones.get(item.get("id"), "")}
    picked, per_zone = [], {}
    for item_key in sorted(found, key=lambda key: -weight[key]):
        item = found[item_key]
        zone = str(item.get("zone") or "")
        if per_zone.get(zone, 0) < _WEAR_WITH_LIMIT.get(zone, 1):
            per_zone[zone] = per_zone.get(zone, 0) + 1
            picked.append(item)
    return sorted(picked, key=outfit_display_order)


def similar_items(w, item) -> list:
    """Похожие вещи в шкафу: та же подкатегория и тот же основной цвет (по основе слова)."""
    def color_stem(value):
        word = (re.findall(r"[а-яё]+", str((value.get("color") or value.get("name") or "")).casefold()) or [""])[0]
        return word[:4]
    stem = color_stem(item)
    return [other for zone, subcategory, other in _flat_wardrobe_items(w)
            if zone == item.get("zone") and subcategory == item.get("subcategory") and stem
            and color_stem(other) == stem]


_CONFLICT_ZONES = (("Обувь", "Не подходит ни к одной твоей паре обуви"), ("Низ", "Не подходит ни к одним твоим брюкам"),
                   ("Верх", "Не подходит ни к одному твоему верху"))


def _in_phrase(name) -> str:
    """«Оливковые брюки» → «оливковым брюкам» — для «зайдёт к …» (грубо, по окончаниям; не узнали — как есть)."""
    words = wardrobe_ui._lower_first(_clean_text(name)).split()
    out = []
    for word in words[:3]:
        for ending, dative in (("ые", "ым"), ("ие", "им"), ("ая", "ой"), ("яя", "ей"), ("ое", "ому"), ("ий", "ему"),
                               ("ый", "ому"), ("ки", "кам"), ("ны", "нам"), ("сы", "сам"), ("ка", "ке"), ("ля", "ле")):
            if word.endswith(ending):
                word = word[:-len(ending)] + dative
                break
        out.append(word)
    return " ".join(out)


def fit_check(w, item) -> dict:
    """«Надо ли оно мне?» без AI: с чем вещь сочетается (как будто она уже в шкафу, в обычный день), сколько сочетаний,
    есть ли похожие. kind — match / duplicate / conflict, reason — вердикт одним предложением:
    «Отлично зайдёт к оливковым брюкам и бежевой рубашке — 6 сочетаний.» / «У тебя уже есть 3 похожих…» /
    «Не подходит ни к одной твоей паре обуви.»"""
    probe = {**item, "id": "__fit__"}
    trial = {**w, "zones": {zone: {sub: list(items) for sub, items in (subs or {}).items()}
                            for zone, subs in (w.get("zones") or {}).items()}}
    trial["zones"].setdefault(item.get("zone") or "Другое", {}).setdefault(item.get("subcategory") or "Другое",
                                                                             []).append(probe)
    combos = _anchor_combos(trial, "__fit__", _MILD_DAY)
    matches = wear_with(trial, "__fit__", _MILD_DAY, combos=combos)
    similar = similar_items(w, item)
    plural = wardrobe_ui.ru_plural
    if similar:
        names = [public_item_name(other) for other in similar]
        reason = (f"У тебя уже есть похожая: {wardrobe_ui._lower_first(names[0])} — можно не брать." if len(names) == 1
                  else f"У тебя уже есть {len(names)} {plural(len(names), 'похожая вещь', 'похожие вещи', 'похожих вещей')}"
                       " — не бери.")
        kind = "duplicate"
    elif not combos:
        kind = "conflict"
        from wardrobe_outfit import outfit_conflicts
        # Где именно не сходится: в зоне (обувь, низ, верх) нет ни одной вещи, которая не спорит с новой.
        reason = next((text + "." for zone, text in _CONFLICT_ZONES
                       if zone != item.get("zone") and not any(
                           not outfit_conflicts([probe, {**other, "zone": z}])
                           for z, _sub, other in _flat_wardrobe_items(w) if z == zone)), "")
        reason = reason or "Не собирается ни в один образ с вещами из шкафа."
    else:
        kind = "match"
        tops = [match for match in matches if match.get("zone") != "Обувь"][:2] or matches[:2]
        with_what = " и ".join(_in_phrase(public_item_name(match)) for match in tops)
        reason = (f"Отлично зайдёт к {with_what} — {len(combos)} "
                  f"{plural(len(combos), 'сочетание', 'сочетания', 'сочетаний')}.")
    return {"kind": kind, "reason": reason, "matches": matches, "combos": len(combos),
            "similar": [public_item_name(other) for other in similar]}


_FIT_KINDS = ("match", "duplicate", "conflict")


def checked_fit_verdict(answer, facts, w, item) -> dict:
    """Вердикт AI — только если честный: вид из трёх; «подходит» — только когда код собрал сочетания; «похожая есть» —
    только когда в шкафу есть вещь той же подкатегории; объяснение по-русски, до 200 символов, без «купи» и без вещей,
    которых нет ни в шкафу, ни в самой вещи. Иначе — вердикт кода (fit_check)."""
    import wardrobe_occasions
    answer = answer if isinstance(answer, dict) else {}
    kind = str(answer.get("kind") or "").strip().casefold()
    reason = wardrobe_occasions._russian(answer.get("reason"), 200)
    names = " ".join([public_item_name(item), *(public_item_name(it) for _z, _s, it in _flat_wardrobe_items(w))])
    same_kind = any(z == item.get("zone") and sub == item.get("subcategory") for z, sub, _it in _flat_wardrobe_items(w))
    honest = (kind in _FIT_KINDS and reason and not re.search(r"\b(?:купи|докупи)", reason, re.I)
              and not (kind == "match" and not facts.get("combos"))
              and not (kind == "duplicate" and not same_kind)
              and not any(stem in reason.casefold() and stem not in names.casefold()
                          for stem in wardrobe_occasions._GARMENTS))
    return {**facts, "kind": kind, "reason": reason} if honest else facts


async def send_wear_with(bot, cid, item_id, q=None):
    """«Хочу надеть» (w_wear_<id>) в карточке вещи: что из шкафа отлично сочетается с ней — списком, на месте карточки;
    «Назад» — снова карточка вещи. Без AI: правила сочетаний кода."""
    zone, _subcat, item = _find_item(cid, item_id)
    if not item:
        await bot.send_message(chat_id=cid, text="Этой вещи уже нет в шкафу.", reply_markup=closet_kb())
        return
    weather_ctx, _flags = await asyncio.to_thread(_wear_weather, store.get_settings(cid), cid)
    matches = await asyncio.to_thread(wear_with, store.load_wardrobe(cid), item_id, weather_ctx,
                                      store.get_wardrobe_history(cid), _settings.wardrobe_prefs_context(cid),
                                      _settings.wardrobe_styles(cid))
    msg = wardrobe_ui.wear_with_screen(public_item_name(item), [public_item_name(match) for match in matches])
    await rich_delivery.show(bot, cid, msg, reply_markup=_kb([[("⬅️ Назад", f"w_item_{item_id}"),
                                                                 ("#️⃣ Главная", "m_menu")]]), query=q)


from wardrobe_management import (  # noqa: E402 — wardrobe_management uses names defined above
    get_wardrobe_gaps,
    add_wardrobe_gap,
    _local_text_item,
    _parse_items,
    _show_added_items,
    add_item,
    add_item_settings,
    add_item_photo,
    _find_item,
    _replace_item,
    edit_item_text,
    edit_add_preview,
    handle_wardrobe_search,
)
from wardrobe_router import (  # noqa: E402 — wardrobe_router uses names defined above
    ingest,
    handle_callback,
)
import rich_delivery
from ui.navigation import nav_row
