import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import pytest

import ai
import provider_runtime


class _NoStore:
    def mutate_kv(self, *_a, **_k):
        return None

    def _load(self, *_a, **_k):
        return None


@pytest.fixture
def providers(monkeypatch):
    """Настоящая цепочка ai.llm; провайдеры подменены, возвращает (calls, behaviour)."""
    calls, behaviour = [], {}
    provider_runtime._ai_breaker.clear()
    monkeypatch.setattr(ai, "_cache_get", lambda *_a, **_k: None)
    monkeypatch.setattr(ai, "_cache_set", lambda *_a, **_k: None)
    monkeypatch.setattr(ai, "_reorder_for_monitor", lambda order: order)
    monkeypatch.setattr(ai, "_gemini_cooldown_error", lambda: None)
    monkeypatch.setattr(ai, "_reserve_gemini_for_action", lambda: True)
    monkeypatch.setattr(provider_runtime, "is_configured", lambda _p: True)
    monkeypatch.setattr(provider_runtime, "activate_fallback", lambda *_a, **_k: False)
    monkeypatch.setattr(provider_runtime, "store", _NoStore())

    def fake(name):
        def run(*_a, **_k):
            calls.append(name)
            result = behaviour.get(name, "ok")
            if isinstance(result, Exception):
                raise result
            return result
        return run

    monkeypatch.setattr(ai, "_gen_gemini", fake("gemini"))
    monkeypatch.setattr(ai, "_gen_compat", lambda name, *_a, **_k: fake(name)())
    monkeypatch.setattr(ai, "_gen_groq", fake("groq"))
    monkeypatch.setattr(ai, "_gen_cf", fake("cf"))
    monkeypatch.setattr(ai, "_openrouter_plain_text_fallback", fake("openrouter"))
    yield calls, behaviour
    provider_runtime._ai_breaker.clear()


def _error(name, error_type):
    return ai.LLMProviderError(name, f"{name} {error_type}", temporary=True, error_type=error_type)


def test_default_order_is_gemini_groq_cf_openrouter():
    assert ai.AI_ORDER == ("gemini", "groq", "cf", "github", "openrouter")


def test_each_failed_provider_hands_over_to_the_next_in_order(providers):
    calls, behaviour = providers
    behaviour.update({
        "gemini": _error("gemini", "ReadTimeout"),
        "groq": _error("groq", "rate_limit"),
        "cf": _error("cf", "temporary"),
        "github": _error("github", "rate_limit"),
        "openrouter": "резерв",
    })

    assert ai.llm("q", module="food", fallback_allowed=True, budget_seconds=30) == "резерв"
    assert calls == ["gemini", "groq", "cf", "github", "openrouter"]


def test_first_working_provider_answers_and_later_ones_are_not_called(providers):
    calls, behaviour = providers
    behaviour["gemini"] = _error("gemini", "rate_limit")

    assert ai.llm("q", module="food", fallback_allowed=True, budget_seconds=30) == "ok"
    assert calls == ["gemini", "groq"]


def test_empty_answer_moves_to_the_next_provider(providers):
    calls, behaviour = providers
    behaviour["gemini"] = ""

    assert ai.llm("q", module="food", budget_seconds=30) == "ok"
    assert calls == ["gemini", "groq"]


def test_unconfigured_provider_is_skipped_without_a_call(providers, monkeypatch):
    calls, _behaviour = providers
    monkeypatch.setattr(provider_runtime, "is_configured", lambda p: p != "gemini")

    assert ai.llm("q", module="food", budget_seconds=30) == "ok"
    assert calls == ["groq"]


def test_all_providers_down_raises_after_trying_every_one(providers):
    calls, behaviour = providers
    for name in ("gemini", "groq", "cf", "github"):
        behaviour[name] = _error(name, "temporary")
    behaviour["openrouter"] = ""

    with pytest.raises(Exception):
        ai.llm("q", module="food", fallback_allowed=True, budget_seconds=30)
    assert calls == ["gemini", "groq", "cf", "github", "openrouter"]


