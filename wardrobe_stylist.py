"""ИИ-стилист: выбирает один из готовых комплектов кода.

Код уже отсеял всё, что не подходит по погоде, и отсортировал комплекты по
сочетаемости. ИИ выбирает между проверенными вариантами с учётом стиля,
предпочтений и трендов недели. Ответ проверяется: номер только из списка.
Иначе — None, и карточку собирают правила кода. Носки бот не советует: это решение пользователя.
"""
import logging
from datetime import timedelta

import ai
import config
import research
import store
from wardrobe_model import public_item_name
import util

_log = logging.getLogger(__name__)

TRENDS_TTL_DAYS = 7
TRENDS_RETRY_DAYS = 1      # поиск не удался — база, повторная попытка завтра
_TRENDS_VERSION = 1
_TREND_MAX_CHARS = 140

# База на случай, если поиск или ИИ недоступны: устойчивые тенденции 2026.
BASE_TRENDS = (
    "Прямые и свободные брюки и джинсы вместо узких",
    "Многослойность: футболка, расстёгнутая рубашка или овершот, лёгкая куртка",
    "Землистая палитра — олива, коричневый, бежевый — в паре с тёмно-синим",
    "Тон в тон: верх и низ одного цвета разной фактуры",
    "Утилитарные детали: накладные карманы, ветровки, технические ткани",
    "Чистые кожаные кеды и лоферы вместо массивных кроссовок",
    "Один цветной акцент на нейтральной базе — носки, шапка или аксессуар",
)
_STYLE_QUERY = {
    "Минимализм": "minimalist", "Скандинавский": "scandinavian", "Повседневный": "casual",
    "Городской": "urban streetwear", "Классический": "smart classic", "Спортивный": "athleisure",
}
_SEASONS = ("winter", "winter", "spring", "spring", "spring", "summer",
            "summer", "summer", "fall", "fall", "fall", "winter")


# ---------- тренды недели ----------
def _trends_query(today, styles):
    words = " ".join(dict.fromkeys(_STYLE_QUERY[s] for s in styles if s in _STYLE_QUERY))
    return f"men's {words} street style trends {_SEASONS[today.month - 1]} {today.year}".replace("  ", " ")


def _clean_trends(data):
    rows = (data or {}).get("trends") if isinstance(data, dict) else None
    trends = [str(row).strip().rstrip(".") for row in rows or [] if isinstance(row, str) and row.strip()]
    trends = [row for row in trends if len(row) <= _TREND_MAX_CHARS]
    return trends[:7] if len(trends) >= 3 else []


def _fetch_trends(today, styles):
    results = research.web_search(_trends_query(today, styles), max_results=5)
    snippets = "\n---\n".join(
        str(row.get("content") or row.get("description") or "")[:1200] for row in results
    ).strip()
    if not snippets:
        return []
    prompt = f"""Ниже выдержки о мужской уличной моде этого сезона.
Сожми их в 5–7 практичных пунктов на русском: силуэты, цвета сезона, сочетания.
Только то, что можно применить к обычному гардеробу; без брендов, цен и подиумной экзотики.
Каждый пункт — до 120 символов, без точки в конце.

{snippets}

JSON без Markdown: {{"trends":["..."]}}"""
    return _clean_trends(ai.llm_json(
        prompt, 600, tier="smart", module="wardrobe", fallback_allowed=True,
        privacy_level="public", budget_seconds=25,
    ))


def weekly_trends(styles=(), today=None, fetch=True):
    """5–7 трендов сезона для стилей пользователя; кэш на неделю, без поиска — база. fetch=False — пользователь ждёт
    экран: только кэш или база, без поиска (кэш обновит ночной прогрев)."""
    today = today or util.local_today()
    key = ",".join(sorted(styles)) or "-"
    cache = store._load(config.WARDROBE_TRENDS_CACHE_KEY)
    cache = cache if isinstance(cache, dict) and cache.get("version") == _TRENDS_VERSION else {}
    entry = (cache.get("styles") or {}).get(key) or {}
    if str(entry.get("expires") or "") > today.isoformat() and entry.get("items"):
        return list(entry["items"])
    if not fetch:
        return list(entry.get("items") or BASE_TRENDS)
    try:
        trends = _fetch_trends(today, styles)
    except Exception as exc:
        _log.warning("Wardrobe trends search failed: %s", exc)
        trends = []
    days = TRENDS_TTL_DAYS if trends else TRENDS_RETRY_DAYS
    trends = trends or list(BASE_TRENDS)

    def mutate(data):
        data = data if isinstance(data, dict) and data.get("version") == _TRENDS_VERSION else {}
        styles_map = {**(data.get("styles") or {}),
                      key: {"expires": (today + timedelta(days=days)).isoformat(), "items": trends}}
        return {"version": _TRENDS_VERSION, "styles": styles_map}, None

    store.mutate_kv(config.WARDROBE_TRENDS_CACHE_KEY, mutate)
    return trends


