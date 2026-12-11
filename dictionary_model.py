"""Чистая модель записи учебного словаря без Telegram и хранилища."""

import re


DICTIONARY_FORMAT_VERSION = 4
STUDY_CARD_VERSION = 1
DICTIONARY_REBUILD_VERSION = 7

_STUDY_CARD_PLACEHOLDERS = (
    "русская транскрипция", "1-2 значения", "2-3 коротких предложения",
    "короткая яркая ассоциация", "один важный нюанс",
    "ассоциация или один важный нюанс", "...",
)


_LEADING_ARTICLE_RE = re.compile(r"^(?:de|het|een|the|a|an|to)\s+", re.I)
_EXAMPLE_STOP_WORDS = {
    "de", "het", "een", "the", "a", "an", "wat", "wie", "waar",
    "je", "jij", "jou", "u", "you", "ik", "i", "we", "wij", "ze",
    "zij", "hij", "is", "zijn", "ben", "be", "doe", "do", "does",
    "daar", "there", "op", "in", "aan", "van", "voor", "to", "of", "and",
    "en", "that", "this", "it",
}


PHRASE_CORRECTIONS = {
    "waar wacht je op": {
        "term": "Waar wacht je op?",
        "translation": "Что ты ждёшь?",
        "english": "What are you waiting for?",
        "bad_translation": "На что ты ждешь",
        "unneeded_preposition": "на",
    },
}

# Каноническое оформление пользовательской записи. Ключи сравниваются без
# учёта регистра, чтобы исправить и новые, и legacy-копии записи.
CANONICAL_ENTRY_OVERRIDES = {
    "bewonderen": ("Bewonderen", "Восхищаться"),
    "wat balen": ("Wat balen", "Вот досада!"),
    "wat doe je daar": ("Wat doe je daar?", "Что ты делаешь там?"),
}


def study_card_data(entry):
    """Возвращает единые учебные поля записи, включая legacy-разбор рассылки."""
    if not isinstance(entry, dict):
        return {}
    legacy = entry.get("daily_word_deep_dive")
    legacy = legacy if isinstance(legacy, dict) else {}
    examples = entry.get("examples")
    if not isinstance(examples, list) or len(examples) < 2:
        examples = legacy.get("examples") or examples or []
    return {
        "term": entry_term(entry),
        "translation": str(entry.get("translation") or legacy.get("translation") or "").strip(),
        "pronunciation": str(entry.get("pronunciation") or legacy.get("pronunciation") or "").strip(),
        "essence": str(entry.get("essence") or legacy.get("essence") or "").strip(),
        "insight": str(
            entry.get("insight") or entry.get("usage_note") or entry.get("memory_hook")
            or legacy.get("insight") or legacy.get("usage_note") or legacy.get("memory_hook")
            or ""
        ).strip(),
        "examples": examples,
        "exercise_ru": str(entry.get("exercise_ru") or legacy.get("exercise_ru") or "").strip(),
        "exercise_answer": str(
            entry.get("exercise_answer") or legacy.get("exercise_answer") or ""
        ).strip(),
    }


def study_card_is_complete(entry):
    """Проверяет, что карточку можно целиком показать без догадок и шаблонов."""
    card = study_card_data(entry)
    required = (
        card.get("term"), card.get("translation"), card.get("pronunciation"),
        card.get("essence"), card.get("insight"), card.get("exercise_ru"),
        card.get("exercise_answer"),
    )
    if not all(str(value or "").strip() for value in required):
        return False
    combined = " ".join(str(value) for value in required).casefold()
    if any(marker in combined for marker in _STUDY_CARD_PLACEHOLDERS):
        return False
    if len(card["essence"]) < 20 or len(card["insight"]) < 12:
        return False
    pronunciation = card["pronunciation"]
    if not re.search(r"[А-Яа-яЁё]", pronunciation) or not (
        "\u0301" in pronunciation or "ё" in pronunciation.casefold()
    ):
        return False
    if not re.search(r"[А-Яа-яЁё]", card["essence"]):
        return False
    examples = card.get("examples")
    if not isinstance(examples, list) or len(examples) < 2:
        return False
    for example in examples[:2]:
        if not isinstance(example, dict):
            return False
        text = str(example.get("text") or "").strip()
        translation = str(example.get("translation") or "").strip()
        context = str(example.get("context") or "").strip()
        if (len(text) < 4 or len(translation) < 4 or len(context) < 3
                or "..." in (text, translation, context)):
            return False
        if not re.search(r"[А-Яа-яЁё]", translation):
            return False
    return True


