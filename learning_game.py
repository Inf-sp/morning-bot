"""Языковая игра-детектив: состояние, генерация, ответы и подсказки."""

import asyncio
import functools
import json
import logging
import re
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import ai
import config
import store
import verify
from ui import learning as learning_ui
import util

_log = logging.getLogger(__name__)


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
    import settings
    return _code(settings.study_lang(cid))


def _flag(language):
    return "🇳🇱" if _code(language) == "nl" else "🇬🇧"


# ================= ИГРА-ДЕТЕКТИВ =================
# Текст карточки игры — на активном языке обучения, кнопки остаются русскими.
GAME_UI = {
    "русский": {
        "title": "Угадай слово · Русский",
        "reply_next": "Напиши ответ следующим сообщением — можно на любом языке.",
        "hint": "💡 Подсказка",
        "hint_title": "💡 Подсказка",
        "found": "✅ Дело раскрыто!",
        "answer_was": "💡 Верный ответ",
        "ended": "Эта загадка уже закончилась — держи новую.",
        "again": "✨ Ещё загадка",
        "back": "⬅️ Назад",
        "home": "#️⃣ Главная",
        "wrong": "❌ Не то",
        "retry": "Попробуй ещё один раз.",
    },
    "английский": {
        "title": "Guess the word",
        "reply_next": "Write your answer in the next message — any language works.",
        "category": "Category",
        "categories": {"животное": "animal", "растение": "plant", "еда": "food", "предмет": "object",
                       "профессия": "job", "транспорт": "transport", "место": "place", "герой": "character",
                       "другое": "other"},
        "no_new": "No new riddle right now. Try again later.",
        "hint": "💡 Подсказка",
        "hint_title": "💡 Hint",
        "found": "✅ Case solved!",
        "answer_was": "💡 The right answer",
        "ended": "This riddle is already over — try a new one.",
        "again": "✨ Ещё загадка",
        "back": "⬅️ Назад",
        "home": "#️⃣ Главная",
        "wrong": "❌ Not yet",
        "retry": "Try one more time.",
    },
    "нидерландский": {
        "title": "Raad het woord",
        "reply_next": "Schrijf je antwoord in het volgende bericht — elke taal is goed.",
        "category": "Categorie",
        "categories": {"животное": "dier", "растение": "plant", "еда": "eten", "предмет": "voorwerp",
                       "профессия": "beroep", "транспорт": "vervoer", "место": "plek", "герой": "personage",
                       "другое": "overig"},
        "no_new": "Er is nu geen nieuw raadsel. Probeer het later nog eens.",
        "hint": "💡 Подсказка",
        "hint_title": "💡 Hint",
        "found": "✅ Zaak opgelost!",
        "answer_was": "💡 Het juiste antwoord",
        "ended": "Dit raadsel is al voorbij — probeer een nieuw.",
        "again": "✨ Ещё загадка",
        "back": "⬅️ Назад",
        "home": "#️⃣ Главная",
        "wrong": "❌ Niet juist",
        "retry": "Probeer nog één keer.",
    },
}


_GAME_CATEGORY_LABELS = {
    "animal": "животное",
    "plant": "растение",
    "food": "еда",
    "object": "предмет",
    "profession": "профессия",
    "transport": "транспорт",
    "place": "место",
    "character": "герой",
}

_GAME_CATEGORY_ALIASES = {
    "животное": "animal", "животные": "animal", "animal": "animal",
    "растение": "plant", "растения": "plant", "plant": "plant", "дерево": "plant", "цветок": "plant",
    "еда": "food", "продукт": "food", "продукты": "food", "food": "food",
    "блюдо": "food", "dish": "food",
    "предмет": "object", "object": "object",
    "профессия": "profession", "profession": "profession",
    "транспорт": "transport", "transport": "transport",
    "место": "place", "place": "place",
    "герой": "character", "персонаж": "character", "character": "character",
}

_GAME_REQUEST_FOCUSES = (
    ("very familiar animal", "animal"),
    ("very familiar fruit or vegetable", "food"),
    ("ordinary everyday object", "object"),
    ("very familiar animal", "animal"),
    ("very familiar fruit or vegetable", "food"),
    ("common type of transport", "transport"),
    ("common profession", "profession"),
    ("well-known place", "place"),
    ("very famous film or cartoon character", "character"),
)


def _game_category_key(value):
    """Normalise the generator's category to the small supported set."""
    return _GAME_CATEGORY_ALIASES.get(str(value or "").strip().casefold(), "")


def _game_category_label(data):
    category = _game_category_key(data.get("category"))
    if category:
        return _GAME_CATEGORY_LABELS[category]
    # Older cached/AI cards did not have a category. Keep those rounds useful
    # when their answer matches the local, curated catalogue.
    answer = data.get("answer", "")
    for cards in _LOCAL_GAME_CARDS.values():
        for card in cards:
            if _game_same(answer, card.get("answer", "")):
                return _GAME_CATEGORY_LABELS[card["category"]]
    return "другое"

_BASE_GAME_LANGS = ("английский", "нидерландский")


def _game_ui(lang=None):
    if lang and lang not in GAME_UI:
        # Язык страны отпуска: подписи по-русски, загадка — на языке страны.
        return {**GAME_UI["русский"], "title": f"Угадай слово · {lang[:1].upper()}{lang[1:]}"}
    return GAME_UI.get(lang) or GAME_UI["русский"]


def _game_lang(cid):
    """Язык загадки: в отпуске, когда «Обучение» на языке страны, — он («африкаанс»); иначе изучаемый."""
    import vacation
    if vacation.replaces_learning(cid):
        language = str(vacation.guide(cid).get("language_ru") or "").strip().casefold()
        if language:
            return language
    return _language_for_code(_active_language_code(cid))


def _dot(s):
    """Гарантирует точку в конце предложения/подсказки."""
    s = (s or "").strip()
    if s and s[-1] not in ".!?…:":
        s += "."
    return s


def _game_norm(s):
    return re.sub(r"[^0-9a-zа-яё]+", "", (s or "").lower())


def _game_same(a, b):
    a, b = _game_norm(a), _game_norm(b)
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a) >= 5 and len(b) >= 5 and (a in b or b in a):
        return True
    if abs(len(a) - len(b)) <= 2:
        diff = sum(1 for x, y in zip(a, b) if x != y) + abs(len(a) - len(b))
        return diff <= 2
    return False


def _game_is_recent(d, recent):
    names = [d.get("answer", "")] + list(d.get("aliases") or [])
    return any(_game_same(name, old) for name in names for old in (recent or []))