# ---------- выбор комплекта ----------
def _item_line(item):
    facts = [str(item.get(key) or "") for key in ("material", "fit")]
    colors = ", ".join(str(c) for c in item.get("colors") or [] if c)
    details = "; ".join(part for part in (colors, *facts) if part)
    return f"{item.get('zone')}: {public_item_name(item)}" + (f" ({details})" if details else "")


def _weather_line(ctx):
    if ctx.get("feels_min") is None and ctx.get("tmax") is None:
        return "нет данных"
    parts = []
    if ctx.get("window"):
        parts.append(f"с {ctx['window'][0]:02d}:00 до {ctx['window'][1]:02d}:00")
    if ctx.get("feels_min") is not None:
        parts.append(f"ощущается от {ctx['feels_min']:+d}° до {ctx['feels_max']:+d}°")
    else:
        parts.append(f"до {ctx['tmax']:+d}°")
    if ctx.get("has_rain"):
        parts.append(f"дождь с {ctx['rain_from']:02d}:00" if ctx.get("rain_from") is not None else "дождь")
    if ctx.get("gust_max"):
        parts.append(f"порывы до {ctx['gust_max']} м/с")
    return ", ".join(parts)


def _weather_bucket(ctx):
    """Погода для ключа кэша — грубо: ощущаемая температура шагом 3°, дождь, сильный ветер. Точные градусы в ключе
    давали промах кэша на каждое обновление прогноза, хотя выбор комплекта от ±1° не меняется."""
    low = ctx.get("feels_min") if ctx.get("feels_min") is not None else ctx.get("tmax")
    high = ctx.get("feels_max") if ctx.get("feels_max") is not None else ctx.get("tmax")
    def step(value):
        return None if value is None else int(value) // 3 * 3

    return {"low": step(low), "high": step(high), "rain": bool(ctx.get("has_rain")),
            "wind": int(ctx.get("gust_max") or 0) >= 12}


def _prompt(outfits, ctx, styles, prefs_text, trends):
    looks = "\n".join(
        f"{index}. " + "; ".join(_item_line(item) for item in outfit)
        for index, outfit in enumerate(outfits, 1)
    )
    trend_lines = "\n".join(f"- {trend}" for trend in trends)
    return f"""Ты персональный стилист. Все комплекты ниже уже подходят по погоде.
Выбери один — самый стильный и современный по трендам сезона, с лучшим сочетанием цветов.

Погода: {_weather_line(ctx)}
Стиль: {", ".join(styles) or "любой"}
Предпочтения: {prefs_text or "нет"}
Тренды сезона:
{trend_lines}

Комплекты:
{looks}

JSON без Markdown: {{"choice":1}}"""


def _studio_prompt(looks, names, ctx, styles, prefs_text, occasion, closet):
    """«Другие образы»: для каждого образа — одно предложение о стиле с идеей для гардероба; аксессуары повода."""
    import secure
    import wardrobe_occasions
    profile = wardrobe_occasions.PROFILES[occasion]
    label = profile["label"]
    formal = occasion in ("work", "special")
    rows = "\n".join(f"{index}. {name}: " + "; ".join(_item_line(item) for item in outfit)
                     for index, (outfit, name) in enumerate(zip(looks, names)))
    closet_lines = "\n".join(f"- {item.get('zone')}: {public_item_name(item)}" for item in closet)
    return f"""Ты персональный стилист. Повод: «{label}». Образы ниже уже подобраны из шкафа и подходят по погоде.

Погода: {_weather_line(ctx)}
Стиль: {", ".join(styles) or "любой"}
Предпочтения: {prefs_text or "нет"}

Образы (номер, настроение, вещи):
{secure.wrap_untrusted(rows, "образы")}

Весь шкаф:
{secure.wrap_untrusted(closet_lines, "шкаф")}

По-русски, коротко и по делу, без выдуманных свойств вещей:
looks — для каждого образа about: одно предложение до 160 символов — суть стиля этого сочетания и одна вещь, которой
нет в шкафу и которая его дополнит («Тёмная база с оливковым акцентом — собранно без строгости, а тёмно-синий
блейзер сделает образ офисным»). Без «купи» и «докупи», без штампов (атмосферный, драйв, в духе){"" if formal else
"; без «строгий» и «деловой» — повод не деловой"}.
accessories — 1–2 аксессуара к этим образам, уместные для повода «{label}» ({profile["accessories_hint"]}),
до 80 символов.

JSON без Markdown: {{"looks":[{{"id":0,"about":""}}],"accessories":""}}"""


