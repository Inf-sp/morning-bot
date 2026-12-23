"""Persistent API usage accounting for the admin API screen.

Only real external requests should call `record_*`. Cache hits are intentionally
not counted as API usage.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta


import config
import provider_runtime
import store

_log = logging.getLogger(__name__)

TAVILY_MONTHLY_LIMIT = 1000
TAVILY_SOFT_LIMIT = 900


def _now():
    return datetime.now(config.TZ)


def _local_request_counter(period_key, used_key, period, limit, consume):
    def mut(data):
        data = data if isinstance(data, dict) else {}
        if data.get(period_key) != period:
            data[period_key] = period
            data[used_key] = 0
        try:
            used = max(0, int(data.get(used_key) or 0))
        except (TypeError, ValueError):
            used = 0
        data[used_key] = used
        allowed = limit is None or used < limit
        if consume and allowed:
            used += 1
            data[used_key] = used
        remaining = max(limit - used, 0) if limit is not None else None
        return data, {"used": used, "remaining": remaining, "allowed": allowed}

    try:
        return store.mutate_kv(config.API_USAGE_KEY, mut)
    except Exception:
        return {"used": 0, "remaining": limit, "allowed": True}


def gemini_requests(model="", *, consume=False) -> dict:
    """Дневной локальный счётчик конкретной модели Gemini."""
    model = str(model or config.GEMINI_MODEL).strip().casefold()
    slug = "".join(char if char.isalnum() else "_" for char in model).strip("_")
    return _local_request_counter(
        f"gemini_{slug}_requests_date", f"gemini_{slug}_requests_used",
        _now().date().isoformat(), int(config.GEMINI_DAILY_LIMIT or 0) or None, consume,
    )


def _model_slug(model: str) -> str:
    return "".join(char if char.isalnum() else "_" for char in str(model or "").strip().casefold()).strip("_")


def groq_model_service(model: str) -> str:
    """Stable usage bucket for one Groq model's daily request quota."""
    return f"groq_model:{_model_slug(model)}"


# Нейроны Workers AI на миллион токенов (вход, выход) — по опубликованным тарифам моделей; бесплатно — 10 000 в день.
_CF_NEURON_RATES = {
    "gpt-oss-20b": (18182, 27273),
    "llama-3.1-8b-instruct-fast": (4119, 34868),  # модель по умолчанию; примерно, по тарифу Workers AI
    "mistral-small-3.1-24b-instruct": (31909, 50455),  # запасная (ai.CF_FALLBACK_MODEL)
    "llama-3.3-70b-instruct-fp8-fast": (26668, 204805),
}


def estimate_cloudflare_neurons(prompt: str, output: str, model: str = "") -> int:
    """Оценка нейронов Workers AI по токенам входа и выхода для модели (ответ API дневной счётчик не отдаёт)."""
    model = str(model or config.CF_MODEL)
    rate_in, rate_out = next((rates for name, rates in _CF_NEURON_RATES.items() if name in model),
                             _CF_NEURON_RATES["llama-3.3-70b-instruct-fp8-fast"])
    input_tokens = max(1, round(len(str(prompt or "")) / 4))
    output_tokens = max(1, round(len(str(output or "")) / 4))
    return max(1, round(input_tokens * rate_in / 1_000_000 + output_tokens * rate_out / 1_000_000))


def last_request_at(service: str) -> int | None:
    """Unix-время последнего реального запроса бота к сервису; None — запросов не было (проверки монитора не в счёт)."""
    try:
        data = store._load(config.API_USAGE_KEY)
        services = (data.get("services") or {}) if isinstance(data, dict) else {}
    except Exception:
        return None
    # У Groq учёт ведётся и по моделям («groq_model:<модель>») — берём самый свежий запрос сервиса.
    stamps = [int(svc.get("last_request_at")) for name, svc in services.items()
              if (name == service or name.startswith(f"{service}_model:")) and isinstance(svc, dict)
              and str(svc.get("last_request_at") or "").isdigit()]
    return max(stamps) if stamps else None