_REPEAT_AFTER_DAYS = 180  # сыгранная загадка может вернуться через полгода; новые — всегда раньше


def _game_recent(cid):
    """Загадки, которые сейчас нельзя повторять: сыгранные за последние полгода.

    Записи без даты (до появления дат) считаются свежими; дата им ставится при следующей игре.
    """
    from datetime import timedelta
    seen_at = (store.get_profile(cid) or {}).get("game_seen_at") or {}
    cutoff = (util.local_today() - timedelta(days=_REPEAT_AFTER_DAYS)).isoformat()
    return [name for name in _game_seen_all(cid) if str(seen_at.get(name.casefold()) or "9999") >= cutoff]


def _game_seen_all(cid):
    """Все когда-либо загаданные пользователю ответы и варианты названий.

    Ключ ``game_recent`` из старых профилей сохраняем как начальную историю.
    """
    prof = store.get_profile(cid)
    persisted = prof.get("game_seen", prof.get("game_recent", [])) if isinstance(prof, dict) else []
    mem = store.game_recent.get(str(cid), [])
    out = []
    for name in list(persisted) + list(mem):
        name = (name or "").strip()
        if name and not any(_game_same(name, old) for old in out):
            out.append(name)
    store.game_recent[str(cid)] = out
    return out


def _set_game_recent(cid, rec):
    rec = [str(x).strip() for x in (rec or []) if str(x).strip()]
    store.game_recent[str(cid)] = rec
    store.mutate_profile(cid, lambda profile: (
        {**profile, "game_seen": rec}, None,
    ))


def _remember_game_answer(cid, d):
    names = [str(name or "").strip() for name in [d.get("answer", ""), *(d.get("aliases") or [])]]
    names = [name for name in names if name]
    rec = _game_seen_all(cid)
    for name in names:
        if not any(_game_same(name, old) for old in rec):
            rec.append(name)
    _set_game_recent(cid, rec)
    today = util.local_today().isoformat()

    def stamp(profile):
        seen_at = dict(profile.get("game_seen_at") or {})
        for name in rec:  # старые записи без даты получают сегодняшнюю — отсчёт полугода с сегодня
            seen_at.setdefault(name.casefold(), today)
        for name in names:
            seen_at[name.casefold()] = today
        return {**profile, "game_seen_at": seen_at}, None

    store.mutate_profile(cid, stamp)


_GAME_VAGUE_CLUE_MARKERS = (
    "активен ночью", "active at night", "'s nachts actief", "большие глаза", "big eyes", "grote ogen",
    "любит рыбу", "likes fish", "houdt van vis", "известн.*друг", "известн.*подруг", "known friend",
    "bekend vriend", "bekend vriendinnetje",
)


def _game_sentences(text):
    return [part.strip() for part in re.split(r"(?<=[.!?…])\s+", str(text or "").strip()) if part.strip()]


def _game_has_answer(text, answer, aliases=()):
    source = str(text or "").casefold()
    for value in [answer] + list(aliases or []):
        value = str(value or "").strip().casefold()
        if not value:
            continue
        words = [re.escape(word) for word in re.findall(r"[\wÀ-ÿА-яЁё]+", value)]
        if words and re.search(
            r"(?<![\wÀ-ÿА-яЁё])" + r"\s+".join(words) + r"(?![\wÀ-ÿА-яЁё])",
            source,
        ):
            return True
    return False


def _game_has_target_language(text, lang):
    # Русские переводы принадлежат только ALIASES и WORDS. Язык страны отпуска может быть
    # кириллическим (сербский, болгарский) — там кириллицу не запрещаем.
    if lang and lang not in _BASE_GAME_LANGS:
        return bool(str(text or "").strip())
    return not re.search(r"[А-Яа-яЁё]", str(text or ""))


def _game_word_in_text(word, text):
    word = str(word or "").strip().casefold()
    source = str(text or "").casefold()
    if not word or not source:
        return False
    return word in source or any(
        _fuzzy(word, token)
        for token in re.findall(r"[a-zà-öø-ÿ]+", source)
    )


def _parse_game_words(raw, source_text):
    basic_words = {"ik", "i", "zijn", "be", "een", "a", "an", "the"}
    words = []
    for item in str(raw or "").split(";"):
        parts = [part.strip() for part in item.split("|", 1)]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            continue
        word, translation = parts
        if word.casefold() not in basic_words and _game_word_in_text(word, source_text):
            words.append({"word": word, "translation": translation})
    return words[:3]


