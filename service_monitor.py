"""Background provider probes and compact admin rendering.

Authoritative catalog, health transitions and fallback state live in
``provider_runtime``. This module only adapts probes and usage data to it.
"""
from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

import api_usage
import config
import provider_runtime
import storage_driver

SPECS = provider_runtime.SPECS
SPEC_BY_KEY = provider_runtime.SPEC_BY_KEY
UNKNOWN = provider_runtime.UNKNOWN
OK = provider_runtime.OK
WARNING = provider_runtime.WARNING
DOWN = provider_runtime.DOWN
_DOT = provider_runtime.DOT

_log = logging.getLogger(__name__)


def _display_status(state: dict) -> str:
    """Статус строки админки: без нейтрального ⚪.

    Неклассифицированный сбой проверки (``error_type == "unknown"``) — 🟢, если
    после него был успешный реальный запрос, иначе 🟡 «сервис не ответил».
    """
    status = state.get("status") if state.get("status") in _DOT else UNKNOWN
    if state.get("error_type") == "unknown":
        failed_at = int(state.get("incident_started_at") or state.get("last_check") or 0)
        return OK if int(state.get("last_real_success") or 0) >= failed_at > 0 else WARNING
    return status


def _row(status: str, text: str) -> str:
    """Строка со значком статуса; без данных о сервисе значка нет."""
    return text if status == UNKNOWN else f"{_DOT[status]} {text}"
_configured = provider_runtime.is_configured
_load = provider_runtime.load_state
_quota_from_headers = provider_runtime.quota_from_headers

_AI_SERVICES = ("gemini", "groq", "cloudflare", "github", "openrouter")
_DATA_SERVICES = (
    "openweather", "firecrawl", "tavily", "tmdb", "youtube", "languagetool",
    "spoonacular", "gtts", "ticketmaster", "ns", "pexels", "unsplash",
)
_DATA_CATEGORIES = {
    "openweather": "Погода",
    "firecrawl": "Поиск",
    "tavily": "Поиск",
    "tmdb": "Кино",
    "youtube": "",  # «YouTube · 3 сегодня» — без категории
    "languagetool": "Обучение",
    "spoonacular": "Питание",
    "gtts": "Озвучка",
    "ticketmaster": "Концерты",
    "ns": "Поезда",
    "pexels": "Фото",
    "unsplash": "Фото",
}
_AI_ROLES = {
    "gemini": "Основной",
    "cloudflare": "Резерв 2",
    "github": "Резерв 3",
    "openrouter": "Резерв 4",
}
_GROQ_MODELS = (
    ("simple", config.GROQ_SIMPLE_MODEL, "Основной"),
    ("standard", config.GROQ_STANDARD_MODEL, "Основной"),
    ("complex", config.GROQ_COMPLEX_MODEL, "Резерв"),
)


def _number(value) -> str:
    return f"{int(value):,}".replace(",", " ")


def _confirmed_quota(service: str, state: dict) -> tuple[int | None, int | None]:
    remaining, total = state.get("quota_remaining"), state.get("quota_total")
    if remaining is not None and total is not None:
        return int(remaining), int(total)
    usage = api_usage.service_usage(service)
    header_remaining, header_total = _quota_from_headers(usage.get("headers"))
    if header_remaining is not None and header_total is not None:
        return header_remaining, header_total
    return None, None


def _usage_detail(service: str) -> str:
    usage = api_usage.service_usage(service)
    requests_today = int(usage["requests_today"])
    if service == "telegram":
        return "ошибка отправки"
    if service == "themealdb":
        return "резервный источник"
    if service == "languagetool":
        return f"{_number(requests_today)} проверок сегодня"
    if service == "gemini":
        model_usage = api_usage.gemini_requests(config.GEMINI_MODEL)
        return f"{_number(model_usage['used'])} сегодня"
    if service.startswith("groq_model:"):
        return f"{_number(requests_today)} сегодня"
    if service == "cloudflare":
        return f"{_number(usage['neurons_today'])} нейронов сегодня"
    if service == "gtts" and usage["characters_today"]:
        return f"{_number(usage['characters_today'])} символов сегодня"
    if service == "database":
        return "подключено"
    if service == "tavily" and usage["credits_month"]:
        return f"{_number(usage['credits_month'])} кредитов сегодня"
    return f"{_number(requests_today)} сегодня"


def _quota_text(remaining: int, total: int) -> str:
    if remaining <= 0:
        return "лимит исчерпан"
    return f"{_number(remaining)}/{_number(total)} осталось"


