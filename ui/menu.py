import html
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from .builder import MessageBuilder, MessageSpec
from .constants import CUISINE_FLAG, LANGUAGE_EMOJI, ui_label
from .food import CUISINE_RU, ingredient_items, recipe_sentence, recipe_tip
from .navigation import nav_row
from .text import ru_plural

def ikb(rows):
    """Ряды пар (подпись, callback); готовая кнопка (ссылка) проходит как есть."""
    return InlineKeyboardMarkup([[item if isinstance(item, InlineKeyboardButton)
                                  else InlineKeyboardButton(item[0], callback_data=item[1]) for item in row] for row in rows])


def main_menu_rows():
    return [
        [(ui_label("myday", "Мой день"), "m_myday")],
        [(ui_label("wardrobe", "Гардероб"), "m_wardrobe"), (ui_label("food", "Кухня"), "m_food")],
        [(ui_label("learning", "Обучение"), "m_learn"), (ui_label("leisure", "Досуг"), "m_leisure")],
        [(ui_label("settings", "Настройки"), "m_settings")],
    ]


def main_menu_kb():
    return ikb(main_menu_rows())


def welcome(name: str = "", city: str = "", country: str = "", flag: str = ""):
    """«👋🏻🇳🇱 Привет, Дмитрий! Я DM — твой помощник на каждый день в Alkmaar, NL.» (в отпуске — город
    поездки); без имени, города или флага — без этих частей."""
    name, city, country = (str(value or "").strip() for value in (name, city, country))
    place = ", ".join(part for part in (city, country) if part)
    hello = f"Привет, {name}!" if name else "Привет!"
    b = MessageBuilder()
    b.bold(f"👋🏻{str(flag or '').strip()} {hello} Я DM — твой помощник на каждый день" + (f" в {place}." if city else "."))
    b.newline()
    b.spacer()
    b.line("Подберу образ по погоде, найду рецепт из того, что есть дома, помогу с языком и подскажу, что посмотреть "
           "вечером.")
    b.spacer()
    b.line("Выбери раздел в меню или просто напиши мне 💬")
    return b.build()


def inactivity_reminder():
    b = MessageBuilder()
    b.title("👋🏻 Давно не виделись")
    b.line("Загляни — подберу образ на сегодня, найду рецепт или подскажу, что посмотреть.")
    b.spacer()
    b.line("Выбери раздел в меню или просто напиши мне 💬")
    return b.build_stripped(reply_markup=main_menu_kb())


def _without_period(value) -> str:
    """«Geen probleem.» → «Geen probleem»; «!» и «?» остаются."""
    return str(value or "").strip().rstrip(".").strip()


def _with_period(value) -> str:
    value = str(value or "").strip()
    return value if not value or value[-1] in ".!?…" else value + "."


def _grammar_parts(rule) -> tuple:
    """«_Hoeven … te_ → нужно, обычно с _niet_…» → («Hoeven … te», «Нужно, обычно с niet…»)."""
    rule = re.sub(r"_([^_]+)_", r"\1", str(rule or "")).strip()
    # Тема отделена «→» (старые и AI-правила — «—»): берём первый разделитель.
    parts = re.split(r"\s(?:→|—)\s", rule, maxsplit=1)
    topic, explanation = (parts + [""])[:2]
    separator = len(parts) > 1
    if not separator:
        return "", _with_period(rule) if rule else ""
    explanation = explanation.strip()
    return topic.strip(), _with_period(explanation[:1].upper() + explanation[1:])


def _grammar_head(phrase) -> tuple:
    """(тема, значение): («Wachten op», «ждать кого-то»); если «значение» — формула, а не перевод
    («daar + предлог»), то тема — она сама, без значения: («Daar + предлог», "")."""
    topic, meaning = str(phrase.get("topic") or "").strip(), str(phrase.get("meaning") or "").strip()
    if "+" in meaning and re.search(r"[a-z]", meaning.split("+")[0], re.I):
        return meaning[:1].upper() + meaning[1:], ""
    return topic, meaning


def _grammar_points(explanation) -> list:
    """Объяснение — пунктами по предложениям, не больше двух: «Неправильный глагол: ik ben, …», «В вопросе с jij —
    ben jij.»."""
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z])", str(explanation or "").strip())
                 if part.strip()]
    return [_with_period(sentence) for sentence in sentences]


def _grammar_explanation(phrase) -> str:
    """Одно объяснение темы (сводка explain) — без повтора заголовка в начале: «Daar + предлог подчёркивает…» →
    «Подчёркивает…», «Daarom — «поэтому»: вводит…» → «Вводит…»."""
    text = _with_period(phrase.get("explain") or (phrase.get("details") or [""])[0])
    for head in (phrase.get("meaning"), phrase.get("topic")):
        head = str(head or "").strip()
        if head and text.casefold().startswith(head.casefold()):
            rest = text[len(head):].lstrip(" —–-:,….")  # «Het zou kunnen dat… — это …» → «Это …»
            if rest:
                text = rest[:1].upper() + rest[1:]
            break
    return text


_EXPLAIN_MAX = 560
_EXPLAIN_SENTENCES = 3  # объяснение до трёх предложений: что показывает, как строится с мини-примером, с чем не путать


