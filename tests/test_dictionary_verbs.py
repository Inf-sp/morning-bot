import asyncio
import logging
import os
from datetime import datetime

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import dictionary_import
import dictionary_model
from dictionary_model import present_conjugation
from fakes import RecordingBot


def _base_entry(term="vervangen"):
    return {
        "lang": "nl",
        "term": term,
        "article": "",
        "translation": "заменять",
        "breakdown": "глагол, инфинитив",
        "examples": [{"text": "Ik wil dit vervangen.", "translation": "Я хочу это заменить."}],
        "pos": "глагол",
        "forms": [],
    }


def _analysis(**changes):
    data = {
        "is_verb": True,
        "infinitive": "vervangen",
        "translations": ["заменять", "менять"],
        "past_singular": "verving",
        "past_participle": "vervangen",
        "auxiliary": "hebben",
        "perfect_form": "heeft vervangen",
        "verb_type": "strong",
        "example_nl": "Ik ga mijn oude telefoon vervangen.",
        "example_ru": "Я собираюсь заменить свой старый телефон.",
        "confidence": 0.98,
    }
    data.update(changes)
    return data


def test_strong_verb_is_enriched_and_rendered_compactly(monkeypatch):
    async def fake_request(_word):
        return _analysis()

    monkeypatch.setattr(dictionary_import, "_request_verb_analysis", fake_request)
    entry = asyncio.run(dictionary_import._enrich_dutch_verb(_base_entry("Vervangen"), "42"))
    message = dictionary_import._dict_entry_message(entry, status="added")

    assert entry["term"] == "vervangen"
    assert entry["translation"] == "заменять, менять"
    assert entry["past_singular"] == "verving"
    assert entry["perfect_form"] == "heeft vervangen"
    assert entry["analysis_provider"] == "app_llm"
    assert "🇳🇱 Добавлено" in message.text
    assert "Vervangen (сильн. гл.) → Заменять · менять" in message.text
    assert "Vervangen (сильн. гл.) → Заменять · менять" in message.text
    assert "• прошедшее — verving\n• перфект — heeft vervangen" in message.text
    assert "Формы:" not in message.text
    assert "Спряжение:\n• ik vervang\n• jij/u/hij vervangt\n• wij/jullie/zij vervangen" in message.text
    assert "Ik ga mijn oude telefoon vervangen → Я собираюсь заменить свой старый телефон" in message.text
    assert "auxiliary" not in message.text
    assert "confidence" not in message.text


def test_weak_verb_example_with_conjugated_stem_passes_validation(monkeypatch):
    async def fake_request(_word):
        return _analysis(
            infinitive="werken",
            translations=["работать"],
            past_singular="werkte",
            past_participle="gewerkt",
            perfect_form="heeft gewerkt",
            verb_type="weak",
            example_nl="Ik werk vandaag thuis.",
            example_ru="Сегодня я работаю дома.",
        )

    monkeypatch.setattr(dictionary_import, "_request_verb_analysis", fake_request)
    entry = asyncio.run(dictionary_import._enrich_dutch_verb(_base_entry("werken"), "42"))
    text = dictionary_import._dict_entry_message(entry).text

    assert "• прошедшее — werkte\n• перфект — heeft gewerkt" in text
    assert "Werken (слаб. гл.) → Работать" in text
    assert "Спряжение:\n• ik werk\n• jij/u/hij werkt\n• wij/jullie/zij werken" in text
    assert "Ik werk vandaag thuis → Сегодня я работаю дома" in text


def test_separable_verb_aanraden_keeps_its_example_in_the_card():
    entry = {
        "lang": "nl",
        "term": "Aanraden",
        "translation": "советовать; рекомендовать",
        "pos": "глагол",
        "breakdown": "глагол",
        "example_nl": "Ik raad je deze film aan.",
        "example_ru": "Я рекомендую тебе этот фильм.",
    }

    text = dictionary_import._dict_entry_message(entry, status="found").text

    assert "Aanraden (гл.) → Советовать · рекомендовать" in text
    assert "Разбор:" not in text
    assert "Ik raad je deze film aan → Я рекомендую тебе этот фильм" in text