_LOCAL_GAME_CARDS = {
    "нидерландский": (
        {
            "description": "Ik woon vaak bij mensen. Overdag slaap ik graag op warme plekken. Ik kan heel stil lopen en soms jaag ik op kleine dieren.",
            "answer": "de kat", "category": "animal", "aliases": ["кошка", "cat", "kat", "poes"], "answer_en": "cat",
            "hint": "Ik heb snorharen en ik zeg miauw.",
            "explain": "Een kat woont vaak bij mensen. Het dier heeft snorharen en jaagt soms op muizen.",
            "words": [{"word": "snorharen", "translation": "усы"}, {"word": "jagen", "translation": "охотиться"}],
        },
        {
            "description": "Ik woon vaak bij mensen en ik hou van wandelen. Ik hoor goed en ik kom snel als iemand mij roept. Soms bewaak ik het huis.",
            "answer": "de hond", "category": "animal", "aliases": ["собака", "dog", "hond"], "answer_en": "dog",
            "hint": "Ik heb een natte neus en ik blaf als ik blij ben.",
            "explain": "Een hond woont vaak bij mensen. Hij wandelt graag en kan het huis bewaken.",
            "words": [{"word": "wandelen", "translation": "гулять"}, {"word": "bewaken", "translation": "охранять"}],
        },
        {
            "description": "Ik ben rond en ik kom vaak uit de oven. Mensen delen mij graag met vrienden. Ik heb vaak tomaat en andere lekkere dingen bovenop. Je eet mij meestal warm.",
            "answer": "de pizza", "category": "food", "aliases": ["пицца", "pizza"], "answer_en": "pizza",
            "hint": "Ik heb vaak kaas en ik word in punten gesneden.",
            "explain": "Een pizza komt uit de oven en wordt vaak warm met kaas gegeten.",
            "words": [{"word": "oven", "translation": "духовка"}, {"word": "delen", "translation": "делить"}],
        },
        {
            "description": "Ik rijd elke dag door de stad en stop vaak onderweg. Veel mensen kunnen tegelijk met mij reizen. Je wacht meestal bij een halte voordat je instapt. Ik heb een vaste route.",
            "answer": "de bus", "category": "transport", "aliases": ["автобус", "bus"], "answer_en": "bus",
            "hint": "Ik heb grote wielen en deuren voor veel passagiers.",
            "explain": "Een bus rijdt een vaste route en neemt veel passagiers mee.",
            "words": [{"word": "halte", "translation": "остановка"}, {"word": "instappen", "translation": "садиться в транспорт"}],
        },
        {
            "description": "Ik werk vaak in een ziekenhuis of een praktijk. Mensen komen bij mij als zij ziek zijn of pijn hebben. Ik stel vragen en probeer hen te helpen. Soms schrijf ik een recept.",
            "answer": "de dokter", "category": "profession", "aliases": ["врач", "doctor", "dokter", "arts"], "answer_en": "doctor",
            "hint": "Ik onderzoek patiënten en luister naar hun klachten.",
            "explain": "Een dokter helpt zieke mensen en onderzoekt patiënten.",
            "words": [{"word": "pijn", "translation": "боль"}, {"word": "onderzoeken", "translation": "осматривать, исследовать"}],
        },
        {
            "description": "Ik leef in een warm land en ik ben heel groot. Ik eet planten en loop vaak samen met mijn familie. Mijn oren zijn groot en ik kan goed zwemmen. Ik ben sterk.",
            "answer": "de olifant", "category": "animal", "aliases": ["слон", "elephant", "olifant"], "answer_en": "elephant",
            "hint": "Ik heb een lange slurf en grote witte tanden.",
            "explain": "Een olifant is groot, heeft een slurf en leeft vaak met zijn familie.",
            "words": [{"word": "slurf", "translation": "хобот"}, {"word": "sterk", "translation": "сильный"}],
        },
    ),
    "английский": (
        {
            "description": "I often live with people. During the day I like to sleep in warm places. I can walk very quietly and sometimes hunt small animals.",
            "answer": "the cat", "category": "animal", "aliases": ["кошка", "cat", "kat", "poes"], "answer_en": "cat",
            "hint": "I have whiskers and I say meow.",
            "explain": "A cat often lives with people. It has whiskers and sometimes hunts mice.",
            "words": [{"word": "whiskers", "translation": "усы"}, {"word": "hunt", "translation": "охотиться"}],
        },
        {
            "description": "I often live with people and I like going for walks. I can hear very well and I come quickly when someone calls me. Sometimes I guard the house.",
            "answer": "the dog", "category": "animal", "aliases": ["собака", "dog", "hond"], "answer_en": "dog",
            "hint": "I have a wet nose and I say woof.",
            "explain": "A dog often lives with people. It likes walks and can guard the house.",
            "words": [{"word": "walk", "translation": "гулять"}, {"word": "guard", "translation": "охранять"}],
        },
        {
            "description": "I am round and often come from the oven. People like to share me with friends. I often have tomato and other tasty things on top. You usually eat me warm.",
            "answer": "the pizza", "category": "food", "aliases": ["пицца", "pizza"], "answer_en": "pizza",
            "hint": "I often have cheese and people cut me into slices.",
            "explain": "A pizza comes from the oven and people often eat it warm with cheese.",
            "words": [{"word": "oven", "translation": "духовка"}, {"word": "share", "translation": "делить"}],
        },
        {
            "description": "I drive through the city every day and stop many times. Many people can travel with me at once. You usually wait at a stop before you get in. I have a fixed route.",
            "answer": "the bus", "category": "transport", "aliases": ["автобус", "bus"], "answer_en": "bus",
            "hint": "I have big wheels and doors for many passengers.",
            "explain": "A bus follows a route and takes many passengers with it.",
            "words": [{"word": "route", "translation": "маршрут"}, {"word": "passenger", "translation": "пассажир"}],
        },
        {
            "description": "I often work in a hospital or a clinic. People come to me when they are sick or have pain. I ask questions and try to help them. Sometimes I write a prescription.",
            "answer": "the doctor", "category": "profession", "aliases": ["врач", "doctor", "dokter", "arts"], "answer_en": "doctor",
            "hint": "I examine patients and listen to their problems.",
            "explain": "A doctor helps sick people and examines patients.",
            "words": [{"word": "pain", "translation": "боль"}, {"word": "examine", "translation": "осматривать"}],
        },
        {
            "description": "I live in a warm country and I am very big. I eat plants and often walk with my family. My ears are large and I can swim well. I am strong.",
            "answer": "the elephant", "category": "animal", "aliases": ["слон", "elephant", "olifant"], "answer_en": "elephant",
            "hint": "I have a long trunk and big white teeth.",
            "explain": "An elephant is big, has a trunk and often lives with its family.",
            "words": [{"word": "trunk", "translation": "хобот"}, {"word": "strong", "translation": "сильный"}],
        },
    ),
}