def migrate_legacy_study_card(entry):
    """Переносит валидный daily-разбор в канонические поля той же записи."""
    if not isinstance(entry, dict) or not study_card_is_complete(entry):
        return False
    card = study_card_data(entry)
    changed = False
    for field in (
        "pronunciation", "essence", "insight", "examples",
        "exercise_ru", "exercise_answer",
    ):
        if entry.get(field) != card[field]:
            entry[field] = card[field]
            changed = True
    if entry.get("study_card_version") != STUDY_CARD_VERSION:
        entry["study_card_version"] = STUDY_CARD_VERSION
        changed = True
    if "daily_word_deep_dive" in entry:
        entry.pop("daily_word_deep_dive", None)
        changed = True
    return changed


def language_code(language):
    if language in ("nl", "en"):
        return language
    if language in ("", "none", "не изучаю"):
        return "nl"
    return "nl" if language == "нидерландский" else "en"


def entry_term(entry):
    if not isinstance(entry, dict):
        return str(entry)
    return str(entry.get("term") or entry.get("word") or entry.get("base_form") or "")


def entry_translation(entry):
    if not isinstance(entry, dict):
        return ""
    translation = str(entry.get("translation") or entry.get("ru") or "")
    override = CANONICAL_ENTRY_OVERRIDES.get(normalize_key(entry_term(entry)))
    return override[1] if override else translation


def capitalize_initial(text):
    """Единое пользовательское оформление: заглавна только первая буква."""
    value = " ".join(str(text or "").split()).strip()
    return value[:1].upper() + value[1:] if value else ""


def display_term(term, article=""):
    """Отображает термин без грамматически неверного ``Het Gevolg``.

    Базовая словарная форма хранится с заглавной буквы. Если у
    существительного есть артикль, заглавной остаётся начало всей записи:
    ``Het gevolg``, а не ``Het Gevolg``.
    """
    value = " ".join(str(term or "").split()).strip()
    article = " ".join(str(article or "").split()).strip()
    if article:
        prefix = article.casefold() + " "
        if value.casefold().startswith(prefix):
            value = value[len(article):].strip()
        if value:
            value = value[:1].lower() + value[1:]
        return capitalize_initial(f"{article} {value}")
    return capitalize_initial(value)


def normalize_translation_case(text):
    return capitalize_initial(text)


def entry_language(entry):
    return str(entry.get("lang") or "nl") if isinstance(entry, dict) else "nl"


_DUTCH_PRESENT_IRREGULAR = {
    "zijn": ("ben", "bent", "is"),
    "hebben": ("heb", "hebt", "heeft"),
    "gaan": ("ga", "gaat", "gaat"),
    "doen": ("doe", "doet", "doet"),
    "komen": ("kom", "komt", "komt"),
    "kunnen": ("kan", "kunt", "kan"),
    "mogen": ("mag", "mag", "mag"),
    "moeten": ("moet", "moet", "moet"),
    "willen": ("wil", "wilt", "wil"),
    "zullen": ("zal", "zult", "zal"),
    "weten": ("weet", "weet", "weet"),
    "staan": ("sta", "staat", "staat"),
    "slaan": ("sla", "slaat", "slaat"),
}
# Неправильные внутри составных: «aankomen» → «kom aan», «verstaan» → «versta».
_DUTCH_IRREGULAR_TAILS = ("gaan", "staan", "slaan", "doen", "komen")
# Длинные раньше коротких: «overeen» раньше «over», «verder» раньше всех на «ver».
_DUTCH_SEPARABLE_PREFIXES = (
    "overeen", "achter", "binnen", "boven", "buiten", "tegen", "terug", "samen",
    "verder", "vast", "voor", "door", "over", "aan", "af", "bij", "in", "mee", "na", "om",
    "op", "toe", "uit", "weg",
)
# Начинаются как отделяемая приставка, но не отделяются: «ik voorzie», «ik overleg».
_DUTCH_INSEPARABLE = frozenset((
    "voorzien", "voorspellen", "overleggen", "overwegen", "overtuigen", "overleven", "overlijden",
    "overwinnen", "overtreffen", "overdrijven", "overvallen", "overschrijden", "overhandigen", "overzien",
    "overbruggen", "overhoren", "overnachten", "overdenken", "doorzoeken", "doorgronden", "doorstaan",
    "achterhalen", "achtervolgen", "aanbidden", "aanvaarden", "aanschouwen", "omarmen", "omringen",
    "omhelzen", "omsingelen", "omvatten", "toetsen", "naderen", "opperen",
))
# И так, и так, смотря по смыслу (voorkómen «предотвратить» / vóórkomen «встречаться») — настоящее время не строим.
_DUTCH_AMBIGUOUS = frozenset(("voorkomen", "doorlopen", "doorbreken", "overkomen", "omschrijven"))