def _grammar_lesson(phrase) -> dict:
    """Тема дня → {term, pos, meaning, explain, example}: «Bovendien (наречие) → Кроме того · к тому же», один
    «Разбор» (суть, порядок слов, с чем не путать) и «Пример» (перевод → фраза B1). Карточка темы (phrase["card"]) —
    из ИИ; нет карточки — из краткого разбора: первое короткое предложение — значение, следующие — разбор."""
    card = phrase.get("card") or {}
    term, meaning = _grammar_head({**phrase, "meaning": card.get("meaning") or phrase.get("meaning")}) \
        if phrase.get("topic") else _grammar_parts(phrase.get("rule"))[0:1] + ("",)
    pos = str(card.get("pos") or "").strip()
    pairs = []
    if phrase.get("topic") and card.get("explain"):
        import live_language  # уже сохранённые карточки — тоже без «Секрет:» и «Совет:»
        sentences = _grammar_points(_grammar_explanation(
            {"topic": phrase.get("topic"), "explain": _quotes(live_language.strip_labels(card["explain"]))}))
        pairs = [(item.get("text"), item.get("translation")) for item in card.get("examples") or []]
        example, translation = card.get("example"), card.get("translation")
    else:
        explanation = _grammar_explanation(phrase) if phrase.get("topic") and phrase.get("explain") else (
            _grammar_parts(phrase.get("rule"))[1])
        sentences = _grammar_points(str(explanation or "").split("\n\n")[0])
        if term and not meaning and sentences and len(sentences[0].split()) <= 3 and ":" not in sentences[0]:
            meaning, sentences = _without_period(sentences[0]), sentences[1:]  # «Zodra» + «Как только.» — значение
        example, translation = phrase.get("more"), phrase.get("more_translation")
        # Без карточки ИИ значения темы — разные смыслы («продолжать, оставаться»): показываем главное, первое.
        meaning = (_meaning_parts(meaning) or [""])[0]
    # Разбор длиннее трёх предложений: «Не путай…» из хвоста остаётся последним — он важнее середины.
    warning = next((item for item in sentences[_EXPLAIN_SENTENCES:] if item.startswith("Не путай")), None)
    sentences = sentences[:_EXPLAIN_SENTENCES - 1] + [warning] if warning else sentences[:_EXPLAIN_SENTENCES]
    explain = ""
    for sentence in sentences:  # разбор — до трёх предложений, не длиннее _EXPLAIN_MAX
        candidate = f"{explain} {_with_period(sentence)}".strip()
        if len(candidate) > _EXPLAIN_MAX:
            break
        explain = candidate
    meaning = _without_period(str(meaning or "").strip().strip("«»\"'"))  # «Должно быть» → Должно быть
    parts = _meaning_parts(meaning)
    # Значения через « · »: первое — с заглавной, остальные — со строчной («Кроме того · к тому же»), аббревиатуры как есть.
    meaning = " · ".join([*parts[:1], *(part if part[:2].isalpha() and part[:2].isupper() else part[:1].lower() + part[1:] for part in parts[1:])])
    # Примеры — фраза → перевод с точкой: «Je moet blijven oefenen → Тебе нужно продолжать тренироваться.»; у
    # карточки — два разных (середина и начало предложения, утверждение и вопрос), без неё — один.
    pairs = pairs or ([(example, translation)] if example and translation else [])
    # Пример, который уже есть в разборе («… например, Dat moet hij zijn — это, должно быть, он»), не повторяем;
    # повторяются все — остаётся первый, чтобы пример не пропал.
    plain = _plain(explain)
    pairs = [pair for pair in pairs if not (pair[0] and _plain(pair[0]) in plain)] or pairs[:1]
    examples = [f"{_without_period(text)} → {_with_period(meaning_ru)}" for text, meaning_ru in pairs[:2]
                if text and meaning_ru]
    if not examples and example:
        examples = [_without_period(example)]
    return {"term": _without_period(term), "pos": pos, "meaning": meaning[:1].upper() + meaning[1:],
            "explain": explain[:1].upper() + explain[1:], "examples": examples}


def _plain(text) -> str:
    """Для сравнения фраз: без регистра, знаков препинания и кавычек — «Dat moet hij zijn.» ≈ «dat moet hij zijn»."""
    return " ".join(re.sub(r"[^\w\s]", " ", str(text or "").casefold()).split())


_CLAUSE_WORD = re.compile(r"(что|чтобы|если|когда|как|который|которая|которое|которые|где|куда|ли|хотя|потому|раз)\b",
                          re.IGNORECASE)


def _meaning_parts(meaning) -> list:
    """«Кроме того, к тому же» → два синонима; «Может быть, что» — одна фраза: часть после запятой с союза («что»,
    «если», «когда»…) — продолжение, а не синоним. «;» и «·» делят всегда."""
    parts = []
    for chunk in re.split(r"\s*[;·]\s*", str(meaning or "")):
        joined = []
        for piece in (piece.strip() for piece in chunk.split(",")):
            if not piece:
                continue
            if joined and _CLAUSE_WORD.match(piece):
                joined[-1] = f"{joined[-1]}, {piece}"
            else:
                joined.append(piece)
        parts += joined
    return parts


def _quotes(text) -> str:
    """'Поэтому' или "поэтому" → «поэтому» — кавычки-ёлочки, как во всём боте; русский перевод в них — со строчной."""
    def fix(match):
        inner = match.group(1)
        return f"«{inner[:1].lower()}{inner[1:]}»" if re.match(r"[А-ЯЁ][а-яё]", inner) else f"«{inner}»"
    return re.sub(r"""(?<![\w])['"]([^'"]{1,40})['"](?![\w])""", fix, str(text or ""))