def _status_detail(service: str, state: dict) -> str:
    if state.get("error_type") == "fallback":
        return str(state.get("last_error") or "резерв недоступен")
    if service == "tavily" and provider_runtime.tavily_monthly_quota_exhausted():
        return "лимит исчерпан"
    if service == "tavily":
        budget = api_usage.tavily_budget()
        mode = " · экономный режим" if budget["mode"] == "economy" else ""
        return (f"{_number(budget['remaining'])}/{_number(budget['total'])} осталось"
                f"{mode} · ≈ {budget['daily_budget']} в день")
    if (
        state.get("status") not in (OK, UNKNOWN)
        and state.get("error_type") not in ("quota", "rate_limit")
    ):
        return str(state.get("last_error") or "сервис не ответил")
    remaining, total = _confirmed_quota(service, state)
    if remaining is not None and total is not None:
        if remaining <= 0:
            return "лимит исчерпан"
        return _quota_text(remaining, total)
    if state.get("status") not in (OK, UNKNOWN):
        return str(state.get("last_error") or "сервис не ответил")
    return _usage_detail(service)


def format_row(service: str, state: dict | None = None) -> str:
    spec = SPEC_BY_KEY[service]
    state = state or provider_runtime.get_state(service)
    status = _display_status(state)
    if service == "groq":
        return _format_groq_row(state)
    if service in ("gemini", "cloudflare", "github", "openrouter"):
        return _format_ai_row(service, state)
    parts = [spec.label]
    category = _DATA_CATEGORIES.get(service, spec.category)
    if category:
        parts.append(category)
    parts.append(_status_detail(service, state))
    fallback = str(state.get("fallback") or "")
    if fallback and fallback in SPEC_BY_KEY:
        parts[-1] = f"{parts[-1]} → {SPEC_BY_KEY[fallback].label}"
    return _row(status, " · ".join(parts))


def _format_groq_row(state: dict | None = None) -> str:
    """Одна пользовательская строка Groq без раскрытия внутренних моделей."""
    state = state or provider_runtime.get_state("groq")
    if not _configured("groq"):
        return "🔴 Groq · Резерв 1 · API-ключ не настроен"
    remaining, total = _confirmed_quota("groq", state)
    status = _display_status(state)
    if (status in (OK, UNKNOWN) and remaining is not None and total
            and int(remaining) * 2 < int(total)):
        status = WARNING
    if remaining is not None and total is not None:
        detail = _quota_text(remaining, total)
    else:
        used = sum(
            int(api_usage.service_usage(api_usage.groq_model_service(model)).get("requests_today") or 0)
            for model in {model for _kind, model, _role in _GROQ_MODELS}
        )
        detail = f"{_number(used)} сегодня"
    if status in (WARNING, DOWN) and state.get("error_type") not in ("", "quota"):
        detail = str(state.get("last_error") or "сервис не ответил")
    return _row(status, f"Groq · Резерв 1 · {detail}")


def _format_ai_row(service: str, state: dict | None = None) -> str:
    state = state or provider_runtime.get_state(service)
    label = SPEC_BY_KEY[service].label
    role = _AI_ROLES[service]
    status = _display_status(state)
    if not _configured(service):
        return f"🔴 {label} · {role} · API-ключ не настроен"
    quota_remaining, quota_total = (
        (None, None) if service == "openrouter"
        else _confirmed_quota(service, state)
    )
    limit = api_usage.limit_state(service) if service == "openrouter" else None
    if service == "gemini":
        detail = _usage_detail(service)
    elif limit:  # «12 из 50 сегодня» — бесплатные модели считают запросы, а не деньги
        detail = (f"{_number(limit['used'])} из {_number(limit['limit'])} сегодня" if limit["used"] < limit["limit"]
                  else "дневной лимит исчерпан")
    else:
        detail = (
            _quota_text(quota_remaining, quota_total)
            if quota_remaining is not None and quota_total is not None
            else _usage_detail(service)
        )
    if service == "gemini" and quota_remaining is not None and quota_remaining <= 0:
        detail = "лимит исчерпан"
    if status in (DOWN, WARNING) and state.get("error_type") == "rate_limit":
        detail = str(state.get("last_error") or "слишком много запросов")
        if service == "gemini":
            cooldown = api_usage.gemini_state(1)
            if int(cooldown.get("cooldown_remaining") or 0) > 0:
                detail = {
                    "RPD": "дневной лимит исчерпан",
                    "RPM": "слишком много запросов",
                    "TPM": "лимит токенов",
                }.get(str(cooldown.get("cooldown_scope") or "").upper(), detail)
    elif status in (DOWN, WARNING) and state.get("error_type") != "quota":
        detail = str(state.get("last_error") or "сервис не ответил")
    fallback = str(state.get("fallback") or "")
    if fallback and fallback in SPEC_BY_KEY:
        detail = f"{detail} → {SPEC_BY_KEY[fallback].label}"
    return _row(status, f"{label} · {role} · {detail}")