def test_legacy_unknown_status_text_is_not_shown_in_admin(monkeypatch):
    monkeypatch.setattr(provider_runtime, "load_state", lambda: {"services": {
        "groq": {"status": "warning", "last_error": "не удалось определить статус"},
    }})

    assert provider_runtime.get_state("groq")["last_error"] == "сервис не ответил"
    assert all(state.get("last_error") != "не удалось определить статус"
               for state in provider_runtime.states())
    assert provider_runtime._friendly_error("boom", 418, "groq")[1] == "ошибка запроса"
    assert provider_runtime._friendly_error("boom", None, "groq")[1] == "сервис не ответил"


class _Response:
    def __init__(self, status, text="{}"):
        self.status_code, self.text, self.headers = status, text, {}

    def json(self):
        return {}


def _fake_post(monkeypatch, gone):
    calls = []

    def post(url, json=None, **_kwargs):
        calls.append((url, json))
        missing = gone in url or (json or {}).get("model") == gone
        return _Response(404, '{"error":{"code":"model_not_found"}}') if missing else _Response(200)

    monkeypatch.setattr(ai, "_MODEL_OVERRIDES", {})
    monkeypatch.setattr(ai.requests, "post", post)
    monkeypatch.setattr(ai.api_usage, "record_request", lambda *_a, **_k: None)
    monkeypatch.setattr(ai.api_usage, "gemini_requests", lambda *_a, **_k: None)
    return calls