_EXTRA_LOCAL_SUBJECTS = (
    ("animal", "rabbit", "konijn", "кролик", "I have long ears and I can jump very well.", "Ik heb lange oren en ik kan heel goed springen.", "I have a soft tail.", "Ik heb een zachte staart."),
    ("animal", "horse", "paard", "лошадь", "I can run fast and people can ride on my back.", "Ik kan snel rennen en mensen kunnen op mijn rug rijden.", "I have a long mane.", "Ik heb een lange manen."),
    ("animal", "cow", "koe", "корова", "I live on a farm and I eat grass every day.", "Ik woon op een boerderij en ik eet elke dag gras.", "People can get milk from me.", "Mensen kunnen melk van mij krijgen."),
    ("animal", "lion", "leeuw", "лев", "I am a large wild animal and I live with a group.", "Ik ben een groot wild dier en ik leef met een groep.", "The male has a big mane.", "Het mannetje heeft een grote manen."),
    ("animal", "giraffe", "giraf", "жираф", "I am very tall and I like to eat leaves from trees.", "Ik ben heel lang en ik eet graag bladeren van bomen.", "I have a very long neck.", "Ik heb een heel lange nek."),
    ("animal", "penguin", "pinguïn", "пингвин", "I live in cold places and I can swim very well.", "Ik leef op koude plekken en ik kan heel goed zwemmen.", "I am black and white and I cannot fly.", "Ik ben zwart en wit en ik kan niet vliegen."),
    ("animal", "turtle", "schildpad", "черепаха", "I move slowly and I can live for many years.", "Ik beweeg langzaam en ik kan heel veel jaren leven.", "I carry a hard shell on my back.", "Ik draag een hard schild op mijn rug."),
    ("animal", "bee", "bij", "пчела", "I am small and I fly from flower to flower.", "Ik ben klein en ik vlieg van bloem naar bloem.", "I make honey and I can sting.", "Ik maak honing en ik kan steken."),
    ("animal", "butterfly", "vlinder", "бабочка", "I am an insect and I often sit on flowers.", "Ik ben een insect en ik zit vaak op bloemen.", "I have colourful wings.", "Ik heb kleurrijke vleugels."),
    ("animal", "owl", "uil", "сова", "I am a bird and I am often awake at night.", "Ik ben een vogel en ik ben vaak wakker in de nacht.", "I have large eyes and I can fly quietly.", "Ik heb grote ogen en ik kan stil vliegen."),
    ("animal", "monkey", "aap", "обезьяна", "I am good at climbing and I live with other animals.", "Ik kan goed klimmen en ik leef met andere dieren.", "I like bananas and I have a long tail.", "Ik houd van bananen en ik heb een lange staart."),
    ("animal", "tiger", "tijger", "тигр", "I am a large wild cat and I can run very fast.", "Ik ben een grote wilde kat en ik kan heel snel rennen.", "I have dark stripes on my orange fur.", "Ik heb donkere strepen op mijn oranje vacht."),
    ("food", "apple", "appel", "яблоко", "People often eat me as a snack and I can be red or green.", "Mensen eten mij vaak als snack en ik kan rood of groen zijn.", "I grow on a tree.", "Ik groei aan een boom."),
    ("food", "banana", "banaan", "банан", "People often eat me as a snack and I am yellow.", "Mensen eten mij vaak als snack en ik ben geel.", "You remove my peel before eating me.", "Je haalt mijn schil eraf voordat je mij eet."),
    ("food", "carrot", "wortel", "морковь", "I am a vegetable and I am usually orange.", "Ik ben een groente en ik ben meestal oranje.", "I grow under the ground.", "Ik groei onder de grond."),
    ("food", "tomato", "tomaat", "помидор", "I am red and people often put me in a salad.", "Ik ben rood en mensen doen mij vaak in een salade.", "I have many small seeds inside.", "Ik heb veel kleine zaden vanbinnen."),
    ("food", "cucumber", "komkommer", "огурец", "I am long, green and full of water.", "Ik ben lang, groen en vol water.", "People often cut me into a salad.", "Mensen snijden mij vaak in een salade."),
    ("food", "strawberry", "aardbei", "клубника", "I am small, sweet and often red.", "Ik ben klein, zoet en vaak rood.", "I have tiny seeds on my skin.", "Ik heb kleine zaadjes op mijn schil."),
    ("food", "lemon", "citroen", "лимон", "I am yellow and people use me in drinks or food.", "Ik ben geel en mensen gebruiken mij in drinken of eten.", "My taste is very sour.", "Mijn smaak is heel zuur."),
    ("food", "orange", "sinaasappel", "апельсин", "I am round and people often make juice from me.", "Ik ben rond en mensen maken vaak sap van mij.", "I have a thick orange peel.", "Ik heb een dikke oranje schil."),
    ("food", "grape", "druif", "виноград", "I am small and I can be green or purple.", "Ik ben klein en ik kan groen of paars zijn.", "I grow together in a bunch.", "Ik groei samen in een tros."),
    ("food", "watermelon", "watermeloen", "арбуз", "I am very big and I have a green skin outside.", "Ik ben heel groot en ik heb een groene schil aan de buitenkant.", "Inside I am red and full of water.", "Vanbinnen ben ik rood en vol water."),
    ("food", "potato", "aardappel", "картофель", "I grow under the ground and I have a brown skin.", "Ik groei onder de grond en ik heb een bruine schil.", "People make fries from me.", "Mensen maken friet van mij."),
    ("food", "broccoli", "broccoli", "брокколи", "I am a green vegetable and I look like a small tree.", "Ik ben een groene groente en ik lijk op een kleine boom.", "People often cook me before eating me.", "Mensen koken mij vaak voordat ze mij eten."),
)


def _extra_local_game_cards(clue_lang):
    """Знакомые темы поддерживают игру, когда внешний генератор недоступен."""
    dutch = clue_lang == "нидерландский"
    cards = []
    for category, english, dutch_word, russian, en_clue, nl_clue, en_hint, nl_hint in _EXTRA_LOCAL_SUBJECTS:
        answer = f"de {dutch_word}" if dutch else f"the {english}"
        if dutch:
            description = (
                "Veel mensen kennen mij goed. Je kunt mij in het dagelijks leven of in de natuur zien. "
                f"{nl_clue}"
            )
            hint, explain = nl_hint, ""  # факт об ответе в разгадке пишет AI (_answer_fact)
            words = [{"word": "kennen", "translation": "знать"}, {"word": "natuur", "translation": "природа"}]
        else:
            description = (
                "Many people know me well. You can see me in everyday life or in nature. "
                f"{en_clue}"
            )
            hint, explain = en_hint, ""
            words = [{"word": "everyday", "translation": "повседневный"}, {"word": "nature", "translation": "природа"}]
        cards.append({
            "description": description, "answer": answer, "answer_en": english,
            "category": category, "aliases": [russian, english, dutch_word],
            "hint": hint, "explain": explain, "words": words, "_trusted_local": True,
        })
    return cards


_RIDDLES_FILE = Path(__file__).with_name("game_riddles.json")
_RIDDLE_LANGS = {"английский": "en", "нидерландский": "nl"}
_CATALOG_MAX = 500  # загадок AI на язык в общем каталоге; новая вытесняет самую старую