def learning_menu(home: dict):
    """Главный экран обучения: материал дня, прогресс и следующий шаг."""
    if home.get("disabled"):
        b = MessageBuilder()
        b.section("🧠 Обучение")
        b.spacer()
        b.line("Изучение языка выключено.")
        b.spacer()
        b.line("Выбери нидерландский или английский в предпочтениях, когда захочешь вернуться к практике.")
        return b.build_stripped(reply_markup=ikb([
            [("📝 Выбрать язык", "set_learning")],
            [("#️⃣ Главная", "m_menu")],
        ]))
    if home.get("vacation"):
        return _trip_learning(home)
    code = home.get("lang_code", "nl")
    flag = home.get("flag") or LANGUAGE_EMOJI.get(code, LANGUAGE_EMOJI["nl"])
    title = home.get("language") or ("Английский" if code == "en" else "Нидерландский")

    b = MessageBuilder()
    if not home.get("has_material"):
        b.bold(f"{flag} Обучение · {title}")
        b.newline()
        _grammar_block(b, home.get("live_language"))  # грамматика дня — и без своих слов
        b.spacer()
        b.line("Добавляй сюда слова, которые хочешь запомнить.")
        b.spacer()
        b.line("Можно просто написать мне в чате:")
        b.line("«добавь в словарь afspraak»")
        b.spacer()
        b.line("Я буду использовать их в практике и повторении.")
        return b.build_stripped(reply_markup=ikb([
            [("✅ Добавить слова", f"a_dictadd_smart_{code}")],
            [("✨ Сгенерировать набор слов", f"a_dictseed_start_{code}")],
            *_grammar_row(code),
            *_language_row(home),
            [("#️⃣ Главная", "m_menu")],
        ]))

    b.bold(f"{flag} Обучение · {title}")
    b.newline()

    # Грамматика дня (фраза дня — в «Моём дне»): суть одной строкой, где тема — жирным, «…:» и под ней 2–3 факта,
    # что важно знать; «Пример:» — перевод → фраза уровня B1.
    _grammar_block(b, home.get("live_language"))
    stats = home.get("stats")
    if stats:  # последней строкой курсивом — слова и тема обучения («Связь предложений (Aanvulling)»)
        b.spacer()
        b.italic(learning_theme_line(title, stats.get("words"), stats.get("theme"))
                 if stats.get("theme") else learning_stats_line(title, stats.get("words"), stats.get("topics")))
        b.newline()

    # Кнопки «Пропустить» нет; старая a_learn_skip из истории чата по-прежнему отмечает тему изученной.
    # Тренировка — в «Грамматике» над темами; у английского справочника нет — она остаётся здесь.
    return b.build_stripped(reply_markup=ikb([
        *(_grammar_row(code) or [[("🎯 Запустить тренировку", f"a_train_{code}")]]),
        [(ui_label("game", "Угадай слово"), "a_game")],
        *_language_row(home),
        [("🎚️ Настроить словарь", f"a_dictlang_{code}_from_menu"), ("#️⃣ Главная", "m_menu")],
    ]))


def _grammar_row(code):
    """«📚 Грамматика» — справочник тем как в учебнике; база есть только для нидерландского."""
    return [[("📚 Грамматика", "gr_home")]] if code == "nl" else []


def _language_row(home):
    """«Интересное о языке» — статья недели: готова — ссылкой, ещё не было — сообщением (learn_week)."""
    url = home.get("article_url")
    if url is None:  # другой язык
        return []
    label = "📰 Интересное о языке"
    return [[InlineKeyboardButton(label, url=url) if url else InlineKeyboardButton(label, callback_data="learn_week")]]


def _grammar_block(b, live):
    """Грамматика дня: «**Bovendien** (нар.) → Кроме того», объяснение и «Пример:» — каждое после пустой строки."""
    lesson = _grammar_lesson(live or {})
    if lesson["term"]:  # сразу под заголовком: «**Bovendien** (наречие) → Кроме того · к тому же»
        b.spacer()
        b.bold(lesson["term"][:1].upper() + lesson["term"][1:])
        if lesson["pos"] and len(lesson["term"].split()) == 1:  # «(нар.)», «(союз)»; у конструкции — без него
            from .learning_entry import pos_abbr
            b.text_line(f" ({pos_abbr(lesson['pos'])})")
        if lesson["meaning"]:
            b.text_line(f" → {lesson['meaning']}")
        b.newline()
    if lesson["explain"]:  # объяснение — обычным текстом, без подписи «Разбор:», с точкой в конце
        b.spacer()
        b.line(_with_period(lesson["explain"]))
    if len(lesson["examples"]) > 1:
        b.spacer()
        b.bold("Примеры:")
        b.newline()
        for line in lesson["examples"]:
            b.line(f"• {line}")
    elif lesson["examples"]:
        b.spacer()
        b.bold("Пример:")
        b.text_line(f" {lesson['examples'][0]}")
        b.newline()


def learning_theme_line(language, words, theme) -> str:
    """«Твой нидерландский · 192 слова · Связь предложений — Aanvulling»."""
    words = int(words or 0)
    return f"Твой {str(language).lower()} · {words} {ru_plural(words, 'слово', 'слова', 'слов')} · {theme}"


def _trip_learning(home: dict):
    """«🇿🇦 Обучение в отпуске · Африкаанс»: сразу 5 ходовых фраз дня через пустую строку — фраза жирным → перевод,
    произношение курсивом в скобках; курсивом факт дня о языке. Строк «Ситуация», грамматики и «Произношение» нет."""
    b = MessageBuilder()
    b.title(f"{home.get('flag') or '🌍'} Обучение в отпуске · {home.get('language') or 'Местный язык'}")
    phrases = (home.get("phrases") or (home.get("situation") or {}).get("phrases") or [])[:3]  # три фразы дня
    if phrases:
        b.bold("Фразы дня:")  # как в погодном предупреждении: подпись с двоеточием, пункты с «•»
        b.newline()
        for phrase in phrases:
            b.text_line("• ")
            b.bold(str(phrase["text"]).strip())
            b.text_line(f" → {phrase['ru']}")
            if phrase.get("say"):
                b.text_line(" ")
                b.italic(f"({str(phrase['say']).strip().strip('()')})")
            b.newline()
    else:
        b.line("Готовлю фразы для поездки — загляни чуть позже.")
    fact = str(home.get("language_fact") or "").strip()
    if fact.startswith("«") and fact.rstrip(".").endswith("»"):  # AI обернул весь факт в кавычки — снимаем внешние
        fact = fact.rstrip(".")[1:-1].strip()
    if fact:
        b.spacer()
        b.italic(_with_period(fact))
        b.newline()
    # В отпуске: тренировка по фразам страны, свой словарь — после возвращения.
    return b.build_stripped(reply_markup=ikb([
        [("🎯 Запустить тренировку", "vac_train")],
        [(ui_label("game", "Угадай слово"), "a_game")],
        [("#️⃣ Главная", "m_menu")],
    ]))