def test_verb_with_zijn_uses_is_perfect_form(monkeypatch):
    async def fake_request(_word):
        return _analysis(
            infinitive="vertrekken",
            translations=["уезжать", "отправляться"],
            past_singular="vertrok",
            past_participle="vertrokken",
            auxiliary="zijn",
            perfect_form="is vertrokken",
            example_nl="De trein is al vertrokken.",
            example_ru="Поезд уже уехал.",
        )

    monkeypatch.setattr(dictionary_import, "_request_verb_analysis", fake_request)
    entry = asyncio.run(dictionary_import._enrich_dutch_verb(_base_entry("vertrekken"), "42"))
    text = dictionary_import._dict_entry_message(entry).text

    assert entry["auxiliary"] == "zijn"
    assert "• прошедшее — vertrok\n• перфект — is vertrokken" in text


def test_irregular_and_english_present_conjugation_are_explicit():
    assert present_conjugation({"lang": "nl", "term": "zijn", "pos": "глагол"}) == [
        "ik ben", "jij/u bent", "hij/zij is", "wij/jullie/zij zijn",
    ]
    assert present_conjugation({"lang": "en", "term": "work", "pos": "verb"}) == [
        "I/you/we/they work", "he/she/it works",
    ]


def test_low_confidence_hides_forms_and_type_but_keeps_valid_example(monkeypatch):
    async def fake_request(_word):
        return _analysis(confidence=0.74)

    monkeypatch.setattr(dictionary_import, "_request_verb_analysis", fake_request)
    entry = asyncio.run(dictionary_import._enrich_dutch_verb(_base_entry(), "42"))
    text = dictionary_import._dict_entry_message(entry).text

    assert "прошедшее —" not in text
    assert "→" in text


def test_missing_main_form_uses_unverified_forms_without_null(monkeypatch):
    async def fake_request(_word):
        return _analysis(past_singular=None)

    monkeypatch.setattr(dictionary_import, "_request_verb_analysis", fake_request)
    entry = asyncio.run(dictionary_import._enrich_dutch_verb(_base_entry(), "42"))
    text = dictionary_import._dict_entry_message(entry).text

    assert "прошедшее —" not in text
    assert "null" not in text.casefold()
    assert "None" not in text


def test_invalid_analysis_falls_back_and_logs_without_blocking(caplog, monkeypatch):
    async def fake_request(_word):
        return _analysis(auxiliary="hebben", perfect_form="is vervangen")

    monkeypatch.setattr(dictionary_import, "_request_verb_analysis", fake_request)
    with caplog.at_level(logging.WARNING):
        entry = asyncio.run(dictionary_import._enrich_dutch_verb(_base_entry(), "user-42"))
    text = dictionary_import._dict_entry_message(entry).text

    assert entry["verb_analysis_failed"] is True
    assert "Не удалось получить формы глагола." not in text
    assert "прошедшее —" not in text
    assert "operation=dutch_verb_analysis" in caplog.text
    assert "user-42" in caplog.text
    assert "vervangen" in caplog.text


def test_cached_analysis_is_reused_without_new_request(monkeypatch):
    cached = {
        **_base_entry(),
        "infinitive": "vervangen",
        "past_singular": "verving",
        "past_participle": "vervangen",
        "auxiliary": "hebben",
        "perfect_form": "heeft vervangen",
        "verb_type": "strong",
        "example_nl": "Ik ga mijn telefoon vervangen.",
        "example_ru": "Я собираюсь заменить телефон.",
        "analysis_confidence": 0.97,
        "analysis_provider": "app_llm",
        "analysis_updated_at": "2026-07-16T12:00:00+02:00",
    }
    monkeypatch.setattr(dictionary_import.store, "get_list", lambda _key, _cid: [cached])

    async def fail_request(_word):
        raise AssertionError("cached verb must not call the model")

    monkeypatch.setattr(dictionary_import, "_request_verb_analysis", fail_request)
    entry = asyncio.run(dictionary_import._enrich_dutch_verb(_base_entry(), "42"))

    assert entry["perfect_form"] == "heeft vervangen"
    assert entry["analysis_updated_at"] == "2026-07-16T12:00:00+02:00"


