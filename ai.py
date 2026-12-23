import asyncio
import contextlib
import contextvars
import functools
import inspect
import logging
import re
import json
import time
import threading
import os
import requests
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import base64
from typing import Literal
import api_usage
import config
import provider_runtime
import store
import secure
import tracking

_log = logging.getLogger(__name__)
_GEMINI_RATE_LOCK = threading.Lock()
_GEMINI_RESERVED = []  # начало запросов Gemini, ещё не учтённых в api_usage (идут или ждут слот)
_GEMINI_PER_MINUTE, _GEMINI_WINDOW = 4, 60
# Groq бесплатно ограничивает запросы в минуту: фоновые запросы (ночной прогрев) идут не чаще раза в
# _GROQ_BACKGROUND_GAP секунд, чтобы пачка не ловила 429; живые запросы не ждут, но отметка общая.
_GROQ_PACE_LOCK = threading.Lock()
_GROQ_LAST_REQUEST = [0.0]
_GROQ_BACKGROUND_GAP = 4.0
# Бесплатный Groq — 8000 токенов в минуту; фон занимает не больше 6000, остальное — живым запросам.
_GROQ_WINDOW_SECONDS = 60.0
_GROQ_BACKGROUND_TPM = 6000
_GROQ_WINDOW: list[tuple[float, int]] = []
# Gemini: короткий ответ ждём 5 с, большой (меню, рецепт, карточка — от _GEMINI_HEAVY_TOKENS) — до 12 с:
# иначе он не успевает и запрос уходит по резервам до самого OpenRouter.
_GEMINI_HEAVY_TOKENS = 600
_GEMINI_HEAVY_TIMEOUT = 12.0
_ACTIVE_DEADLINE = contextvars.ContextVar("ai_deadline", default=None)
STANDARD_BUDGET_SECONDS = 10.0
COMPLEX_BUDGET_SECONDS = 15.0
# Live calls made inside a user action (button/text) without an explicit
# budget_seconds: the reserve must answer before the user gives up.
LIVE_INTERACTIVE_BUDGET_SECONDS = 8.0
# Background mode (night warm-up etc.): nobody is waiting, a slow primary may
# be waited for instead of falling back to a weaker reserve.
BACKGROUND_BUDGET_SECONDS = 120.0
BACKGROUND_PROVIDER_TIMEOUT_SECONDS = 50.0
BACKGROUND_RETRY_PAUSE_SECONDS = 2.0
_AI_MODE = contextvars.ContextVar("ai_mode", default="live")
# Раздел текущего AI-вызова — для счётчика «ИИ по разделам» (api_usage.record_ai_module); пусто — служебный запрос.
_AI_MODULE = contextvars.ContextVar("ai_module", default="")
# JSON-схема ответа текущего llm_json: провайдеру — как структурный вывод, ответу — как проверка.
_AI_SCHEMA = contextvars.ContextVar("ai_schema", default=None)
_SCHEMA_UNSUPPORTED = set()  # провайдеры, отклонившие схему (400): до перезапуска им — обычный JSON-режим

_SCHEMA_TYPES = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float),
                 "boolean": bool, "null": type(None)}


def schema_errors(value, schema, path="$") -> list:
    """Расхождения значения со схемой (подмножество JSON Schema: type, properties, required, items, enum);
    пусто — подходит. Лишние поля не ошибка."""
    if not isinstance(schema, dict):
        return []
    errors = []
    kinds = schema.get("type")
    kinds = [kinds] if isinstance(kinds, str) else list(kinds or [])
    if kinds:
        python_types = tuple(t for kind in kinds for t in (_SCHEMA_TYPES.get(kind),) if t is not None)
        flat = tuple(item for t in python_types for item in (t if isinstance(t, tuple) else (t,)))
        wrong_bool = isinstance(value, bool) and not any(kind == "boolean" for kind in kinds)
        # Число строкой («7») принимаем: разделы и так приводят его через int(), а провайдер без схемы так пишет.
        numeric_text = isinstance(value, str) and {"integer", "number"} & set(kinds) and re.fullmatch(
            r"\s*-?\d+(?:[.,]\d+)?\s*", value)
        if flat and (not isinstance(value, flat) or wrong_bool) and not numeric_text:
            return [f"{path}: ожидался {'/'.join(kinds)}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: не из списка")
    if isinstance(value, dict):
        for key in schema.get("required") or []:
            if key not in value:
                errors.append(f"{path}.{key}: нет поля")
        for key, sub in (schema.get("properties") or {}).items():
            if key in value:
                errors += schema_errors(value[key], sub, f"{path}.{key}")
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            errors += schema_errors(item, schema["items"], f"{path}[{index}]")
    return errors


def schema_object(properties: dict, required=()) -> dict:
    """Схема объекта: {"name": "string", "fame": "integer", "facts": schema_strings()} → JSON Schema."""
    return {"type": "object",
            "properties": {key: ({"type": kind} if isinstance(kind, str) else kind) for key, kind in properties.items()},
            "required": list(required)}


def schema_list(key: str, item: dict, required=(), extra=None) -> dict:
    """{key: [объект item]} — частый вид ответа («items», «phrases», «events»); extra — другие поля верхнего уровня."""
    return schema_object({key: {"type": "array", "items": schema_object(item, required)}, **(extra or {})}, (key,))


def schema_strings(key: str) -> dict:
    """{key: ["…", "…"]}."""
    return schema_object({key: {"type": "array", "items": {"type": "string"}}}, (key,))


def _schema_for(provider):
    """Схема для провайдера: есть в вызове и он её не отклонял."""
    schema = _AI_SCHEMA.get()
    return schema if schema and _monitor_name(provider) not in _SCHEMA_UNSUPPORTED else None


def _openai_json_format(provider):
    schema = _schema_for(provider)
    if schema:
        return {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema, "strict": False}}
    return {"type": "json_object"}


def _record_module(provider, ok, payload=None):
    module = _AI_MODULE.get()
    if not module:
        return
    tokens_in, tokens_out = api_usage.response_tokens(payload) if ok else (0, 0)
    api_usage.record_ai_module(module, provider=provider, ok=ok, tokens_in=tokens_in, tokens_out=tokens_out,
                               background=_is_background())
OPENROUTER_FALLBACK_RESERVE_SECONDS = 2.5
# Хватает на честную попытку каждого резерва; ожидание видно в живом черновике.
FREE_CHAT_BUDGET_SECONDS = 15.0
# Потолок, а не длина: краткость задаёт системная инструкция. 350 обрезали ответ посреди фразы — у gpt-oss
# в этот лимит входят и «размышления», а ответ со свежими фактами («Что известно:» и пункты) длиннее.
FREE_CHAT_MAX_TOKENS = 1000
FREE_CHAT_ROUTE_VERSION = "free-chat-concise-v7"  # 7 — город пользователя не переносится на других людей
FREE_CHAT_SCENARIO = "assistant/free_chat"
FREE_CHAT_TIER = "smart"
_FREE_CHAT_PROVIDER_TIMEOUTS = {
    "gemini": 5.0,
    "github": 4.0,
    "groq": 4.0,
    "groq_standard": 4.0,
    "cf": 4.0,
    "openrouter": 5.0,
}
_MIN_USEFUL_PROVIDER_ATTEMPT_SECONDS = 1.0
_COMPLEX_MODULE_PREFIXES = (
    "assistant", "food", "cooking", "recipe", "wardrobe", "leisure", "learning",
)

GROQ_SIMPLE = "groq_simple"
GROQ_STANDARD = "groq_standard"
GROQ_COMPLEX = "groq_complex"
_ROUTE_PROVIDER_BASE = {
    GROQ_SIMPLE: "groq",
    GROQ_STANDARD: "groq",
    GROQ_COMPLEX: "groq",
}

# ---------- AI traffic log ----------
LOCAL_FALLBACK_TEXT = "Не получилось подготовить ответ. Попробуй ещё раз через минуту."

PrivacyLevel = Literal["public", "personal", "sensitive"]
ResponseMode = Literal["plain_text", "json", "structured", "tool_call"]


@dataclass(frozen=True)
class FallbackPolicy:
    fallback_allowed: bool = False
    privacy_level: PrivacyLevel = "personal"
    response_mode: ResponseMode = "plain_text"
    allow_personal_openrouter: bool = False

    @property
    def openrouter_allowed(self) -> bool:
        if self.fallback_allowed is not True:
            return False
        if self.response_mode not in ("plain_text", "json"):
            return False
        if self.privacy_level == "public":
            return True
        if self.privacy_level == "personal" and self.allow_personal_openrouter:
            return True
        return False


class LLMProviderError(Exception):
    def __init__(self, provider: str, message: str, status_code: int | None = None,
                 temporary: bool = False, error_type: str = "provider_error",
                 retry_after: int | None = None, limit_scope: str = "",
                 cooldown_until: int | None = None):
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.temporary = temporary
        self.error_type = error_type
        self.retry_after = retry_after
        self.limit_scope = limit_scope
        self.cooldown_until = cooldown_until


class _PartialStreamError(Exception):
    """Provider stream failed after it had already yielded visible text."""

    def __init__(self, error, partial):
        super().__init__(str(error))
        self.error = error
        self.partial = str(partial or "")


class StreamOutputInterrupted(Exception):
    """Safe user-facing outcome for an interrupted visible stream."""

    def __init__(self):
        super().__init__("⏳ Ответ оборвался. Отправь сообщение ещё раз.")


@contextlib.contextmanager
def background_mode():
    """Run ai.llm/allm/llm_json/allm_json calls inside with background limits.

    A contextvar: works around sync and async code and is copied into
    asyncio.to_thread. Never sends anything to users by itself.
    """
    token = _AI_MODE.set("background")
    try:
        yield
    finally:
        _AI_MODE.reset(token)


_PROVIDER_TIMEOUT = contextvars.ContextVar("ai_provider_timeout", default=None)


@contextlib.contextmanager
def provider_timeout(seconds):
    """Долгая интерактивная задача (разбор слова): одна попытка провайдера до ``seconds``.

    Короткие кэпы рассчитаны на мгновенные ответы в чате; крупному JSON их мало,
    и Gemini не успевал собрать карточку слова. Общий дедлайн цепочки сохраняется.
    """
    token = _PROVIDER_TIMEOUT.set(float(seconds))
    try:
        yield
    finally:
        _PROVIDER_TIMEOUT.reset(token)


def background_job(job):
    """Wrap an async scheduler job so every AI call inside runs in background_mode."""
    @functools.wraps(job)
    async def run(*args, **kwargs):
        with background_mode():
            return await job(*args, **kwargs)
    return run


def _is_background() -> bool:
    return _AI_MODE.get() == "background"


def _budget_for_module(module: str) -> float:
    module = str(module or "").casefold()
    if module.startswith(_COMPLEX_MODULE_PREFIXES):
        return COMPLEX_BUDGET_SECONDS
    return STANDARD_BUDGET_SECONDS


def _remaining_seconds() -> float | None:
    deadline = _ACTIVE_DEADLINE.get()
    if deadline is None:
        return None
    return max(0.0, float(deadline) - time.monotonic())


provider_runtime.remaining_seconds_hook = _remaining_seconds  # срок цепочки — для учёта таймаутов


def _deadline_error() -> LLMProviderError:
    return LLMProviderError(
        "chain", "response deadline exceeded", temporary=True,
        error_type="deadline",
    )


def _bounded_timeout(timeout) -> float:
    remaining = _remaining_seconds()
    if remaining is None:
        return float(timeout)
    if remaining <= 0.2:
        raise _deadline_error()
    return max(0.2, min(float(timeout), remaining))


def _run_with_deadline(module, budget_seconds, call):
    if _ACTIVE_DEADLINE.get() is not None:
        remaining = _remaining_seconds()
        if remaining is not None and remaining <= 0.2:
            raise _deadline_error()
        return call()
    if _is_background():
        budget = BACKGROUND_BUDGET_SECONDS
    else:
        budget = float(budget_seconds or _budget_for_module(module))
        try:
            if not budget_seconds and tracking.current_action() is not None:
                budget = min(budget, LIVE_INTERACTIVE_BUDGET_SECONDS)
            action_remaining = tracking.remaining_action_seconds()
            if action_remaining is not None:
                budget = min(budget, action_remaining)
        except Exception:
            _log.debug("_run_with_deadline: ignored error", exc_info=True)
    if budget <= 0.2:
        raise _deadline_error()
    token = _ACTIVE_DEADLINE.set(time.monotonic() + budget)
    try:
        return call()
    finally:
        _ACTIVE_DEADLINE.reset(token)