_DUTCH_UNSTRESSED_PREFIXES = ("ver", "her", "ont", "be", "ge", "er")
_DUTCH_LONG_VOWELS = ("aa", "ee", "oo", "uu", "ei", "ij", "ui", "oe", "ou", "au", "eu", "ie")
# ponytail: эвристика ударения по написанию; редкие исключения — списками ниже.
_DUTCH_STRESSED_EREN = ("sseren",)  # passeren -> passeer
_DUTCH_UNSTRESSED_EREN = ("beteren", "leveren", "veroveren", "naderen")


def _dutch_unstressed_ending(word):
    """-eren/-elen/-enen с безударным e: veranderen, wandelen, rekenen; и ademen (но nemen → neem)."""
    if word.endswith("ademen"):
        return True
    if not word.endswith(("eren", "elen", "enen")):
        return False
    root = word[:-4]
    prefix = next((p for p in _DUTCH_UNSTRESSED_PREFIXES
                   if root.startswith(p) and len(root) > len(p)), "")
    root = root[len(prefix):]
    if not any(char in "aeiou" for char in root):
        return False  # leren, spelen, beheren: ударный корень -> leer, speel
    if not word.endswith("eren"):
        return True
    if word.endswith(_DUTCH_STRESSED_EREN):
        return False
    if word.endswith(_DUTCH_UNSTRESSED_EREN):
        return True
    # luisteren, veranderen (стечение согласных) и weigeren (долгий гласный)
    # безударны; studeren, regeren — заимствования с ударным -eren. Двусложный корень (informeren,
    # presenteren) и стечение на r / ll (parkeren, sorteren, installeren) — тоже заимствования.
    if len(re.findall(r"[aeiou]+", root)) >= 2:
        return False
    cluster = (len(root) >= 2 and root[-1] not in "aeiou" and root[-2] not in "aeiou"
               and root[-2] != "r" and root[-2:] != "ll")
    return cluster or root[-3:-1] in _DUTCH_LONG_VOWELS


def _dutch_present_stem(infinitive):
    word = str(infinitive or "").casefold()
    if word.endswith("iën") and len(word) >= 4:
        return word[:-2] + "e"  # skiën → skie
    if word.endswith("ëren") and len(word) >= 6:
        return word[:-4] + ("eer" if word[-5] == "i" else "ëer")  # kopiëren → kopieer, creëren → creëer
    if not word.endswith("en") or len(word) < 4:
        return ""
    if word.endswith("oen") or (word.endswith("ien") and word[-4] not in "aeiou"):
        return word[:-1]  # zien → zie, voorzien → voorzie, voldoen → voldoe; groeien → groei — ниже
    stem = word[:-2]
    if _dutch_unstressed_ending(word):
        return stem
    if len(stem) >= 2 and stem[-1] == stem[-2]:
        stem = stem[:-1]
    elif (len(stem) >= 2 and stem[-1] not in "aeiou" and stem[-2] in "aeou"
          and (len(stem) == 2 or stem[-3] not in "aeiou")):
        # Открытый слог — долгая гласная: maken → maak, eten → eet; «i» не удваивается: verdedigen → verdedig.
        stem = stem[:-1] + stem[-2] + stem[-1]
    if stem.endswith("v"):
        stem = stem[:-1] + "f"
    elif stem.endswith("z"):
        stem = stem[:-1] + "s"
    return stem


def _english_third_person(verb):
    if verb.endswith(("s", "sh", "ch", "x", "z", "o")):
        return verb + "es"
    if len(verb) > 1 and verb.endswith("y") and verb[-2] not in "aeiou":
        return verb[:-1] + "ies"
    return verb + "s"