def describe_studio(looks, names, ctx, styles, prefs_text, occasion, closet, budget_seconds=20):
    """«Другие образы»: {"about": [предложение на образ], "accessories": ""} — сырые тексты AI (проверяет
    wardrobe_occasions.checked_look_about, checked_notes). AI не ответил — None: всё из правил кода."""
    if not looks:
        return None
    try:
        data = ai.llm_json(
            _studio_prompt(looks, names, ctx, styles, prefs_text, occasion, closet), 900, tier="smart",
            module="wardrobe", budget_seconds=budget_seconds,
            cache_context={
                "scenario": "wardrobe_studio", "looks": [[it.get("id") for it in look] for look in looks],
                "weather": _weather_line(ctx), "styles": list(styles), "preferences": prefs_text,
                "occasion": occasion, "closet": sorted(str(it.get("id")) for it in closet),
                "language": "ru", "schema_version": 7,
            },
        )
    except Exception as exc:
        _log.warning("Wardrobe studio stylist failed: %s", exc)
        return None
    if not isinstance(data, dict):
        return None
    about = [""] * len(looks)
    for row in data.get("looks") or ():
        if isinstance(row, dict) and str(row.get("id", "")).isdigit() and int(row["id"]) < len(looks):
            about[int(row["id"])] = str(row.get("about") or "")
    return {"about": about, "accessories": str(data.get("accessories") or "")}


def fit_verdict(item, facts, closet, budget_seconds=8):
    """«Надо ли оно мне?»: вердикт стилиста по вещи и шкафу — {"kind": match|duplicate|conflict, "reason": ""}; код уже
    посчитал сочетания и похожие (facts), AI объясняет по-человечески. Сбой — None (вердикт кода)."""
    import secure
    closet_lines = "\n".join(f"- {it.get('zone')}: {public_item_name(it)}" for it in closet)
    known = (f"сочетаний с вещами шкафа: {facts.get('combos', 0)}; лучше всего с: "
             f"{', '.join(public_item_name(m) for m in facts.get('matches') or []) or 'ни с чем'}; "
             f"похожие в шкафу: {', '.join(facts.get('similar') or []) or 'нет'}")
    prompt = f"""Ты персональный стилист. Пользователь в магазине и спрашивает, нужна ли ему эта вещь.
Новая вещь: {secure.wrap_untrusted(_item_line(item), "вещь")}
Расчёт по правилам сочетаний: {known}
Шкаф:
{secure.wrap_untrusted(closet_lines, "шкаф")}

kind — match (хорошо дополнит шкаф), duplicate (похожие уже есть — не нужна), conflict (не сочетается с тем, что
есть). reason — одно предложение по-русски до 160 символов, конкретно, с вещами из шкафа и числом сочетаний, без «купи»:
match — «Отлично зайдёт к оливковым брюкам и бежевой рубашке — 6 сочетаний»; duplicate — «У тебя уже есть 3 похожих
чёрных лонгслива — не бери»; conflict — «Не подходит ни к одной твоей паре обуви». Не выдумывай вещи, которых нет в
шкафу.
JSON без Markdown: {{"kind":"match","reason":""}}"""
    try:
        data = ai.llm_json(prompt, 300, tier="smart", module="wardrobe", budget_seconds=budget_seconds,
                           schema=ai.schema_object({"kind": "string", "reason": "string"}, ("kind", "reason")))
    except Exception as exc:
        _log.warning("Wardrobe fit verdict failed: %s", exc)
        return None
    return data if isinstance(data, dict) else None


INTERACTIVE_BUDGET_S = 6  # пользователь ждёт экран: стилист не ответил за 6 с — лучший комплект по оценке кода


def choose(outfits, ctx, styles, prefs_text, trends, budget_seconds=20):
    """{index} или None — тогда карточку собирают правила кода. budget_seconds — сколько ждать ИИ (ночной прогрев —
    20 с, открытие Гардероба — INTERACTIVE_BUDGET_S)."""
    if len(outfits) < 2:
        return None
    try:
        data = ai.llm_json(
            _prompt(outfits, ctx, styles, prefs_text, trends), 200, tier="smart", module="wardrobe",
            budget_seconds=budget_seconds, schema=ai.schema_object({"choice": "integer"}, ("choice",)),
            cache_context={
                "scenario": "wardrobe_stylist", "outfits": [[it.get("id") for it in o] for o in outfits],
                "weather": _weather_bucket(ctx), "styles": list(styles), "preferences": prefs_text,
                "trends": list(trends), "language": "ru", "schema_version": 4,
            },
        )
    except Exception as exc:
        _log.warning("Wardrobe stylist failed: %s", exc)
        return None
    if not isinstance(data, dict):
        return None
    try:
        index = int(data.get("choice")) - 1
    except (TypeError, ValueError):
        return None
    if not 0 <= index < len(outfits):
        return None
    return {"index": index}