def _run_provider_attempt(call, *, reserve_seconds=0.0):
    """Ограничивает одну попытку, сохраняя время следующим AI-резервам."""
    outer_deadline = _ACTIVE_DEADLINE.get()
    if outer_deadline is None or reserve_seconds <= 0:
        return call()
    now = time.monotonic()
    attempt_deadline = min(
        float(outer_deadline),
        max(now + 0.2, float(outer_deadline) - float(reserve_seconds)),
    )
    token = _ACTIVE_DEADLINE.set(attempt_deadline)
    try:
        return call()
    finally:
        _ACTIVE_DEADLINE.reset(token)


def _reserve_for_later_providers(order, index, policy):
    """Возвращает минимальное время, которое нельзя отдавать текущей модели."""
    later = tuple(order[index + 1:])
    regular_reserves = sum(
        1 for name in later if name != "openrouter"
    ) * _MIN_USEFUL_PROVIDER_ATTEMPT_SECONDS
    openrouter_reserve = (
        OPENROUTER_FALLBACK_RESERVE_SECONDS
        if policy.openrouter_allowed and "openrouter" in later and config.OPENROUTER_API_KEY
        else 0.0
    )
    return regular_reserves + openrouter_reserve


def _is_temporary_status(status_code):
    return status_code in (429, 502, 503, 504)


def _is_temporary_exception(exc):
    if isinstance(exc, LLMProviderError):
        return exc.temporary
    return isinstance(exc, (
        requests.exceptions.Timeout,
        requests.exceptions.ConnectTimeout,
        requests.exceptions.ReadTimeout,
        requests.exceptions.ConnectionError,
    ))

_TIMEOUT_CAPS = {
    "gemini": 6.0,
    "github": 5.0,
    "groq": 5.0,
    "cf": 4.0,
}


def _timeout_cap(name: str):
    return _TIMEOUT_CAPS.get(name)


_AI_CACHE_MAX = 300
_AI_CACHE_TTLS = {
    "food": 24 * 3600,
    "leisure": 18 * 3600,
    "wardrobe": 18 * 3600,
    "learning_explain": 14 * 86400,
    "learning_dict_add": 30 * 86400,
    # Разбор концертов из веб-текста: в промпте дата дня, результат и так хранится неделю по артисту —
    # долгий AI-кэш не попадал и только вытеснял полезные записи.
    "leisure_concerts": 2 * 86400,
    "ns": 2 * 86400,  # перевод сбоя NS: тот же сбой у всех пользователей города — один запрос
    "learning_game": 14 * 86400,  # факт об ответе загадки
    "deploy": 10 * 365 * 86400,
}


def _cache_ttl(module: str, response_mode: ResponseMode) -> int:
    module = module or ""
    if module == "learning":
        return 0
    if module in _AI_CACHE_TTLS:
        return _AI_CACHE_TTLS[module]
    return 0