def test_request_uses_utility_route_without_retrying_timeout(monkeypatch):
    calls = []

    async def fake_allm_json(prompt, *_args, **kwargs):
        calls.append((prompt, kwargs))
        raise asyncio.TimeoutError

    monkeypatch.setattr(dictionary_import.ai, "allm_json", fake_allm_json)
    try:
        asyncio.run(dictionary_import._request_verb_analysis("vervangen"))
    except asyncio.TimeoutError:
        pass
    else:
        raise AssertionError("timeout must not trigger a second AI request")

    assert len(calls) == 1
    assert calls[0][1]["order"] == ("gemini", "openrouter")
    assert calls[0][1]["fallback_allowed"] is True
    assert calls[0][1]["privacy_level"] == "public"
    assert '"word": "vervangen"' in calls[0][0]
    assert "user-42" not in calls[0][0]


def test_strict_schema_rejects_extra_properties():
    data = _analysis(extra="not allowed")

    result, reason = dictionary_import._validate_verb_analysis(data)

    assert result is None
    assert reason == "schema_keys"


def test_analysis_failure_still_saves_word_and_shows_safe_fallback(monkeypatch):
    saved = []
    sent = []

    async def fake_normalize(*_args, **_kwargs):
        return {
            **_base_entry(),
            "added_at": datetime.now(dictionary_import.config.TZ).isoformat(),
            "status": "new",
            "last_shown_at": None,
        }

    async def fail_request(_word):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(dictionary_import, "_normalize_dict_entry_full", fake_normalize)
    monkeypatch.setattr(dictionary_import, "_request_verb_analysis", fail_request)
    monkeypatch.setattr(
        dictionary_import.learning_data_quality, "check_new_entry",
        lambda entry: asyncio.sleep(0, result=entry),
    )
    monkeypatch.setattr(dictionary_import.store, "get_list", lambda _key, _cid: [])
    monkeypatch.setattr(
        dictionary_import.store, "add_to_list",
        lambda _key, _cid, entry: saved.append(dict(entry)),
    )

    asyncio.run(dictionary_import.add_dict_entry_from_chat(RecordingBot(sent), "42", "vervangen", "nl"))

    assert saved[0]["term"] == "vervangen"
    assert saved[0]["verb_analysis_failed"] is True
    assert sent[-1]["text"].startswith("🇳🇱 Добавлено")
    assert "Не удалось получить формы глагола." not in sent[-1]["text"]
    assert "provider unavailable" not in sent[-1]["text"]


def test_non_verb_keeps_existing_flow_without_verb_request(monkeypatch):
    noun = {
        **_base_entry("huis"),
        "article": "het",
        "translation": "дом",
        "breakdown": "существительное, het-слово",
        "pos": "существительное",
    }

    async def fail_request(_word):
        raise AssertionError("noun must not request verb analysis")

    monkeypatch.setattr(dictionary_import, "_request_verb_analysis", fail_request)
    result = asyncio.run(dictionary_import._enrich_dutch_verb(noun, "42"))

    assert result == noun
    assert "Формы:" not in dictionary_import._dict_entry_message(result).text


def test_bevelen_card_uses_verb_analysis_and_related_noun():
    message = dictionary_import._dict_entry_message({
        "lang": "nl", "term": "bevelen", "article": "het",
        "translation": "приказывать", "pos": "существительное",
        "breakdown": "существительное · het-слово", "plural": "bevelen",
        "examples": [{
            "text": "Ik moet hem bevelen om te stoppen.",
            "translation": "Мне нужно приказать ему остановиться.",
        }],
    }, status="added")

    assert message.text == (
        "🇳🇱 Добавлено новое слово · Нидерландский\n\n"
        "Bevelen (гл.) → Приказывать\n\n"
        "Спряжение:\n• ik beveel\n• jij/u/hij beveelt\n• wij/jullie/zij bevelen\n"
        "• прошедшее — beval\n• перфект — heeft bevolen\n\n"  # список — с новой строки
        "Пример: Ik moet hem bevelen om te stoppen → Мне нужно приказать ему остановиться\n\n"  # пример — свой блок
        "Существительное: het bevel → приказ (de bevelen)"
    )