_PAST_CONFIDENCE = 0.75  # прошедшее из разбора — только уверенное


def past_forms(entry):
    """«прошедшее — drew», «перфект — have drawn» из проверенного разбора глагола; нет или не уверен — []."""
    if not isinstance(entry, dict):
        return []
    try:
        confident = float(entry.get("analysis_confidence") or 0) >= _PAST_CONFIDENCE
    except (TypeError, ValueError):
        confident = False
    past, perfect = (" ".join(str(entry.get(key) or "").split()) for key in ("past_singular", "perfect_form"))
    if not confident or not past or re.search(r"[А-Яа-яЁё]", past + perfect):
        return []
    return [f"прошедшее — {past}", *([f"перфект — {perfect}"] if perfect else [])]


def present_conjugation(entry):
    """Спряжение глагола без AI-запроса: настоящее время, ниже — прошедшее и перфект, если они проверены."""
    present = _present_lines(entry)
    if not present and isinstance(entry, dict) and entry_language(entry) == "nl" and str(
            entry.get("infinitive") or entry_term(entry)).strip().casefold() in _DUTCH_AMBIGUOUS:
        return past_forms(entry)  # voorkomen: настоящее зависит от смысла, прошедшее из разбора — верное
    return present + past_forms(entry) if present else []


def _dutch_loan_eren(prefix, core):
    """Заимствование на ударное -eren (inspireren, informeren, opereren): приставки в нём нет. «in» + длинная
    основа на -eren (informeren, installeren) — заимствование; leveren, keren, voeren, wakkeren — свои."""
    if not core.endswith("eren") or core.endswith(_DUTCH_UNSTRESSED_EREN):
        return False
    if prefix == "in" and len(core) >= 7:
        return True
    return (core[-5] not in "aeiou" and any(char in "aeiou" for char in core[:-4])
            and not _dutch_unstressed_ending(core))


def _dutch_separable_prefix(word):
    """Отделяемая приставка или "": основа после неё — от 4 букв и с согласной (bijten, openen — не составные)."""
    if word in _DUTCH_INSEPARABLE:
        return ""
    for prefix in _DUTCH_SEPARABLE_PREFIXES:
        core = word[len(prefix):]
        if (word.startswith(prefix) and len(core) >= 4 and core[0] not in "aeiouéë"
                and not _dutch_loan_eren(prefix, core)):
            return prefix
    return ""


def _present_lines(entry):
    if not isinstance(entry, dict):
        return []
    pos = canonical_part_of_speech(entry)
    infinitive = str(entry.get("infinitive") or entry_term(entry)).strip().casefold()
    if pos != "глагол" and not entry.get("infinitive"):
        return []
    if not infinitive or len(infinitive.split()) != 1:
        return []
    if entry_language(entry) == "en":
        if infinitive == "be":
            return ["I am", "you/we/they are", "he/she/it is"]
        third = {"have": "has", "do": "does", "go": "goes"}.get(
            infinitive, _english_third_person(infinitive),
        )
        return [f"I/you/we/they {infinitive}", f"he/she/it {third}"]

    irregular = _DUTCH_PRESENT_IRREGULAR.get(infinitive)
    if irregular:
        first, second, third = irregular
        return [
            f"ik {first}", f"jij/u {second}", f"hij/zij {third}",
            f"wij/jullie/zij {infinitive}",
        ]
    else:
        if infinitive in _DUTCH_AMBIGUOUS:
            return []
        prefix = _dutch_separable_prefix(infinitive)
        core = infinitive[len(prefix):]
        tail = next((tail for tail in _DUTCH_IRREGULAR_TAILS if core.endswith(tail)), "")
        if tail:  # aankomen → kom aan, verstaan → versta
            head = core[:-len(tail)]
            stem, with_t = (head + form for form in _DUTCH_PRESENT_IRREGULAR[tail][:2])
        else:
            stem = _dutch_present_stem(core)
            if not stem:
                return []
            with_t = stem if stem.endswith("t") else stem + "t"
        first = f"{stem} {prefix}".strip()
        second = third = f"{with_t} {prefix}".strip()
    return [
        f"ik {first}", f"jij/u/hij {second}", f"wij/jullie/zij {infinitive}",
    ]