@functools.lru_cache(maxsize=None)
def _builtin_riddles(clue_lang) -> tuple:
    """Встроенный набор (game_riddles.json): 100 тем на английском и нидерландском, с фактом и вариантами."""
    code = _RIDDLE_LANGS.get(clue_lang)
    if not code:
        return ()
    try:
        rows = json.loads(_RIDDLES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _log.warning("game riddles file unavailable", exc_info=True)
        return ()

    def bare(answer):
        return re.sub(r"^(the|a|an|de|het|een)\s+", "", str(answer or ""), flags=re.I).strip()

    cards = []
    for row in rows:
        text = row.get(code) or {}
        if not text.get("answer"):
            continue
        cards.append({
            "description": text["description"], "answer": text["answer"], "answer_en": bare(row["en"]["answer"]),
            "category": row.get("category", ""), "aliases": [row.get("ru", ""), bare(row["en"]["answer"]),
                                                               bare(row["nl"]["answer"])],
            "hint": text["hint"], "explain": text.get("fact", ""), "wrong": list(text.get("wrong") or []),
            "words": [], "_trusted_local": True, "_fact": True,
        })
    return tuple(cards)


def _all_local_cards(clue_lang) -> list:
    """Локальные загадки языка: прежние карточки, запасные темы и встроенный набор."""
    return [*(_LOCAL_GAME_CARDS.get(clue_lang) or _LOCAL_GAME_CARDS["английский"]),
            *_extra_local_game_cards(clue_lang), *_builtin_riddles(clue_lang)]


def _catalog_cards(clue_lang) -> list:
    return list(((store._load(config.GAME_CATALOG_KEY) or {}).get(clue_lang)) or [])


def _catalog_add(clue_lang, card) -> None:
    """Удачная загадка AI попадает в общий каталог языка — её получат и другие раунды и пользователи."""
    keep = {key: card.get(key) for key in ("description", "answer", "answer_en", "category", "aliases",
                                           "hint", "explain", "wrong", "words") if card.get(key)}

    def mutate(data):
        data = data if isinstance(data, dict) else {}
        cards = [item for item in data.get(clue_lang) or []
                 if not _game_same(item.get("answer", ""), keep.get("answer", ""))]
        data[clue_lang] = [*cards, {**keep, "_fact": True}][-_CATALOG_MAX:]
        return data, None

    store.mutate_kv(config.GAME_CATALOG_KEY, mutate)


def _stored_card(clue_lang, recent, attempt=0) -> dict:
    """Ещё не сыгранная загадка из каталога, затем из встроенного набора; категории — по кругу.

    Для языка страны отпуска — только каталог этого языка (встроенные загадки — на других языках).
    """
    import random
    pool = _catalog_cards(clue_lang) + (_all_local_cards(clue_lang) if clue_lang in _RIDDLE_LANGS else [])
    fresh = [card for card in pool if not _game_is_recent(card, recent) and _description_is_guessable(card, clue_lang)]
    if not fresh:
        return {}
    category = _GAME_REQUEST_FOCUSES[(len(recent) + attempt) % len(_GAME_REQUEST_FOCUSES)][1]
    same = [card for card in fresh if card.get("category") == category]
    return dict(random.choice(same or fresh))


def _local_game_data(clue_lang, recent, category=None):
    """Запасная встроенная загадка (английская или нидерландская); category — только этой категории."""
    cards = list(_LOCAL_GAME_CARDS.get(clue_lang) or _LOCAL_GAME_CARDS["английский"])
    cards.extend(_extra_local_game_cards(clue_lang))
    for card in cards:
        if not _game_is_recent(card, recent) and (category is None or card.get("category") == category):
            return {**card, "_local": True}  # запасная карточка (английская или нидерландская)
    return {}


def _oldest_local_card(lang, recent):
    """Все локальные загадки сыграны: та, что была давнее всех, — лучше, чем «новой загадки нет»."""
    cards = _all_local_cards(lang)

    def played_at(card):
        names = [card.get("answer"), *(card.get("aliases") or [])]
        return next((index for index, old in enumerate(recent) if any(_game_same(old, name) for name in names)), -1)

    card = min(cards, key=played_at) if cards else None
    return {**card, "_local": True} if card else {}


def _description_is_guessable(data, lang=None):
    """Проверяет связное языковое описание, а не список отдельных улик."""
    description = " ".join(str(data.get("description") or "").split())
    answer = str(data.get("answer") or "").strip()
    aliases = data.get("aliases") or []
    hint = " ".join(str(data.get("hint") or "").split())
    sentences = _game_sentences(description)
    if not answer or not hint or not (2 <= len(sentences) <= 5):
        return False
    if not 20 <= len(description.split()) <= 55:
        return False
    if _game_has_answer(description, answer, aliases) or _game_has_answer(hint, answer, aliases):
        return False
    if lang and (
        not _game_has_target_language(description, lang)
        or not _game_has_target_language(hint, lang)
        or not _game_has_target_language(data.get("explain", ""), lang)
    ):
        return False
    if data.get("_trusted_local"):
        return True
    # Туманные улики («активен ночью», «большие глаза») — не больше одной; подсказка добавляет новое,
    # а не повторяет описание. Жёсткого списка «обязательных» слов нет: он отбрасывал нормальные загадки.
    combined = " ".join((description, hint, data.get("explain", ""))).casefold()
    if sum(bool(re.search(marker, combined)) for marker in _GAME_VAGUE_CLUE_MARKERS) >= 2:
        return False
    return hint.casefold().rstrip(".!") not in description.casefold()


# В отпуске загадывается только природа страны: животные и растения по очереди.
_TRIP_FOCUSES = (("wild animal", "animal"), ("plant: tree, flower or edible plant", "plant"))


def game_data(clue_lang, recent, attempt=0, country=""):
    """country — страна отпуска: только её животные и растения (спрингбок, протея), по очереди."""
    subject, expected_category = _GAME_REQUEST_FOCUSES[(len(recent) + attempt) % len(_GAME_REQUEST_FOCUSES)]
    if country:
        subject, expected_category = _TRIP_FOCUSES[(len(recent) + attempt) % len(_TRIP_FOCUSES)]
        subject = (f"{subject} native to or iconic for {country}, well known to visitors — not a dish, place, "
                   "object or person")
    avoid = ("Не загадывай ничего из этого списка и их переводы/синонимы: " + ", ".join(recent[-80:])) if recent else ""
    prompt = f"""Create a short guessing game for a language learner.
Target language: {clue_lang}. CEFR level: A1-A2.
Choose exactly one {subject}. It must be familiar to a beginner.
{avoid}
Write a natural mini-description of 3-4 connected sentences, about 25-45 words total.
Use simple, natural language. Do not write a list of clues. Include 2-4 concrete characteristics.
Make guessing possible without making the answer immediately obvious. Never include the answer itself.
Avoid metaphors, vague statements, trivia, specialist knowledge and factual errors.
HINT must be one strong short sentence in the target language. It should make the answer almost obvious
without saying the answer; use a distinctive characteristic, not a generic fact.
EXPLAIN must be one interesting, true and well-known fact about the answer: 1-2 short sentences in the target language.
WORDS must contain at most 3 useful words from DESCRIPTION, HINT or EXPLAIN, with Russian translations.
Do not choose function words such as ik, I, zijn, be, een, a, the.
Attempt: {attempt + 1}. Return exactly these fields, one per line, without markdown:
DESCRIPTION: 3-4 connected sentences in {clue_lang}, 25-45 words
ANSWER: answer in {clue_lang}
CATEGORY: exactly {expected_category}
ALIASES: accepted Russian, English and Dutch names separated by | (Russian first)
WRONG: two other familiar {expected_category} names in {clue_lang} (same form as ANSWER), plausible but wrong, separated by |
ENGLISH: English name in 1-4 words
HINT: one strong hint in {clue_lang}
EXPLAIN: one interesting fact about the answer, 1-2 short sentences in {clue_lang}
WORDS: word|Russian translation; word|Russian translation; word|Russian translation"""
    try:
        raw = ai.llm(
            prompt, 900, 1.0, tier="cheap", module="learning_game",
            fallback_allowed=True, privacy_level="public",
        )
    except Exception:
        # Загадка не должна превращаться в ошибку интерфейса, если одновременно
        # недоступны все AI-провайдеры и последний общий OpenRouter fallback.
        return _local_game_data(clue_lang, recent)
    out = {}
    for key, field in (("DESCRIPTION", "description"), ("ANSWER", "answer"), ("CATEGORY", "category"),
                       ("ALIASES", "aliases"),
                       ("ENGLISH", "answer_en"),
                       ("HINT", "hint"), ("EXPLAIN", "explain"), ("WORDS", "words_raw"), ("WRONG", "wrong")):
        m = re.search(rf"{key}:\s*(.+?)(?=\n[A-Z]+\d*:\s|\Z)", raw, re.S)
        out[field] = m.group(1).strip() if m else ""
    out["aliases"] = [x.strip() for x in out.get("aliases", "").split("|") if x.strip()]
    out["wrong"] = [x.strip() for x in out.get("wrong", "").split("|") if x.strip()][:2]
    out["category"] = _game_category_key(out.get("category"))
    source_text = " ".join((out.get("description", ""), out.get("hint", ""), out.get("explain", "")))
    out["description"] = " ".join(str(out.get("description") or "").split())
    out["hint"] = " ".join(str(out.get("hint") or "").split())
    out["explain"] = " ".join(str(out.get("explain") or "").split())
    out["words"] = _parse_game_words(out.get("words_raw", ""), source_text)
    return out




def _game_play_kb(ui, *, hint_available):
    """Под загадкой: «Подсказка» (пока не взята) и навигация; варианты и «Сдаюсь» — под подсказкой."""
    rows = [[InlineKeyboardButton(ui["hint"], callback_data="game_hint")]] if hint_available else []
    rows.append([
        InlineKeyboardButton(ui["back"], callback_data="m_learn"),
        InlineKeyboardButton(ui["home"], callback_data="m_menu"),
    ])
    return InlineKeyboardMarkup(rows)


def _game_hint_kb(ui, options, hidden=(), rid=""):
    """Варианты кнопками — для сообщений до викторины (старые подсказки в истории чата), без «Сдаюсь».
    rid — номер раунда: ответ со старой загадки не засчитывается новой."""
    rows = [[InlineKeyboardButton(option, callback_data=f"game_opt_{rid}_{index}" if rid else f"game_opt_{index}")]
            for index, option in enumerate(options) if index not in hidden]
    rows.append([
        InlineKeyboardButton(ui["back"], callback_data="m_learn"),
        InlineKeyboardButton(ui["home"], callback_data="m_menu"),
    ])
    return InlineKeyboardMarkup(rows)


def _game_result_kb(ui):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(ui["again"], callback_data="game_again")],
        [
            InlineKeyboardButton(ui["back"], callback_data="m_learn"),
            InlineKeyboardButton(ui["home"], callback_data="m_menu"),
        ],
    ])