def learning_stats_line(language, words, topics=0) -> str:
    """«Твой нидерландский · 192 слова» — без счётчика изученных тем."""
    words = int(words or 0)
    return f"Твой {str(language).lower()} · {words} {ru_plural(words, 'слово', 'слова', 'слов')}"


def menu_screen(key):
    """Неизвестный раздел «m_*» (у разделов главного меню свои маршруты)."""
    return MessageSpec(text="Выбери раздел через /menu.")


_COOKING_EMOJI_RE = re.compile(
    r"[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF"
    r"\u2190-\u21FF\u2300-\u23FF\u2B00-\u2BFF\ufe0f\u200d\U0001F3FB-\U0001F3FF]+"
)


_SHORT_SENTENCES = 4  # приготовление блюда дня — до четырёх предложений, что бы ни пришло в данных


def _short_cooking(value) -> str:
    """Приготовление на экране: первые четыре предложения (длинный ответ ИИ или старый кэш — обрезаем)."""
    text = _cooking_text(value)
    sentences = [part for part in re.split(r"(?<=[.!?…])\s+", text) if part]
    return " ".join(sentences[:_SHORT_SENTENCES])


def _cooking_text(value) -> str:
    value = html.unescape(str(value or ""))
    value = value.replace("**", "").replace("\\-", "-")
    value = _COOKING_EMOJI_RE.sub("", value)
    return " ".join(value.split()).strip(" -•")




_MEAL_NAMES = (("breakfast", "Завтрак"), ("lunch", "Обед"), ("dinner", "Ужин"))
# «Из моих продуктов» → что приготовить (как поводы в Гардеробе): приём пищи или вид блюда.
# Один принцип — что хочу приготовить; «Горячее» — ключ dinner (горячее блюдо), «Обед» — только старые кнопки.
MINE_KINDS = (("breakfast", "Завтрак"), ("dinner", "Горячее"), ("soup", "Суп"), ("snack", "Салат или закуска"),
              ("baking", "Выпечка"), ("dessert", "Десерт"))


# «Южноафриканская кухня — это …» / «Кухня Южной Африки — это …»: название уже в заголовке — не повторяем.


def trip_food_stats(stats) -> str:
    """«День 4 из 14» — запасная строка внизу Кухни в отпуске, когда нет чаевых и курса; нет данных — ""."""
    stats = stats or {}
    day, days = int(stats.get("day") or 0), int(stats.get("days") or 0)
    if day <= 0:
        return ""
    return f"День {day} из {days}" if days >= day else f"День {day}"


def _trip_dish_block(b, dish, kind=""):
    """«Банни чоу · Bunny Chow:» жирным (у второго — «Десерт · Мальва-пудинг · Malva Pudding:»), описание пунктами «•»."""
    title = " · ".join(part for part in (kind[:1].upper() + kind[1:] if kind else "", dish["name"],
                                          dish.get("original")) if part)
    b.bold(title + ":")
    b.newline()
    note = _cooking_text(dish.get("note"))
    for sentence in re.split(r"(?<=[.!?])\s+", note) if note else []:
        sentence = sentence.strip()
        if sentence:
            b.line(f"• {_with_period(sentence[:1].upper() + sentence[1:])}")


def _restaurants_button(url=""):
    """«Куда сходить» — статья недели о местах города (тема меняется, подпись — нет): кнопка-ссылка сразу открывает
    статью; ни одной готовой нет — собирает по нажатию (food_rest)."""
    if url:
        return InlineKeyboardButton("🍽 Куда сходить", url=url)
    return InlineKeyboardButton("🍽 Куда сходить", callback_data="food_rest")


def with_restaurants_url(markup, url):
    """Та же клавиатура Кухни, но «Куда сходить» — ссылка на готовую статью (кнопка food_rest заменена)."""
    rows = [[_restaurants_button(url) if getattr(button, "callback_data", None) == "food_rest" else button
             for button in row] for row in markup.inline_keyboard]
    return InlineKeyboardMarkup(rows)


def _trip_menu(dish, *, cuisine_label, intro, flag, fact, trip_stats=None, eating_out="", extra=None,
               restaurants_url=""):
    """«🇿🇦 Пробуем в отпуске · Южноафриканская кухня»: описание кухни одним коротким предложением без повтора
    названия, одно блюдо жирным — «🥩 Билтонг · Biltong» (эмодзи и местное название, если есть) — с описанием, курсивом
    что пригодится в кафе — «Чаевые: 10–15 % в кафе · 1 € = 18,51 R» (eating_out); нет — день поездки;
    кнопки «Другое блюдо» и «Главная» — в поездке не готовим, рецептов нет."""
    b = MessageBuilder()
    b.section(f"{flag} Пробуем в отпуске · {cuisine_label} кухня")
    # Описания кухни нет — каждый день одно и то же; главное — блюдо: название и местное название без эмодзи.
    if (dish or {}).get("name"):  # как в погодном предупреждении: «Банни чоу · Bunny Chow:», описание пунктами «•»
        b.spacer()
        _trip_dish_block(b, dish)
        if (extra or {}).get("name") and extra["name"].casefold() != dish["name"].casefold():
            b.spacer()  # второе — десерт, напиток или закуска
            _trip_dish_block(b, extra, extra.get("kind") or "")
    else:  # AI не дал блюда кухни страны — честно, без подмены домашней кухней
        b.spacer()
        b.line("Блюдо дня сейчас недоступно — загляни чуть позже.")
    footer = str(eating_out or "").strip() or trip_food_stats(trip_stats)
    if footer:
        b.spacer()
        b.italic(footer)
        b.newline()
    return b.build_stripped(reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("✨ Другое блюдо", callback_data="food_trip_next")],
        [_restaurants_button(restaurants_url)],  # места города поездки
        [InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")],
    ]))