def _safe_row(service, state):
    """Сбой одной строки не роняет экран админки: строка «нет данных», ошибка — в лог."""
    try:
        return _format_groq_row(state) if service == "groq" else format_row(service, state)
    except Exception:
        _log.exception("service_monitor: row failed service=%s", service)
        label = SPEC_BY_KEY[service].label if service in SPEC_BY_KEY else service
        return f"{label} · нет данных"


_IDLE_DAYS = 7


def idle_line(now=None) -> str:
    """«💤 Давно без запросов: SerpApi · 23 дн. · OpenRouter · ни разу» — настроенные сервисы без реальных запросов
    бота от недели (`api_usage.last_request_at`; проверки монитора не в счёт). Все в работе — ""."""
    now = float(now or time.time())
    parts = []
    for service in (*_AI_SERVICES, *_DATA_SERVICES, "serpapi"):
        if not _configured(service):
            continue
        last = api_usage.last_request_at(service)
        days = int((now - last) // 86400) if last else None
        if days is None or days >= _IDLE_DAYS:
            label = SPEC_BY_KEY[service].label if service in SPEC_BY_KEY else service
            parts.append(f"{label} · {'ни разу' if days is None else f'{days} дн.'}")
    return f"💤 Давно без запросов: {' · '.join(parts)}" if parts else ""


# Где менять ключ, если сервис его не принимает: имя переменной в /etc/morning-bot.env.
_ENV_KEYS = {
    "gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY",
    "cloudflare": "CF_API_TOKEN", "github": "GITHUB_API_KEY", "openrouter": "OPENROUTER_API_KEY",
    "openweather": "WEATHER_API_KEY", "firecrawl": "FIRECRAWL_API_KEY", "tavily": "TAVILY_API_KEY",
    "tmdb": "TMDB_API_KEY", "youtube": "YOUTUBE_API_KEY", "spoonacular": "SPOONACULAR_API_KEY",
    "ticketmaster": "TICKETMASTER_API_KEY", "ns": "NS_API_KEY", "pexels": "PEXELS_API_KEY",
    "unsplash": "UNSPLASH_ACCESS_KEY",
}
_TAVILY_LOW_SHARE = 0.1  # меньше 10% месячного лимита — предупредить заранее
_OUTAGE_ALERT_S = 3 * 3600  # сеть или таймаут: сказать админу, только если сервис молчит дольше 3 часов


def attention(critical_only=False) -> list[str]:
    """Что сделать руками: настроенный сервис не принимает ключ, исчерпал лимит или лежит; Tavily на исходе.
    «Groq — ключ не принимается: обнови GROQ_API_KEY». Всё в порядке — []."""
    current = _load().get("services") or {}
    out = []
    for service in (*_AI_SERVICES, *_DATA_SERVICES):
        if not _configured(service):
            continue
        state = current.get(service) or provider_runtime.get_state(service)
        label = SPEC_BY_KEY[service].label if service in SPEC_BY_KEY else service
        if _display_status(state) != DOWN:
            # Разовый обрыв сети или таймаут — не повод писать: бот берёт резерв, проверка повторится. Долгий сбой
            # (с начала больше 3 часов, без успеха после) — уже стоит посмотреть.
            started = int(state.get("incident_started_at") or 0)
            if (state.get("error_type") in ("network", "timeout") and started
                    and time.time() - started >= _OUTAGE_ALERT_S
                    and int(state.get("last_success") or 0) < started):
                out.append(f"{label} — не отвечает больше 3 часов ({state.get('last_error') or 'ошибка сети'})")
            continue
        kind = str(state.get("error_type") or "")
        if kind == "auth":
            env = _ENV_KEYS.get(service)
            out.append(f"{label} — ключ не принимается" + (f": обнови {env}" if env else ""))
        elif kind == "model":
            out.append(f"{label} — модель закрыта для ключа: открой её в настройках проекта или смени модель")
        elif kind == "gone":
            out.append(f"{label} — сервис закрыт: убери его из цепочки")
        elif kind == "access_denied":
            out.append(f"{label} — доступ запрещён (403): проверь права ключа")
        elif kind == "quota" and "кредит" in str(state.get("last_error") or ""):
            env = _ENV_KEYS.get(service)
            out.append(f"{label} — закончились оплаченные кредиты: пополни счёт или замени {env or 'ключ'} на ключ "
                       "бесплатного проекта")
        elif kind == "quota":
            out.append(f"{label} — лимит исчерпан")
        else:
            out.append(f"{label} — {state.get('last_error') or 'не отвечает'}")
    if not critical_only:  # уведомление не ушло по вине Telegram — шапка админки не пишет «всё работает»
        row = telegram_row(current.get("telegram") or provider_runtime.get_state("telegram"))
        if row.startswith("🔴"):
            out.append("Telegram — " + row.split(" · ", 1)[1])
    for service in config.API_FREE_LIMITS:
        if _configured(service):
            label = SPEC_BY_KEY[service].label if service in SPEC_BY_KEY else service
            if critical_only:  # админу в чат — только когда лимит кончился, а не «израсходовано 84%»
                state = api_usage.limit_state(service)
                if state and state["share"] >= 1:
                    out.append(f"{label} — лимит на сегодня исчерпан: бот перешёл на резерв")
                continue
            warning = api_usage.limit_warning(service, label)
            if warning:
                out.append(warning)
    if critical_only:
        return out  # «Tavily — осталось 10%» — только на экране админки
    try:
        budget = api_usage.tavily_budget()
        if _configured("tavily") and budget["total"] and budget["remaining"] < budget["total"] * _TAVILY_LOW_SHARE:
            out.append(f"Tavily — осталось {_number(budget['remaining'])} из {_number(budget['total'])} на месяц")
    except Exception:
        _log.debug("attention: tavily budget unavailable", exc_info=True)
    return out


def header_problems() -> list[str]:
    """Вердикт в заголовке админки: только то, что видно 🔴-строкой ниже или требует рук, — без «израсходовано 80%»
    и остатка Tavily, которых на экране нет."""
    out = attention(critical_only=True)
    row = telegram_row((_load().get("services") or {}).get("telegram") or provider_runtime.get_state("telegram"))
    if row.startswith("🔴"):
        out.append("Telegram — " + row.split(" · ", 1)[1])
    return out


_GROUPS = (("🟢", "Работают"), ("🟡", "С перебоями"), ("🔴", "Не работают"), ("⚪", "Нет данных"))


_LOW_QUOTA_SHARE = 0.1  # у работающего сервиса остаток лимита виден, только когда он почти кончился


def _quota_low(left) -> bool:
    """«80/1 000» — осталось не больше десятой части лимита."""
    match = re.fullmatch(r"([\d ]+)/([\d ]+)", str(left or "").strip())
    if not match:
        return False
    remaining, total = (int(part.replace(" ", "")) for part in match.groups())
    return total > 0 and remaining <= total * _LOW_QUOTA_SHARE


def _group_rows(section_rows) -> list[str]:
    """Компактно: по строке на статус, сервисы через запятую, в порядке ролей. У работающих — только названия, остаток
    лимита — лишь когда он почти кончился («Tavily 80/1 000»); у остальных — причина в скобках:
    «🔴 Не работают: NS (сервис не ответил)»."""
    groups = {dot: [] for dot, _title in _GROUPS}
    for row in section_rows:
        dot = next((dot for dot, _title in _GROUPS if row.startswith(dot)), "⚪")
        parts = [part.strip() for part in row.removeprefix(dot).split(" · ") if part.strip()]
        if not parts:
            continue
        label = parts[0]
        if dot == "🟢":
            left = next((part.removesuffix(" осталось") for part in parts[1:] if part.endswith(" осталось")), "")
            groups[dot].append(f"{label} {left}" if _quota_low(left) else label)
        else:
            reason = parts[-1] if len(parts) > 1 else ""
            groups[dot].append(f"{label} ({reason})" if reason else label)
    return [f"{dot} {title}: {', '.join(groups[dot])}" for dot, title in _GROUPS if groups[dot]]


def rows(compact=False) -> list[str]:
    """Строки «AI» и «Данные». compact — по строке на статус, сервисы через запятую (`_group_rows`):
    «🟢 Работают: Gemini, Groq 999/1 000, …», «🔴 Не работают: NS (сервис не ответил)». Полные строки — без compact
    и в «Проверить API»."""
    current = _load().get("services") or {}

    def section(services):
        return [_safe_row(service, current.get(service) or provider_runtime.get_state(service)) for service in services]

    ai_rows, data_rows = section(_AI_SERVICES), section(_DATA_SERVICES)
    if compact:
        ai_rows, data_rows = _group_rows(ai_rows), _group_rows(data_rows)
    out = ["AI", *ai_rows, "Данные", *data_rows]
    telegram = telegram_row(current.get("telegram") or provider_runtime.get_state("telegram"))
    if telegram:
        out.append(telegram)
    for service in ("database",):
        state = current.get(service) or provider_runtime.get_state(service)
        if state.get("status") not in (OK, UNKNOWN):
            label = "База данных" if service == "database" else "Telegram"
            detail = "нет подключения" if service == "database" else "ошибка отправки"
            out.append(f"🔴 {label} · {detail}")
    return out


# Записи до разбора причины хранили только класс ошибки Telegram.
_OLD_SEND_ERRORS = {"Forbidden": "пользователь заблокировал бота", "TimedOut": "Telegram не ответил",
                    "NetworkError": "Telegram не ответил", "RetryAfter": "лимит Telegram",
                    "BadRequest": "Telegram отклонил сообщение"}
_SEND_FAILURE_SHOWN_S = 24 * 3600  # не ушедшее уведомление видно в админке сутки


def telegram_row(state) -> str:
    """Строка о не ушедшем уведомлении: «🔴 Telegram · не отправлено «План на завтра» · 07:01 · Telegram не ответил».
    Сбой Telegram (сеть, лимит, отказ) — красная сутки, пока после него не ушло ни одно уведомление; блокировка бота
    пользователем и ошибка подготовки — «⚪ Уведомления · …» сутки, Telegram от них не краснеет. Нет — ""."""
    from datetime import datetime
    usage = api_usage.service_usage("telegram")
    at = int(usage.get("last_error_at") or 0)
    reason, _sep, title = str(usage.get("last_error_reason") or "").partition(" · ")
    reason = _OLD_SEND_ERRORS.get(reason, reason) or "ошибка отправки"
    red = state.get("status") not in (OK, UNKNOWN)
    if not at or time.time() - at > _SEND_FAILURE_SHOWN_S:
        # Сбой старше суток (или записи о нём нет) — не висит голым «ошибка отправки» без причины: после него
        # уведомления просто не уходили (нечего было слать), причина — в «⚠️ Ошибки».
        return ""
    if red and at < int(usage.get("last_success_at") or 0):
        red = False  # после сбоя уведомления уходят
    telegram_fault = reason not in ("пользователь заблокировал бота", "чат удалён", "ошибка при подготовке")
    if telegram_fault and not red:
        return ""
    what = f"не отправлено «{title}»" if title else "уведомление не отправлено"
    when = datetime.fromtimestamp(at, config.TZ).strftime("%H:%M")
    return f"{'🔴 Telegram' if red else '⚪ Уведомления'} · {what} · {when} · {reason}"


def _probe_request(service: str):
    """Return a declarative minimal request. No status rules live here."""
    import ai
    common = {"timeout": 15}
    probes = {
        "gemini": ("GET", "https://generativelanguage.googleapis.com/v1beta/models", {"params": {"key": config.GEMINI_API_KEY, "pageSize": 1}}),
        "groq": ("GET", "https://api.groq.com/openai/v1/models", {"headers": {"Authorization": f"Bearer {config.GROQ_API_KEY}"}}),
        "ns": ("GET", "https://gateway.apiportal.ns.nl/disruptions/v3", {"params": {"isActive": "true"}, "headers": {"Ocp-Apim-Subscription-Key": config.NS_API_KEY}}),
        "github": ("GET", "https://models.github.ai/catalog/models", {"headers": {"Authorization": f"Bearer {config.GITHUB_API_KEY}"}}),
        "openrouter": ("GET", "https://openrouter.ai/api/v1/key", {"headers": {"Authorization": f"Bearer {config.OPENROUTER_API_KEY}"}}),
        "cloudflare": (
            "POST",
            f"https://api.cloudflare.com/client/v4/accounts/{config.CF_ACCOUNT_ID}/ai/run/{ai._resolve_model(config.CF_MODEL)}",
            {
                "headers": {
                    "Authorization": f"Bearer {config.CF_API_TOKEN}",
                    "Content-Type": "application/json",
                },
                "json": {
                    "messages": [{"role": "user", "content": "Reply only OK"}],
                    "max_tokens": 8,
                },
            },
        ),
        "openweather": ("GET", "https://api.openweathermap.org/data/2.5/weather", {"params": {"q": "Amsterdam", "appid": config.WEATHER_API_KEY}}),
        "tavily": ("GET", "https://api.tavily.com/usage", {"headers": {"Authorization": f"Bearer {config.TAVILY_API_KEY}"}}),
        "firecrawl": ("GET", "https://api.firecrawl.dev/v2/team/credit-usage", {"headers": {"Authorization": f"Bearer {config.FIRECRAWL_API_KEY}"}}),
        "tmdb": ("GET", "https://api.themoviedb.org/3/configuration", {"params": {"api_key": config.TMDB_API_KEY}}),
        # videos.list стоит 1 единицу квоты (поиск — 100): проверяет только ключ.
        "youtube": ("GET", "https://www.googleapis.com/youtube/v3/videos", {"params": {"part": "id", "id": "dQw4w9WgXcQ", "key": config.YOUTUBE_API_KEY}}),
        "languagetool": ("POST", f"{config.LANGUAGETOOL_API_URL}/check", {"data": {"text": "Dit is goed.", "language": "nl-NL"}}),
        "spoonacular": ("GET", "https://api.spoonacular.com/food/ingredients/search", {"params": {"query": "apple", "number": 1, "apiKey": config.SPOONACULAR_API_KEY}}),
        "themealdb": ("GET", f"https://www.themealdb.com/api/json/v1/{config.THEMEALDB_API_KEY}/lookup.php", {"params": {"i": "52772"}}),
        "gtts": ("GET", "https://translate.google.nl", {}),
        "ticketmaster": ("GET", "https://app.ticketmaster.com/discovery/v2/events.json", {"params": {"apikey": config.TICKETMASTER_API_KEY, "size": 1}}),
        "serpapi": ("GET", "https://serpapi.com/account.json", {"params": {"api_key": config.SERP_API_KEY}}),
        "pexels": ("GET", "https://api.pexels.com/v1/curated", {"headers": {"Authorization": config.PEXELS_API_KEY}, "params": {"per_page": 1}}),
        "unsplash": ("GET", "https://api.unsplash.com/photos", {"headers": {"Authorization": f"Client-ID {config.UNSPLASH_ACCESS_KEY}", "Accept-Version": "v1"}, "params": {"per_page": 1}}),
        "telegram": ("GET", f"https://api.telegram.org/bot{config.TELEGRAM_TOKEN}/getMe", {}),
    }
    method, url, kwargs = probes[service]
    return method, url, {**common, **kwargs}


def probe(service: str) -> bool:
    started = time.monotonic()
    if service == "tavily" and provider_runtime.tavily_monthly_quota_exhausted():
        return False
    if service == "database":
        try:
            if not storage_driver.ping():
                raise storage_driver.StorageUnavailableError("database ping returned no row")
        except Exception as exc:
            provider_runtime.record_result(
                service, False, error=str(exc) or type(exc).__name__,
                exception_type=type(exc).__name__,
                latency_ms=int((time.monotonic() - started) * 1000),
                record_history=False,
            )
            return False
        provider_runtime.record_result(
            service, True, latency_ms=int((time.monotonic() - started) * 1000),
            record_history=False,
        )
        return True
    if not _configured(service):
        provider_runtime.record_result(
            service, False, status_code=401, error="not configured",
            record_history=False,
        )
        return False
    try:
        method, url, kwargs = _probe_request(service)
        response = requests.request(method, url, **kwargs)
        ok = 200 <= response.status_code < 300
        error = ""
        if not ok:
            error = (
                provider_runtime.google_error_details(response)
                if service == "youtube"
                else f"HTTP {response.status_code}"
            )
        remaining = total = None
        if service == "firecrawl" and ok:
            payload = response.json() if response.content else {}
            remaining = payload.get("remainingCredits")
            if remaining is None:
                remaining = payload.get("remaining_credits")
            total = payload.get("totalCredits")
            if total is None:
                total = payload.get("total_credits")
        elif service == "openrouter" and ok:
            # /api/v1/key: лимит бесплатных моделей — прямо в free_model_daily_requests {used, limit, remaining};
            # старый ответ без него — по is_free_tier (без кредитов 50 в день, с кредитами от $10 — 1000).
            payload = (response.json() or {}).get("data") or {}
            daily = payload.get("free_model_daily_requests") or {}
            if isinstance(daily, dict) and daily.get("limit"):
                api_usage.set_plan_limit("openrouter", int(daily["limit"]),
                                         int(daily["used"]) if daily.get("used") is not None else None)
                if daily.get("remaining") is not None:
                    total, remaining = int(daily["limit"]), max(0, int(daily["remaining"]))
            elif "is_free_tier" in payload:
                api_usage.set_plan_limit("openrouter", None if payload.get("is_free_tier")
                                         else config.OPENROUTER_PAID_DAILY_LIMIT)
        elif service == "tavily" and ok:
            payload = (response.json() or {}).get("key") or {}
            used, limit = payload.get("usage"), payload.get("limit")
            if limit is not None and used is not None:
                total, remaining = int(limit), max(0, int(limit) - int(used))
        provider_runtime.record_result(
            service, ok, status_code=response.status_code,
            error=error, headers=response.headers,
            quota_remaining=remaining, quota_total=total,
            latency_ms=int((time.monotonic() - started) * 1000),
            allow_quota_recovery=False,
            record_history=False,
        )
        return ok
    except requests.Timeout as exc:
        provider_runtime.record_result(
            service, False, error="timeout", exception_type=type(exc).__name__,
            latency_ms=int((time.monotonic() - started) * 1000),
            record_history=False,
        )
    except requests.ConnectionError as exc:
        provider_runtime.record_result(
            service, False, error="network error", exception_type=type(exc).__name__,
            latency_ms=int((time.monotonic() - started) * 1000),
            record_history=False,
        )
    except Exception as exc:
        provider_runtime.record_result(
            service, False, error=str(exc) or type(exc).__name__,
            exception_type=type(exc).__name__,
            latency_ms=int((time.monotonic() - started) * 1000),
            record_history=False,
        )
    return False


def check_all(*, force=False) -> None:
    now = int(time.time())
    current = _load().get("services") or {}
    due = []
    for spec in SPECS:
        # Проверка Groq и Cloudflare может расходовать лимит. Их
        # состояние обновляют реальные попытки из цепочки; фон проверяет лишь
        # основной сервис и последний резерв.
        # Groq и GitHub проверяются бесплатным списком моделей раз в час: без этого статус резерва,
        # до которого цепочка редко доходит, неделями показывал старую ошибку. Cloudflare — только реальными
        # запросами: его проверка — вызов модели за нейроны.
        if spec.key == "cloudflare":
            continue
        if spec.key == "tavily" and provider_runtime.tavily_monthly_quota_exhausted(now):
            continue
        state = current.get(spec.key) or {}
        last = int(state.get("last_check") or 0)
        retryable_failure = state.get("error_type") in (
            "temporary", "timeout", "network", "unknown", "response",
        )
        # Недоступный внешний сервис не должен получать новый тяжёлый probe каждые
        # пять минут: это создаёт шум в админке и съедает лимиты именно во время сбоя.
        probe_every = min(spec.probe_every, 1800) if retryable_failure else spec.probe_every
        if not force and last and now - last < probe_every:
            continue
        due.append(spec.key)
    # One slow provider must not delay all other statuses past the five-minute
    # monitoring window. State writes remain atomic through store.mutate_kv.
    if due:
        with ThreadPoolExecutor(max_workers=min(8, len(due))) as pool:
            futures = {pool.submit(probe, service): service for service in due}
            for future in as_completed(futures):
                service = futures[future]
                try:
                    future.result()
                except Exception as exc:
                    provider_runtime.record_result(
                        service, False, error=type(exc).__name__,
                        record_history=False,
                    )
    # Probe results are diagnostic only. A reserve becomes selected only after
    # it has answered a real feature request in the AI router.


async def monitoring_job(context) -> None:
    import asyncio
    await asyncio.to_thread(check_all)
    try:
        await notify_admin(getattr(context, "bot", None))
    except Exception:
        _log.warning("monitoring: admin alert failed", exc_info=True)


def _new_alerts(items, today) -> list[str]:
    """Пункты «внимания», о которых сегодня ещё не писали админу (ключ — сервис до « — »); отмечает их."""
    import store
    sent = store._load(config.ADMIN_ALERTS_KEY) or {}
    sent = sent if isinstance(sent, dict) else {}
    fresh = [item for item in items if sent.get(item.split(" — ", 1)[0]) != today]
    if fresh:
        def mutate(data):
            data = data if isinstance(data, dict) else {}
            data.update({item.split(" — ", 1)[0]: today for item in fresh})
            return data, None
        store.mutate_kv(config.ADMIN_ALERTS_KEY, mutate)
    return fresh


async def notify_admin(bot) -> bool:
    """Сервис подходит к лимиту, исчерпал его или не принимает ключ — коротко админу, один раз в день на сервис:
    «⚠️ Сервисы · нужно внимание», пункты «•», внизу курсивом, что бот делает сам. Нечего сказать — False."""
    import asyncio
    from datetime import datetime
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from ui.builder import MessageBuilder
    if bot is None or not config.ADMIN_CHAT_ID:
        return False
    # В чат — только критическое: сервис не работает (ключ, доступ, лимит кончился, молчит дольше 3 часов);
    # «израсходовано 84%» и «осталось 10%» — только на экране админки.
    items = await asyncio.to_thread(attention, True)
    fresh = await asyncio.to_thread(_new_alerts, items, datetime.now(config.TZ).date().isoformat())
    if not fresh:
        return False
    b = MessageBuilder()
    b.title("⚠️ Сервисы · нужно внимание")
    for item in fresh:
        b.line(f"• {item}")
    b.spacer()
    b.italic("Пользователь ошибок не видит: бот берёт резерв — другой сервис или сохранённый ответ.")
    b.newline()
    msg = b.build_stripped()
    await bot.send_message(chat_id=config.ADMIN_CHAT_ID, text=msg.text, entities=msg.entities,
                           reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛠 Админка", callback_data="adm_home")],
                                                              [InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")]]))
    return True


# ================= Ручная проверка API (🩺 Проверить API) =================

LIVE_CHECK_TIMEOUT = 15  # секунд на один сервис; весь прогон ≈ самый медленный
# Cloudflare probe — реальный вызов модели (тратит нейроны): состояние обновляют
# только реальные запросы.
_LIVE_CHECK_REAL_ONLY = ("cloudflare",)
# Проверка ключа плюс состояние реальных запросов модели: «🩺 Проверить API» не показывает 🟢, пока модель на паузе.
_LIVE_CHECK_REAL_TOO = ("gemini", "groq", "github", "openrouter")
# Админ только что нажал кнопку — Telegram заведомо отвечает.
_LIVE_CHECK_EXCLUDED = ("telegram",)


def live_check(service: str) -> dict | None:
    """Один синхронный probe для админской проверки; запись — через probe()."""
    def result(status, seconds=None, detail=""):
        return {"service": service, "label": SPEC_BY_KEY[service].label,
                "status": status, "seconds": seconds, "detail": detail}

    if not _configured(service):
        return result("fail", detail="не подключена" if service == "database" else "ключ не настроен")
    if service in _LIVE_CHECK_REAL_ONLY:
        # Платный probe не делаем: статус — по последнему реальному запросу.
        state = provider_runtime.get_state(service)
        status = _display_status(state)
        if status == UNKNOWN:
            return None
        if status == OK:
            return result("ok", detail="по реальным запросам")
        return result("fail", detail=state.get("last_error") or "сервис не ответил")
    if service == "tavily" and provider_runtime.tavily_monthly_quota_exhausted():
        return result("limit", detail="лимит исчерпан")
    if service == "database":
        try:
            return result("ok", storage_driver.query_latency())
        except Exception:
            return result("fail", detail="нет подключения")
    before = provider_runtime.get_state(service) if service in _LIVE_CHECK_REAL_TOO else {}
    started = time.monotonic()
    ok = probe(service)
    seconds = time.monotonic() - started
    if ok and before.get("error_type") == "gone":
        return result("fail", seconds, before.get("last_error"))
    if ok and before:
        # Ключ отвечает, но список моделей ничего не говорит о самой модели: реальные запросы сейчас на паузе
        # после 429 — показываем это (⚠️), а не 🟢.
        if int(before.get("cooldown_until") or 0) > time.time():  # реальные запросы на паузе после 429
            reason = before.get("last_error") or "слишком много запросов"
            return result("limit", seconds, f"ключ рабочий; реальные запросы: {reason}")
    if ok:
        return result("ok", seconds)
    # probe() уже записал дружелюбную причину; сырые ошибки сюда не попадают.
    detail = provider_runtime.get_state(service).get("last_error") or "сервис не ответил"
    return result("fail", seconds, detail)


async def live_check_all() -> list[dict]:
    """Проверить все сервисы параллельно; порядок строк — как в SPECS."""
    import asyncio
    services = [spec.key for spec in SPECS if spec.key not in _LIVE_CHECK_EXCLUDED]
    loop = asyncio.get_running_loop()
    # Свой пул: общий executor asyncio на маленькой VM даёт 5–6 потоков и
    # растянул бы проверку на несколько «волн».
    pool = ThreadPoolExecutor(max_workers=len(services))

    async def one(service):
        try:
            return await asyncio.wait_for(
                loop.run_in_executor(pool, live_check, service), LIVE_CHECK_TIMEOUT,
            )
        except asyncio.TimeoutError:
            return {"service": service, "label": SPEC_BY_KEY[service].label, "status": "fail",
                    "seconds": float(LIVE_CHECK_TIMEOUT), "detail": "сервис не ответил"}
        except Exception:
            import logging
            logging.getLogger(__name__).exception("live check failed for %s", service)
            return {"service": service, "label": SPEC_BY_KEY[service].label, "status": "fail",
                    "seconds": None, "detail": "не удалось проверить"}

    try:
        results = await asyncio.gather(*(one(service) for service in services))
        return [result for result in results if result is not None]
    finally:
        # Зависший probe дорабатывает в фоне и сам запишет результат.
        pool.shutdown(wait=False)