def service_usage(service: str) -> dict:
    """Фактический расход и последние rate-limit-заголовки без сетевых проверок."""
    try:
        data = store._load(config.API_USAGE_KEY)
        svc = ((data.get("services") or {}).get(service) or {}) if isinstance(data, dict) else {}
    except Exception:
        svc = {}
    return {
        "requests_today": _count(svc, "day", "requests"),
        "messages_today": _count(svc, "day", "messages"),
        "characters_today": _count(svc, "day", "characters"),
        "tokens_today": _count(svc, "day", "tokens"),
        "neurons_today": _count(svc, "day", "neurons"),
        "credits_month": _count(svc, "month", "credits"),
        "headers": dict(svc.get("last_headers") or {}),
        "last_error_reason": str(svc.get("last_error_reason") or ""),
        "last_error_at": int(svc.get("last_error_at") or 0),
        "last_success_at": int(svc.get("last_success_at") or 0),
    }


_PERIOD_LABEL = {"day": "дневного", "month": "месячного", "hour": "часового"}


def limit_state(service: str) -> dict | None:
    """Расход бесплатного лимита сервиса (config.API_FREE_LIMITS): {used, limit, period, share}; без лимита — None."""
    spec = config.API_FREE_LIMITS.get(service)
    if not spec or not spec[2]:
        return None
    period, unit, limit = spec
    try:
        data = store._load(config.API_USAGE_KEY)
        svc = ((data.get("services") or {}).get(service) or {}) if isinstance(data, dict) else {}
    except Exception:
        svc = {}
    limit = int(svc.get("plan_limit") or limit)  # тариф ключа из проверки сервиса (OpenRouter: 50 или 1000)
    used = _count(svc, period, unit)
    remote = svc.get("plan_used") or {}  # расход, который сообщил сам сервис (OpenRouter) за этот же период
    if remote.get("bucket") == _bucket(period):
        used = max(used, int(remote.get("used") or 0))
    return {"used": used, "limit": int(limit), "period": period, "share": used / int(limit)}


def set_plan_limit(service: str, limit: int | None, used: int | None = None) -> None:
    """Лимит по тарифу ключа и расход, которые увидела проверка сервиса; limit None — по config.API_FREE_LIMITS."""
    period = (config.API_FREE_LIMITS.get(service) or ("day",))[0]

    def mut(data):
        data = data or _template()
        svc = _service(data, service)
        if limit:
            svc["plan_limit"] = int(limit)
        else:
            svc.pop("plan_limit", None)
        if used is not None:
            svc["plan_used"] = {"bucket": _bucket(period), "used": int(used)}
        return data, True

    try:
        store.mutate_kv(config.API_USAGE_KEY, mut)
    except Exception:
        _log.debug("set_plan_limit: ignored error", exc_info=True)


def has_budget(service: str, share: float | None = None) -> bool:
    """False — израсходовано от share лимита (по умолчанию API_LIMIT_RESERVE_SHARE): дальше бот берёт резерв, а не
    тратит последнее."""
    state = limit_state(service)
    return state is None or state["share"] < (config.API_LIMIT_RESERVE_SHARE if share is None else share)


def limit_warning(service: str, label: str) -> str:
    """«YouTube — израсходовано 82% дневного лимита (8 200 из 10 000)»; меньше API_LIMIT_WARN_SHARE — ""."""
    state = limit_state(service)
    if not state or state["share"] < config.API_LIMIT_WARN_SHARE:
        return ""
    number = lambda value: f"{value:,}".replace(",", " ")  # noqa: E731
    text = (f"{label} — израсходовано {min(100, round(state['share'] * 100))}% "
            f"{_PERIOD_LABEL.get(state['period'], '')} лимита ({number(state['used'])} из {number(state['limit'])})")
    return text + (": бот перешёл на резерв" if state["share"] >= config.API_LIMIT_RESERVE_SHARE else "")