DISH_OF_DAY_ORDER = ("dinner", "lunch", "breakfast")


def day_menu(menu, *, cuisine_label, intro="", flag="", show_mine=True, stats=None, trip=False, trip_dish=None,
             fact="", trip_stats=None, eating_out="", trip_extra=None, restaurants_url=""):
    """Главный экран Кухни: кухня дня, тон меню под заголовком, блюда без рецептов, статистика внизу.

    show_mine=False — в отпуске: кнопки «Из моих продуктов» нет (в поездке не готовишь дома).
    trip — в отпуске: «Пробуем в отпуске» — одно блюдо trip_dish и факт о кухне fact (_trip_menu).
    stats — {"tomorrow": "Японская", "favorites": 6}: курсивом внизу — «Завтра — японская кухня · 6 любимых кухонь
    по кругу».
    """
    flag = flag or CUISINE_FLAG.get(str((menu or {}).get("cuisine") or ""), "🍳")
    if trip:
        return _trip_menu(trip_dish, cuisine_label=cuisine_label, intro=intro, flag=flag, fact=fact,
                          trip_stats=trip_stats, eating_out=eating_out, extra=trip_extra,
                          restaurants_url=restaurants_url)
    b = MessageBuilder()
    b.section(f"{flag} Кухня · {cuisine_label}")  # «🇷🇺 Кухня · Русская» — название кухни, не страна
    dishes = (menu or {}).get("dishes") or {}
    dish = next((dishes[meal] for meal in DISH_OF_DAY_ORDER if (dishes.get(meal) or {}).get("name")), None)
    if intro and not dish:  # блюда нет — факт сразу под заголовком
        b.spacer()
        b.line(intro)
    # Одно блюдо дня — самое сытное из меню: ужин, иначе обед, иначе завтрак (выбранные приёмы пищи).
    # «**Манты по-турецки (Mantı)**», «**Ингредиенты:** … , соль и перец по вкусу», «**Приготовление:**» и шаги
    # пунктами «•»; без ингредиентов — «**Название:**» и сразу шаги. Время и калории не пишутся. Факт — под
    # названием, как разбор под темой в Обучении: без повтора названия и без двоеточия.
    if dish:
        b.spacer()
        name = re.sub(r"\s*\([^)]*\)", "", str(dish["name"])).strip() or dish["name"]  # без пояснения в скобках
        if dish.get("original"):  # «Курица терияки (Tori no teriyaki)» — по-русски, в скобках оригинал
            name = f"{name} ({dish['original']})"
        how = _short_cooking(dish.get("how"))
        ingredients = ingredient_items(_cooking_text(item) for item in (dish.get("ingredients") or []))
        fact = _fact_without_name(intro, name) if intro else ""
        if ingredients:
            b.bold(name)
            b.newline()
            if fact:
                b.spacer()
                b.line(fact)
            b.spacer()
            b.labeled_line("Ингредиенты", ", ".join(ingredients), lowercase=False)  # одной строкой через запятую
            if how:
                b.spacer()
                b.bold("Приготовление:")
                b.newline()
        else:
            b.bold(f"{name}:" if how and not fact else name)
            b.newline()
            if fact:
                b.spacer()
                b.line(fact)
                if how:
                    b.spacer()
        for step in re.split(r"(?<=[.!?…])\s+", how) if how else ():  # шаг — пунктом «•», как список
            b.bullet(step)
    if stats:
        b.spacer()
        b.italic(tomorrow_line(stats.get("tomorrow"), stats.get("favorites")))
        b.newline()
    return b.build_stripped(reply_markup=food_card_kb(show_mine=show_mine, restaurants_url=restaurants_url))


def _fact_without_name(fact, name) -> str:
    """Факт под названием блюда — без его повтора и без двоеточия, парой коротких предложений: «Жаркое в горшочках —
    наследие русской печи: мясо томилось…» → «Это наследие русской печи. Мясо томилось…». Название-подлежащее
    («Блины пекли на Масленицу…») не трогаем — иначе сломается фраза."""
    text = str(fact or "").strip()
    head = re.sub(r"\s*\([^)]*\)", "", str(name or "")).strip()
    found = re.match(re.escape(head) + r"\s*(?:—|–|-|:|,)\s*", text, re.I) if head else None
    if found and text[found.end():]:
        text = "Это " + text[found.end():][:1].lower() + text[found.end() + 1:]
    text = re.sub(r":\s+(\w)", lambda m: ". " + m.group(1).upper(), text)  # «…печи: мясо…» → «…печи. Мясо…»
    return text[:1].upper() + text[1:]


def tomorrow_line(tomorrow, favorites=0) -> str:
    """Низ меню дня: какая кухня завтра и по скольким любимым идёт круг — «Завтра — японская кухня · Кулинарное
    путешествие по 7 кухням мира»; любимая одна — подсказка добавить ещё; не выбраны — «по всем кухням мира»."""
    label = str(tomorrow or "").strip().lower()
    favorites = int(favorites or 0)
    if favorites == 1:
        return f"Любимая кухня одна — {label}: добавь ещё в Настройках, и меню будет меняться."
    tail = (f"Кулинарное путешествие по {favorites} {ru_plural(favorites, 'кухне', 'кухням', 'кухням')} мира"
            if favorites else "Кулинарное путешествие по всем кухням мира")
    return f"Завтра — {label} кухня · {tail}" if label else tail