_ROUND_KEY = "game_round"  # текущая загадка в профиле: перезапуск бота (обновление кода) её не теряет


def _round(cid):
    """Текущая загадка: из памяти, после перезапуска — из профиля; нет — None."""
    st = store.game_state.get(str(cid))
    if st is None:
        saved = (store.get_profile(cid) or {}).get(_ROUND_KEY)
        if isinstance(saved, dict) and saved.get("answer"):
            st = store.game_state[str(cid)] = dict(saved)
    return st


def _save_round(cid):
    st = store.game_state.get(str(cid))
    if st is not None:
        store.mutate_profile(cid, lambda profile: ({**profile, _ROUND_KEY: dict(st)}, None))


def _round_ui(cid, st=None):
    """Подписи на языке раунда; язык хранится и в самом раунде — на случай перезапуска."""
    lang = store.game_config.get(str(cid), {}).get("lang") or (st or {}).get("lang") or "русский"
    return _game_ui(lang)


def has_round(cid) -> bool:
    return _round(cid) is not None


def drop_round(cid):
    """Раунд закончен или пользователь ушёл из игры: текст в чате больше не ответ на загадку."""
    store.game_state.pop(str(cid), None)
    if _ROUND_KEY in (store.get_profile(cid) or {}):
        def clear(profile):
            profile = dict(profile)
            profile.pop(_ROUND_KEY, None)
            return profile, None
        store.mutate_profile(cid, clear)


async def start(bot, cid, status=None):
    store.challenge_state.pop(str(cid), None)
    store.game_config[str(cid)] = {"lang": _game_lang(cid)}
    await send_game(bot, cid, status=status)