SRS_FIELDS = (
    "srs_level", "srs_easiness", "srs_interval_days", "srs_due_at",
    "srs_history", "srs_last_exercise_type",
)


def _srs_progress_rank(entry):
    def number(field):
        try:
            return int(entry.get(field) or 0)
        except (TypeError, ValueError):
            return 0
    history = entry.get("srs_history")
    history = [item for item in history if isinstance(item, dict)] if isinstance(history, list) else []
    last_ts = max((str(item.get("ts") or "") for item in history), default="")
    return number("srs_level"), number("srs_interval_days"), len(history), last_ts


def merged_srs_block(existing, duplicate):
    """SRS-поля самой продвинутой из двух копий одного слова.

    Блок берётся целиком у одной копии (уровень, интервал, due, история
    согласованы между собой), поэтому прогресс при схлопывании дублей не
    теряется и не смешивается. Ранг: уровень → интервал → число ответов →
    время последнего ответа; при равенстве остаётся существующая копия.
    """
    best = max((existing, duplicate), key=_srs_progress_rank)
    return {field: best[field] for field in SRS_FIELDS if field in best}


def apply_srs_block(entry, block):
    for field in SRS_FIELDS:
        entry.pop(field, None)
    entry.update(block)


def normalize_key(text):
    return " ".join(re.findall(
        r"[\wÀ-ÖØ-öø-ÿ'-]+", str(text or "").lower(), re.UNICODE))


def example_matches_term(entry, example):
    """Проверяет, что пример действительно относится к записи словаря.

    Для фраз одного совпадения общего служебного слова недостаточно: иначе
    пример для ``Wat doe je daar?`` ошибочно привязывается к ``Wat balen``
    только из-за слова ``wat``.
    """
    if not isinstance(entry, dict) or not isinstance(example, dict):
        return False
    term = entry_term(entry)
    text = str(example.get("text") or example.get("nl") or example.get("sentence") or "")
    term_words = re.findall(r"[\wÀ-ÖØ-öø-ÿ'-]+", term.casefold())
    candidate_words = re.findall(r"[\wÀ-ÖØ-öø-ÿ'-]+", text.casefold())
    if not term_words or not candidate_words:
        return False

    search_words = list(term_words)
    for key in ("infinitive", "past_singular", "past_participle", "perfect_form"):
        search_words.extend(re.findall(
            r"[\wÀ-ÖØ-öø-ÿ'-]+", str(entry.get(key) or "").casefold()))
    forms = entry.get("forms")
    if isinstance(forms, list):
        for form in forms:
            search_words.extend(re.findall(
                r"[\wÀ-ÖØ-öø-ÿ'-]+", str(form or "").casefold()))
    search_words = list(dict.fromkeys(search_words))

    def related_word(left, right):
        if left == right:
            return True
        if len(left) < 5 or len(right) < 4:
            return False
        common = 0
        for left_char, right_char in zip(left, right):
            if left_char != right_char:
                break
            common += 1
        return common >= 4

    def dutch_verb_stem(infinitive):
        """Best-effort spelling stem for regular Dutch infinitives."""
        word = str(infinitive or "").casefold()
        if not word.endswith("en") or len(word) < 5:
            return ""
        stem = word[:-2]
        if len(stem) >= 2 and stem[-1] == stem[-2]:
            return stem[:-1]
        vowels = "aeiou"
        if (len(stem) >= 3 and stem[-1] not in vowels
                and stem[-2] in vowels and stem[-3] not in vowels):
            return stem[:-1] + stem[-2] + stem[-1]
        return stem

    def matches_separable_dutch_verb(infinitive):
        prefixes = (
            "achter", "binnen", "boven", "buiten", "tegen", "terug",
            "voor", "door", "over", "onder", "samen", "vast", "verder",
            "aan", "af", "bij", "in", "mee", "na", "om", "op", "toe",
            "uit", "weg",
        )
        for prefix in prefixes:
            if not infinitive.startswith(prefix) or prefix not in candidate_words:
                continue
            stem = dutch_verb_stem(infinitive[len(prefix):])
            if stem and any(related_word(stem, candidate) for candidate in candidate_words):
                return True
        return False

    if len(term_words) > 1:
        normalized_term = " ".join(term_words)
        normalized_text = " ".join(candidate_words)
        if normalized_term in normalized_text:
            return True
        meaningful = [word for word in term_words if word not in _EXAMPLE_STOP_WORDS]
        if not meaningful:
            meaningful = term_words
        # Каждый смысловой компонент фразы должен быть подтверждён примером.
        return all(
            any(related_word(word, candidate) for candidate in candidate_words)
            for word in meaningful
        )

    if any(
        related_word(search_word, candidate)
        for search_word in search_words for candidate in candidate_words
    ):
        return True
    return entry_language(entry) == "nl" and matches_separable_dutch_verb(term_words[0])