def food_menu(idea=None, *, meal="", from_fridge=False, cuisine=""):
    """Полный рецепт блюда из меню дня для выбранного приёма пищи.

    from_fridge — рецепт «Из моих продуктов»: строка «Не хватает» и кнопка «Другой рецепт»;
    у блюда меню дня (из любых продуктов) их нет.
    """
    idea = idea or {}
    b = MessageBuilder()
    cuisine_code = str(idea.get("cuisine") or "").strip().lower()
    cuisine_name = CUISINE_RU.get(cuisine_code, CUISINE_RU["international"])
    # Эмодзи кухни, как в заголовке меню дня: «🇹🇭 Ужин · Тайская кухня» (без приёма пищи — «Рецепт»).
    flag = CUISINE_FLAG.get(cuisine_code, "🍳")
    names = {**dict(_MEAL_NAMES), **dict(MINE_KINDS)} if from_fridge else {**dict(MINE_KINDS), **dict(_MEAL_NAMES)}
    title = f"{flag} {names.get(meal, 'Рецепт')}"  # «Горячее» из моих продуктов, «Ужин» у блюда меню дня
    b.section(f"{title} · {cuisine_name}")

    name = _cooking_text(idea.get("name"))
    if name:
        b.spacer()
        b.bold(name)
        b.newline()

    ingredients = ingredient_items(_cooking_text(item) for item in (idea.get("ingredients") or []))
    if ingredients:
        b.spacer()
        b.labeled_line("Ингредиенты", ", ".join(ingredients), lowercase=False)  # одной строкой через запятую
    missing = idea.get("missing_ingredients") or idea.get("missing") or []
    if isinstance(missing, str):
        missing = [missing]
    missing = [str(item).strip() for item in missing if str(item).strip()] if from_fridge else []
    if missing:
        b.spacer()
        b.labeled_list("Не хватает", missing)  # один — сразу после двоеточия, несколько — пунктами

    steps = []
    for raw_step in (idea.get("steps") or [])[:3]:
        step = raw_step if isinstance(raw_step, dict) else {"text": raw_step}
        text = _cooking_text(step.get("text"))
        minutes = step.get("minutes")
        if text and minutes and not re.search(r"\d+(?:\s*[–-]\s*\d+)?\s*мин", text, re.I):
            text = f"{text.rstrip('.!?…')} — {int(minutes)} мин"
        text = recipe_sentence(_cooking_text(text))
        if text:
            steps.append(text)
    if steps:
        b.spacer()
        b.bold("Приготовление:")
        b.newline()
        for step in steps:
            b.bullet(step)
    tip = recipe_tip(_cooking_text(idea.get("tip")), steps)
    if tip:  # повтор шага приготовления не показываем
        b.spacer()
        b.italic(tip)  # финальная подсказка экрана — курсивом
        b.newline()

    return b.build_stripped(reply_markup=mine_recipe_kb(meal, cuisine) if from_fridge else
                            InlineKeyboardMarkup([_fridge_row(), nav_row("m_food")]))


def _fridge_row():
    """«Настроить продукты» — на каждом экране Кухни над «Назад | Главная»."""
    return [InlineKeyboardButton("🎚️ Настроить продукты", callback_data="as_fridge_home")]


def dish_recipe_unavailable(name, meal=""):
    """Рецепт блюда меню не собрался (сервис рецептов не ответил): честно и с повтором, без общей ошибки."""
    b = MessageBuilder()
    b.section(f"🍳 {dict(_MEAL_NAMES).get(meal, 'Рецепт')}")
    b.spacer()
    dish = str(name or "").strip()
    b.line((f"Рецепт «{dish}» сейчас не собрать" if dish else "Рецепт сейчас не собрать")
           + " — сервис рецептов не ответил. Нажми ещё раз через минуту.")
    return b.build_stripped(reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton(label, callback_data=f"a_recipe_{key}") for key, label in _MEAL_NAMES if key == meal],
        _fridge_row(),
        nav_row("m_food"),
    ] if meal in dict(_MEAL_NAMES) else [_fridge_row(), nav_row("m_food")]))


def mine_recipe_kb(meal="", cuisine=""):
    """Под рецептом «Из моих продуктов» — финальный экран: «Настроить продукты» и «Назад | Главная». «Назад» — выбор кухни для того
    же вида (food_mine_k_<вид>): там и другой рецепт, и другая кухня; без вида — выбор вида блюда (food_mine)."""
    return InlineKeyboardMarkup([_fridge_row(), nav_row(f"food_mine_k_{meal}" if meal else "food_mine")])


def mine_kinds_kb():
    """«Из моих продуктов»: что приготовить — Завтрак, Обед, Ужин, Выпечка, Закуска, Суп в один столбец
    (food_mine_k_<вид> → выбор кухни); «Назад» — снова экран Кухни (food_card)."""
    return InlineKeyboardMarkup([
        *([InlineKeyboardButton(label, callback_data=f"food_mine_k_{key}")] for key, label in MINE_KINDS),
        _fridge_row(),
        nav_row("food_card"),
    ])


def mine_intro_screen():
    """«Из моих продуктов» (food_mine): экран целиком меняется на объяснение и выбор вида блюда."""
    b = MessageBuilder()
    b.title("🥕 Из моих продуктов")
    b.line("Рецепт из того, что ты отметил в «Моих продуктах», плюс базовое: соль, масло, лук, чеснок.")
    b.spacer()
    b.italic("Выбери, что хочешь приготовить, затем кухню.")
    b.newline()
    return b.build_stripped(reply_markup=mine_kinds_kb())