def tavily_budget() -> dict:
    """Local monthly budget view; never makes a Tavily network request."""
    usage = service_usage("tavily")
    used = int(usage["credits_month"])
    try:
        state = provider_runtime.get_state("tavily")
        total = int(state.get("quota_total") or TAVILY_MONTHLY_LIMIT)
        remaining = state.get("quota_remaining")
        if remaining is not None:
            used = max(used, max(0, total - int(remaining)))
    except (TypeError, ValueError):
        total = TAVILY_MONTHLY_LIMIT
    total = max(1, total)
    remaining = max(0, total - used)
    now = _now()
    next_month = (now.replace(day=28) + timedelta(days=4)).replace(day=1)
    remaining_days = max(1, (next_month.date() - now.date()).days)
    return {
        "used": used,
        "total": total,
        "remaining": remaining,
        "mode": "blocked" if used >= total else ("economy" if used >= TAVILY_SOFT_LIMIT else "normal"),
        "daily_budget": remaining // remaining_days,
    }


def record_tavily_event(scenario: str, event: str, *, credits: int = 0) -> None:
    """Scenario-level Tavily accounting for budget diagnostics, without PII."""
    scenario = "".join(char if char.isalnum() or char == "_" else "_" for char in str(scenario or "generic"))[:48]
    event = str(event or "request")[:32]
    month = _now().strftime("%Y-%m")

    def mut(data):
        data = data or _template()
        svc = _service(data, "tavily")
        stats = svc.setdefault("scenario_stats", {})
        row = stats.setdefault(month, {}).setdefault(scenario, {"requests": 0, "credits_used": 0, "cache_hits": 0, "skipped_policy": 0, "skipped_quota": 0, "basic_calls": 0, "advanced_calls": 0})
        if event in ("basic", "advanced"):
            row["requests"] += 1
            row["credits_used"] += max(0, int(credits or 0))
            row[f"{event}_calls"] += 1
        elif event in row:
            row[event] += 1
        return data, None

    try:
        store.mutate_kv(config.API_USAGE_KEY, mut)
    except Exception:
        _log.debug("record_tavily_event: ignored error", exc_info=True)


def _bucket(period: str, dt=None) -> str:
    dt = dt or _now()
    if period == "minute":
        return dt.strftime("%Y-%m-%dT%H:%M")
    if period == "hour":
        return dt.strftime("%Y-%m-%dT%H")
    if period == "month":
        return dt.strftime("%Y-%m")
    return dt.strftime("%Y-%m-%d")


def _template():
    return {"services": {}}


def _service(data, name: str):
    svc = data.setdefault("services", {}).setdefault(name, {})
    svc.setdefault("counts", {})
    svc.setdefault("errors", [])
    return svc


def _inc_count(svc: dict, period: str, unit: str, amount: int, dt=None) -> None:
    key = f"{period}:{unit}:{_bucket(period, dt)}"
    counts = svc.setdefault("counts", {})
    counts[key] = int(counts.get(key) or 0) + int(amount or 0)


def _count(svc: dict, period: str, unit: str, dt=None) -> int:
    key = f"{period}:{unit}:{_bucket(period, dt)}"
    return int((svc.get("counts") or {}).get(key) or 0)


# Счётчики читаются только за текущие минуту/час/день/месяц: без чистки
# минутные и часовые бакеты копились бы бесконечно и раздували общий KV-ключ.
_COUNT_RETENTION = {
    "minute": timedelta(hours=2),
    "hour": timedelta(days=2),
    "day": timedelta(days=40),
    "month": timedelta(days=400),
}


def _count_is_fresh(key: str, now) -> bool:
    period, _unit, bucket = (str(key).split(":", 2) + ["", ""])[:3]
    retention = _COUNT_RETENTION.get(period)
    return retention is None or bucket >= _bucket(period, now - retention)