def is_dictionary_word(term, kind=""):
    """True для одиночной словарной единицы, включая вариант с артиклем."""
    text = _LEADING_ARTICLE_RE.sub("", " ".join(str(term or "").split()))
    return bool(text) and len(text.split()) == 1


def normalize_term_case(term, kind=""):
    """Сохраняет одиночные словарные формы с заглавной первой буквой."""
    text = " ".join(str(term or "").split()).strip()
    override = CANONICAL_ENTRY_OVERRIDES.get(normalize_key(text))
    if override:
        return override[0]
    return text.lower().capitalize() if text and is_dictionary_word(text, kind) else text


_POS_PATTERNS = (
    ("прилагательное", r"\b(?:прилагательное|adjective|adj|bijvoeglijk naamwoord)\b"),
    ("глагол", r"\b(?:глагол|verb|werkwoord)\b"),
    ("существительное", r"\b(?:существительное|noun|zelfstandig naamwoord)\b"),
    ("местоимение", r"\b(?:местоимение|pronoun|voornaamwoord)\b"),
    ("наречие", r"\b(?:наречие|adverb|bijwoord)\b"),
    ("предлог", r"\b(?:предлог|preposition|voorzetsel)\b"),
    ("числительное", r"\b(?:числительное|numeral|telwoord)\b"),
    ("союз", r"\b(?:союз|conjunction|voegwoord)\b"),
    ("частица", r"\b(?:частица|particle)\b"),
    ("междометие", r"\b(?:междометие|interjection|tussenwerpsel)\b"),
    ("фраза", r"\b(?:фраза|предложение|выражение|конструкция|phrase|sentence|expression|construction)\b"),
)


def canonical_part_of_speech(entry) -> str:
    """Сводит pos и грамматический разбор к одному значению.

    Разбор появляется после лексикографической проверки, поэтому при
    конфликте он исправляет legacy-pos. Глагольная конструкция остаётся глаголом.
    """
    source = entry if isinstance(entry, dict) else {}
    breakdown = " ".join(str(source.get("breakdown") or "").casefold().split())
    for canonical, pattern in _POS_PATTERNS:
        if re.search(pattern, breakdown, re.I):
            return canonical
    raw_pos = " ".join(str(source.get("pos") or "").casefold().split())
    for canonical, pattern in _POS_PATTERNS:
        if re.fullmatch(pattern, raw_pos, re.I):
            return canonical
    return raw_pos


def entry_is_dictionary_word(entry) -> bool:
    """Отделяет одиночные слова от архивных фраз и конструкций.

    Форма термина надёжнее старых ``pos``/``kind``: legacy-анализ иногда
    ошибочно помечал обычное слово как выражение. Такое слово нужно оставить
    видимым и дать фоновой проверке исправить категорию.
    """
    source = entry if isinstance(entry, dict) else {"term": str(entry or "")}
    return is_dictionary_word(entry_term(source))


def normalize_entry(entry, *, language=None):
    """Возвращает единую схему поверх legacy term/word/base_form и ru."""
    source = dict(entry) if isinstance(entry, dict) else {"term": str(entry)}
    raw_term = entry_term(source)
    source["term"] = normalize_term_case(raw_term, source.get("kind", ""))
    source["translation"] = normalize_translation_case(entry_translation(source))
    source["lang"] = language or entry_language(source)
    source.setdefault("kind", "phrase" if " " in source["term"].strip() else "word")
    canonical_pos = canonical_part_of_speech(source)
    if canonical_pos:
        source["pos"] = canonical_pos
    # Legacy AI records sometimes marked a whole construction as a noun and
    # attached ``de/het``.  An article belongs only to a single noun entry.
    if not is_dictionary_word(source["term"], source.get("kind", "")):
        source.pop("article", None)
    source.setdefault("examples", [])
    source.setdefault("srs_history", [])
    return source