def mine_cuisine_screen(meal, cuisines):
    """«Из моих продуктов» → вид блюда: экран меняется на выбор кухни (food_mine_c_<вид>_<кухня>), рецепт собирается
    только после неё; «Назад» — снова выбор вида блюда (food_mine)."""
    label = dict(MINE_KINDS).get(meal, "Рецепт")
    b = MessageBuilder()
    b.title(f"🥕 Из моих продуктов · {label}")
    b.line("Какой страны кухню хочешь? Соберу рецепт из твоих продуктов.")
    # «Любая кухня» первой (food_mine_c_<вид>_any): в приоритете блюда своей кулинарной книги под продукты.
    return b.build_stripped(reply_markup=food_cuisine_kb([("any", "Любая кухня"), *cuisines],
                                                         prefix=f"food_mine_c_{meal}_", back="food_mine",
                                                         fridge=True))


def mine_cuisine_unavailable(meal, cuisine):
    """Рецепт выбранной кухни не собрался: честно, без чужой кухни. «Другой рецепт» — та же кухня ещё раз,
    «Назад» — выбор кухни (food_mine_k_<вид>)."""
    kind = dict(MINE_KINDS).get(meal, "Рецепт")
    b = MessageBuilder()
    b.title(f"🥕 Из моих продуктов · {kind}")
    b.line(f"{kind} · {CUISINE_RU.get(cuisine, 'выбранная кухня').lower()} — рецепт сейчас не собрался. "
           "Нажми «Другой рецепт» или выбери другую кухню.")
    return b.build_stripped(reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("✨ Другой рецепт", callback_data=f"food_mine_c_{meal}_{cuisine}")],
        _fridge_row(),
        nav_row(f"food_mine_k_{meal}"),
    ]))


def fridge_empty_for_mine():
    """«Из моих продуктов», а любимых ещё нет: отметить их в базовом наборе."""
    b = MessageBuilder()
    b.section("🥕 Из моих продуктов")
    b.spacer()
    b.line("Моих продуктов пока нет. Отметь в категориях, что любишь и обычно покупаешь, — и я соберу рецепт "
           "из них.")
    return b.build_stripped(reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("🎚️ Настроить продукты", callback_data="as_fridge_home")],
        nav_row("m_food"),
    ]))