def _prune(svc: dict, now_ts: int) -> None:
    now = datetime.fromtimestamp(now_ts, config.TZ)
    svc["counts"] = {
        key: value for key, value in (svc.get("counts") or {}).items()
        if _count_is_fresh(key, now)
    }
    cutoff = now_ts - 40 * 86400
    svc["errors"] = [e for e in (svc.get("errors") or [])[-20:] if int(e.get("ts") or 0) >= cutoff]
    svc["events"] = [e for e in (svc.get("events") or [])[-100:] if int(e.get("ts") or 0) >= cutoff]


def _append_event(svc: dict, event: dict, now_ts: int) -> None:
    events = svc.setdefault("events", [])
    events.append({"ts": now_ts, **event})
    svc["events"] = events[-100:]


def record_request(service: str, ok: bool = True, *, units: dict | None = None,
                   status_code: int | None = None, error: str = "",
                   latency_ms: int | None = None, headers: dict | None = None,
                   include_request: bool = True, monitor_result: bool = True) -> None:
    now = _now()
    now_ts = int(now.timestamp())
    units = ({"requests": 1} if include_request else {}) | (units or {})
    if ok and include_request:
        # Успешные запросы — отдельно: отказы (401, 429, сеть) лимит у сервиса не тратят и в расход не идут.
        units = {**units, "success": 1}

    def mut(data):
        data = data or _template()
        svc = _service(data, service)
        for unit, amount in units.items():
            for period in ("minute", "hour", "day", "month"):
                _inc_count(svc, period, unit, int(amount or 0), now)
        svc["last_request_at"] = now_ts
        svc["last_ok"] = bool(ok)
        if ok:
            svc["last_success_at"] = now_ts
        else:
            svc["last_error_at"] = now_ts
            svc["last_error_reason"] = str(error or f"HTTP {status_code or '?'}")[:120]
            if status_code == 429 or "rate" in str(error).lower():
                svc["rate_limit_errors"] = int(svc.get("rate_limit_errors") or 0) + 1
                svc["last_rate_limit_at"] = now_ts
            svc.setdefault("errors", []).append({
                "ts": now_ts,
                "status_code": status_code,
                "reason": str(error or "")[:120],
            })
        if latency_ms is not None:
            prev_n = int(svc.get("latency_count") or 0)
            prev_avg = int(svc.get("avg_latency_ms") or 0)
            svc["latency_count"] = prev_n + 1
            svc["avg_latency_ms"] = round((prev_avg * prev_n + int(latency_ms)) / (prev_n + 1))
        if headers:
            svc["last_headers"] = {
                k: str(v)[:80] for k, v in headers.items()
                if str(k).lower().startswith((
                    "x-ratelimit", "ratelimit", "retry-after", "x-api-quota",
                ))
            }
        _prune(svc, now_ts)
        return data, True

    try:
        store.mutate_kv(config.API_USAGE_KEY, mut)
    except Exception:
        _log.debug("record_request: ignored error", exc_info=True)
    if monitor_result:
        try:
            provider_runtime.record_result(
                service, ok, status_code=status_code, error=error, headers=headers,
                latency_ms=latency_ms,
            )
        except Exception:
            # Usage accounting must never make a product request fail.
            _log.debug("record_request: ignored error", exc_info=True)


def set_gemini_rate_limit(*, limit_scope: str = "", retry_after: int | None = None,
                          cooldown_until: int | None = None, message: str = "") -> None:
    now_ts = int(_now().timestamp())
    scope = (limit_scope or "limit").upper()
    until = int(cooldown_until or (now_ts + max(60, int(retry_after or 0))))

    def mut(data):
        data = data or _template()
        svc = _service(data, "gemini")
        svc["last_ok"] = False
        svc["last_error_at"] = now_ts
        svc["last_error_reason"] = f"лимит {scope}".strip()
        svc["last_rate_limit_at"] = now_ts
        svc["last_429_at"] = now_ts
        svc["cooldown_until"] = until
        svc["cooldown_scope"] = scope
        svc["last_retry_after"] = int(retry_after or 0)
        _append_event(svc, {
            "type": "rate_limit",
            "limit_scope": scope,
            "retry_after": int(retry_after or 0),
            "cooldown_until": until,
            "message": str(message or "")[:120],
        }, now_ts)
        _prune(svc, now_ts)
        return data, True

    try:
        store.mutate_kv(config.API_USAGE_KEY, mut)
    except Exception:
        _log.debug("set_gemini_rate_limit: ignored error", exc_info=True)
    try:
        provider_runtime.record_result(
            "gemini", False, status_code=429, error=message or f"quota {scope}",
        )
    except Exception:
        _log.debug("set_gemini_rate_limit: ignored error", exc_info=True)