def test_gemini_404_switches_to_latest_alias_with_new_thinking_format(monkeypatch):
    calls = _fake_post(monkeypatch, "gemini-2.5-flash")
    payload = {"generationConfig": {"thinkingConfig": {"thinkingBudget": 0}}}

    response = ai._post("https://g/v1beta/models/gemini-2.5-flash:generateContent", {}, payload, 5, "gemini")

    assert response.status_code == 200
    url, sent = calls[-1]
    assert url == "https://g/v1beta/models/gemini-flash-latest:generateContent"
    assert sent["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}
    assert ai._resolve_model("gemini-2.5-flash") == "gemini-flash-latest"


def test_groq_missing_model_switches_to_stable_fallback(monkeypatch):
    calls = _fake_post(monkeypatch, "qwen/qwen3.6-27b")

    response = ai._post("https://api.groq.com/x", {}, {"model": "qwen/qwen3.6-27b"}, 5, "groq_standard")

    assert response.status_code == 200
    assert calls[-1][1]["model"] == "openai/gpt-oss-120b"
    assert ai._resolve_model("qwen/qwen3.6-27b") == "openai/gpt-oss-120b"


def test_gemini_thinking_format_matches_model_generation():
    assert ai._gemini_thinking("gemini-2.5-flash") == {"thinkingBudget": 0}
    assert ai._gemini_thinking("gemini-3.8-flash") == {"thinkingLevel": "low"}


def test_github_models_missing_model_switches_to_fallback_and_key_is_hidden(monkeypatch):
    calls = _fake_post(monkeypatch, "openai/gpt-4.1-mini")
    response = ai._post("https://models.github.ai/inference/chat/completions", {},
                        {"model": "openai/gpt-4.1-mini"}, 5, "github")

    assert response.status_code == 200
    assert calls[-1][1]["model"] == "openai/gpt-4o-mini"
    monkeypatch.setattr(ai.config, "GITHUB_API_KEY", "github_pat_secret")
    assert "github_pat_secret" not in ai.secure.redact("token github_pat_secret")
    assert provider_runtime.is_configured("github")


def test_groq_model_closed_for_the_key_is_not_an_auth_error_and_switches_model():
    import ai
    body = '{"error":{"message":"The model `qwen/qwen3.8-27b` is blocked at the project level","code":"model_permission_blocked_project"}}'
    assert provider_runtime._friendly_error(body, 403, "groq") == ("model", "модель закрыта для ключа")
    assert provider_runtime._friendly_error("invalid api key", 401, "groq")[0] == "auth"
    assert provider_runtime._friendly_error("API key not valid", 403, "gemini")[0] == "auth"
    assert provider_runtime._friendly_error("Forbidden", 403, "openrouter") == ("access_denied", "доступ запрещён")
    try:
        url, payload = ai._fallback_request("groq", 403, body, "https://api.groq.com/x", {"model": "qwen/qwen3.8-27b"})
        assert payload["model"] == ai.GROQ_FALLBACK_MODEL and ai._resolve_model("qwen/qwen3.8-27b") == ai.GROQ_FALLBACK_MODEL
        assert ai._fallback_request("groq", 403, "Forbidden", "u", {"model": "qwen/qwen3.8-27b"}) is None  # не о модели
    finally:
        ai._MODEL_OVERRIDES.pop("qwen/qwen3.8-27b", None)
    provider_runtime._ai_breaker.clear()
    ai._mark_cooldown("groq", ai.LLMProviderError("groq", f"groq 403: {body}", status_code=403))
    assert provider_runtime.ai_breaker_kind("groq") == ""  # модели нет — Groq целиком не выключается
    ai._mark_cooldown("groq", ai.LLMProviderError("groq", "groq 401: invalid key", status_code=401))
    assert provider_runtime.ai_breaker_kind("groq") == "auth"
    provider_runtime._ai_breaker.clear()


def test_gemini_out_of_prepaid_credits_is_billing_not_a_minute_rate_limit():
    import ai
    body = ('{"error": {"code": 402, "message": "Your prepayment credits are depleted. Please go to AI Studio at '
            'https://ai.studio/projects to manage your project and billing."}}')
    assert ai.is_billing_error(402, "") and ai.is_billing_error(429, body) and not ai.is_billing_error(429, "quota")
    scope, _retry, pause = ai._classify_gemini_limit(body)
    assert scope == "billing" and pause == ai.GEMINI_BILLING_PAUSE_SECONDS  # 3 часа, а не «повтор после 52 сек»
    assert provider_runtime._friendly_error(body, 429, "gemini") == ("quota", "закончились оплаченные кредиты")
    assert provider_runtime._friendly_error("HTTP 402", 402, "gemini")[1] == "закончились оплаченные кредиты"
    assert provider_runtime._friendly_error("HTTP 402", 402, "spoonacular")[1] == "дневной лимит исчерпан"


def test_retired_model_410_switches_to_the_reserve_model(monkeypatch):
    """410 «закрыто насовсем» — как 404: запасная модель провайдера, дальше сразу она."""
    calls = []

    def post(url, json=None, **_kwargs):
        calls.append((url, json))
        gone = "old-model" in url or (json or {}).get("model") == "old-model"
        return _Response(410, "deprecated") if gone else _Response(200)

    _fake_post(monkeypatch, "-")
    monkeypatch.setattr(ai.requests, "post", post)
    for name, url, payload in (("github", "https://m/x", {"model": "old-model"}), ("groq", "https://g/x", {"model": "old-model"}),
                               ("gemini", "https://g/models/old-model:generateContent", {}),
                               ("cf", "https://c/accounts/a/ai/run/@cf/meta/old-model", {"messages": []})):
        ai._MODEL_OVERRIDES.clear()
        assert ai._post(url, {}, payload, 5, name).status_code == 200, name
    assert calls[-1][0] == f"https://c/accounts/a/ai/run/{ai.CF_FALLBACK_MODEL}"
    assert ai._resolve_model("@cf/meta/old-model") == ai.CF_FALLBACK_MODEL
    monkeypatch.setattr(ai.config, "CF_MODEL", "@cf/meta/old-model")
    assert ai._provider_model_name("cf") == ai.CF_FALLBACK_MODEL
    import service_monitor
    assert service_monitor._probe_request("cloudflare")[1].endswith(ai.CF_FALLBACK_MODEL)


def test_closed_service_is_paused_for_a_day_and_a_probe_does_not_reopen_it(monkeypatch):
    import time
    _fake_post(monkeypatch, "-")
    monkeypatch.setattr(ai.requests, "post", lambda *_a, **_k: _Response(410, "retired"))
    with pytest.raises(ai.LLMProviderError) as error:
        ai._post("https://m/x", {}, {"model": "openai/gpt-4.1-mini"}, 5, "github")
    assert error.value.status_code == 410
    ai._mark_cooldown("github", error.value)
    assert provider_runtime.ai_breaker_kind("github") == "gone"
    assert provider_runtime._ai_breaker["github"]["until"] - time.time() > 86000
    provider_runtime.reset_ai_breaker("github", keep_rate_limit=True)  # проверка по расписанию
    assert provider_runtime.ai_breaker_kind("github") == "gone"
    provider_runtime.reset_ai_breaker("github")  # настоящий ответ
    assert provider_runtime.ai_breaker_kind("github") == ""