def test_bevelen_is_normalized_before_verb_enrichment():
    entry = asyncio.run(dictionary_import._enrich_dutch_verb({
        "lang": "nl", "term": "bevelen", "article": "het",
        "translation": "приказывать", "pos": "существительное",
        "breakdown": "существительное · het-слово", "plural": "bevelen",
    }, "42"))

    assert entry["pos"] == "глагол"
    assert entry["article"] == ""
    assert entry["past_singular"] == "beval"
    assert entry["past_participle"] == "bevolen"
    assert entry["related_noun"] == {
        "term": "het bevel", "translation": "приказ", "plural": "de bevelen",
    }


def test_known_dutch_verb_is_added_without_ai_when_providers_are_unavailable(monkeypatch):
    async def unavailable(*_args, **_kwargs):
        raise AssertionError("bewegen must use its local card")

    monkeypatch.setattr(dictionary_import.ai, "allm_json", unavailable)

    entry = asyncio.run(dictionary_import._normalize_dict_entry_full("bewegen", "nl"))

    assert entry["translation"] == "двигаться; шевелить"
    assert entry["past_singular"] == "bewoog"
    assert entry["perfect_form"] == "heeft bewogen"
    assert entry["analysis_provider"] == "local_grammar"


def test_bare_add_eisen_uses_local_dutch_card_when_ai_is_unavailable(monkeypatch):
    """Точный сценарий из чата: Add eisen не должен идти к AI-резервам."""
    async def unavailable(*_args, **_kwargs):
        raise AssertionError("eisen must use its local card")

    monkeypatch.setattr(dictionary_import.ai, "allm_json", unavailable)

    payload, lang = dictionary_import._extract_chat_dict_add("Add eisen", "42")
    assert (payload, lang) == ("eisen", "nl")

    entry = asyncio.run(dictionary_import._normalize_dict_entry_full(payload, lang))

    assert entry["translation"] == "требовать"
    assert entry["past_singular"] == "eiste"
    assert entry["perfect_form"] == "heeft geëist"


def test_common_dutch_noun_is_added_without_ai_when_providers_are_unavailable(monkeypatch):
    """Обычные слова не должны уходить в уточнение только из-за AI-сбоя."""
    async def unavailable(*_args, **_kwargs):
        raise AssertionError("de waarde must use its local card")

    monkeypatch.setattr(dictionary_import.ai, "allm_json", unavailable)

    entry = asyncio.run(dictionary_import._normalize_dict_entry_full("de waarde", "nl"))

    assert entry["term"] == "Waarde"
    assert entry["article"] == "de"
    assert entry["translation"] == "Ценность; значение"
    assert "De waarde (de waarden) → Ценность · значение" in dictionary_import._dict_entry_message(
        entry, status="added").text


def test_successful_analysis_fields_are_saved_in_existing_dictionary_record(monkeypatch):
    stored = []
    monkeypatch.setattr(dictionary_import.store, "get_list", lambda _key, _cid: [])
    monkeypatch.setattr(
        dictionary_import.store, "add_to_list",
        lambda _key, _cid, entry: stored.append(dict(entry)),
    )

    entry = {
        **_base_entry(),
        **{
            "infinitive": "vervangen",
            "past_singular": "verving",
            "past_participle": "vervangen",
            "auxiliary": "hebben",
            "perfect_form": "heeft vervangen",
            "verb_type": "strong",
            "example_nl": "Ik wil mijn telefoon vervangen.",
            "example_ru": "Я хочу заменить телефон.",
            "analysis_confidence": 0.98,
            "analysis_provider": "app_llm",
            "analysis_updated_at": "2026-07-16T12:00:00+02:00",
            "added_at": "2026-07-16T12:00:00+02:00",
        },
    }

    status, saved = dictionary_import._save_normalized_dict_entry("42", entry)

    assert status == "added"
    for key in (
        "infinitive", "past_singular", "past_participle", "auxiliary",
        "perfect_form", "verb_type", "example_nl", "example_ru",
        "analysis_confidence", "analysis_provider", "analysis_updated_at",
    ):
        assert stored[0][key] == saved[key] == entry[key]