def record_gemini_fallback(*, target: str = "local", reason: str = "") -> None:
    now_ts = int(_now().timestamp())

    def mut(data):
        data = data or _template()
        svc = _service(data, "gemini")
        svc["last_fallback_at"] = now_ts
        svc["fallback_count"] = int(svc.get("fallback_count") or 0) + 1
        _append_event(svc, {
            "type": "fallback",
            "target": str(target or "local")[:40],
            "reason": str(reason or "")[:80],
        }, now_ts)
        _prune(svc, now_ts)
        return data, True

    try:
        store.mutate_kv(config.API_USAGE_KEY, mut)
    except Exception:
        _log.debug("record_gemini_fallback: ignored error", exc_info=True)
    try:
        provider_runtime.activate_fallback("gemini", target, reason=reason)
    except Exception:
        _log.debug("record_gemini_fallback: ignored error", exc_info=True)


def should_log_gemini_limit(dedup_token: str) -> bool:
    """Персистентная дедупликация лог-записей о лимите Gemini.

    Переживает рестарт процесса: без этого каждый деплой/рестарт
    сбрасывал бы in-memory дедуп и плодил дубли записей об одном и том же
    ещё не истёкшем cooldown.
    """
    result = {"log": False}

    def mut(data):
        data = data or _template()
        svc = _service(data, "gemini")
        if svc.get("last_logged_dedup_token") == dedup_token:
            return data, False
        svc["last_logged_dedup_token"] = dedup_token
        result["log"] = True
        return data, True

    try:
        store.mutate_kv(config.API_USAGE_KEY, mut)
    except Exception:
        return True
    return result["log"]


def gemini_state(period_days: int = 1) -> dict:
    try:
        data = store._load(config.API_USAGE_KEY)
        svc = ((data.get("services") or {}).get("gemini") or {}) if isinstance(data, dict) else {}
    except Exception:
        svc = {}
    cutoff = int(time.time() - period_days * 86400)
    events = [e for e in (svc.get("events") or []) if int(e.get("ts") or 0) >= cutoff]
    cooldown_until = int(svc.get("cooldown_until") or 0)
    now_ts = int(time.time())
    return {
        "last_429_at": int(svc.get("last_429_at") or svc.get("last_rate_limit_at") or 0),
        "cooldown_until": cooldown_until,
        "cooldown_active": cooldown_until > now_ts,
        "cooldown_seconds": max(0, cooldown_until - now_ts),
        "cooldown_scope": str(svc.get("cooldown_scope") or "").upper(),
        "last_retry_after": int(svc.get("last_retry_after") or 0),
        "rate_limits": sum(1 for e in events if e.get("type") == "rate_limit"),
        "fallbacks": sum(1 for e in events if e.get("type") == "fallback"),
        "events": events,
        "last_error_reason": svc.get("last_error_reason") or "",
    }


def record_cache_hit(service: str) -> None:
    now = _now()

    def mut(data):
        data = data or _template()
        svc = _service(data, service)
        _inc_count(svc, "day", "cache_hits", 1, now)
        return data, True

    try:
        store.mutate_kv(config.API_USAGE_KEY, mut)
    except Exception:
        _log.debug("record_cache_hit: ignored error", exc_info=True)


