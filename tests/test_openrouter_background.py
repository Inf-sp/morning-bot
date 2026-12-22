"""OpenRouter: фон без личных данных начинает с него, нажатия и личные запросы — как раньше; только бесплатные модели."""
import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import pytest

import ai
import config
import provider_runtime


class _Resp:
    headers = {}

    def __init__(self, text="", status=200):
        self.status_code, self._text = status, text

    def json(self):
        return {"choices": [{"message": {"content": self._text}}]}


class _NoStore:
    def mutate_kv(self, *_a, **_k):
        return None

    def _load(self, *_a, **_k):
        return None


@pytest.fixture
def net(monkeypatch):
    """Настоящая цепочка и вызов OpenRouter; сеть подменена. state: answer — ответ, used — доля лимита."""
    calls, state = [], {"answer": _Resp("Ответ ночи."), "used": 0.0, "slept": []}
    provider_runtime._ai_breaker.clear()
    monkeypatch.setattr(ai, "_OPENROUTER_NEXT_SLOT", [0.0], raising=False)
    monkeypatch.setattr(ai, "_cache_get", lambda *_a, **_k: None)
    monkeypatch.setattr(ai, "_cache_set", lambda *_a, **_k: None)
    monkeypatch.setattr(ai, "_reorder_for_monitor", lambda order: order)
    monkeypatch.setattr(ai, "_gemini_cooldown_error", lambda: None)
    monkeypatch.setattr(ai, "_reserve_gemini_for_action", lambda: True)
    monkeypatch.setattr(provider_runtime, "is_configured", lambda _p: True)
    monkeypatch.setattr(provider_runtime, "activate_fallback", lambda *_a, **_k: False)
    monkeypatch.setattr(provider_runtime, "store", _NoStore())
    monkeypatch.setattr(ai.config, "OPENROUTER_API_KEY", "key")
    monkeypatch.setattr(ai.config, "OPENROUTER_MODELS", ("z-ai/glm-5.3:free", "openrouter/free"))
    monkeypatch.setattr(ai.api_usage, "record_request", lambda *_a, **_k: None)
    monkeypatch.setattr(ai.api_usage, "limit_state", lambda _service: {"share": state["used"]})
    monkeypatch.setattr(ai.time, "sleep", state["slept"].append)

    def post(*_a, **_k):
        calls.append("openrouter")
        return state["answer"]

    def provider(name):
        def run(*_a, **_k):
            calls.append(name)
            if state.get("all_down"):
                raise ai.LLMProviderError(name, "down", temporary=True, error_type="ReadTimeout")
            return '{"ok": 1}'
        return run
    monkeypatch.setattr(ai.requests, "post", post)
    monkeypatch.setattr(ai, "_gen_gemini", provider("gemini"))
    monkeypatch.setattr(ai, "_gen_groq", provider("groq"))
    monkeypatch.setattr(ai, "_gen_cf", provider("cf"))
    monkeypatch.setattr(ai, "_gen_compat", lambda name, *_a, **_k: provider(name)())
    yield calls, state
    provider_runtime._ai_breaker.clear()


def _ask(privacy="public"):
    return ai.llm("q", module="leisure", fallback_allowed=True, privacy_level=privacy)


def test_background_public_starts_with_openrouter(net):
    calls, _state = net
    with ai.background_mode():
        assert _ask() == "Ответ ночи."
    assert calls == ["openrouter"]


def test_personal_and_live_requests_keep_their_order(net):
    calls, _state = net
    with ai.background_mode():
        _ask("personal")
    assert calls == ["groq"]
    calls.clear()
    _ask()
    assert calls == ["gemini"]


def test_random_router_does_not_go_first(net, monkeypatch):
    calls, _state = net
    monkeypatch.setattr(ai.config, "OPENROUTER_MODELS", ("openrouter/free",))
    with ai.background_mode():
        _ask()
    assert calls == ["groq"]


def test_bad_json_goes_to_groq_and_openrouter_is_not_asked_again(net):
    calls, state = net
    state["answer"] = _Resp("не json")
    with ai.background_mode():
        assert ai.llm_json("q", module="leisure", fallback_allowed=True, privacy_level="public") == {"ok": 1}
    assert calls == ["openrouter", "groq"]


def test_failure_is_one_attempt_and_429_pauses_it(net):
    calls, state = net
    state.update(answer=_Resp(status=429), all_down=True)
    with ai.background_mode():
        with pytest.raises(Exception):
            _ask()
        assert calls.count("openrouter") == 1
        calls.clear()
        state["all_down"] = False
        _ask()
    assert calls == ["groq"]


def test_last_reserve_answer_must_match_json(net):
    _calls, state = net
    state.update(answer=_Resp('{"other": 1}'), all_down=True)
    with pytest.raises(Exception):
        ai.llm_json("q", module="leisure", fallback_allowed=True, privacy_level="public",
                    schema=ai.schema_strings("facts"))


def test_background_leaves_daily_share_for_taps(net):
    calls, state = net
    state["used"] = 0.75
    with ai.background_mode():
        _ask()
    assert calls == ["groq"]
    calls.clear()
    state["all_down"] = True
    assert _ask() == "Ответ ночи."
    assert calls[-1] == "openrouter"


def test_background_requests_are_spaced_and_live_do_not_wait(net):
    calls, state = net
    with ai.background_mode():
        _ask(), _ask()
    assert len(state["slept"]) == 1 and 3 < state["slept"][0] <= 3.5
    for _ in range(20):  # длинная очередь — не ждём, берём следующего
        with ai.background_mode():
            _ask()
    assert max(state["slept"]) <= ai._OPENROUTER_MAX_WAIT and "groq" in calls
    state["slept"].clear()
    state["all_down"] = True
    _ask()
    assert not state["slept"]


def test_only_free_models_are_used(caplog):
    assert config.openrouter_free_models(["openai/gpt-5", " z-ai/glm-5.3:free", "openrouter/free", ""]) == (
        "z-ai/glm-5.3:free", "openrouter/free")
    assert "openai/gpt-5" in caplog.text
    assert config.openrouter_free_models(["openai/gpt-5"]) == ("openrouter/free",)