def test_unknown_dutch_verb_uses_one_combined_ai_response(monkeypatch):
    calls = []

    async def analyze(*_args, **_kwargs):
        calls.append("combined")
        return {
            "ok": True,
            "lang": "nl",
            "term": "wandelen",
            "article": "",
            "translation": "гулять",
            "breakdown": "глагол",
            "examples": [{"text": "Ik wandel elke dag.", "translation": "Я гуляю каждый день."}],
            "pos": "глагол",
            "plural": "",
            "forms": [],
            "topic": "быт",
            "difficulty": "A1",
            "construction": "",
            "situation_type": "",
            "alt_translations": [],
            "verb": {
                "is_verb": True,
                "infinitive": "wandelen",
                "translations": ["гулять"],
                "past_singular": "wandelde",
                "past_participle": "gewandeld",
                "auxiliary": "hebben",
                "perfect_form": "heeft gewandeld",
                "verb_type": "weak",
                "example_nl": "Ik wandel elke dag.",
                "example_ru": "Я гуляю каждый день.",
                "confidence": 0.98,
            },
            "needs_confirmation": False,
            "reason": "",
        }

    async def should_not_run(*_args, **_kwargs):
        raise AssertionError("second verb AI request")

    monkeypatch.setattr(dictionary_import.ai, "allm_json", analyze)
    monkeypatch.setattr(dictionary_import, "_request_verb_analysis", should_not_run)

    entry = asyncio.run(dictionary_import._normalize_dict_entry_full("wandelen", "nl"))
    enriched = asyncio.run(dictionary_import._enrich_dutch_verb(entry, "42"))

    assert calls == ["combined"]
    assert enriched["analysis_provider"] == "combined_llm"
    assert enriched["perfect_form"] == "heeft gewandeld"


def test_english_verb_form_becomes_infinitive_with_past_in_conjugation():
    analysis = {"pos": "глагол", "verb": {
        "is_verb": True, "infinitive": "draw", "past_singular": "drew", "past_participle": "drawn",
        "perfect_form": "have drawn", "confidence": 0.9}}
    assert dictionary_import._verb_form_of("drew", analysis, "en") == "draw"
    assert dictionary_import._verb_form_of("drew", {**analysis, "verb": {**analysis["verb"], "infinitive": "paint",
                                                                         "past_singular": "painted"}}, "en") is None
    entry = {"lang": "en", "term": "draw", "pos": "глагол"}
    dictionary_import._apply_english_verb_analysis(entry, analysis["verb"])
    assert dictionary_model.present_conjugation(entry) == [
        "I/you/we/they draw", "he/she/it draws", "прошедшее — drew", "перфект — have drawn"]


def test_dutch_past_form_becomes_infinitive():
    analysis = {"pos": "глагол", "verb": {"is_verb": True, "infinitive": "tekenen", "past_singular": "tekende",
                                          "past_participle": "getekend", "perfect_form": "heeft getekend"}}
    assert dictionary_import._verb_form_of("tekende", analysis, "nl") == "tekenen"
    assert dictionary_import._verb_form_of("tekenden", analysis, "nl") == "tekenen"


def test_unverified_past_is_not_shown():
    entry = {"lang": "en", "term": "draw", "pos": "глагол", "past_singular": "drew",
             "perfect_form": "have drawn", "analysis_confidence": 0.5}
    assert dictionary_model.present_conjugation(entry) == ["I/you/we/they draw", "he/she/it draws"]