async def send_game(bot, cid, status=None):
    store.challenge_state.pop(str(cid), None)   # фикс: чтобы перевод не перехватывал
    cfg = store.game_config.get(str(cid)) or {"lang": _game_lang(cid)}  # после перезапуска — заново
    lang = cfg.get("lang") or _game_lang(cid)
    ui = _game_ui(lang)
    recent = _game_recent(cid)
    attempted = list(recent)
    country = ""
    if lang not in GAME_UI:  # язык страны отпуска — и загадки про эту страну
        import vacation
        country = vacation.country_name_en(cid) or store.get_settings(cid).get("country") or ""
    try:
        # Сначала — несыгранная загадка из каталога и встроенного набора; AI — когда они кончились.
        # В отпуске каталог не берём: прежние загадки языка — не обязательно природа этой страны.
        d = {} if country else _stored_card(lang, recent)
        for attempt in range(0 if d else 5):
            # game_data вызывает синхронный ai.llm: не блокируем event loop.
            cand = await asyncio.to_thread(game_data, lang, attempted, attempt=attempt,
                                           **({"country": country} if country else {}))
            if (cand.get("answer") and _description_is_guessable(cand, lang)
                    and not _game_is_recent(cand, recent)):
                d = cand
                if not cand.get("_local"):
                    _catalog_add(lang, cand)  # удачная загадка AI пополняет общий каталог языка
                break
            if cand.get("answer"):
                attempted += [cand.get("answer", "")] + list(cand.get("aliases") or [])
        if not d:
            # Повторы и невалидный формат от AI не должны оставлять пользователя
            # без раунда. Локальный резерв сверяем только с реальными сыгранными
            # загадками: неудачная попытка AI не может спрятать новую карточку.
            fallback = (_local_game_data(lang, recent, category="animal") if country  # в отпуске — про животных
                        else _local_game_data(lang, recent) or _oldest_local_card(lang, recent))
            if fallback.get("answer") and _description_is_guessable(fallback, lang):
                d = fallback
            else:
                msg = learning_ui.game_no_new_round(ui)
                kb = _game_result_kb(ui)
                if status is not None:
                    await status.replace(msg.text, entities=msg.entities, reply_markup=kb)
                else:
                    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=kb)
                return
    except Exception as e:
        await verify.safe_error(bot, cid, e, back="m_learn"); return
    if d.get("_local") and lang not in GAME_UI:
        ui = _game_ui("английский")  # запасная карточка языка страны — английская, подписи под неё
    _remember_game_answer(cid, d)
    category = _game_category_label(d)
    category = (ui.get("categories") or {}).get(category, category)
    store.game_state[str(cid)] = {"answer": d.get("answer", ""), "answer_en": d.get("answer_en", ""),
                                  "aliases": d.get("aliases", []),
                                  "category": category,
                                  "description": d.get("description", ""),
                                  "hint": _dot(d.get("hint", "")),
                                  "hint_used": False,
                                  "explain": _dot(d.get("explain", "")),
                                  "words": d.get("words", []), "tries": 0,
                                  # У запасных карточек explain — описание, а не факт: факт в разгадке — от AI.
                                  "local": bool(d.get("_local")) and not d.get("_fact")}
    options, correct = _game_options(d, lang)
    import secrets
    store.game_state[str(cid)].update(options=options, correct=correct, wrong_picked=[], lang=lang,
                                      rid=secrets.token_hex(2))  # номер раунда — в кнопках вариантов
    _save_round(cid)
    msg = learning_ui.game_card(ui, d.get("description", ""), category=category)
    kb = _game_play_kb(ui, hint_available=True)
    if status is not None:
        await status.replace(msg.text, entities=msg.entities, reply_markup=kb)
    else:
        await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=kb)

def _fuzzy(a, b):
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    if abs(len(a) - len(b)) <= 3:
        diff = sum(1 for x, y in zip(a, b) if x != y) + abs(len(a) - len(b))
        return diff <= 3
    return False


def _get_english_query(st):
    """Возвращает только английское название ответа для поиска фото."""
    explicit = str(st.get("answer_en") or "").strip()
    if explicit and re.search(r"[A-Za-z]", explicit):
        return explicit

    # Старые состояния не имели отдельного answer_en. По контракту генератора
    # второй alias — английский: русский | английский | нидерландский.
    aliases = [str(alias or "").strip() for alias in (st.get("aliases") or [])]
    if len(aliases) > 1 and re.search(r"[A-Za-z]", aliases[1]):
        return aliases[1]
    if re.search(r"[A-Za-z]", str(st.get("answer") or "")):
        return str(st.get("answer") or "").strip()
    for alias in aliases:
        if re.search(r"[A-Za-z]", alias):
            return alias
    return ""


def _answer_fact(answer, english, lang) -> str:
    """Один интересный правдивый факт об ответе на языке загадки (для изучения языка); сбой — ""."""
    try:
        data = ai.llm_json(
            f"Give one interesting, true, well-known fact about «{english or answer}» for a language learner "
            f"(CEFR A2), one or two short sentences in {lang}. No invented numbers. JSON: {{\"fact\": \"\"}}",
            200, tier="cheap", module="learning_game", fallback_allowed=True, privacy_level="public",
            cache_context={"scenario": "game_answer_fact", "answer": english or answer, "lang": lang,
                           "schema_version": 1},
        )
    except Exception:
        _log.info("game answer fact unavailable for %r", answer)
        return ""
    fact = " ".join(str((data or {}).get("fact") or "").split()) if isinstance(data, dict) else ""
    if not fact or (lang in _BASE_GAME_LANGS and re.search(r"[а-яё]", fact, re.I)):
        return ""  # для английского и нидерландского русский ответ — брак
    return fact


_RESULT_WAIT = 6  # сек: факт и фото к ответу ищутся вместе и не дольше; не успели — ответ без них


async def _send_game_result(bot, cid, st, ui, kb, solved=True):
    import travel_photos
    fact = "" if st.get("local") else st.get("explain", "")
    jobs = {}
    if not fact:
        lang = store.game_config.get(str(cid), {}).get("lang") or "английский"
        jobs["fact"] = asyncio.ensure_future(asyncio.to_thread(
            _answer_fact, st.get("answer", ""), st.get("answer_en", ""), lang))
    query = _get_english_query(st)
    if query:
        jobs["photo"] = asyncio.ensure_future(asyncio.to_thread(travel_photos.find_illustration, query))
    if jobs:
        await asyncio.wait(jobs.values(), timeout=_RESULT_WAIT)
        for job in jobs.values():  # опоздавшие дорабатывают в потоке; их ошибка не всплывает в лог как забытая
            job.add_done_callback(lambda finished: finished.cancelled() or finished.exception())

    def done(name):
        job = jobs.get(name)
        if job is None or not job.done() or job.cancelled() or job.exception() is not None:
            return None
        return job.result()

    fact = fact or done("fact") or ""
    photo = done("photo")
    msg = learning_ui.game_found(ui, st.get("answer", ""), fact,
                                 title=ui["found"] if solved else ui.get("answer_was", ui["found"]))
    if (_is_landscape_photo(photo)):
        try:
            await bot.send_photo(
                chat_id=cid,
                photo=photo["url"],
                caption=msg.text,
                caption_entities=msg.entities,
                reply_markup=kb,
            )
            return
        except Exception:
            _log.debug("_send_game_result: ignored error", exc_info=True)
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=kb)


def _is_landscape_photo(photo):
    """Детектив показывает только горизонтальный кадр с одним объектом."""
    if not isinstance(photo, dict) or not photo.get("url"):
        return False
    try:
        return int(photo.get("width") or 0) > int(photo.get("height") or 0) > 0
    except (TypeError, ValueError):
        return False


async def _finish_game_round(bot, cid, st, ui, solved=True):
    """Единое завершение раунда; solved=False — заголовок «💡 Het juiste antwoord» вместо «✅ Zaak opgelost!»."""
    drop_round(cid)
    _remember_game_answer(cid, st)
    await _send_game_result(bot, cid, st, ui, _game_result_kb(ui), solved=solved)


def _local_answers(lang, category=None) -> list:
    """Ответы локальных загадок на языке игры (запасные неверные варианты), без повторов."""
    cards = _all_local_cards(lang)
    return list(dict.fromkeys(str(card["answer"]) for card in cards
                              if category in (None, card.get("category")) and card.get("answer")))