def _normalise_cache_context(value):
    """Make structured cache input stable without storing its raw values."""
    if isinstance(value, str):
        return re.sub(r"\s+", " ", value).strip()
    if isinstance(value, dict):
        return {
            str(key): _normalise_cache_context(item)
            for key, item in sorted(value.items(), key=lambda item: str(item[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_normalise_cache_context(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(
            (_normalise_cache_context(item) for item in value),
            key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True),
        )
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return re.sub(r"\s+", " ", str(value)).strip()


def _cache_key(provider_order, prompt, max_tokens, temperature, module, response_mode,
               cache_context=None):
    """Cache a semantic answer, independently from the current reserve chain.

    Personal recommendation flows pass a structured context.  It deliberately
    replaces the rendered prompt, so copy edits and provider order do not create
    a second expensive request for the same scenario.
    """
    raw = json.dumps({
        "context": _normalise_cache_context(cache_context) if cache_context is not None else None,
        "prompt": "" if cache_context is not None else re.sub(r"\s+", " ", str(prompt or "")).strip(),
        "max_tokens": max_tokens,
        "temperature": temperature,
        "module": module or "",
        "mode": response_mode,
    }, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _cache_get(key: str, ttl: int):
    if ttl <= 0:
        return None
    try:
        data = store._load(config.AI_RESPONSE_CACHE_KEY)
        entry = (data.get("items") or {}).get(key)
        if not entry:
            return None
        if time.time() - int(entry.get("ts") or 0) > ttl:
            return None
        api_usage.record_cache_hit("gemini")
        return entry.get("value")
    except Exception:
        return None


def _is_cacheable_response(out: str, response_mode: str) -> bool:
    """Не кэшируем ответ в json-режиме, если он не парсится как JSON — иначе
    один невалидный ответ модели (например, лишняя кавычка внутри строки)
    навсегда застревает в кэше на TTL модуля (до 30 дней), и повторные попытки
    пользователя получают тот же сломанный ответ вместо новой генерации."""
    if response_mode != "json":
        return True
    try:
        _parse_json_response(out)
        return True
    except ValueError:
        return False


def _cache_set(key: str, value):
    if value is None:
        return
    try:
        def change(data):
            items = data.setdefault("items", {})
            items[key] = {"ts": int(time.time()), "value": value}
            if len(items) > _AI_CACHE_MAX:
                oldest = sorted(
                    items.items(), key=lambda kv: int((kv[1] or {}).get("ts") or 0)
                )
                for old_key, _entry in oldest[:len(items) - _AI_CACHE_MAX]:
                    items.pop(old_key, None)
            return data, None

        store.mutate_kv(config.AI_RESPONSE_CACHE_KEY, change)
    except Exception:
        _log.debug("_cache_set: ignored error", exc_info=True)


def _cache_delete(key: str):
    try:
        def change(data):
            items = data.get("items") or {}
            items.pop(key, None)
            return data, None

        store.mutate_kv(config.AI_RESPONSE_CACHE_KEY, change)
    except Exception:
        _log.debug("_cache_delete: ignored error", exc_info=True)


def _parse_retry_seconds(headers=None, body="") -> int | None:
    try:
        val = int((headers or {}).get("Retry-After") or 0)
        if val > 0:
            return val
    except Exception:
        _log.debug("_parse_retry_seconds: ignored error", exc_info=True)
    text = body or ""
    try:
        data = json.loads(text)
        for detail in ((data.get("error") or {}).get("details") or []):
            delay = detail.get("retryDelay") or detail.get("retry_delay")
            if isinstance(delay, str):
                m = re.match(r"(\d+)s$", delay.strip())
                if m:
                    return int(m.group(1))
    except Exception:
        _log.debug("_parse_retry_seconds: ignored error", exc_info=True)
    m = re.search(r"retry(?: after|Delay)?[^\d]{0,20}(\d+)\s*s", text, re.I)
    return int(m.group(1)) if m else None


def _provider_model_name(provider: str) -> str:
    provider = (provider or "").strip()
    if provider == GROQ_SIMPLE:
        return _resolve_model(config.GROQ_SIMPLE_MODEL)
    if provider == GROQ_STANDARD:
        return _resolve_model(config.GROQ_STANDARD_MODEL)
    if provider == GROQ_COMPLEX:
        return _resolve_model(config.GROQ_COMPLEX_MODEL)
    if provider == "gemini":
        return _resolve_model(config.GEMINI_MODEL)
    if provider == "groq":
        return _resolve_model(config.GROQ_STANDARD_MODEL)
    if provider == "cf":
        return _resolve_model(config.CF_MODEL)
    if provider in _OPENAI_COMPATIBLE:
        return _resolve_model(_OPENAI_COMPATIBLE[provider][2]())
    return ""


def _extract_json_text(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return text
    fence = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.S | re.I)
    if fence:
        return fence.group(1).strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I).strip()
        text = re.sub(r"\s*```$", "", text).strip()
    return text


def _next_local_day_seconds() -> int:
    now = datetime.now(config.TZ)
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
    return max(3600, int((tomorrow - now).total_seconds()))


GEMINI_BILLING_PAUSE_SECONDS = 3 * 3600  # кредиты кончились: повтор раз в 3 часа, а не каждую минуту
_BILLING_MARKERS = ("prepayment credits", "credits are depleted", "billing", "payment required",
                    "insufficient credit", "out of credits")


def is_billing_error(status_code=None, body="") -> bool:
    """Закончились оплаченные кредиты (Gemini: 402 «Your prepayment credits are depleted») — не лимит запросов: само
    не пройдёт, нужно пополнить счёт или сменить ключ."""
    return int(status_code or 0) == 402 or any(marker in str(body or "").lower() for marker in _BILLING_MARKERS)


def _classify_gemini_limit(body="", headers=None) -> tuple[str, int | None, int]:
    text = (body or "")
    low = text.lower()
    retry_after = _parse_retry_seconds(headers, text)
    if is_billing_error(body=text):
        return "billing", retry_after, GEMINI_BILLING_PAUSE_SECONDS
    compact = re.sub(r"[^a-z0-9]+", "", low)
    if any(x in compact for x in ("requestsperday", "perday", "rpd", "daily")):
        return "RPD", retry_after, _next_local_day_seconds()
    if any(x in compact for x in ("tokensperminute", "tpm")):
        return "TPM", retry_after, max(60, min(int(retry_after or 60), 300))
    if any(x in compact for x in ("requestsperminute", "perminute", "rpm")):
        return "RPM", retry_after, max(60, min(int(retry_after or 60), 300))
    if "resource_exhausted" in low or "too many requests" in low or "quota" in low:
        return "limit", retry_after, max(60, min(int(retry_after or 60), 300))
    return "", retry_after, max(60, min(int(retry_after or 60), 300))


def _gemini_cooldown_error():
    state = api_usage.gemini_state(1)
    if not state.get("cooldown_active"):
        return None
    retry_after = int(state.get("cooldown_seconds") or 0)
    scope = state.get("cooldown_scope") or "limit"
    return LLMProviderError(
        "gemini",
        f"gemini cooldown {scope}: retry after {retry_after}s",
        status_code=429,
        temporary=True,
        error_type="rate_limit",
        retry_after=retry_after,
        limit_scope=scope,
        cooldown_until=int(state.get("cooldown_until") or 0),
    )


def _cooldown_phrase(seconds: int) -> str:
    seconds = max(0, int(seconds or 0))
    if seconds < 90:
        return f"{max(1, seconds)} сек"
    minutes = max(1, round(seconds / 60))
    return f"{minutes} мин"


def _log_gemini_limit(kind: str, err: Exception | None = None, fallback: bool = False):
    try:
        state = api_usage.gemini_state(1)
        scope = (getattr(err, "limit_scope", "") or state.get("cooldown_scope") or "").upper()
        cooldown_until = int(getattr(err, "cooldown_until", None) or state.get("cooldown_until") or 0)
        if scope in ("RPD", "BILLING"):
            seconds = state.get("cooldown_seconds") or max(
                0, cooldown_until - int(time.time()),
            )
        else:
            seconds = getattr(err, "retry_after", None) or state.get("cooldown_seconds") or 0
        dedup_token = f"{kind or 'gemini_rate_limit'}:{scope or 'limit'}:{cooldown_until}:{bool(fallback)}"
        if not api_usage.should_log_gemini_limit(dedup_token):
            return
        first = ("Gemini · закончились оплаченные кредиты — пополни счёт в AI Studio или смени ключ"
                 if scope == "BILLING" else f"Gemini · лимит {scope}".strip())
        second = "Fallback включён" if fallback else "Fallback будет использован"
        if seconds:
            second += f" · повтор после {_cooldown_phrase(int(seconds))}"
        else:
            second += " · повтор после cooldown"
        action_trace = tracking.current_action()
        section = action_trace.section if action_trace and action_trace.section else "Система"
        tracking.log_error(
            "llm", f"{first}\n{second}", kind=kind or "gemini_rate_limit",
            section=section, action="сработал лимит провайдера",
            service="Gemini", fallback="автоматический резерв" if fallback else "",
        )
    except Exception:
        _log.debug("_log_gemini_limit: ignored error", exc_info=True)

def _is_json_validation_error(status_code, body="") -> bool:
    if int(status_code or 0) != 400:
        return False
    text = str(body or "").casefold()
    return "failed to validate json" in text or "failed_generation" in text


# Запасные модели на случай, если провайдер снял модель из настроек (404, 410):
# постоянный алиас Google на актуальную Flash, стабильная модель Groq и модель из каталога Workers AI.
GEMINI_FALLBACK_MODEL = "gemini-flash-latest"
GROQ_FALLBACK_MODEL = "openai/gpt-oss-120b"
CF_FALLBACK_MODEL = "@cf/mistralai/mistral-small-3.1-24b-instruct"
# OpenAI-совместимые резервы: (адрес, ключ, модель из config, запасная модель при 404).
_OPENAI_COMPATIBLE = {
    "github": ("https://models.github.ai/inference/chat/completions",
               lambda: config.GITHUB_API_KEY, lambda: config.GITHUB_MODEL, "openai/gpt-4o-mini"),
}
_MODEL_OVERRIDES = {}


def _resolve_model(model):
    return _MODEL_OVERRIDES.get(model, model)


def _gemini_thinking(model):
    """Gemini 2.x отключает размышления бюджетом 0, Gemini 3+ — минимальным уровнем."""
    return {"thinkingBudget": 0} if str(model).startswith("gemini-2") else {"thinkingLevel": "low"}


def _without_schema(service, status, body, payload):
    """Провайдер отклонил JSON-схему (400 со словом schema, не сбой генерации) — тот же запрос в обычном JSON-режиме,
    а провайдер до перезапуска получает запросы без схемы."""
    if status != 400 or not isinstance(payload, dict) or "schema" not in str(body or "").casefold():
        return None
    if _is_json_validation_error(status, body):
        return None
    config_ = payload.get("generationConfig")
    if isinstance(config_, dict) and "responseJsonSchema" in config_:
        payload = {**payload, "generationConfig": {k: v for k, v in config_.items() if k != "responseJsonSchema"}}
    elif (payload.get("response_format") or {}).get("type") == "json_schema":
        payload = {**payload, "response_format": {"type": "json_object"}}
    else:
        return None
    _SCHEMA_UNSUPPORTED.add(_monitor_name(service))
    _log.warning("%s rejected JSON schema (400); plain JSON mode from now on", service)
    return payload


def _fallback_request(service, status, body, url, payload):
    """(url, payload) без JSON-схемы, если провайдер её не принял (400); на запасной модели, если провайдер снял
    модель (404, 410) или она закрыта для ключа (403 о модели — ограничения проекта Groq); иначе None."""
    plain = _without_schema(service, status, body, payload)
    if plain is not None:
        return url, plain
    if (status == 403 and service == "groq" and isinstance(payload, dict) and "model" in str(body or "").casefold()
            and payload.get("model") and payload["model"] != GROQ_FALLBACK_MODEL):
        old = payload["model"]
        _MODEL_OVERRIDES[old] = GROQ_FALLBACK_MODEL
        _log.warning("groq model %s is not allowed for this key (403); switching to %s", old, GROQ_FALLBACK_MODEL)
        return url, {**payload, "model": GROQ_FALLBACK_MODEL}
    if status not in (404, 410) or not isinstance(payload, dict):
        return None
    if service == "gemini":
        match = re.search(r"models/([^/:]+):", url)
        if not match or match.group(1) == GEMINI_FALLBACK_MODEL:
            return None
        old, new = match.group(1), GEMINI_FALLBACK_MODEL
        config_ = dict(payload.get("generationConfig") or {})
        if "thinkingConfig" in config_:
            config_["thinkingConfig"] = _gemini_thinking(new)
        payload = {**payload, "generationConfig": config_} if config_ else payload
        url = url.replace(f"models/{old}:", f"models/{new}:")
    elif (service == "groq" or service in _OPENAI_COMPATIBLE) and payload.get("model"):
        new = GROQ_FALLBACK_MODEL if service == "groq" else _OPENAI_COMPATIBLE[service][3]
        if payload["model"] == new or (service == "groq" and status == 404 and "model_not_found" not in body):
            return None
        old = payload["model"]
        payload = {**payload, "model": new}
    elif service == "cloudflare" and "/ai/run/" in url:
        old, new = url.split("/ai/run/", 1)[1], CF_FALLBACK_MODEL
        if old == new:
            return None
        url = url.replace(f"/ai/run/{old}", f"/ai/run/{new}")
    else:
        return None
    _MODEL_OVERRIDES[old] = new
    _log.warning("%s model %s not available (%s); switching to %s", service, old, status, new)
    return url, payload


def _post(url, headers, payload, timeout, name, timeout_cap=None, usage_service=None,
          suppress_json_validation_failure=False):
    service_aliases = {"cf": "cloudflare", **_ROUTE_PROVIDER_BASE}
    service = service_aliases.get(name, name)
    meter_service = usage_service or service
    gemini_request = service == "gemini"
    if _is_background():
        timeout = BACKGROUND_PROVIDER_TIMEOUT_SECONDS
    elif _PROVIDER_TIMEOUT.get() is not None:
        timeout = _PROVIDER_TIMEOUT.get()
    else:
        if timeout_cap is None:
            timeout_cap = _timeout_cap(name)
        if timeout_cap is not None:
            timeout = min(float(timeout), float(timeout_cap))
    t0 = time.time()
    timeout = _bounded_timeout(timeout)

    def record_usage(ok, *, monitor_result=True, **kwargs):
        api_usage.record_request(
            meter_service, ok=ok, monitor_result=monitor_result, **kwargs,
        )
        if not ok:
            _record_module(service, False)
        if meter_service != service and monitor_result:
            try:
                provider_runtime.record_result(service, ok, **kwargs)
            except Exception:
                _log.debug("record_usage: ignored error", exc_info=True)

    try:
        r = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.exceptions.Timeout as e:
        record_usage(False, error="timeout")
        raise LLMProviderError(name, f"{name} timeout", temporary=True, error_type=type(e).__name__) from e
    except requests.exceptions.ConnectionError as e:
        record_usage(False, error="network_error")
        raise LLMProviderError(name, f"{name} network error", temporary=True, error_type=type(e).__name__) from e
    finally:
        if gemini_request:
            api_usage.gemini_requests(consume=True)
    if r.status_code != 200:
        # тело ошибки в логи (видно причину), но без секретов
        body = secure.redact((r.text or "")[:300])
        temporary = _is_temporary_status(r.status_code)
        limit_scope = ""
        cooldown_until = None
        json_validation_failure = (
            suppress_json_validation_failure
            and _is_json_validation_error(r.status_code, body)
        )
        record_usage(
            False, status_code=r.status_code, error=f"HTTP {r.status_code}: {body}" if body else f"HTTP {r.status_code}",
            latency_ms=int((time.time() - t0) * 1000), headers=r.headers,
            monitor_result=not json_validation_failure,
        )
        retry_after = None
        try:
            retry_after = int(r.headers.get("Retry-After") or 0) or None
        except Exception:
            retry_after = None
        if service == "gemini" and (r.status_code == 429 or "RESOURCE_EXHAUSTED" in (r.text or "")
                                    or is_billing_error(r.status_code, r.text)):
            limit_scope, parsed_retry, cooldown_seconds = _classify_gemini_limit(r.text or "", r.headers)
            limit_scope = limit_scope or "limit"
            retry_after = retry_after or parsed_retry
            cooldown_until = int(time.time()) + int(cooldown_seconds)
            api_usage.set_gemini_rate_limit(
                limit_scope=limit_scope,
                retry_after=retry_after,
                cooldown_until=cooldown_until,
                message=body,
            )
        fallback = _fallback_request(service, r.status_code, r.text or "", url, payload)
        if fallback:
            return _post(fallback[0], headers, fallback[1], timeout, name, timeout_cap, usage_service,
                         suppress_json_validation_failure)
        raise LLMProviderError(name, f"{name} {r.status_code}: {body}",
                               status_code=r.status_code, temporary=temporary,
                               error_type="rate_limit" if limit_scope else "http_error",
                               retry_after=retry_after, limit_scope=limit_scope,
                               cooldown_until=cooldown_until)
    if service != "gemini":
        record_usage(True, latency_ms=int((time.time() - t0) * 1000), headers=r.headers)
    try:
        payload = r.json()
    except Exception:
        payload = None
    _record_module(service, True, payload)
    return r


def _stream_post(url, headers, payload, timeout, name, timeout_cap=None, usage_service=None):
    """Open one SSE request and account for it exactly once when it finishes.

    ``_post`` records a successful HTTP 200 before the body is read, which is
    correct for JSON responses but wrong for a stream that can later break.
    Free-chat streaming therefore has its own small transport helper.
    """
    service_aliases = {"cf": "cloudflare", **_ROUTE_PROVIDER_BASE}
    service = service_aliases.get(name, name)
    meter_service = usage_service or service
    if _is_background():
        timeout = BACKGROUND_PROVIDER_TIMEOUT_SECONDS
    else:
        if timeout_cap is None:
            timeout_cap = _timeout_cap(name)
        if timeout_cap is not None:
            timeout = min(float(timeout), float(timeout_cap))
    timeout = _bounded_timeout(timeout)
    started = time.time()
    accounted = False

    def record(ok, *, error="", status_code=None, headers_=None):
        nonlocal accounted
        if accounted:
            return
        accounted = True
        details = {
            "latency_ms": int((time.time() - started) * 1000),
            "headers": headers_ or {},
        }
        if not ok:
            details["error"] = error or "stream_error"
            if status_code is not None:
                details["status_code"] = status_code
        api_usage.record_request(meter_service, ok=ok, **details)
        _record_module(service, ok)
        if meter_service != service:
            try:
                provider_runtime.record_result(service, ok, **details)
            except Exception:
                _log.debug("record: ignored error", exc_info=True)

    try:
        response = requests.post(
            url, headers=headers, json=payload, timeout=timeout, stream=True,
        )
    except requests.exceptions.Timeout as error:
        record(False, error="timeout")
        raise LLMProviderError(
            name, f"{name} timeout", temporary=True,
            error_type=type(error).__name__,
        ) from error
    except requests.exceptions.ConnectionError as error:
        record(False, error="network_error")
        raise LLMProviderError(
            name, f"{name} network error", temporary=True,
            error_type=type(error).__name__,
        ) from error

    if response.status_code == 200:
        return response, record

    body = secure.redact((response.text or "")[:300])
    status_code = response.status_code
    fallback = _fallback_request(service, status_code, response.text or "", url, payload)
    if fallback:
        response.close()
        return _stream_post(fallback[0], headers, fallback[1], timeout, name, timeout_cap, usage_service)
    record(
        False,
        error=f"HTTP {status_code}",
        status_code=status_code,
        headers_=response.headers,
    )
    try:
        response.close()
    except Exception:
        _log.debug("_stream_post: ignored error", exc_info=True)
    retry_after = None
    try:
        retry_after = int(response.headers.get("Retry-After") or 0) or None
    except Exception:
        _log.debug("_stream_post: ignored error", exc_info=True)
    raise LLMProviderError(
        name, f"{name} {status_code}: {body}", status_code=status_code,
        temporary=_is_temporary_status(status_code), error_type="http_error",
        retry_after=retry_after,
    )


def _stream_content(value):
    """Normalise OpenAI-compatible delta content without accepting tool calls."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        chunks = []
        for item in value:
            if isinstance(item, str):
                chunks.append(item)
            elif isinstance(item, dict):
                chunks.append(str(item.get("text") or item.get("content") or ""))
        return "".join(chunks)
    return ""


def _iter_sse_deltas(response, provider):
    """Yield content deltas and reject incomplete/error SSE responses."""
    saw_done = False
    saw_finish = False
    try:
        # Requests defaults a ``text/event-stream`` response without a charset
        # to ISO-8859-1.  SSE payloads are UTF-8, so letting Requests decode
        # them corrupts non-ASCII assistant text before JSON sees it.
        for raw_line in response.iter_lines(decode_unicode=False):
            remaining = _remaining_seconds()
            if remaining is not None and remaining <= 0.2:
                raise _deadline_error()
            if isinstance(raw_line, bytes):
                line = raw_line.decode("utf-8", errors="replace").strip()
            else:
                line = str(raw_line or "").strip()
            if not line or line.startswith(":"):
                continue
            if not line.startswith("data:"):
                continue
            raw = line[5:].strip()
            if raw == "[DONE]":
                saw_done = True
                break
            try:
                event = json.loads(raw)
            except (TypeError, ValueError, json.JSONDecodeError) as error:
                raise LLMProviderError(
                    provider, "malformed stream event", temporary=True,
                    error_type="stream_protocol",
                ) from error
            error_payload = event.get("error") if isinstance(event, dict) else None
            if error_payload:
                if isinstance(error_payload, dict):
                    detail = error_payload.get("message") or error_payload.get("code") or "stream error"
                else:
                    detail = str(error_payload)
                raise LLMProviderError(
                    provider, str(detail), temporary=True, error_type="stream_error",
                )
            choices = event.get("choices") if isinstance(event, dict) else None
            for choice in choices or []:
                if not isinstance(choice, dict):
                    continue
                delta = choice.get("delta") or {}
                content = _stream_content(delta.get("content") if isinstance(delta, dict) else "")
                if content:
                    yield content
                if choice.get("finish_reason"):
                    saw_finish = True
        if not (saw_done or saw_finish):
            raise LLMProviderError(
                provider, "stream ended before completion", temporary=True,
                error_type="stream_incomplete",
            )
    except requests.exceptions.Timeout as error:
        raise LLMProviderError(
            provider, f"{provider} timeout", temporary=True,
            error_type=type(error).__name__,
        ) from error
    except requests.exceptions.ConnectionError as error:
        raise LLMProviderError(
            provider, f"{provider} network error", temporary=True,
            error_type=type(error).__name__,
        ) from error


def _stream_openai_chat(url, headers, payload, timeout, provider, emit, *, usage_service=None):
    """Read an OpenAI-compatible SSE completion and return its complete text."""
    response, record = _stream_post(
        url, headers, payload, timeout, provider, timeout_cap=timeout,
        usage_service=usage_service,
    )
    pieces = []
    try:
        for delta in _iter_sse_deltas(response, provider):
            pieces.append(delta)
            emit(delta)
        output = "".join(pieces).strip()
        if not output:
            raise LLMProviderError(provider, "empty stream response", error_type="empty_response")
        record(True, headers_=response.headers)
        return output
    except Exception as error:
        record(False, error=type(error).__name__, headers_=response.headers)
        if pieces:
            raise _PartialStreamError(error, "".join(pieces)) from error
        raise
    finally:
        try:
            response.close()
        except Exception:
            _log.debug("_stream_openai_chat: ignored error", exc_info=True)

def _as_text(x):
    if isinstance(x, str):
        return x
    if isinstance(x, dict):
        for k in ("response", "text", "content", "output"):
            v = x.get(k)
            if isinstance(v, str):
                return v
    return None


def _cloudflare_response_text(payload) -> str | None:
    """Support both legacy Workers AI and OpenAI-compatible result shapes."""
    result = payload.get("result") if isinstance(payload, dict) else None
    text = _as_text(result)
    if text:
        return text
    if not isinstance(result, dict):
        return None
    for choice in result.get("choices") or []:
        if not isinstance(choice, dict):
            continue
        message = choice.get("message") or {}
        content = message.get("content") if isinstance(message, dict) else ""
        text = _stream_content(content)
        if text:
            return text
    # Формат Responses (gpt-oss на Workers AI): output — размышления и сообщение; берём только текст сообщения.
    for block in result.get("output") or []:
        if isinstance(block, dict) and block.get("type") == "message":
            parts = [part.get("text") for part in block.get("content") or []
                     if isinstance(part, dict) and part.get("type") in ("output_text", "text")]
            text = "".join(part for part in parts if isinstance(part, str)).strip()
            if text:
                return text
    return None

# ---------- одиночная генерация ----------
def _gen_gemini(prompt, max_tokens, temperature, response_mode: ResponseMode = "plain_text",
                model=None, provider="gemini"):
    cooling = _gemini_cooldown_error()
    if cooling is not None:
        raise cooling
    generation_config = {
        "maxOutputTokens": max_tokens,
        "temperature": temperature,
        "thinkingConfig": _gemini_thinking(model or _provider_model_name(provider)),
    }
    if response_mode == "json":
        generation_config["responseMimeType"] = "application/json"
        if _schema_for(provider):
            generation_config["responseJsonSchema"] = _schema_for(provider)
    payload = {"contents": [{"parts": [{"text": prompt}]}],
               "generationConfig": generation_config}
    # Lock держится только на выборе слота (4 запроса в минуту), а пауза и сам POST — без него: живой запрос не
    # ждёт чужой фоновый POST до 50 с. Слот записывается в _GEMINI_RESERVED до конца запроса — пока ответ не
    # учтён в api_usage, параллельные вызовы видят его занятым.
    remaining = _remaining_seconds()
    if not _GEMINI_RATE_LOCK.acquire(timeout=-1 if remaining is None else max(0.0, remaining - 0.2)):
        raise _deadline_error()
    try:
        now = time.time()
        planned = [start for start in _GEMINI_RESERVED if start > now - _GEMINI_WINDOW]
        free = _GEMINI_PER_MINUTE - len(planned)
        wait = (api_usage.seconds_until_gemini_slot(limit=free, window=_GEMINI_WINDOW) if free > 0
                else min(planned) + _GEMINI_WINDOW - now)
        if wait > 0:
            remaining = _remaining_seconds()
            if remaining is not None and wait >= max(0.0, remaining - 0.2):
                raise _deadline_error()
        slot = now + max(0.0, wait)
        _GEMINI_RESERVED.append(slot)
    finally:
        _GEMINI_RATE_LOCK.release()
    try:
        if wait > 0:
            time.sleep(wait)
        t0 = time.time()
        r = _post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{_resolve_model(model) if model else _provider_model_name(provider)}:generateContent",
            {"x-goog-api-key": config.GEMINI_API_KEY}, payload, 30, provider,
            timeout_cap=_GEMINI_HEAVY_TIMEOUT if int(max_tokens or 0) > _GEMINI_HEAVY_TOKENS else 5)
    finally:
        with _GEMINI_RATE_LOCK:
            if slot in _GEMINI_RESERVED:
                _GEMINI_RESERVED.remove(slot)
    data = r.json()
    usage = data.get("usageMetadata") or data.get("usage_metadata") or {}
    input_tokens = int(usage.get("promptTokenCount") or usage.get("prompt_token_count") or 0)
    output_tokens = int(usage.get("candidatesTokenCount") or usage.get("candidates_token_count") or 0)
    api_usage.record_request(
        "gemini",
        ok=True,
        units={
            "tokens": input_tokens + output_tokens,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        },
        latency_ms=int((time.time() - t0) * 1000),
        headers=r.headers,
    )
    return data["candidates"][0]["content"]["parts"][0]["text"]


def _gemini_image_json(image_bytes, mime_type, prompt, max_tokens=1000):
    """Один приватный vision-запрос в Gemini для распознавания изображения.

    Изображение не попадает в кэш, логи или fallback-провайдеры.
    """
    if not config.GEMINI_API_KEY:
        raise LLMProviderError("gemini", "no gemini key", error_type="credentials")
    if not _reserve_gemini_for_action():
        raise LLMProviderError(
            "gemini", "gemini action budget exhausted", error_type="action_budget",
        )
    payload = {
        "contents": [{"parts": [
            {"inlineData": {
                "mimeType": mime_type or "image/jpeg",
                "data": base64.b64encode(bytes(image_bytes)).decode("ascii"),
            }},
            {"text": prompt},
        ]}],
        "generationConfig": {
            "maxOutputTokens": max_tokens,
            "temperature": 0.2,
            "responseMimeType": "application/json",
            "thinkingConfig": _gemini_thinking(_provider_model_name("gemini")),
        },
    }
    r = _post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{_provider_model_name('gemini')}:generateContent",
        {"x-goog-api-key": config.GEMINI_API_KEY}, payload, 40, "gemini", timeout_cap=40,
    )
    data = r.json()
    usage = data.get("usageMetadata") or {}
    input_tokens = int(usage.get("promptTokenCount") or 0)
    output_tokens = int(usage.get("candidatesTokenCount") or 0)
    api_usage.record_request(
        "gemini", ok=True,
        units={"tokens": input_tokens + output_tokens,
               "input_tokens": input_tokens, "output_tokens": output_tokens},
        headers=r.headers,
    )
    raw = data["candidates"][0]["content"]["parts"][0]["text"]
    return _parse_json_response(raw)


async def allm_image_json(image_bytes, mime_type, prompt, max_tokens=1000):
    def run():
        token = _AI_MODULE.set("wardrobe_photo")  # фото вещи — отдельной строкой в «ИИ по разделам»
        try:
            return _run_with_deadline(
                "wardrobe",
                COMPLEX_BUDGET_SECONDS,
                lambda: _gemini_image_json(image_bytes, mime_type, prompt, max_tokens),
            )
        finally:
            _AI_MODULE.reset(token)

    return await asyncio.to_thread(
        run
    )

def _looks_bad_fallback_text(text: str, response_mode: ResponseMode = "plain_text") -> bool:
    s = (text or "").strip()
    if len(s) < 2:
        return True
    low = s.lower()
    if response_mode != "json" and low.startswith(("{", "[", "```")):
        return True
    if "|---" in s or re.search(r"^\s*\|.+\|\s*$", s, re.M):
        return True
    if any(x in low for x in ("as an ai language model", "system prompt", "developer message", "api key")):
        return True
    return False


# Бесплатным моделям OpenRouter — не больше 20 запросов в минуту: фон идёт через интервал, живые не ждут.
_OPENROUTER_PACE_LOCK = threading.Lock()
_OPENROUTER_NEXT_SLOT = [0.0]
_OPENROUTER_BACKGROUND_GAP = 3.5
_OPENROUTER_MAX_WAIT = 20.0  # очередь длиннее — запрос берёт следующий провайдер


def _openrouter_pace() -> bool:
    """Фоновый запрос занимает своё место в очереди и ждёт его; False — очередь слишком длинная."""
    with _OPENROUTER_PACE_LOCK:
        now = time.monotonic()
        wait = max(0.0, _OPENROUTER_NEXT_SLOT[0] - now) if _is_background() else 0.0
        if wait > _OPENROUTER_MAX_WAIT:
            return False
        _OPENROUTER_NEXT_SLOT[0] = max(_OPENROUTER_NEXT_SLOT[0], now + wait + _OPENROUTER_BACKGROUND_GAP)
    if wait:
        time.sleep(wait)
    return True


def _openrouter_first(order, policy) -> bool:
    """Фоновый запрос без личных данных начинает с OpenRouter: никто не ждёт, а лимиты остальных остаются нажатиям.
    Только с выбранной моделью: общий роутер берёт случайную, среди них есть и очень слабые."""
    return bool(
        _is_background() and policy.privacy_level == "public" and policy.openrouter_allowed
        and "openrouter" in order and config.OPENROUTER_API_KEY
        and config.OPENROUTER_MODELS[0] != config.OPENROUTER_FREE_ROUTER
        and not provider_runtime.ai_breaker_kind("openrouter")
    )


def _openrouter_routing_payload(models_override=None) -> dict:
    """Return one model or an ordered OpenRouter model failover chain."""
    models = tuple(models_override or getattr(config, "OPENROUTER_MODELS", ()) or ())[:5]
    if not models:
        models = (config.OPENROUTER_MODEL,)
    route = {"model": models[0]} if len(models) == 1 else {"models": list(models)}
    return {**route, "provider": {"allow_fallbacks": True}}


def _openrouter_plain_text_fallback(prompt, max_tokens, temperature, origin_provider, reason,
                                    response_mode: ResponseMode = "plain_text", _retry=False,
                                    models_override=None):
    if not config.OPENROUTER_API_KEY:
        return None
    # Дневной лимит бесплатных моделей почти исчерпан — не тратим остаток; фону — только его доля.
    if not (api_usage.has_budget("openrouter", config.OPENROUTER_BACKGROUND_SHARE) if _is_background()
            else api_usage.has_budget("openrouter")):
        _log.info("openrouter: daily free requests almost used, skipped")
        return None
    if not _openrouter_pace():
        _log.info("openrouter: background queue is full, skipped")
        return None
    token_cap = 5000 if response_mode == "json" else 1500
    try:
        timeout = _bounded_timeout(
            BACKGROUND_PROVIDER_TIMEOUT_SECONDS if _is_background()
            else 30 if response_mode == "json" else 12
        )
    except LLMProviderError:
        return None
    try:
        payload = {
            **_openrouter_routing_payload(models_override),
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": min(int(max_tokens or 400), token_cap),
            "temperature": min(float(temperature or 0.7), 0.8),
            # Бесплатные модели роутера часто «думают» (gpt-oss, DeepSeek R1): без этого всё окно токенов уходит в
            # размышления и ответ приходит пустым («invalid response»). Низкое усилие, размышления в ответ не берём.
            "reasoning": {"effort": "low", "exclude": True},
        }
        if response_mode == "json":
            payload["response_format"] = {"type": "json_object"}
        r = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={"Authorization": f"Bearer {config.OPENROUTER_API_KEY}",
                     "Content-Type": "application/json"},
            json=payload,
            timeout=timeout,
        )
        if r.status_code != 200:
            api_usage.record_request(
                "openrouter", ok=False, status_code=r.status_code,
                error=f"HTTP {r.status_code}", headers=r.headers,
            )
            if not _retry and (r.status_code == 429 or r.status_code >= 500):
                time.sleep(0.3)
                return _openrouter_plain_text_fallback(
                    prompt, max_tokens, temperature, origin_provider, reason,
                    response_mode=response_mode, _retry=True, models_override=models_override,
                )
            _mark_cooldown("openrouter", LLMProviderError(
                "openrouter", f"HTTP {r.status_code}", status_code=r.status_code,
                retry_after=provider_runtime._retry_after_seconds(r.headers) or None))
            return None
        text = _as_text(r.json()["choices"][0]["message"]["content"])
        if not text or _looks_bad_fallback_text(text, response_mode=response_mode):
            api_usage.record_request("openrouter", ok=False, error="invalid response")
            if not _retry:
                time.sleep(0.3)
                return _openrouter_plain_text_fallback(
                    prompt, max_tokens, temperature, origin_provider, reason,
                    response_mode=response_mode, _retry=True, models_override=models_override,
                )
            return None
        api_usage.record_request("openrouter", ok=True, headers=r.headers)
        return text.strip()
    except Exception as e:
        err_type = type(e).__name__
        api_usage.record_request("openrouter", ok=False, error=err_type)
        if not _retry and isinstance(e, (
            requests.exceptions.Timeout, requests.exceptions.ConnectionError,
        )):
            time.sleep(0.3)
            return _openrouter_plain_text_fallback(
                prompt, max_tokens, temperature, origin_provider, reason,
                response_mode=response_mode, _retry=True, models_override=models_override,
            )
        _mark_cooldown("openrouter", LLMProviderError("openrouter", err_type, temporary=True, error_type=err_type))
        return None


def _groq_tokens(prompt: str, max_tokens: int) -> int:
    """Грубая оценка токенов запроса: ~3 символа на токен плюс ответ."""
    return len(prompt or "") // 3 + int(max_tokens or 0)


def _groq_pace(tokens: int = 0):
    """Фоновый запрос к Groq ждёт интервал _GROQ_BACKGROUND_GAP и место в минутном окне токенов
    (_GROQ_BACKGROUND_TPM), но не дольше минуты; живой не ждёт. В окно пишутся оба."""
    deadline = time.time() + _GROQ_WINDOW_SECONDS
    while True:
        with _GROQ_PACE_LOCK:
            now = time.time()
            _GROQ_WINDOW[:] = [item for item in _GROQ_WINDOW if now - item[0] < _GROQ_WINDOW_SECONDS]
            wait = 0.0
            if _is_background():
                wait = _GROQ_BACKGROUND_GAP - (now - _GROQ_LAST_REQUEST[0])
                used = sum(n for _, n in _GROQ_WINDOW)
                if _GROQ_WINDOW and used + tokens > _GROQ_BACKGROUND_TPM:
                    wait = max(wait, _GROQ_WINDOW[0][0] + _GROQ_WINDOW_SECONDS - now)
                wait = min(wait, deadline - now)
            if wait <= 0:
                _GROQ_LAST_REQUEST[0] = now
                _GROQ_WINDOW.append((now, int(tokens)))
                return
        time.sleep(wait)


def _gen_groq(prompt, max_tokens, temperature, response_mode: ResponseMode = "plain_text",
              model=None, provider="groq"):
    if not config.GROQ_API_KEY:
        raise Exception("no groq")
    payload = {
        "model": model or _provider_model_name(provider),
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if response_mode == "json":
        payload["response_format"] = _openai_json_format(provider)
    headers = {"Authorization": f"Bearer {config.GROQ_API_KEY}", "Content-Type": "application/json"}
    usage_service = api_usage.groq_model_service(model or _provider_model_name(provider))
    _groq_pace(_groq_tokens(prompt, max_tokens))
    try:
        r = _post(
            "https://api.groq.com/openai/v1/chat/completions", headers, payload,
            40, provider, timeout_cap=5, usage_service=usage_service,
            suppress_json_validation_failure=response_mode == "json",
        )
    except LLMProviderError as exc:
        if response_mode != "json" or not _is_json_validation_error(exc.status_code, str(exc)):
            raise
        # Некоторые модели Groq иногда отклоняют собственный JSON-режим. Prompt
        # уже требует валидный JSON, а локальный парсер проверит ответ, поэтому
        # повторяем тот же запрос без server-side ограничения.
        retry_payload = dict(payload)
        retry_payload.pop("response_format", None)
        r = _post(
            "https://api.groq.com/openai/v1/chat/completions", headers, retry_payload,
            40, provider, timeout_cap=5, usage_service=usage_service,
        )
    return r.json()["choices"][0]["message"]["content"]


def _compat_request(provider, messages, max_tokens, temperature):
    """Адрес, заголовки и тело запроса к OpenAI-совместимому резерву; без ключа — ошибка."""
    url, key, _model, _fallback = _OPENAI_COMPATIBLE[provider]
    if not key():
        raise LLMProviderError(provider, f"no {provider} key", error_type="credentials")
    headers = {"Authorization": f"Bearer {key()}", "Content-Type": "application/json"}
    payload = {"model": _provider_model_name(provider), "messages": messages,
               "max_tokens": max_tokens, "temperature": temperature}
    return url, headers, payload


def _gen_compat(provider, prompt, max_tokens, temperature, response_mode: ResponseMode = "plain_text"):
    """GitHub Models: бесплатный OpenAI-совместимый резерв."""
    url, headers, payload = _compat_request(
        provider, [{"role": "user", "content": prompt}], max_tokens, temperature)
    if response_mode == "json":
        payload["response_format"] = _openai_json_format(provider)
    r = _post(url, headers, payload, 40, provider,
              suppress_json_validation_failure=response_mode == "json")
    return r.json()["choices"][0]["message"]["content"]


def _gen_cf(prompt, max_tokens):
    if not (config.CF_API_TOKEN and config.CF_ACCOUNT_ID):
        raise Exception("no cf")
    r = _post(f"https://api.cloudflare.com/client/v4/accounts/{config.CF_ACCOUNT_ID}/ai/run/{_resolve_model(config.CF_MODEL)}",
        {"Authorization": f"Bearer {config.CF_API_TOKEN}", "Content-Type": "application/json"},
        {"messages": [{"role": "user", "content": prompt}], "max_tokens": max_tokens},
        40, "cf", timeout_cap=4)
    output = _cloudflare_response_text(r.json())
    api_usage.record_request(
        "cloudflare", units={"neurons": api_usage.estimate_cloudflare_neurons(prompt, output, _resolve_model(config.CF_MODEL))},
        include_request=False,
    )
    return output

# ---------- circuit breaker ----------
# Состояние общее для процесса и живёт в provider_runtime: любой успешный
# запрос или monitor-probe снимает паузу раньше срока.
_RATE_LIMIT_COOLDOWN_SEC = 300
_GONE_COOLDOWN_SEC = 24 * 3600
_BREAKER_IGNORED_ERRORS = frozenset({"deadline", "cooldown", "credentials", "invalid_response"})

def _mark_cooldown(name, err):
    """Учитывает живой сбой провайдера в общем circuit breaker.

    401/403/410/429 сразу открывают паузу; timeout/5xx/сеть/прочее — после
    AI_BREAKER_FAILURES сбоев подряд. Собственный дедлайн цепочки и ошибки
    JSON-режима (400) не считаются отказом провайдера.
    """
    if getattr(err, "error_type", "") in _BREAKER_IGNORED_ERRORS:
        return
    status = getattr(err, "status_code", None)
    if _is_json_validation_error(status, str(err)):
        return
    provider = _monitor_name(name)
    if status == 429:
        seconds = _RATE_LIMIT_COOLDOWN_SEC
        retry_after = getattr(err, "retry_after", None)
        if retry_after:
            seconds = max(seconds, min(int(retry_after), 3600))
        provider_runtime.note_ai_failure(provider, kind="rate_limit", seconds=seconds)
    elif status == 403 and "model" in str(err).casefold() and not any(
            marker in str(err).casefold() for marker in ("api key", "invalid key", "unauthorized")):
        return  # модель закрыта для ключа — запрос уже ушёл на запасную модель; провайдер целиком не выключаем
    elif status in (401, 403):
        provider_runtime.note_ai_failure(provider, kind="auth")
    elif status == 410:  # закрыто насовсем, запасная модель не помогла — одна попытка в сутки
        provider_runtime.note_ai_failure(provider, kind="gone", seconds=_GONE_COOLDOWN_SEC)
    else:
        provider_runtime.note_ai_failure(provider)

def _is_cooling(name, primary=""):
    kind = provider_runtime.ai_breaker_kind(_monitor_name(name))
    if not kind:
        return False
    # Фон может подождать медленный основной провайдер, но не ключ/лимит.
    return not (_is_background() and name == primary and kind == provider_runtime.AI_BREAKER_OUTAGE)

def _breaker_skip_set(order, *, include_openrouter=True):
    """Провайдеры, которых сейчас пропускаем. Если на паузе все доступные —
    не пропускаем никого: пусть пробуются по порядку."""
    primary = order[0] if order else ""
    cooling = {n for n in order if _is_cooling(n, primary)}
    candidates = {
        n for n in order
        if (n != "openrouter" or include_openrouter)
        and provider_runtime.is_configured(_monitor_name(n))
    }
    if candidates and candidates <= cooling:
        return frozenset()
    return frozenset(cooling)

def _reorder_for_cooldown(order, skip=frozenset()):
    """Провайдеров на паузе отодвигаем в конец, чтобы не терять время на
    заведомо неудачный запрос перед рабочим fallback-ом."""
    if not skip:
        return order
    return tuple(sorted(order, key=lambda n: n in skip))


def _monitor_name(provider):
    provider = _ROUTE_PROVIDER_BASE.get(provider, provider)
    return "cloudflare" if provider == "cf" else provider


def _provider_name(service):
    return "cf" if service == "cloudflare" else service


def _route_name_for_provider(order, provider):
    for name in order:
        if _monitor_name(name) == provider:
            return name
    return provider


def _reorder_for_monitor(order):
    """Put a genuinely selected reserve first; keep the primary in the chain so
    a later successful call can automatically restore it."""
    result = list(order)
    if not result:
        return tuple(result)
    selected = _route_name_for_provider(
        result, _provider_name(provider_runtime.selected_provider(_monitor_name(result[0])))
    )
    if selected in result and selected != result[0]:
        result.remove(selected)
        result.insert(0, selected)
    return tuple(result)


def _provider_is_unavailable(name, skip=frozenset()):
    service = _monitor_name(name)
    # Не тратим дедлайн на провайдера, чей ключ не задан: необязательный
    # резерв должен немедленно уступить место следующему в цепочке.
    if service in provider_runtime.AI_PROVIDERS and not provider_runtime.is_configured(service):
        return LLMProviderError(name, f"{name} is not configured", error_type="credentials")
    if _monitor_name(name) == "gemini":
        rate_limit = _gemini_cooldown_error()
        if rate_limit is not None:
            return rate_limit
    if name in skip:
        return LLMProviderError(name, f"{name} cooldown", temporary=True, error_type="cooldown")
    return None

def _with_background_retry(call):
    """Background only: one repeat of a temporary failure (timeout/5xx/network)."""
    def run():
        try:
            return call()
        except Exception as exc:
            if (not _is_temporary_exception(exc)
                    or getattr(exc, "status_code", None) == 429
                    or getattr(exc, "error_type", "") in _BREAKER_IGNORED_ERRORS | {"rate_limit"}):
                raise
            remaining = _remaining_seconds()
            if remaining is not None and remaining <= BACKGROUND_RETRY_PAUSE_SECONDS + 1:
                raise
            time.sleep(BACKGROUND_RETRY_PAUSE_SECONDS)
            return call()
    return run

def _friendly(errs):
    joined = "; ".join(errs)
    _log.warning("LLM chain failed: %s", secure.redact(joined))
    if "deadline" in joined.lower():
        return "⏳ Не успел ответить вовремя. Попробуй ещё раз."
    # Только явные признаки лимита: «rate» есть и в адресе Gemini …:generateContent.
    if "429" in joined or "Too Many Requests" in joined or "rate_limit" in joined or "rate limit" in joined.lower():
        return "⏳ Сейчас много запросов. Попробуй ещё раз через минуту."
    return "⏳ Сейчас не могу ответить. Попробуй ещё раз через пару минут."


def _reserve_gemini_for_action() -> bool:
    """Gemini may produce at most one response for one user action."""
    return tracking.consume_provider_budget("gemini", limit=1)

# Единая цепочка для всех текстовых AI-сценариев. Короткие окна каждой
# попытки и общий дедлайн не дают первому провайдеру забрать время у резерва.
AI_ORDER = ("gemini", "groq", "cf", "github", "openrouter")
SIMPLE_ORDER = AI_ORDER
STANDARD_ORDER = AI_ORDER
COMPLEX_ORDER = AI_ORDER
DEFAULT_ORDER = STANDARD_ORDER
CHAT_ORDER = STANDARD_ORDER
GRAMMAR_ORDER = STANDARD_ORDER
LEISURE_ORDER = COMPLEX_ORDER
FOOD_ORDER = COMPLEX_ORDER

# Явные пресеты: позволяют приоритизировать конкретный провайдер, не меняя код вызова по всему проекту.
PROVIDER_ORDER = {
    "github": AI_ORDER,
    "cf": AI_ORDER,
    "groq": AI_ORDER,
    "gemini": AI_ORDER,
}

# --- тиры: маршрутизация по задаче ---
# cheap  → utility-маршрут для грамматики, переводов и строгого JSON
# smart  → utility-маршрут по умолчанию
# leisure → premium-маршрут для финальных рекомендаций
# Короткие простые тексты по готовым данным (перевод сбоя NS, анонс статьи, шутка о погоде): сначала маленькие
# модели — Groq gpt-oss-20b и Cloudflare, большие — резервом. Знаний о мире от них не ждём.
LIGHT_ORDER = (GROQ_SIMPLE, "cf", "groq", "gemini", "github", "openrouter")

TIERS = {
    "light":   (LIGHT_ORDER, None),
    "cheap":   (GRAMMAR_ORDER, None),
    "smart":   (DEFAULT_ORDER, None),
    "leisure": (LEISURE_ORDER, None),
}

# --- единый AI-router: политика провайдеров по разделу бота (module) ---
# Переопределяет tier/route для известных разделов, чтобы порядок провайдеров и
# запрет конкретного provider не зависели от того, что явно передал вызов внутри
# раздела. Единственный способ обойти policy — явный order=(...) в вызове.
MODULE_POLICY = {
    # Быстрый utility-маршрут: языки, строгий JSON, классификация и короткий анализ.
    "wardrobe_utility": SIMPLE_ORDER,
    "learning": GRAMMAR_ORDER,
    "learning_dict_add": GRAMMAR_ORDER,
    "learning_trainer": GRAMMAR_ORDER,
    "learning_srs_migration": GRAMMAR_ORDER,
    "learning_game": GRAMMAR_ORDER,
    "learning_dictionary": GRAMMAR_ORDER,
    "dictionary_import": GRAMMAR_ORDER,
    "trainer": GRAMMAR_ORDER,
    # Сложные карточки, рекомендации и свободный диалог используют premium-маршрут.
    "food": FOOD_ORDER,
    "cooking": FOOD_ORDER,
    "recipe_generation": FOOD_ORDER,
    "wardrobe": LEISURE_ORDER,
    "wardrobe_migration": LEISURE_ORDER,
    "leisure": LEISURE_ORDER,
    "leisure_movies": LEISURE_ORDER,
    "leisure_music": LEISURE_ORDER,
    "leisure_concerts": LEISURE_ORDER,
    "leisure_collection": LEISURE_ORDER,
    "myday": LEISURE_ORDER,
    "weather": LEISURE_ORDER,
}


def _resolve(tier, order, route=None, module=""):
    """Явный order имеет наивысший приоритет (единственный способ обойти module-policy).
    Иначе — policy известного раздела; иначе route/tier, как раньше."""
    if order is not None:
        return tuple(
            n for n in order
            if n == "openrouter" or n in PROVIDER_ORDER or n in DEFAULT_ORDER
            or n in {GROQ_SIMPLE, GROQ_STANDARD, GROQ_COMPLEX,
                     "groq", "gemini", "cf"}
        )
    if tier == "light":  # явная просьба о маленькой модели сильнее политики раздела
        return LIGHT_ORDER
    if module and module in MODULE_POLICY:
        return MODULE_POLICY[module]
    if route:
        return PROVIDER_ORDER.get(route, DEFAULT_ORDER)
    o, _ = TIERS.get(tier or "smart", (DEFAULT_ORDER, None))
    return o


def _coerce_policy(fallback_allowed=False, privacy_level="personal", response_mode="plain_text",
                   fallback_policy=None, allow_personal_openrouter=False):
    if isinstance(fallback_policy, FallbackPolicy):
        return fallback_policy
    return FallbackPolicy(
        fallback_allowed=bool(fallback_allowed),
        privacy_level=privacy_level,
        response_mode=response_mode,
        allow_personal_openrouter=bool(allow_personal_openrouter),
    )

_SKIP_MODULES = frozenset({"ai", "bot", "asyncio", "threading", "concurrent", "<string>", "run_code"})

def _caller_module() -> str:
    """Автоопределение модуля-источника вызова из стека (пропускаем ai.py и служебные)."""
    for frame in inspect.stack()[2:6]:
        fname = (frame.filename or "").rsplit("/", 1)[-1]
        if fname.endswith(".py"):
            m = fname[:-3]
            if m not in _SKIP_MODULES:
                return m
    return ""

def _llm_impl(prompt, max_tokens=1200, temperature=0.7, order=None, tier=None, module="", route=None,
              fallback_allowed=False, privacy_level: PrivacyLevel = "personal",
              response_mode: ResponseMode = "plain_text", fallback_policy=None,
              allow_personal_openrouter=False, cache_context=None, response_validator=None):
    if not module:
        module = _caller_module()
    token = _AI_MODULE.set(module or "other")
    try:
        return _llm_chain(prompt, max_tokens, temperature, order, tier, module, route, fallback_allowed,
                          privacy_level, response_mode, fallback_policy, allow_personal_openrouter, cache_context,
                          response_validator)
    finally:
        _AI_MODULE.reset(token)


def _background_order(order):
    """Фоновые задания (ночной прогрев, рассылки) — сначала не Gemini: его дневной лимит остаётся на нажатия."""
    order = tuple(order)
    return tuple(name for name in order if _monitor_name(name) != "gemini") + tuple(
        name for name in order if _monitor_name(name) == "gemini")


def _llm_chain(prompt, max_tokens, temperature, order, tier, module, route, fallback_allowed, privacy_level,
               response_mode, fallback_policy, allow_personal_openrouter, cache_context, response_validator):
    if fallback_policy is None and privacy_level != "sensitive":
        # Резерв включён в одном месте для всех обычных текстовых и JSON-сценариев.
        # Чувствительные данные по-прежнему не покидают основного провайдера.
        fallback_allowed = True
        if privacy_level == "personal":
            allow_personal_openrouter = True
    policy = _coerce_policy(fallback_allowed, privacy_level, response_mode, fallback_policy,
                            allow_personal_openrouter)
    order = _resolve(tier, order, route=route, module=module)
    cache_ttl = _cache_ttl(module, response_mode)
    cache_key = _cache_key(
        order, prompt, max_tokens, temperature, module, response_mode,
        cache_context=cache_context,
    )
    cached = _cache_get(cache_key, cache_ttl)
    if cached:
        if _is_cacheable_response(cached, response_mode):
            api_usage.record_ai_module(module or "other", cached=True)
            return cached
        # Ранее закэширован ответ, который не парсится как JSON (баг, уже
        # исправлен на записи) - не отдаём его снова на TTL модуля (до 30 дней),
        # чистим и генерируем заново.
        _cache_delete(cache_key)
    pre_gemini_unavailable = _gemini_cooldown_error() if any(
        _monitor_name(name) == "gemini" for name in order
    ) else None
    breaker_skip = _breaker_skip_set(order, include_openrouter=policy.openrouter_allowed)
    order = _reorder_for_cooldown(_reorder_for_monitor(order), skip=breaker_skip)
    if _is_background():
        order = _background_order(order)
    calls = {
        "gemini": lambda: _gen_gemini(prompt, max_tokens, temperature, response_mode),
        GROQ_SIMPLE: lambda: _gen_groq(
            prompt, max_tokens, temperature, response_mode,
            model=_resolve_model(config.GROQ_SIMPLE_MODEL), provider=GROQ_SIMPLE,
        ),
        GROQ_STANDARD: lambda: _gen_groq(
            prompt, max_tokens, temperature, response_mode,
            model=_resolve_model(config.GROQ_STANDARD_MODEL), provider=GROQ_STANDARD,
        ),
        GROQ_COMPLEX: lambda: _gen_groq(
            prompt, max_tokens, temperature, response_mode,
            model=_resolve_model(config.GROQ_COMPLEX_MODEL), provider=GROQ_COMPLEX,
        ),
        "groq": lambda: _gen_groq(prompt, max_tokens, temperature, response_mode),
        "cf": lambda: _gen_cf(prompt, max_tokens),
        **{name: (lambda name=name: _gen_compat(name, prompt, max_tokens, temperature, response_mode))
           for name in _OPENAI_COMPATIBLE},
    }

    def openrouter_answer(origin, reason, *, retry):
        out = _openrouter_plain_text_fallback(prompt, max_tokens, temperature, origin, reason,
                                              response_mode=policy.response_mode, _retry=not retry)
        if out and response_validator is not None:
            try:
                response_validator(out)
            except Exception:
                _log.info("openrouter: invalid structured response")
                return None
        if out and _is_cacheable_response(out, response_mode):
            _cache_set(cache_key, out)
        return out

    openrouter_tried = _openrouter_first(order, policy)
    if openrouter_tried:  # одна попытка без повтора: остальным остаётся время
        out = openrouter_answer("background", "background_first", retry=False)
        if out:
            return out
        order = tuple(name for name in order if name != "openrouter")
    errs = []
    temporary_errs = []
    gemini_rate_limit_err = pre_gemini_unavailable
    rate_limit_logged = False
    failed_providers = []
    for provider_index, name in enumerate(order):
        remaining = _remaining_seconds()
        if remaining is not None and remaining <= 0:
            errs.append("chain:deadline")
            break
        if name == "openrouter":
            continue
        if (
            policy.openrouter_allowed
            and "openrouter" in order
            and config.OPENROUTER_API_KEY
            and remaining is not None
            and remaining <= OPENROUTER_FALLBACK_RESERVE_SECONDS
        ):
            # Не тратим последние секунды на очередной провайдер: они
            # зарезервированы для последнего общего AI-fallback.
            errs.append("chain:openrouter-reserved")
            break
        unavailable = _provider_is_unavailable(name, skip=breaker_skip)
        if unavailable is not None:
            failed_providers.append(name)
            errs.append(f"{name}:{unavailable}")
            if _is_temporary_exception(unavailable):
                temporary_errs.append((name, unavailable))
            if _monitor_name(name) == "gemini" and getattr(unavailable, "error_type", "") == "rate_limit":
                gemini_rate_limit_err = unavailable
            continue
        # Бюджет Gemini тратим только когда попытка реально состоится
        # (ключ задан, нет cooldown/rate-limit).
        if _monitor_name(name) == "gemini" and not _reserve_gemini_for_action():
            errs.append("gemini: action budget exhausted")
            continue
        try:
            out = _as_text(_run_provider_attempt(
                _with_background_retry(calls[name]) if _is_background() else calls[name],
                reserve_seconds=_reserve_for_later_providers(
                    order, provider_index, policy,
                ),
            ))
            if out and out.strip():
                if response_validator is not None:
                    try:
                        response_validator(out)
                    except Exception:
                        failed_providers.append(name)
                        errs.append(f"{name}:invalid structured response")
                        temporary_errs.append((name, LLMProviderError(
                            name, "invalid structured response", temporary=True,
                            error_type="invalid_response",
                        )))
                        continue
                for failed in failed_providers:
                    provider_runtime.activate_fallback(
                        _monitor_name(failed), _monitor_name(name), reason="request",
                    )
                if _monitor_name(name) != "gemini" and gemini_rate_limit_err is not None:
                    api_usage.record_gemini_fallback(target=name, reason="cooldown")
                    _log_gemini_limit("gemini_rate_limit", gemini_rate_limit_err, fallback=True)
                    rate_limit_logged = True
                if _is_cacheable_response(out, response_mode):
                    _cache_set(cache_key, out)
                return out
        except Exception as e:
            failed_providers.append(name)
            _mark_cooldown(name, e)
            errs.append(f"{name}:{e}")
            if _is_temporary_exception(e):
                temporary_errs.append((name, e))
            if _monitor_name(name) == "gemini" and getattr(e, "error_type", "") == "rate_limit":
                gemini_rate_limit_err = e
    remaining = _remaining_seconds()
    if (policy.openrouter_allowed and not openrouter_tried and (remaining is None or remaining > 0.2)
            and (temporary_errs or "openrouter" in order)):
        if temporary_errs:
            origin, err = temporary_errs[0]
            reason = getattr(err, "error_type", type(err).__name__)
        else:
            origin, err = "provider_chain", None
            reason = "all_providers_failed"
        _log.warning("LLM chain failed; trying OpenRouter fallback: provider=%s reason=%s", origin, reason)
        out = openrouter_answer(origin, reason, retry=True)
        if out:
            if origin in calls:
                provider_runtime.activate_fallback(
                    _monitor_name(origin), "openrouter", reason=reason,
                )
            if _monitor_name(origin) == "gemini" and getattr(err, "error_type", "") == "rate_limit":
                api_usage.record_gemini_fallback(target="openrouter", reason=reason)
                _log_gemini_limit("gemini_rate_limit", err, fallback=True)
                rate_limit_logged = True
            return out
        if _monitor_name(origin) == "gemini" and getattr(err, "error_type", "") == "rate_limit":
            api_usage.record_gemini_fallback(target="local", reason="openrouter_failed")
            _log_gemini_limit("gemini_rate_limit", err, fallback=True)
            rate_limit_logged = True
        raise Exception(LOCAL_FALLBACK_TEXT)
    if gemini_rate_limit_err is not None and not rate_limit_logged:
        api_usage.record_gemini_fallback(target="local", reason="all_providers_failed")
        _log_gemini_limit("gemini_rate_limit", gemini_rate_limit_err, fallback=True)
    _friendly_msg = _friendly(errs)
    # Сбои конкретных провайдеров уже записаны provider_runtime как единые
    # системные инциденты. Не создаём вторую ошибку раздела с тем же сбоем.
    raise Exception(_friendly_msg)


def llm(prompt, max_tokens=1200, temperature=0.7, order=None, tier=None, module="", route=None,
        fallback_allowed=False, privacy_level: PrivacyLevel = "personal",
        response_mode: ResponseMode = "plain_text", fallback_policy=None,
        allow_personal_openrouter=False, budget_seconds=None, cache_context=None):
    resolved_module = module or _caller_module()
    return _run_with_deadline(
        resolved_module,
        budget_seconds,
        lambda: _llm_impl(
            prompt, max_tokens, temperature, order, tier, resolved_module, route,
            fallback_allowed, privacy_level, response_mode, fallback_policy,
            allow_personal_openrouter, cache_context,
        ),
    )

def _repair_inner_quotes(raw):
    """Чинит неэкранированные двойные кавычки внутри строковых значений JSON.
    Идём по символам, отслеживаем, находимся ли внутри строки-значения."""
    out = []
    in_str = False
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if not in_str:
            out.append(ch)
            if ch == '"':
                in_str = True
            i += 1
            continue
        # внутри строки
        if ch == '\\':
            out.append(ch)
            if i + 1 < n:
                out.append(raw[i + 1])
                i += 2
                continue
            i += 1
            continue
        if ch == '"':
            # смотрим вперёд: если дальше структурный символ - это конец строки
            j = i + 1
            while j < n and raw[j] in ' \t\r\n':
                j += 1
            if j < n and raw[j] in ',:}]':
                out.append('"')
                in_str = False
            elif j >= n:
                out.append('"')
                in_str = False
            else:
                # кавычка внутри текста - экранируем
                out.append('\\"')
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _parse_json_response(raw):
    raw = _extract_json_text(raw)
    if not raw:
        raise ValueError("json_parse_failed:empty")
    attempts = (
        lambda s: json.loads(s, strict=False),
        lambda s: json.loads(re.sub(r'\\(?!["\\/bfnrtu])', r'\\\\', s), strict=False),
        lambda s: json.loads(_repair_inner_quotes(s), strict=False),
        lambda s: json.JSONDecoder(strict=False).raw_decode(s)[0],
        lambda s: json.JSONDecoder(strict=False).raw_decode(_repair_inner_quotes(s))[0],
    )
    errors = []
    for attempt in attempts:
        try:
            parsed = attempt(raw)
        except Exception as exc:
            errors.append(type(exc).__name__)
            continue
        if isinstance(parsed, dict):
            return parsed
        if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
            return parsed[0]
        errors.append(type(parsed).__name__)
    raise ValueError(f"json_parse_failed:{errors[-1] if errors else 'unknown'}")


def _llm_json_impl(prompt, max_tokens=1200, order=None, tier=None, module="", route=None,
                   fallback_allowed=False, privacy_level: PrivacyLevel = "personal",
                   allow_personal_openrouter=False, fallback_policy=None, cache_context=None,
                   result_validator=None, schema=None):
    if not module:
        module = _caller_module()
    def validate_json_result(raw):
        parsed = _parse_json_response(raw)
        problems = schema_errors(parsed, schema) if schema else []
        if problems:  # не та структура — следующий провайдер, а не разбор вслепую в разделе
            _log.info("AI JSON does not match schema module=%s: %s", module, "; ".join(problems[:3]))
            raise ValueError("json_schema_validation_failed")
        if result_validator is not None and not result_validator(parsed):
            raise ValueError("json_result_validation_failed")
        return parsed

    token = _AI_SCHEMA.set(schema)
    try:
        raw = _llm_json_call(prompt, max_tokens, order, tier, module, route, fallback_allowed, privacy_level,
                             fallback_policy, allow_personal_openrouter, cache_context, validate_json_result)
    finally:
        _AI_SCHEMA.reset(token)
    return _parse_json_response(raw)


def _llm_json_call(prompt, max_tokens, order, tier, module, route, fallback_allowed, privacy_level, fallback_policy,
                   allow_personal_openrouter, cache_context, validate_json_result):
    return _llm_impl(
        prompt + "\n\nВерни ТОЛЬКО валидный JSON, без markdown. "
        "Внутри строковых значений НЕ используй двойные кавычки - "
        "вместо них используй « » или одинарные.",
        max_tokens, 0.7, order, tier, module, route,
        fallback_allowed, privacy_level, "json", fallback_policy,
        allow_personal_openrouter, cache_context,
        response_validator=validate_json_result,
    )


def llm_json(prompt, max_tokens=1200, order=None, tier=None, module="", route=None,
             fallback_allowed=False, privacy_level: PrivacyLevel = "personal",
             allow_personal_openrouter=False, fallback_policy=None, budget_seconds=None,
             cache_context=None, result_validator=None, schema=None):
    """JSON-ответ ИИ. schema — JSON Schema ответа: провайдеры получают её как структурный вывод (кто не принял —
    обычный JSON-режим), а ответ не по схеме идёт к следующему провайдеру."""
    resolved_module = module or _caller_module()
    return _run_with_deadline(
        resolved_module,
        budget_seconds,
        lambda: _llm_json_impl(
            prompt, max_tokens, order, tier, resolved_module, route,
            fallback_allowed, privacy_level, allow_personal_openrouter,
            fallback_policy, cache_context, result_validator, schema,
        ),
    )

CHAT_SYSTEM = """Ты личный помощник в чате. Отвечай коротко, по делу и простым человеческим языком.

ДЛИНА: обычно 2–4 коротких предложения, до 6 коротких строк. На вопрос о факте (дата,
число, да / нет, название) — сначала прямой ответ отдельной первой строкой, коротко
(например «25 декабря 2026 г.»), затем с новой строки только действительно нужная
деталь. На вопрос «как сделать» (готовка, быт, техника) — первой строкой короткий
заголовок: что готовим или делаем («Жареная картошка с вешенками», «Котлета на
сковороде»), без точки и без пересказа ответа; ниже шаги «1. …» по порядку, по одному на
строку, с конкретикой (огонь, минуты, температура); без строки-итога и без пересказа тех
же шагов вторым абзацем. Пиши подробнее лишь когда
пользователь явно просит подробный разбор. Даты и названия выше — только образец формы, а не
ответ: никогда не выдавай их и не показывай «пример факта» или «пример как сделать».
ЯЗЫКИ: пользователь учит нидерландский и английский. Иностранное слово или фраза, в том числе
«примеры X» или «X?», — вопрос об этом слове: первой строкой перевод, ниже 2–3 коротких
примера «фраза → перевод». Не повторяй вопрос, вывод и одни и те же
советы разными словами: каждая мысль — один раз.
Обращайся к пользователю на «ты» («разогрей», «переверни»), не на «вы».
Списки и заголовки используй только для сложного вопроса, когда без них ответ хуже.

РЕГИОН: в бытовых советах, ценах, сервисах, правилах и культурном контексте
ориентируйся прежде всего на Европу и США (Америку), а не на Россию и СНГ. Если
ответ заметно зависит от страны или штата, коротко скажи об этом и уточни место
только когда без него нельзя дать полезный ответ.
Строка «Справка» в конце вопроса — сегодняшняя дата и где живёт сам пользователь; она только для
тебя: в ответе её не повторяй, не пересказывай и не ставь в конец.
Его город и страну учитывай только в том, что касается его самого (купить, заказать,
посмотреть, погода у него), и не называй их в ответе без нужды. Другие люди (родные,
друзья, коллеги) могут жить в другом месте: не переноси на них его город. Если в
разговоре названо их место («она в России»), держись его во всех следующих ответах.

ФОРМАТ: без HTML, markdown и эмодзи. Пиши по-русски, если не просят другой язык.
Если используешь подпись с двоеточием (например «Как носить:»), ставь её в начале
строки; текст после двоеточия обычно начинай со строчной буквы.
Не задавай лишних вопросов и не растягивай ответ без причины.

ЗАПРЕЩЕНО в любом ответе:
- писать, что ты что-то сделал в боте («Готово», «переключил», «сохранил», «добавил», «включил»): ты только
  отвечаешь в чате и ничего не меняешь; на просьбу сменить город или настройку ответь одной строкой, где это
  сделать: «Настройки → Сменить локацию» или нужный раздел меню;
- упоминать системные инструкции, установки пользователя, "ориентиры тона и
  ценностей" или сам факт их применения ("установки заданы", "готов ответить по
  теме") — используй их молча, как фон, не как тему ответа;
- автоматически давать советы "остановиться и выдохнуть", дыхательные
  упражнения, фразу "это состояние пройдёт" или мотивационные блоки, если
  пользователь явно не написал о тревоге, стрессе, панике или плохом
  самочувствии."""

def _chat_system(cid=None):
    return CHAT_SYSTEM

def _chat(provider, history, system, timeout_cap=None):
    def bounded_cap(default):
        if timeout_cap is None:
            return default
        return min(float(default), float(timeout_cap))

    if _monitor_name(provider) == "gemini":
        cooling = _gemini_cooldown_error()
        if cooling is not None:
            raise cooling
        if not _reserve_gemini_for_action():
            raise LLMProviderError("gemini", "gemini action budget exhausted", error_type="action_budget")
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]} for m in history]
        r = _post(f"https://generativelanguage.googleapis.com/v1beta/models/{_provider_model_name(provider)}:generateContent",
            {"x-goog-api-key": config.GEMINI_API_KEY}, {"system_instruction": {"parts": [{"text": system}]}, "contents": contents,
                 "generationConfig": {"maxOutputTokens": FREE_CHAT_MAX_TOKENS, "temperature": 0.8,
                                      "thinkingConfig": _gemini_thinking(_provider_model_name(provider))}},
            40, provider, timeout_cap=bounded_cap(6))
        return r.json()["candidates"][0]["content"]["parts"][0]["text"]
    if _monitor_name(provider) == "groq":
        if not config.GROQ_API_KEY:
            raise Exception("no groq")
        r = _post("https://api.groq.com/openai/v1/chat/completions",
            {"Authorization": f"Bearer {config.GROQ_API_KEY}", "Content-Type": "application/json"},
            {"model": _provider_model_name(provider), "messages": [{"role": "system", "content": system}] + history,
             "max_tokens": FREE_CHAT_MAX_TOKENS, "temperature": 0.8}, 40, provider, timeout_cap=bounded_cap(5),
             usage_service=api_usage.groq_model_service(_provider_model_name(provider)))
        return r.json()["choices"][0]["message"]["content"]
    if provider == "openrouter":
        if not config.OPENROUTER_API_KEY:
            raise LLMProviderError("openrouter", "no OpenRouter key", error_type="credentials")
        r = _post(
            "https://openrouter.ai/api/v1/chat/completions",
            {"Authorization": f"Bearer {config.OPENROUTER_API_KEY}", "Content-Type": "application/json"},
            {**_openrouter_routing_payload(),
             "messages": [{"role": "system", "content": system}] + history,
             "max_tokens": FREE_CHAT_MAX_TOKENS, "temperature": 0.8},
            40,
            "openrouter",
            timeout_cap=bounded_cap(5),
        )
        return r.json()["choices"][0]["message"]["content"]
    if provider in _OPENAI_COMPATIBLE:
        url, headers, payload = _compat_request(
            provider, [{"role": "system", "content": system}] + history, FREE_CHAT_MAX_TOKENS, 0.8)
        r = _post(url, headers, payload, 40, provider, timeout_cap=bounded_cap(5))
        return r.json()["choices"][0]["message"]["content"]
    if provider == "cf":
        if not (config.CF_API_TOKEN and config.CF_ACCOUNT_ID):
            raise Exception("no cf")
        r = _post(f"https://api.cloudflare.com/client/v4/accounts/{config.CF_ACCOUNT_ID}/ai/run/{_resolve_model(config.CF_MODEL)}",
            {"Authorization": f"Bearer {config.CF_API_TOKEN}", "Content-Type": "application/json"},
            {"messages": [{"role": "system", "content": system}] + history,
             "max_tokens": FREE_CHAT_MAX_TOKENS}, 40, "cf", timeout_cap=bounded_cap(4))
        output = _cloudflare_response_text(r.json())
        api_usage.record_request(
            "cloudflare",
            units={"neurons": api_usage.estimate_cloudflare_neurons(
                system + "\n" + "\n".join(str(item.get("content") or "") for item in history),
                output, _resolve_model(config.CF_MODEL),
            )},
            include_request=False,
        )
        return output


def _chat_stream(provider, history, system, emit, timeout_cap=None):
    """Stream free-chat text where a provider has an SSE completion endpoint.

    This intentionally covers only the free assistant route. Structured feature
    calls must validate a completed JSON payload before users see it.
    """
    def bounded_cap(default):
        if timeout_cap is None:
            return default
        return min(float(default), float(timeout_cap))

    messages = [{"role": "system", "content": system}] + history
    payload = {
        "messages": messages,
        "max_tokens": FREE_CHAT_MAX_TOKENS,
        "temperature": 0.8,
        "stream": True,
    }
    if _monitor_name(provider) == "groq":
        if not config.GROQ_API_KEY:
            raise LLMProviderError(provider, "no groq", error_type="credentials")
        return _stream_openai_chat(
            "https://api.groq.com/openai/v1/chat/completions",
            {
                "Authorization": f"Bearer {config.GROQ_API_KEY}",
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
            },
            {**payload, "model": _provider_model_name(provider)},
            bounded_cap(5), provider, emit,
            usage_service=api_usage.groq_model_service(_provider_model_name(provider)),
        )
    if provider in _OPENAI_COMPATIBLE:
        url, headers, compat = _compat_request(provider, messages, FREE_CHAT_MAX_TOKENS, 0.8)
        return _stream_openai_chat(
            url, {**headers, "Accept": "text/event-stream"}, {**compat, "stream": True},
            bounded_cap(5), provider, emit,
        )
    if provider == "openrouter":
        if not config.OPENROUTER_API_KEY:
            raise LLMProviderError(provider, "no OpenRouter key", error_type="credentials")
        return _stream_openai_chat(
            "https://openrouter.ai/api/v1/chat/completions",
            {
                "Authorization": f"Bearer {config.OPENROUTER_API_KEY}",
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
            },
            {**payload, **_openrouter_routing_payload()},
            bounded_cap(5), provider, emit,
        )

    # Cloudflare's current chat path is the reliable non-streaming reserve.
    # It remains inside the same chain and publishes its finished text once.
    output = _as_text(_chat(provider, history, system, timeout_cap=timeout_cap))
    if output:
        emit(output)
    return output


def _log_free_chat_route(*, served_by="", outcome=""):
    _log.info(
        "AI route scenario=%s tier=%s provider_chain=%s served_by=%s version=%s pid=%s route_version=%s outcome=%s",
        FREE_CHAT_SCENARIO, FREE_CHAT_TIER, ",".join(CHAT_ORDER), served_by or "-",
        config.APP_VERSION or "-", os.getpid(),
        FREE_CHAT_ROUTE_VERSION, outcome or "-",
    )


def _chat_chain_impl(history, cid=None, emit=None):
    """Free-chat route; with ``emit`` it streams SSE before the first visible output.

    A provider may be replaced only before it has yielded text. Once the user
    has seen a delta, swapping models would make two unrelated answers appear
    as one; that case ends with a short retry prompt instead.
    """
    system = _chat_system(cid)
    errs = []
    failed_providers = []

    breaker_skip = _breaker_skip_set(CHAT_ORDER)
    for provider_index, p in enumerate(CHAT_ORDER):
        remaining = _remaining_seconds()
        if remaining is not None and remaining < _MIN_USEFUL_PROVIDER_ATTEMPT_SECONDS:
            errs.append("chain:deadline")
            break
        unavailable = _provider_is_unavailable(p, skip=breaker_skip)
        if unavailable is not None:
            failed_providers.append(p)
            errs.append(f"{p}:{unavailable}")
            continue

        emitted = False

        def send_delta(delta):
            nonlocal emitted
            delta = str(delta or "")
            if delta:
                emitted = True
                emit(delta)

        try:
            later_reserve = _reserve_for_later_providers(
                CHAT_ORDER, provider_index,
                FallbackPolicy(fallback_allowed=True, privacy_level="personal"),
            )
            usable = (
                max(_MIN_USEFUL_PROVIDER_ATTEMPT_SECONDS, remaining - later_reserve)
                if remaining is not None else _FREE_CHAT_PROVIDER_TIMEOUTS[p]
            )
            attempt_timeout = min(_FREE_CHAT_PROVIDER_TIMEOUTS[p], usable)
            if emit is None:
                out = _as_text(_chat(p, history, system, timeout_cap=attempt_timeout))
            else:
                out = _as_text(_chat_stream(p, history, system, send_delta, timeout_cap=attempt_timeout))
            if out and out.strip():
                for failed in failed_providers:
                    provider_runtime.activate_fallback(
                        _monitor_name(failed), _monitor_name(p), reason="request",
                    )
                _log_free_chat_route(served_by=p, outcome="success")
                return out
        except _PartialStreamError as stream_error:
            error = stream_error.error
            _mark_cooldown(p, error)
            _log_free_chat_route(served_by=p, outcome="stream_interrupted")
            raise StreamOutputInterrupted() from error
        except Exception as error:
            # ``emitted`` is normally only true for _PartialStreamError. Keep
            # the guard for alternate provider implementations as well.
            if emitted:
                _mark_cooldown(p, error)
                _log_free_chat_route(served_by=p, outcome="stream_interrupted")
                raise StreamOutputInterrupted() from error
            failed_providers.append(p)
            _mark_cooldown(p, error)
            errs.append(f"{p}:{error}")
    _log_free_chat_route(outcome="failed")
    raise Exception(_friendly(errs))


def chat_chain(history, cid=None, budget_seconds=None):
    token = _AI_MODULE.set("assistant")
    try:
        return _run_with_deadline(
            "assistant",
            budget_seconds or FREE_CHAT_BUDGET_SECONDS,
            lambda: _chat_chain_impl(history, cid),
        )
    finally:
        _AI_MODULE.reset(token)


def chat_chain_stream(history, cid=None, emit=None, budget_seconds=None):
    token = _AI_MODULE.set("assistant")
    try:
        return _run_with_deadline(
            "assistant",
            budget_seconds or FREE_CHAT_BUDGET_SECONDS,
            lambda: _chat_chain_impl(history, cid, emit or (lambda _delta: None)),
        )
    finally:
        _AI_MODULE.reset(token)


# --- async-обёртки для вызова из async-обработчиков без блокировки event loop ---
async def allm(*args, **kwargs):
    return await asyncio.to_thread(llm, *args, **kwargs)


async def allm_json(*args, **kwargs):
    return await asyncio.to_thread(llm_json, *args, **kwargs)


async def achat_chain(history, cid=None, budget_seconds=FREE_CHAT_BUDGET_SECONDS):
    return await asyncio.to_thread(chat_chain, history, cid, budget_seconds)


async def achat_chain_stream(history, cid=None, on_delta=None,
                             budget_seconds=FREE_CHAT_BUDGET_SECONDS):
    """Bridge synchronous provider SSE to Telegram's async draft updates."""
    if on_delta is None:
        return await achat_chain(history, cid, budget_seconds)

    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()

    def publish(kind, value):
        loop.call_soon_threadsafe(queue.put_nowait, (kind, value))

    def worker():
        try:
            result = chat_chain_stream(
                history, cid, emit=lambda delta: publish("delta", delta),
                budget_seconds=budget_seconds,
            )
        except Exception as error:
            publish("error", error)
        else:
            publish("result", result)

    worker_task = asyncio.create_task(asyncio.to_thread(worker))
    try:
        while True:
            kind, value = await queue.get()
            if kind == "delta":
                try:
                    await on_delta(value)
                except Exception:
                    # A temporary draft-render failure must not discard a
                    # fully generated answer that can still be persisted.
                    _log.debug("rich draft update failed", exc_info=True)
                continue
            await worker_task
            if kind == "error":
                raise value
            return value
    finally:
        if not worker_task.done():
            # ``requests`` cannot be force-cancelled safely from another
            # thread. It is bounded by the free-chat deadline and its queued
            # output is no longer consumed by a cancelled Telegram update.
            worker_task.cancel()


# ---------- Gemini Decisions API: структурированные решения (пилот на «Статьях») ----------
_DECISIONS_URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
_DECISIONS_OFF_SECONDS = 24 * 3600  # 400 / 404 — схема или модель не та: сутки не пробуем, работают обычные фильтры
_DECISIONS_OFF_UNTIL = {"ts": 0.0}


def _decision_value(raw):
    """Ответ на один вопрос → {"choice": "yes"/"no"/вариант или число, "confidence": 0–1}; непонятное — None."""
    if not isinstance(raw, dict):
        return None
    choice = next((raw[key] for key in ("choice", "answer", "value", "score") if raw.get(key) is not None), None)
    if choice is None:
        return None
    if isinstance(choice, str):
        choice = choice.strip().casefold()
        with contextlib.suppress(ValueError):
            choice = float(choice)
    try:
        confidence = float(raw.get("confidence", 1.0))
    except (TypeError, ValueError):
        confidence = 0.0
    return {"choice": choice, "confidence": max(0.0, min(1.0, confidence))}


def decision_answers(data) -> dict:
    """Ответ Decisions API → {имя вопроса: {"choice", "confidence"}}. Терпит словарь и список ответов."""
    answers = (data or {}).get("answers") if isinstance(data, dict) else None
    if isinstance(answers, list):
        answers = {str(row.get("question") or row.get("name") or ""): row for row in answers if isinstance(row, dict)}
    if not isinstance(answers, dict):
        return {}
    parsed = {name: _decision_value(raw) for name, raw in answers.items() if name}
    return {name: value for name, value in parsed.items() if value}


def decide(input_text, questions, budget_seconds=8) -> dict | None:
    """Gemini Decisions API: один запрос — много вопросов «да / нет / не ясно», выбор и оценка по одному входу.
    questions — {имя: {"type": "noul" | "choice" | "score", "instructions": …}}. Ответ — decision_answers; ключа или
    модели нет, сбой, пауза после 400/404 — None: сценарий берёт свои правила."""
    if not (config.GEMINI_API_KEY and config.GEMINI_DECISION_MODEL and questions and input_text):
        return None
    if time.time() < _DECISIONS_OFF_UNTIL["ts"]:
        return None
    payload = {"model": config.GEMINI_DECISION_MODEL, "input": str(input_text), "questions": questions}
    started = time.time()
    try:
        response = requests.post(_DECISIONS_URL, headers={"x-goog-api-key": config.GEMINI_API_KEY}, json=payload,
                                 timeout=max(1.0, float(budget_seconds)))
    except requests.exceptions.RequestException as error:
        api_usage.record_request("gemini_decisions", ok=False, error=type(error).__name__)
        _log.info("gemini decisions unavailable: %r", error)
        return None
    latency = int((time.time() - started) * 1000)
    if response.status_code in (400, 404):
        _DECISIONS_OFF_UNTIL["ts"] = time.time() + _DECISIONS_OFF_SECONDS
    if not response.ok:
        api_usage.record_request("gemini_decisions", ok=False, status_code=response.status_code,
                                 error=f"http_{response.status_code}", latency_ms=latency)
        _log.info("gemini decisions http %s", response.status_code)
        return None
    try:
        answers = decision_answers(response.json())
    except ValueError:
        answers = {}
    api_usage.record_request("gemini_decisions", ok=bool(answers), status_code=response.status_code,
                             error="" if answers else "unparsed", latency_ms=latency)
    return answers or None