def food_card_kb(show_mine=True, restaurants_url=""):
    """Кнопки меню дня: «Из моих продуктов» (кроме отпуска), «Лучшие рестораны» (статья города). Кнопок «Пропустить» и «Завтрак / Обед / Ужин» нет —
    короткое приготовление уже в меню; старые кнопки food_skip и a_recipe_* из истории чата по-прежнему работают."""
    rows = []
    if show_mine:
        # Рецепт из моих продуктов под время суток (меню дня — из любых продуктов).
        rows.append([InlineKeyboardButton("🥕 Из моих продуктов", callback_data="food_mine")])
    rows.append([_restaurants_button(restaurants_url)])  # статья города: готова — сразу ссылкой
    rows.append([InlineKeyboardButton("🎚️ Настроить продукты", callback_data="as_fridge_home"),
                 InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")])
    return InlineKeyboardMarkup(rows)


def food_cuisine_kb(cuisines, prefix="food_go_day_", back="food_card", fridge=False):
    """Выбор кухни; cuisines — [(код, подпись)]. По умолчанию — старая «Другое меню на сегодня» из истории
    чата; «Другой рецепт» из моих продуктов — prefix food_mine_go_, back food_mine_card."""
    rows = [[InlineKeyboardButton(label, callback_data=f"{prefix}{key}")]
            for key, label in cuisines]
    if fridge:  # «Из моих продуктов» → выбор кухни
        rows.append(_fridge_row())
    rows.append(nav_row(back))
    return InlineKeyboardMarkup(rows)



# ── «Лучшие рестораны» — статья Telegraph и сообщение со ссылкой ──

def restaurants_title(title, city) -> str:
    """«Лучшие завтраки · Alkmaar» — тема недели и город."""
    return f"{title} · {city}"


def _maps_url(item) -> str:
    from urllib.parse import quote_plus
    query = ", ".join(part for part in (item.get("name"), item.get("address")) if part)
    url = "https://www.google.com/maps/search/?api=1&query=" + quote_plus(query)
    return url + (f"&query_place_id={quote_plus(item['place_id'])}" if item.get("place_id") else "")


def restaurant_meta(item) -> str:
    """«★ 4.8 · 81 отзыв · €€€€ · Laat 85 · Michelin Guide» — оценка, отзывы, цены, адрес без города и индекса; из
    гидов — «TheFork 9.2/10 · Veerstraat 22»."""
    reviews = int(item.get("reviews") or 0)
    address = str(item.get("address") or "").split(",")[0].strip()
    parts = [str(item.get("guide_rating") or "").strip(),
             f"★ {float(item.get('rating') or 0):.1f}" if item.get("rating") else "",
             f"{reviews} {ru_plural(reviews, 'отзыв', 'отзыва', 'отзывов')}" if reviews else "",
             str(item.get("price") or "").strip(), address, "Michelin Guide" if item.get("michelin") else ""]
    return " · ".join(part for part in parts if part)


def _with_dot(text) -> str:
    text = str(text or "").strip()
    return text if not text or text[-1] in ".!?…" else text + "."


def place_nodes(item, site="Сайт и меню") -> list:
    """Место в статье: фото, имя ссылкой на Google Maps, метаданные, описание, строка ссылок — рестораны и магазины."""
    nodes = []
    if str(item.get("thumbnail") or "").startswith("https://"):
        nodes.append({"tag": "figure", "children": [{"tag": "img", "attrs": {"src": item["thumbnail"]}}]})
    nodes.append({"tag": "h4", "children": [{"tag": "a", "attrs": {"href": _maps_url(item)},
                                             "children": [item["name"]]}]})
    nodes.append({"tag": "p", "children": [{"tag": "em", "children": [restaurant_meta(item)]}]})
    if item.get("about"):
        nodes.append({"tag": "p", "children": [_with_dot(item["about"][:1].upper() + item["about"][1:])]})
    links = [("Google Карты", _maps_url(item)), (site, str(item.get("website") or "")),
             *((f"Обзор {label}", url) for label, url in item.get("reviews_urls") or ())]
    children = []
    for label, url in links:
        if str(url).startswith(("https://", "http://")):
            children += [" · "] if children else []
            children.append({"tag": "a", "attrs": {"href": url}, "children": [label]})
    nodes.append({"tag": "p", "children": children})  # «Google Карты · Сайт и меню · Обзор TheFork»
    return nodes


def restaurants_nodes(items, pick="", intro="Лучшие по качеству кухни, а не по популярности.", map_link=None, extras=()) -> list:
    """Статья: вступление курсивом; «• • •» и «Мой выбор №1» — фото, имя (ссылка на Google Maps), метаданные курсивом,
    описание и почему он; «• • •» и «Топ ресторанов» — остальные через линию; «• • •» и «Если хочется…» — что в каком
    месте лучше («Неаполитанской пиццы — Pizza Beppe»); ссылка «Все … на Google Картах» (map_link); внизу — источники
    курсивом. Под каждым местом — строка ссылок «Google Карты · Сайт и меню · Обзор TheFork» (что есть). extras —
    готовые ноды «Местная кухня» и «Праздники и фестивали с едой» (`ui/journal.food_extras`) перед ссылкой на карту."""
    if not items:
        return []

    nodes = [{"tag": "p", "children": [{"tag": "em", "children": [intro]}]},
             {"tag": "aside", "children": ["• • •"]}, {"tag": "h3", "children": ["Мой выбор №1"]}, *place_nodes(items[0])]
    if pick:
        nodes.append({"tag": "p", "children": [{"tag": "strong", "children": ["Почему он: "]}, _with_dot(pick)]})
    if items[1:]:
        nodes += [{"tag": "aside", "children": ["• • •"]}, {"tag": "h3", "children": ["Топ ресторанов"]}]
        for index, item in enumerate(items[1:]):
            if index:
                nodes.append({"tag": "hr"})
            nodes += place_nodes(item)
    wants = [(item["want"], item["name"]) for item in items if item.get("want")]
    if len(wants) >= 2:  # «Если хочется…» — шпаргалка выбора: «Неаполитанской пиццы — Pizza Beppe»
        nodes += [{"tag": "aside", "children": ["• • •"]}, {"tag": "h3", "children": ["Если хочется…"]},
                  {"tag": "ul", "children": [{"tag": "li", "children": [f"{want[:1].upper()}{want[1:]} — {name}"]}
                                             for want, name in wants]}]
    nodes += list(extras)
    if map_link:  # «Все итальянские рестораны на Google Картах» — поиск темы на карте
        label, url = map_link
        nodes.append({"tag": "p", "children": [{"tag": "a", "attrs": {"href": url}, "children": [label]}]})
    nodes.append({"tag": "p", "children": [{"tag": "em", "children": [
        f"По данным {restaurants_sources(items)}. Оценки и цены на разных платформах могут отличаться."]}]})
    return nodes


def restaurants_sources(items) -> str:
    """«Google Maps и Michelin Guide»; из гидов — сами гиды по порядку: «Michelin Guide, TheFork и Tripadvisor»."""
    labels = []
    for item in items:
        found = item.get("sources") or ["Google Maps", *(["Michelin Guide"] if item.get("michelin") else [])]
        labels += [label for label in found if label not in labels]
    return ", ".join(labels[:-1]) + f" и {labels[-1]}" if len(labels) > 1 else (labels or ["Google Maps"])[0]


def restaurants_message(title, intro, city, cc, items, pick, url) -> MessageSpec:
    """«**Лучшие завтраки · Alkmaar, NL 🇳🇱**» (тема недели), строка-пояснение, «**Мой выбор:** Neder — …»; статья — кнопкой
    «Открыть статью» (ссылка в кнопке, без строки-ссылки и превью). Статьи нет (Telegraph недоступен) — тот же список
    пунктами прямо в сообщении."""
    from util import flag_from_cc
    code = str(cc or "").upper()
    place = ", ".join(part for part in (city, code) if part)
    b = MessageBuilder()
    b.title(" ".join(part for part in (f"{title} · {place}", flag_from_cc(code)) if part))
    b.line(intro)
    b.spacer()
    best = items[0]
    about = best.get("about") or ""
    b.labeled_line("Мой выбор", _with_dot(f"{best['name']} — {about[:1].lower()}{about[1:]}" if about
                                          else best["name"]), lowercase=False)
    if not url:
        b.spacer()
        b.bold("Топ ресторанов:")
        b.newline()
        for item in items:
            b.bullet(f"{item['name']} · {restaurant_meta(item)}")
    rows = [[InlineKeyboardButton("📰 Открыть статью", url=url)]] if url else []
    return b.build_stripped(reply_markup=InlineKeyboardMarkup([*rows, nav_row("food_card")]))


def restaurants_note(text, map_url="") -> MessageSpec:
    """Статьи нет сразу (собирается, ничего не нашлось): одна строка и навигация в Кухню; не нашлось — над навигацией
    кнопка-ссылка «Google Карты» с поиском темы в городе."""
    b = MessageBuilder()
    b.line(text)
    rows = [[InlineKeyboardButton("🗺 Google Карты", url=map_url)]] if map_url else []
    return b.build_stripped(reply_markup=InlineKeyboardMarkup([*rows, nav_row("food_card")]))