def _game_options(data, lang):
    """Три варианта на языке загадки: верный и два правдоподобных той же категории, порядок случайный."""
    import random
    correct = " ".join(str(data.get("answer") or "").split())
    taken = {correct.casefold()}
    same, anything = _local_answers(lang, data.get("category")), _local_answers(lang)
    wrong = []
    for name in [*(data.get("wrong") or []), *random.sample(same, len(same)), *random.sample(anything, len(anything))]:
        name = " ".join(str(name or "").split())
        if name and name.casefold() not in taken and len(name) <= 30 and _game_has_target_language(name, lang):
            taken.add(name.casefold())
            wrong.append(name)
        if len(wrong) == 2:
            break
    options = [correct, *wrong]
    random.shuffle(options)
    return options, options.index(correct)


_GAME_ARTICLES = {"de", "het", "een", "the", "a", "an"}


def _game_guess_correct(text, names):
    """Ответ засчитывается по названию или отдельному слову, но не по артиклю.

    Порог опечаток берётся из тренажёра: прежний ``_fuzzy`` принимал любые
    два трёхбуквенных слова (dog/cat) и любую догадку с подстрокой «de».
    """
    import trainer_grading

    def parts(value):
        value = str(value or "").lower().strip()
        return [value] + [token for token in value.split() if token not in _GAME_ARTICLES]

    guesses = [part for part in parts(text) if part]
    pool = [part for name in names for part in parts(name) if part]
    return any(trainer_grading.fuzzy_match(guess, target) for guess in guesses for target in pool)


async def game_answer(bot, cid, text):
    """Ответ текстом в чат — пока игра ждёт ответа (любая другая кнопка бота это ожидание снимает)."""
    st = _round(cid)
    if not st:
        return False
    ui = _round_ui(cid, st)
    if _game_guess_correct(text, [st["answer"], *st.get("aliases", [])]):
        await _finish_game_round(bot, cid, st, ui)
        return True
    st["tries"] = st.get("tries", 0) + 1
    _save_round(cid)
    if st["tries"] >= 2:
        await _finish_game_round(bot, cid, st, ui)
    else:
        kb = _game_play_kb(ui, hint_available=not st.get("hint_used"))
        await bot.send_message(chat_id=cid, text=f"{ui['wrong']}\n\n{ui['retry']}", reply_markup=kb)
    return True


async def game_hint(bot, cid, q):
    st = _round(cid)
    ui = _round_ui(cid, st)
    if st and not st.get("hint_used") and st.get("hint"):
        st["hint_used"] = True
        try:  # у загадки остаётся только навигация; варианты — в викторине под подсказкой
            await q.message.edit_reply_markup(reply_markup=_game_play_kb(ui, hint_available=False))
        except Exception:
            _log.debug("game_hint: ignored error", exc_info=True)
        # Подсказка — викториной Telegram: одна попытка, верный вариант Telegram отмечает сам,
        # следом бот присылает разгадку (game_poll_answer).
        message = await bot.send_poll(
            chat_id=cid,
            question=f"{ui['hint_title']}\n\n{st['hint']}".strip()[:300],
            options=[str(option)[:100] for option in st.get("options") or ()],
            type="quiz", correct_option_id=int(st.get("correct") or 0), is_anonymous=False,
            reply_markup=_game_play_kb(ui, hint_available=False),
        )
        if getattr(message, "poll", None):
            _GAME_POLLS[str(message.poll.id)] = str(cid)
            st["poll_id"] = str(message.poll.id)
        _save_round(cid)
    elif not st:
        await _round_ended(q, ui)


async def _round_ended(q, ui):
    """Загадка уже закончилась (или забыта) — не тишина и не чужой раунд, а предложение новой."""
    await q.message.reply_text(ui.get("ended", GAME_UI["русский"]["ended"]), reply_markup=_game_result_kb(ui))


_GAME_POLLS: dict = {}  # id викторины-подсказки → чат; после перезапуска старая викторина просто молчит


async def game_poll_answer(bot, poll_answer) -> bool:
    """Ответ в викторине подсказки: раунд завершён — верно («✅ Zaak opgelost!») или нет (верный ответ).

    False — это не викторина игры (её ждёт тренажёр).
    """
    poll_id = str(getattr(poll_answer, "poll_id", ""))
    cid = _GAME_POLLS.pop(poll_id, None)
    if cid is None:  # после перезапуска — по пользователю и id викторины в сохранённом раунде
        user = str(getattr(getattr(poll_answer, "user", None), "id", "") or "")
        if not user or (_round(user) or {}).get("poll_id") != poll_id:
            return False
        cid = user
    st = _round(cid)
    option_ids = list(getattr(poll_answer, "option_ids", None) or [])
    if not st or not option_ids:
        return True
    ui = _round_ui(cid, st)
    await _finish_game_round(bot, cid, st, ui, solved=int(option_ids[0]) == st.get("correct"))
    return True


async def game_option(bot, cid, q, ref):
    """Выбран вариант ответа (game_opt_<раунд>_<вариант>): верный — разгадка; неверный — вариант убирается, вторая
    ошибка — разгадка. Загадка остаётся в чате, результат приходит под ней. Кнопка другого раунда (или старая, без
    номера) — «загадка закончилась»."""
    st = _round(cid)
    ui = _round_ui(cid, st)
    rid, _sep, index = str(ref).rpartition("_")
    index = int(index) if index.isdigit() else -1
    if not st or not rid or rid != st.get("rid") or not 0 <= index < len(st.get("options") or ()):
        await _round_ended(q, ui)
        return
    if index != st.get("correct"):
        st["tries"] = st.get("tries", 0) + 1
        st["wrong_picked"] = [*(st.get("wrong_picked") or []), index]
        _save_round(cid)
        if st["tries"] < 2:
            kb = _game_hint_kb(ui, st["options"], st["wrong_picked"], st["rid"])
            try:
                await q.message.edit_reply_markup(reply_markup=kb)
            except Exception:
                _log.debug("game_option: ignored error", exc_info=True)
            await q.message.reply_text(f"{ui['wrong']}\n\n{ui['retry']}")
            return
    try:
        await q.message.edit_reply_markup(reply_markup=None)
    except Exception:
        _log.debug("game_option: ignored error", exc_info=True)
    await _finish_game_round(bot, cid, st, ui)


async def game_reveal(bot, cid, q):
    st = _round(cid)
    ui = _round_ui(cid, st)
    if not st:
        await _round_ended(q, ui)
        return
    try:
        await q.message.edit_reply_markup(reply_markup=None)
    except Exception:
        _log.debug("game_reveal: ignored error", exc_info=True)
    await _finish_game_round(bot, cid, st, ui)