def seconds_until_gemini_slot(limit: int = 4, window: int = 60) -> float:
    data = store._load(config.API_USAGE_KEY)
    svc = ((data.get("services") or {}).get("gemini") or {}) if isinstance(data, dict) else {}
    starts = []
    now = _now()
    for i in (0, 1):
        minute = now - timedelta(minutes=i)
        bucket_start = minute.replace(second=0, microsecond=0)
        used = _count(svc, "minute", "requests", bucket_start)
        starts.extend([bucket_start.timestamp()] * used)
    cutoff = time.time() - window
    starts = sorted(ts for ts in starts if ts >= cutoff)
    if len(starts) < limit:
        return 0
    return max(0, window - (time.time() - starts[0]))


# ---------- ИИ по разделам ----------
_AI_MODULE_DAYS = 14


def response_tokens(payload) -> tuple[int, int]:
    """(вход, выход) токенов из ответа провайдера: Gemini — usageMetadata (выход вместе с «размышлениями»),
    OpenAI-совместимые и Cloudflare — usage; нет данных — (0, 0)."""
    if not isinstance(payload, dict):
        return 0, 0
    meta = payload.get("usageMetadata")
    if isinstance(meta, dict):
        return (int(meta.get("promptTokenCount") or 0),
                int(meta.get("candidatesTokenCount") or 0) + int(meta.get("thoughtsTokenCount") or 0))
    result = payload.get("result")
    usage = payload.get("usage") or (result.get("usage") if isinstance(result, dict) else None)
    if isinstance(usage, dict):
        return int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
    return 0, 0


def record_ai_module(module: str, *, provider: str = "", ok: bool = True, tokens_in: int = 0,
                     tokens_out: int = 0, cached: bool = False, background: bool = False) -> None:
    """Один запрос раздела к ИИ (или ответ из кэша) — в дневной счётчик; сбой учёта бота не роняет."""
    module = str(module or "other")
    day = _bucket("day")
    cutoff = _bucket("day", _now() - timedelta(days=_AI_MODULE_DAYS))

    def mut(data):
        data = data if isinstance(data, dict) else {}
        for old in [key for key in data if key < cutoff]:
            data.pop(old, None)
        row = data.setdefault(day, {}).setdefault(module, {})
        if cached:
            row["cache"] = int(row.get("cache") or 0) + 1
            return data, None
        row["req"] = int(row.get("req") or 0) + 1
        if not ok:
            row["fail"] = int(row.get("fail") or 0) + 1
        if background:
            row["bg"] = int(row.get("bg") or 0) + 1
        row["in"] = int(row.get("in") or 0) + int(tokens_in or 0)
        row["out"] = int(row.get("out") or 0) + int(tokens_out or 0)
        if provider:
            providers = row.setdefault("providers", {})
            providers[provider] = int(providers.get(provider) or 0) + 1
        return data, None

    try:
        store.mutate_kv(config.AI_MODULE_USAGE_KEY, mut)
    except Exception:
        _log.debug("record_ai_module: ignored error", exc_info=True)


def ai_module_usage(days: int = 1) -> dict:
    """Сумма по разделам за последние days дней (сегодня — 1): {раздел: {req, fail, in, out, cache, bg, providers}}."""
    try:
        data = store._load(config.AI_MODULE_USAGE_KEY) or {}
    except Exception:
        return {}
    since = _bucket("day", _now() - timedelta(days=max(1, days) - 1))
    total = {}
    for day, modules in data.items():
        if day < since or not isinstance(modules, dict):
            continue
        for module, row in modules.items():
            out = total.setdefault(module, {"req": 0, "fail": 0, "in": 0, "out": 0, "cache": 0, "bg": 0,
                                            "providers": {}})
            for key in ("req", "fail", "in", "out", "cache", "bg"):
                out[key] += int((row or {}).get(key) or 0)
            for provider, count in ((row or {}).get("providers") or {}).items():
                out["providers"][provider] = out["providers"].get(provider, 0) + int(count or 0)
    return total
