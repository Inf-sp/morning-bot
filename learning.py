import random
from datetime import datetime
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
import config
import live_language
import srs
import store
from dictionary_repository import DictionaryRepository
from learning_dictionary import entry_language, entry_term, entry_translation
from dictionary_model import entry_is_dictionary_word, normalize_term_case
from trainer_engine import (
    EXERCISE_CHOOSE_TRANSLATION, EXERCISE_RECALL,
    EXERCISE_BUILD_SENTENCE, EXERCISE_FIND_ERROR,
    EXERCISE_FILL_GAP,
)
from ui import learning as learning_ui
from ui.navigation import nav_row

def _cap(value):
    value = str(value or "").strip()
    return value[:1].upper() + value[1:] if value else value

def _code(language):
    if language in ("nl", "en"):
        return language
    return "nl" if language == "нидерландский" else "en"

def _language_for_code(code):
    return "английский" if code == "en" else "нидерландский"

def _active_language_code(cid):
    code = store.get_learning_language(cid)
    if code in ("nl", "en"):
        return code
    import settings as _s
    return _code(_s.study_lang(cid))

def active_language(cid):
    return _language_for_code(_active_language_code(cid))

def _language_display(language):
    return f"{_flag(language)} {'Нидерландский' if _code(language) == 'nl' else 'Английский'}"

def _flag(language):
    return "🇳🇱" if _code(language) == "nl" else "🇬🇧"

_DAILY_MATERIAL_CACHE = {}  # cid -> {"date": iso, "entry": dict, "lang": code}


def _save_daily_material(cid, today, lang, entry):
    cached = {"date": today, "lang": lang, "entry": entry}
    _DAILY_MATERIAL_CACHE[str(cid)] = cached
    store.mutate_profile(cid, lambda profile: (
        {**profile, "learning_daily_material": cached}, None,
    ))
    return entry


def daily_material_type(entry):
    """Пользовательский тип материала для короткой карточки дня."""
    if str(entry.get("kind") or "").strip().casefold() == "rule":
        return "rule"
    if str(entry.get("construction") or "").strip():
        return "construction"
    term = entry_term(entry)
    return "phrase" if " " in term.strip() else "word"


def select_daily_material(cid):
    """Материал дня для карточек 'Мой день' и 'Обучение' — ОДИН и тот же выбор
    на календарный день, без похода в AI. Приоритет — давно не показанные и
    ещё не выученные записи словаря активного языка. Кэшируется по дате
    (см. _DAILY_MATERIAL_CACHE), чтобы оба экрана показывали одно и то же и не
    выбирали заново при каждом открытии. Возвращает саму запись (dict) или None,
    если словарь на активном языке пуст — вызывающий код решает, как это
    показать."""
    lang = _active_language_code(cid)
    today = datetime.now(config.TZ).date().isoformat()
    cached = _DAILY_MATERIAL_CACHE.get(str(cid))
    if cached and cached.get("date") == today and cached.get("lang") == lang:
        cached_entry = cached.get("entry")
        if cached_entry is None or entry_is_dictionary_word(cached_entry):
            return cached_entry
    saved = store.get_profile(cid).get("learning_daily_material")
    if (isinstance(saved, dict) and saved.get("date") == today
            and saved.get("lang") == lang and "entry" in saved):
        saved_entry = saved.get("entry")
        if saved_entry is None or entry_is_dictionary_word(saved_entry):
            _DAILY_MATERIAL_CACHE[str(cid)] = saved
            return saved_entry

    repository = DictionaryRepository(cid)
    words = repository.all()
    pool = [
        w for w in words
        if (entry_term(w) and entry_translation(w) and entry_language(w) == lang
            and entry_is_dictionary_word(w))
    ]
    if not pool:
        return _save_daily_material(cid, today, lang, None)

    def _priority_key(w):
        shown = w.get("last_shown_at")
        never_shown = 0 if not shown else 1
        not_known = 0 if w.get("status") != "known" else 1
        return (never_shown, not_known, shown or "")

    pool.sort(key=_priority_key)
    top_n = pool[:max(1, len(pool) // 3)] or pool
    entry = random.choice(top_n)

    entry = dict(entry)
    entry["last_shown_at"] = datetime.now(config.TZ).isoformat()
    for idx, w in enumerate(words):
        if entry_language(w) == lang and entry_term(w) == entry_term(entry):
            words[idx] = entry
            repository.save_all(words)
            break

    return _save_daily_material(cid, today, lang, entry)


def build_learning_home(cid):
    """Данные для главного экрана раздела 'Обучение': материал дня + короткий
    фокус тренировки. UI (ui/menu.py) только рендерит эти поля, не читает
    store и не выбирает материал сам — см. §8 CLAUDE.md."""
    import vacation
    trip = vacation.learning_home(cid)
    if trip:
        return trip  # в отпуске — язык страны; словарь и прогресс не трогаются
    if not store.learning_is_enabled(cid):
        return {"has_material": False, "disabled": True, "lang_code": ""}
    entry = select_daily_material(cid)
    lang_code = _active_language_code(cid)
    phrase = live_language.grammar_of_day(cid, lang_code)  # грамматика дня — без повторов, по уровню
    card = live_language.lesson_card(phrase.get("id")) if phrase else None
    if phrase and not card:  # карточки темы ещё нет — экран из полного разбора, карточка соберётся фоном
        import util
        topic = next((item for item in live_language.day_topics(lang_code) if item["id"] == phrase.get("id")), None)
        if topic:
            util.build_off_loop(("grammar_card", topic["id"]), live_language.build_lesson_card, topic)
    if card:
        phrase = {**phrase, "card": card}
    import language_journal
    article = {"article_url": language_journal.article_url(cid)} if lang_code == "nl" else {}
    if not entry:
        return {
            "has_material": False,
            "lang_code": lang_code,
            **article,
            "live_language": phrase,
        }
    kind = daily_material_type(entry)
    raw_term = entry.get("rule") or entry_term(entry)
    display_term = (
        _cap(raw_term) if kind == "rule"
        else normalize_term_case(raw_term, kind) if kind == "word"
        else _cap(raw_term)
    )
    examples = entry.get("examples") or []
    example = examples[0] if examples else {}
    return {
        "has_material": True,
        "lang_code": lang_code,
        **article,
        "kind": kind,  # "word" | "phrase" | "construction" | "rule"
        "term": display_term,
        "translation": entry_translation(entry).replace(";", ","),
        "example_text": str(example.get("text") or "").strip(),
        "example_translation": str(example.get("translation") or "").strip(),
        "note": str(entry.get("breakdown") or "").strip(),
        "live_language": phrase,
        "stats": {**_learning_stats(cid, lang_code), "theme": _theme_label(phrase)},
    }


def _theme_label(phrase) -> str:
    """«Связь предложений (Aanvulling)» — тема обучения темы дня (нидерландский), для нижней строки; иначе ""."""
    import learning_themes
    return learning_themes.label(learning_themes.theme_of((phrase or {}).get("id")) or 0)


def skip_theme(cid):
    """«Пропустить»: тема обучения темы дня — изучена (в настройках тем гаснет), сразу следующая тема."""
    import learning_themes
    lang_code = _active_language_code(cid)
    phrase = live_language.grammar_of_day(cid, lang_code)
    number = learning_themes.theme_of((phrase or {}).get("id"))
    if number:
        learning_themes.mark_done(cid, number)
    live_language.grammar_of_day(cid, lang_code, renew=True)
    return build_learning_home(cid)


def _learning_stats(cid, lang_code):
    """Нижняя строка «Обучения»: слов в словаре языка и изученных тем грамматики."""
    words = sum(1 for w in DictionaryRepository(cid).all() if entry_language(w) == lang_code and entry_term(w))
    progress = ((store.get_profile(cid) or {}).get("grammar_progress") or {}).get(lang_code) or {}
    return {"words": words, "topics": len(progress.get("seen") or [])}


def refresh_learning_home(cid):
    """«Новая тема»: следующая несыгранная тема грамматики становится темой дня; словарь не меняется."""
    live_language.grammar_of_day(cid, _active_language_code(cid), renew=True)
    return build_learning_home(cid)


def warm_home_cache(cid):
    """Фиксирует материал дня и заранее собирает карточки темы дня и двух следующих («Новая тема»): один запрос к
    ИИ на тему, общий для всех пользователей и навсегда."""
    select_daily_material(cid)
    if store.learning_is_enabled(cid):
        lang_code = _active_language_code(cid)
        live_language.grammar_of_day(cid, lang_code)
        for topic in live_language.upcoming_topics(cid, lang_code):
            live_language.build_lesson_card(topic)
    return True


def reset_daily_material_cache(cid):
    """Сбрасывает материал дня после ручной нормализации словаря."""
    _DAILY_MATERIAL_CACHE.pop(str(cid), None)
    def change(profile):
        profile.pop("learning_daily_material", None)
        return profile, None

    store.mutate_profile(cid, change)


# ================= ЕДИНЫЙ ТРЕНАЖЁР =================
# Один режим "Тренажёр": сам выбирает материал, формат задания и сложность
# (см. docs/word-trainer.md, spec-learning-rework). Прогресс/уровни/интервалы
# считает srs.py — этот модуль только оркестрирует UI и очередь.

def _train_full_entries(cid, language):
    """Полные записи словаря нужного языка с переводом — материал для тренировки."""
    return DictionaryRepository(cid).training_entries(_code(language))


async def send_train_lang_select(bot, cid):
    language = active_language(cid)
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"▶️ {_language_display(language)}", callback_data=f"a_train_{_code(language)}")],
        [InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")],
    ])
    msg = learning_ui.train_lang_select()
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=kb)
def build_progress_screen(cid):
    """Данные экрана прогресса — доля самостоятельных ответов без подсказок
    важнее процента правильных ответов в quiz (см. docs/word-trainer.md,
    'Экран прогресса'). Только чтение уже посчитанного SRS-состояния, без AI."""
    language = active_language(cid)
    lang_code = _code(language)
    entries = _train_full_entries(cid, language)
    total = len(entries)
    states = [srs.normalize_state(entry) for entry in entries]
    confident = sum(1 for state in states if state["srs_level"] >= 4)
    due_count = sum(1 for state in states if srs.is_due(state))

    no_hint_answers = 0
    total_answers = 0
    by_exercise_ok = {}
    by_exercise_total = {}
    for state in states:
        for h in state["srs_history"]:
            total_answers += 1
            quality = h.get("result", "")
            ex_type = h.get("exercise_type", "")
            if quality in ("recalled_free", "used_in_sentence", "confident_no_hint"):
                no_hint_answers += 1
            by_exercise_total[ex_type] = by_exercise_total.get(ex_type, 0) + 1
            if quality not in ("not_remembered",):
                by_exercise_ok[ex_type] = by_exercise_ok.get(ex_type, 0) + 1

    no_hint_pct = round(100 * no_hint_answers / total_answers) if total_answers else 0
    strongest = weakest = ""
    if by_exercise_total:
        rates = {
            k: by_exercise_ok.get(k, 0) / v
            for k, v in by_exercise_total.items() if v >= 3
        }
        if rates:
            strongest = _EXERCISE_LABELS.get(max(rates, key=rates.get), "")
            weakest = _EXERCISE_LABELS.get(min(rates, key=rates.get), "")

    return {
        "lang_code": lang_code,
        "lang_title": "Английский" if lang_code == "en" else "Нидерландский",
        "total": total,
        "confident": confident,
        "due_count": due_count,
        "strongest": strongest,
        "weakest": weakest,
        "no_hint_pct": no_hint_pct,
    }


_EXERCISE_LABELS = {
    EXERCISE_CHOOSE_TRANSLATION: "перевод и понимание",
    EXERCISE_RECALL: "вспоминание слова",
    EXERCISE_BUILD_SENTENCE: "порядок слов в предложении",
    EXERCISE_FIND_ERROR: "поиск ошибок",
    EXERCISE_FILL_GAP: "грамматику в контексте",
}


async def send_progress(bot, cid):
    data = build_progress_screen(cid)
    msg = learning_ui.progress_screen(data)
    kb = InlineKeyboardMarkup([nav_row("m_learn")])
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=kb)
