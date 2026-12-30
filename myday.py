import asyncio
import logging
import re
from datetime import date, datetime
import random
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
import config

_log = logging.getLogger(__name__)
import store
import sun
import weather
import learning
import util
from util import _WEEKDAY_SHORT, _MONTHS
import verify
from ui import myday as myday_ui
from ui.navigation import nav_row

TZ = config.TZ


def _item_text(item):
    """Текст элемента списка: элемент может быть строкой или {"id":..., "value": строка}
    (после захода в удаление, см. store.ensure_list_ids_via)."""
    if isinstance(item, dict):
        return str(item.get("value", "")).strip()
    return str(item or "").strip()


# Кураторская база цитат из известных книг — fallback, когда AI недоступен
# или вернул невалидную цитату. Ключ — casefold названия книги.
_BOOK_QUOTES = {
    "мастер и маргарита": ("Рукописи не горят.", "Михаил Булгаков"),
    "1984": ("Война — это мир. Свобода — это рабство. Незнание — сила.", "Джордж Оруэлл"),
    "маленький принц": ("Мы в ответе за тех, кого приручили.", "Антуан де Сент-Экзюпери"),
    "преступление и наказание": ("Тварь ли я дрожащая или право имею?", "Фёдор Достоевский"),
    "идиот": ("Красота спасёт мир.", "Фёдор Достоевский"),
    "братья карамазовы": ("Все виноваты за всех, и я больше всех.", "Фёдор Достоевский"),
    "сто лет одиночества": (
        "Много лет спустя перед лицом расстрела полковник Аурелиано Буэндиа вспомнит тот далёкий день, когда отец взял его на поиски льда.",
        "Габриэль Гарсиа Маркес",
    ),
    "убить пересмешника": ("Заберись в чужую шкуру и походи в ней.", "Харпер Ли"),
    "анна каренина": (
        "Все счастливые семьи похожи друг на друга, каждая несчастливая семья несчастлива по-своему.",
        "Лев Толстой",
    ),
    "евгений онегин": ("Привычка свыше нам дана: замена счастию она.", "Александр Пушкин"),
    "герой нашего времени": (
        "Глупец я или злодей, не знаю; но то верно, что я также очень достоин сожаления.",
        "Михаил Лермонтов",
    ),
    "горе от ума": ("Служить бы рад, прислуживаться тошно.", "Александр Грибоедов"),
    "капитанская дочка": ("Береги честь смолоду.", "Александр Пушкин"),
    "лолита": ("Лолита, свет моей жизни, огонь моих чресел.", "Владимир Набоков"),
    "над пропастью во ржи": (
        "Я люблю, когда человек сам становится лучше, а не просто делает мир лучше.",
        "Джером Сэлинджер",
    ),
    "великий гэтсби": (
        "И так мы пытаемся плыть вперёд, борясь с течением, а оно всё сносит и сносит нас назад, в прошлое.",
        "Фрэнсис Фицджеральд",
    ),
    "старик и море": ("Человека можно уничтожить, но нельзя победить.", "Эрнест Хемингуэй"),
    "451 градус по фаренгейту": (
        "Не спрашивайте, что нужно сжечь, спрашивайте, что нужно сохранить.",
        "Рэй Брэдбери",
    ),
    "о дивный новый мир": (
        "Слова могут быть как рентгеновские лучи — они проходят сквозь всё.",
        "Олдос Хаксли",
    ),
    "гордость и предубеждение": (
        "Гордость и предубеждение — два главных препятствия к счастью.",
        "Джейн Остин",
    ),
    "джейн эйр": ("Я не птица и не падаю в силок.", "Шарлотта Бронте"),
    "граф монте-кристо": ("Ждать и надеяться — вот моё счастье.", "Александр Дюма"),
    "три мушкетёра": ("Один за всех, все за одного.", "Александр Дюма"),
    "отверженные": (
        "Любить — это не значит смотреть друг на друга, это значит смотреть в одном направлении.",
        "Виктор Гюго",
    ),
    "приключения шерлока холмса": (
        "Когда исключено всё невозможное, то оставшееся, каким бы невероятным оно ни было, и есть правда.",
        "Артур Конан Дойл",
    ),
    "властелин колец": ("Даже самый маленький человек может изменить ход будущего.", "Джон Толкин"),
    "гарри поттер": (
        "Счастье можно найти даже в самые тёмные времена, если только не забывать включать свет.",
        "Джоан Роулинг",
    ),
    "алиса в стране чудес": (
        "Здесь нужно бежать со всех ног, чтобы только оставаться на месте.",
        "Льюис Кэрролл",
    ),
    "приключения тома сойера": (
        "Работа — это то, что ты обязан делать, а игра — то, что ты не обязан делать.",
        "Марк Твен",
    ),
    "думай медленно решай быстро": (
        "Ничто в жизни не является таким важным, как ты думаешь, пока ты об этом думаешь.",
        "Даниэль Канеман",
    ),
    "атомные привычки": (
        "Ты не поднимаешься до уровня своих целей, ты падаешь до уровня своих систем.",
        "Джеймс Клир",
    ),
    "богатый папа бедный папа": (
        "Богатые не работают за деньги. Они заставляют деньги работать на себя.",
        "Роберт Кийосаки",
    ),
    "как заводить друзей и оказывать влияние на людей": (
        "Улыбка ничего не стоит, но много даёт.",
        "Дейл Карнеги",
    ),
}

# Только мотивирующие цитаты для финального блока «Моего дня». Отдельный пул
# не даёт случайно выбрать мрачную или ироничную строку из общей книжной базы.
_MOTIVATING_BOOK_QUOTE_KEYS = (
    "маленький принц",
    "убить пересмешника",
    "капитанская дочка",
    "над пропастью во ржи",
    "великий гэтсби",
    "старик и море",
    "451 градус по фаренгейту",
    "о дивный новый мир",
    "джейн эйр",
    "граф монте-кристо",
    "три мушкетёра",
    "отверженные",
    "властелин колец",
    "гарри поттер",
    "алиса в стране чудес",
    "приключения тома сойера",
    "думай медленно решай быстро",
    "атомные привычки",
    "как заводить друзей и оказывать влияние на людей",
)


def _motivating_book_quote(cid, shown_ids=None):
    """Неповторяющаяся мотивирующая цитата; любимые книги имеют приоритет."""
    pool = {
        key: _BOOK_QUOTES[key]
        for key in _MOTIVATING_BOOK_QUOTE_KEYS
        if key in _BOOK_QUOTES
    }
    shown = {str(value) for value in (shown_ids or []) if str(value) in pool}
    if len(shown) >= len(pool):
        shown.clear()
    favorite_keys = [
        _item_text(book).casefold()
        for book in store.get_list(config.FAVORITE_BOOKS_KEY, cid)
        if _item_text(book).casefold() in pool and _item_text(book).casefold() not in shown
    ]
    available = favorite_keys or [key for key in pool if key not in shown]
    quote_id = random.choice(available)
    quote, author = pool[quote_id]
    return {
        "id": quote_id,
        "quote": quote,
        "src": author,
        "book": quote_id,
    }, list(shown)


# Цитаты авторов страны из настроек (в отпуске — страны поездки), без AI: только проверенные
# цитаты. Страны нет в списке — общий пул книжных цитат.
_COUNTRY_QUOTES = {
    "NL": (
        ("Как замечательно, что никому не нужно ждать ни минуты, чтобы начать улучшать мир.", "Анна Франк"),
        ("Тот, кто счастлив, сделает счастливыми и других.", "Анна Франк"),
        ("Великие дела совершаются не порывом, а чередой мелочей, сложенных вместе.", "Винсент ван Гог"),
        ("Если внутренний голос говорит тебе «ты не умеешь рисовать» — рисуй во что бы то ни стало, "
         "и этот голос замолчит.", "Винсент ван Гог"),
        ("Не смеяться, не плакать, не проклинать, а понимать.", "Бенедикт Спиноза"),
        ("Всё прекрасное так же трудно, как и редко.", "Бенедикт Спиноза"),
        ("У каждого недостатка есть своё преимущество.", "Йохан Кройф"),
        ("Призвание человека — быть человеком.", "Мультатули"),
    ),
    "BE": (
        ("Таланта не существует. Талант — это желание что-то делать.", "Жак Брель"),
        ("Всё, что мы видим, скрывает что-то другое.", "Рене Магритт"),
    ),
    "DE": (
        ("Недостаточно знать, надо и применять. Недостаточно хотеть, надо и делать.", "Иоганн Вольфганг Гёте"),
        ("Кто не знает иностранных языков, ничего не знает о своём собственном.", "Иоганн Вольфганг Гёте"),
        ("Что меня не убивает, делает меня сильнее.", "Фридрих Ницше"),
        ("У кого есть «зачем» жить, тот выдержит почти любое «как».", "Фридрих Ницше"),
        ("Имей мужество пользоваться собственным умом.", "Иммануил Кант"),
    ),
    "FR": (
        ("Зорко одно лишь сердце. Самого главного глазами не увидишь.", "Антуан де Сент-Экзюпери"),
        ("Надо возделывать свой сад.", "Вольтер"),
        ("Посреди зимы я обнаружил в себе непобедимое лето.", "Альбер Камю"),
        ("Человек — всего лишь тростник, слабейшее из творений природы, но он тростник мыслящий.", "Блез Паскаль"),
        ("Я мыслю, следовательно, существую.", "Рене Декарт"),
    ),
    "GB": (
        ("Весь мир — театр, а люди в нём — актёры.", "Уильям Шекспир"),
        ("Не все, кто странствует, потеряны.", "Джон Толкин"),
        ("Нужно бежать со всех ног, чтобы только оставаться на месте, а чтобы куда-то попасть, "
         "надо бежать как минимум вдвое быстрее.", "Льюис Кэрролл"),
        ("Когда исключено всё невозможное, то, что остаётся, и есть правда, каким бы невероятным оно ни казалось.",
         "Артур Конан Дойл"),
        ("Это было лучшее из всех времён, это было худшее из всех времён.", "Чарльз Диккенс"),
    ),
    "IE": (
        ("Мы все лежим в сточной канаве, но некоторые из нас смотрят на звёзды.", "Оскар Уайльд"),
        ("Разумный человек приспосабливается к миру, неразумный упорно пытается приспособить мир к себе. "
         "Поэтому прогресс зависит от неразумных.", "Бернард Шоу"),
        ("Пробовал. Ошибался. Неважно. Пробуй снова. Ошибайся снова. Ошибайся лучше.", "Сэмюэл Беккет"),
    ),
    "ES": (
        ("Кто много читает и много странствует, тот много видит и много знает.", "Мигель де Сервантес"),
        ("Я — это я и моё обстоятельство.", "Хосе Ортега-и-Гассет"),
        ("Вдохновение существует, но оно должно застать тебя за работой.", "Пабло Пикассо"),
        ("Путник, дороги нет — дорогу прокладывает идущий.", "Антонио Мачадо"),
    ),
    "IT": (
        ("Земную жизнь пройдя до половины, я очутился в сумрачном лесу.", "Данте Алигьери"),
        ("Как хорошо проведённый день дарит спокойный сон, так хорошо прожитая жизнь дарит спокойную смерть.",
         "Леонардо да Винчи"),
        ("Кто не читает, к семидесяти годам проживёт одну жизнь — свою. Кто читает, проживёт пять тысяч лет.",
         "Умберто Эко"),
        ("Классика — это книга, которая никогда не заканчивает говорить то, что должна сказать.", "Итало Кальвино"),
    ),
    "AT": (
        ("Границы моего языка означают границы моего мира.", "Людвиг Витгенштейн"),
        ("О чём невозможно говорить, о том следует молчать.", "Людвиг Витгенштейн"),
        ("Когда мы больше не в силах изменить ситуацию, перед нами стоит задача изменить себя.", "Виктор Франкл"),
    ),
    "CH": (
        ("Человек рождается свободным, но повсюду он в оковах.", "Жан-Жак Руссо"),
        ("Кто смотрит наружу — видит сны, кто смотрит внутрь — пробуждается.", "Карл Густав Юнг"),
        ("Чтобы стало возможным возможное, нужно снова и снова тянуться к невозможному.", "Герман Гессе"),
    ),
    "PL": (
        ("В жизни нечего бояться, есть только то, что нужно понять.", "Мария Склодовская-Кюри"),
        ("Когда я думал, что достиг дна, снизу постучали.", "Станислав Ежи Лец"),
        ("Ничто не бывает дважды.", "Вислава Шимборская"),
    ),
    "SE": (
        ("Я никогда этого не делала, поэтому точно справлюсь!", "Астрид Линдгрен"),
        ("Спокойствие, только спокойствие!", "Астрид Линдгрен"),
        ("Никогда не мерь высоту горы, пока не достиг вершины. Тогда увидишь, какой низкой она была.",
         "Даг Хаммаршёльд"),
    ),
    "DK": (
        ("Жизнь можно понять, только оглядываясь назад, но прожить её можно, только глядя вперёд.", "Сёрен Кьеркегор"),
        ("Просто жить мало, — сказала бабочка. — Нужны солнце, свобода и маленький цветок.",
         "Ханс Кристиан Андерсен"),
        ("Эксперт — это человек, который совершил все возможные ошибки в очень узкой области.", "Нильс Бор"),
    ),
    "NO": (
        ("Самый сильный человек на свете — тот, кто наиболее одинок.", "Генрик Ибсен"),
        ("Трудное — это то, что требует немного времени; невозможное — то, что требует немного больше времени.",
         "Фритьоф Нансен"),
    ),
    "PT": (
        ("Всё стоит того, если душа не мелка.", "Фернандо Пессоа"),
        ("Нужно покинуть остров, чтобы увидеть остров.", "Жозе Сарамаго"),
    ),
    "CZ": (
        ("Книга должна быть топором для замёрзшего моря внутри нас.", "Франц Кафка"),
        ("Надежда — это не уверенность, что всё кончится хорошо, а уверенность, что в происходящем есть смысл.",
         "Вацлав Гавел"),
    ),
    "GR": (
        ("Я ни на что не надеюсь. Я ничего не боюсь. Я свободен.", "Никос Казандзакис"),
        ("Нельзя дважды войти в одну и ту же реку.", "Гераклит"),
        ("Я знаю, что ничего не знаю.", "Сократ"),
    ),
    "US": (
        ("Человека можно уничтожить, но нельзя победить.", "Эрнест Хемингуэй"),
        ("Если человек уверенно идёт к своей мечте, его ждёт успех, какого он не ждал в обычные часы.",
         "Генри Дэвид Торо"),
        ("Если не можешь лететь — беги, не можешь бежать — иди, не можешь идти — ползи, но двигайся вперёд.",
         "Мартин Лютер Кинг"),
        ("Заберись в чужую шкуру и походи в ней.", "Харпер Ли"),
    ),
    "RU": (
        ("Красота спасёт мир.", "Фёдор Достоевский"),
        ("Рукописи не горят.", "Михаил Булгаков"),
        ("В человеке должно быть всё прекрасно: и лицо, и одежда, и душа, и мысли.", "Антон Чехов"),
        ("Береги честь смолоду.", "Александр Пушкин"),
    ),
    "ZA": (
        ("Всё кажется невозможным, пока не сделаешь это.", "Нельсон Мандела"),
        ("Образование — самое мощное оружие, которым можно изменить мир.", "Нельсон Мандела"),
    ),
    "JP": (
        ("Боль неизбежна. Страдание — выбор.", "Харуки Мураками"),
        ("Старый пруд. Прыгнула в воду лягушка. Всплеск в тишине.", "Мацуо Басё"),
    ),
}


def _country_quote(cc, shown_ids=None):
    """Неповторяющаяся цитата автора страны cc (пока не показаны все); история других пулов сохраняется."""
    pool = {f"{cc}:{index}": quote for index, quote in enumerate(_COUNTRY_QUOTES[cc])}
    history = [str(value) for value in (shown_ids or [])]
    seen = [value for value in history if value in pool]
    if len(set(seen)) >= len(pool):
        seen = []
    quote_id = random.choice([key for key in pool if key not in seen])
    quote, author = pool[quote_id]
    return {"id": quote_id, "quote": quote, "src": author}, [value for value in history if value not in pool] + seen


def _cap(s):
    s = (s or "").strip()
    return s[:1].upper() + s[1:] if s else s


_QUOTE_MAX_CHARS = 220  # ограничивает цитату 2-3 строками в Telegram-карточке


def _clip_quote(text):
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if len(text) <= _QUOTE_MAX_CHARS:
        return text
    return text[:_QUOTE_MAX_CHARS - 1].rstrip(" ,.;:") + "…"


def _word_of_day(cid):
    """Строка «💬 Фраза дня»: «Doe maar rustig aan → Не торопись.» (перевод — под спойлером).

    Каждый день новая разговорная фраза из запаса 300+ на изучаемом языке, без повторов до конца запаса
    (live_language.daily_phrase); экран «Обучение» начинается с грамматики.
    """
    if not store.learning_is_enabled(cid):
        return "", ""
    import live_language
    lang = learning._active_language_code(cid)
    phrase = live_language.daily_phrase(cid, lang)
    text = str(phrase.get("text") or "").strip().rstrip(".")
    translation = str(phrase.get("translation") or "").strip()
    if not text or not translation:
        return "", lang
    if translation[-1] not in ".!?…":  # «Удачи!» — без лишней точки
        translation += "."
    return f"{_cap(text)} → {_cap(translation)}", lang


def _movie_rebus_of_day(day):
    """Локальная альтернатива языковой строке, когда обучение выключено."""
    import leisure_movies
    return leisure_movies.daily_movie_rebus(day)


_DAY_CACHE_VERSION = 35  # 35 — работы на ЖД только через станции города; 34 — воздух только очень плохой, в строке погоды; 33 — город в цифрах: темы по кругу (CBS, Eurostat, World Bank, воздух); 32 — «Работы на ЖД:», «сегодня», «без ветра»; 31 — цитата курсивом без 💭; 30 — концерт только своего артиста; 29 — каждый пункт одной строкой, без переносов; 28 — шапка снова одной строкой «Мой день · дата · город»; 27 — без подписей: значок в начале строки, шапка «☀️ Мой день», ниже «🇳🇱 Alkmaar · дата»; 26 — шапка «Мой день · Сегодня», дата второй строкой; 25 — без статьи дня (она — утренней рассылкой); 24 — короче: два жанра, заголовок статьи до 60, «облачно, до +2°», работы «до 30 ноября»; 23 — без образа и блюда; кино, статья, город в цифрах, цитата последней; 22 — блюдо по времени суток, событие недели и статья дня из других разделов
_day_cache = {}  # cid -> {"date":..., "version":..., "text":..., "entities":..., "ts": float}

_day_fields = {}  # cid -> {"date", "fields", "hourly", "daily"}: данные последней сборки сводки — из них сайт (daily_site.py)
_day_generation = {}  # cid -> сколько раз сводку сбрасывали: сборка, начатая до сброса, кэш не пишет


def reset_day_cache(cid):
    _day_generation[str(cid)] = _day_generation.get(str(cid), 0) + 1
    _day_cache.pop(str(cid), None)
    _day_fields.pop(str(cid), None)
    def change(profile):
        profile.pop("myday_home_cache", None)
        return profile, None

    store.mutate_profile(cid, change)


def day_fields(cid, today):
    """Поля сегодняшней сводки до сборки текста; после рестарта, до первой пересборки, — None."""
    saved = _day_fields.get(str(cid))
    return saved if saved and saved["date"] == today else None


def _weather_period():
    # Строка погоды считается по текущему периоду дня: с началом нового периода сводка пересобирается.
    return weather.current_period_label(datetime.now(TZ))


_WEATHER_FRESH = 30 * 60  # открытие «Моего дня»: погода в сводке не старше получаса — туман и дождь меняются быстро


def _load_day_cache(cid, today, fresh_weather=False, any_age=False):
    """Сводка дня из кэша; fresh_weather — открытие экрана: сводка старше _WEATHER_FRESH собирается заново.
    any_age — запасная сводка за сегодня без проверки части дня и возраста (пересборка не успела)."""
    import time as _time
    period = _weather_period()
    cached = _day_cache.get(str(cid))
    if (cached and cached.get("date") == today and cached.get("version") == _DAY_CACHE_VERSION
            and (any_age or cached.get("period") == period)):
        if any_age:
            return cached
        return cached if not fresh_weather or _time.time() - float(cached.get("ts") or 0) < _WEATHER_FRESH else None
    prof = store.get_profile(cid)
    saved = prof.get("myday_home_cache")
    if (not isinstance(saved, dict) or saved.get("date") != today
            or saved.get("version") != _DAY_CACHE_VERSION or not saved.get("text")
            or (saved.get("period") != period and not any_age)):
        return None
    cached = {
        "date": today,
        "version": _DAY_CACHE_VERSION,
        "period": saved.get("period"),
        "text": saved["text"],
        "entities": util.entities_from_json(saved.get("entities")),
        "ts": saved.get("ts", 0),
    }
    if cached["period"] == period:
        _day_cache[str(cid)] = cached
    if any_age:
        return cached
    return cached if not fresh_weather or _time.time() - float(cached.get("ts") or 0) < _WEATHER_FRESH else None


def _daily_literary_quote(cid):
    """Одна проверенная цитата в день без AI: автор страны из настроек (в отпуске — страны поездки),
    для страны без своего списка — общий пул книжных цитат."""
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    cc = str(store.get_settings(cid).get("cc") or "").upper()
    cc = cc if cc in _COUNTRY_QUOTES else ""
    profile = store.get_profile(cid)
    cached = profile.get("myday_quote_cache") or {}
    if (
        cached.get("date") == today
        and cached.get("kind") == "book"
        and cached.get("version") == 3
        and cached.get("cc", "") == cc
        and isinstance(cached.get("data"), dict)
    ):
        return cached["data"]
    history = profile.get("myday_quote_history") or []
    quote, history = _country_quote(cc, history) if cc else _motivating_book_quote(cid, history)
    history.append(quote["id"])
    store.mutate_profile(cid, lambda profile: (
        {
            **profile,
            "myday_quote_history": history,
            "myday_quote_cache": {
                "date": today, "kind": "book", "version": 3, "cc": cc, "data": quote,
            },
        },
        None,
    ))
    return quote


def _save_day_cache(cid, today, text, entities, ts):
    period = _weather_period()
    cached = {"date": today, "version": _DAY_CACHE_VERSION, "period": period,
              "text": text, "entities": entities, "ts": ts}
    _day_cache[str(cid)] = cached
    saved = {
        "date": today,
        "version": _DAY_CACHE_VERSION,
        "period": period,
        "text": text,
        "entities": util.entities_to_json(entities),
        "ts": ts,
    }
    store.mutate_profile(cid, lambda profile: (
        {**profile, "myday_home_cache": saved}, None,
    ))
    return cached


def _reads_button(cid):
    """«Статьи» — дайджест дня в Telegraph: готов — ссылкой, выпусков ещё не было — собирается по нажатию (lz_reads)."""
    import reads_journal
    url = reads_journal.article_url(cid) if cid is not None else ""
    return InlineKeyboardButton("📰 Статьи", url=url) if url else InlineKeyboardButton("📰 Статьи", callback_data="lz_reads")


def _day_menu_kb(cid=None):
    import vacation
    away = cid is not None and vacation.active(cid)
    trip = [[InlineKeyboardButton("🏠 Вернуться из отпуска", callback_data="set_vachome")]] if away else []
    reads = [] if away else [[_reads_button(cid)]]
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🗓️ Погода на неделю", callback_data="a_w_week")],
        *reads,
        # План на завтра — только вечерняя рассылка.
        # Блоки сводки — «Настроить день» (синяя); в отпуске над «Главной» — «Вернуться из отпуска».
        [InlineKeyboardButton("🎚️ Настроить день", callback_data="set_myday")],
        *trip,
        [InlineKeyboardButton("#️⃣ Главная", callback_data="m_menu")],
    ])


def _day_wind_text(wind_ms):
    """Короткое обозначение ветра для сводки дня."""
    value = float(wind_ms or 0)
    if round(value) == 0:  # «ветер до 0 м/с» — бессмыслица
        return "без ветра"
    label = "сильный ветер" if value > 10 else "ветер"
    return f"{label} до {value:.0f} м/с"

def _event_of_day(cid, day=None, shown=()):
    """Событие дня — то, что идёт сегодня: концерт твоего артиста, иначе фестиваль, выставка или событие города
    (афиша города и кэш концертов, без сети и AI); сегодня ничего — None. shown — строки праздников и событий
    города сводки («Сегодня: Name — …»): то же событие под другим названием второй раз не показывается."""
    try:
        import leisure_events
        cards = leisure_events.feed(cid, parts=("concerts", "city"))  # без премьер и статей — без сети
    except Exception:
        _log.warning("myday: events unavailable", exc_info=True)
        return None
    iso = (day or datetime.now(TZ).date()).isoformat()
    # Концерт — только твоего артиста: чужие концерты — в рассылках, не в «Моём дне».
    import local_events
    city = str(store.get_settings(cid).get("city") or "")
    names = [line.get("name") if isinstance(line, dict)
             else str(line).partition(": ")[2].split(" — ")[0].split(" · ")[0] or str(line) for line in shown]
    events = [line for line in shown if isinstance(line, dict)]  # события города сводки: даты и место

    def seen(card):
        if any(local_events.same_event(card.get("name"), name, city) for name in names):
            return True
        event = {"name": card.get("name"), "start": card.get("date"), "end": card.get("end"),
                 "place": card.get("place"), "about": card.get("about")}
        return any(local_events.same_occasion(event, other, city) for other in events)
    today = [card for card in cards if card["kind"] not in ("premiere", "read", "holiday")
             and (card["kind"] != "concert" or card.get("mine"))
             and card["date"] <= iso <= card["end"] and not seen(card)]
    return next((card for card in today if card["kind"] == "concert"), None) or next(iter(today), None)


def _worth_showing(event) -> bool:
    """Событие понятно без перехода по ссылке: описание из 6+ слов или место и описание из 4+ слов. «De Levende
    Adventskalender · Живой календарь на 24 дня» — непонятно, что это и куда идти, — не показываем."""
    words = len(str(event.get("about") or "").split())
    return words >= 6 or (bool(event.get("place")) and words >= 4)


def _rotation_key(value) -> str:
    import recommendation_rotation
    return recommendation_rotation.identity(value.get("name") if isinstance(value, dict) else value)


def _event_for_today(cid, shown, today):
    """Одно событие на день, по очереди: пока день тот же — то же событие; назавтра — следующее ещё не показанное в
    порядке афиши (`recommendation_rotation`: свежие раньше повторов, после круга — не вчерашнее). Одно — оно и есть."""
    if len(shown) <= 1 or cid is None:
        return shown[:1]
    import recommendation_rotation as rotation
    profile = store.get_profile(cid)
    saved = profile.get("myday_city_event") or {}
    same = [item for item in shown if _rotation_key(item) == _rotation_key(saved.get("name"))]
    if saved.get("date") == today and same:
        return same[:1]
    history = profile.get("myday_city_event_history") or []
    pick = rotation.candidates_for_cycle(shown, history, current=saved.get("name"), key=_rotation_key)[0]
    store.mutate_profile(cid, lambda data: ({
        **data, "myday_city_event": {"date": today, "name": pick["name"]},
        "myday_city_event_history": rotation.remember(history, pick["name"], limit=30, key=_rotation_key)}, None))
    return [pick]


def _city_today(holidays, event, city="", cid=None, today=""):
    """«🎉 Сегодня в городе:» — одно событие города: из местных событий (словари из `_holidays`) и события дня Досуга
    (🏙️, не концерт твоего артиста) без повторов (`local_events._dedupe`: пустые место и время — у дубля), только
    понятные (`_worth_showing`), в порядке афиши (события дня раньше фона сезона); если их несколько — каждый день
    другое (`_event_for_today`). Место — площадкой без адреса. Праздники страны (строки) и 🎫 концерт — как были."""
    texts = [line for line in holidays if not isinstance(line, dict)]
    pool = [line for line in holidays if isinstance(line, dict)]
    card = event if event and event.get("kind") != "concert" else None
    if card:
        pool.append({"name": card.get("name") or "", "url": card.get("url") or "", "start": card.get("date") or "",
                     "end": card.get("end") or "", "time": card.get("time") or "", "place": card.get("place") or "",
                     "about": card.get("about") or ""})
    if not pool:
        return holidays, event
    import local_events
    shown = sorted((item for item in local_events._dedupe(pool, city) if _worth_showing(item)),
                   key=local_events.agenda_order)
    items = [{**item, "place": str(item.get("place") or "").split(",")[0].strip()}
             for item in _event_for_today(cid, shown, today)]
    return [*texts, *items], None if card else event


def _bike_today(data, now) -> str:
    """«сухо 08:00–13:00, потом дождь» — велоокно в оставшиеся часы сегодня (`plan.bike_window`, тот же прогноз, что
    у строки погоды, без сети); весь день хорошо или плохо, нет прогноза — ""."""
    import plan
    try:
        return plan.bike_window((data or {}).get("hourly"), now.date(), now.hour)
    except Exception:
        _log.warning("myday: bike window failed", exc_info=True)
        return ""


def _sky_tonight(cid, settings_data, data) -> list:
    """Небо этой ночью для съёмки (`sky.tonight`): сияние, пик метеоров, полнолуние — [(значок, текст)]; Kp — из
    кэша (сеть — в прогреве), облачность — из прогноза строки погоды; в отпуске — время и небо места поездки."""
    import sky
    import vacation
    try:
        local = vacation.local_tz(cid)
        return sky.tonight(settings_data.get("lat"), datetime.now(local).date(), local,
                           (data or {}).get("hourly"), sky.fetch_kp(network=False))
    except Exception:
        _log.warning("myday: sky unavailable", exc_info=True)
        return []


async def _warm_extras(cid):
    """Прогноз Kp для «Неба для фото» — в кэш, сводка сеть не ждёт."""
    import sky
    try:
        await asyncio.wait_for(asyncio.to_thread(sky.fetch_kp), _SOURCE_WAIT)
    except Exception:
        _log.warning("myday warm: kp failed", exc_info=True)


def _air_values(settings_data, day):
    """Воздух и пыльца на день из кэша (прогрев тянет данные заранее); нет — None."""
    import air_quality
    try:
        data = air_quality.fetch(settings_data.get("lat"), settings_data.get("lon"), network=False)
        return air_quality.day_values(data, day) if data else None
    except Exception:
        _log.warning("myday: air values failed", exc_info=True)
        return None


def _air_line(settings_data, day):
    """«🌿 Пыльца · берёза — высокая» — только виды из аллергии; иначе None. Воздух — в строке погоды (`_air_note`)."""
    import air_quality
    values = _air_values(settings_data, day)
    return air_quality.summary(values, air_quality.allergy(settings_data)) if values else None


def _air_note(settings_data, day) -> str:
    """«очень плохой воздух» — в строку погоды, только от индекса 80; иначе ""."""
    import air_quality
    return air_quality.air_note(_air_values(settings_data, day))


def _city_fact(settings_data, day) -> str:
    """Город в цифрах (только Нидерланды, кэш, без сети): CBS — люди, жильё и аренда, доходы, безопасность, инфляция;
    city_stats — стоимость жизни и сравнение городов (Eurostat), экономика (World Bank), воздух за месяц. Тема дня —
    по кругу по датам, каждый день другая; факт в теме — тоже по кругу. Нет фактов — ""."""
    if str(settings_data.get("cc") or "").upper() != "NL":
        return ""
    found = []
    try:
        import cbs
        found += cbs.topic_facts(settings_data.get("city"), fetch=False)
    except Exception:
        _log.warning("myday: cbs fact unavailable", exc_info=True)
    try:
        import city_stats
        found += city_stats.facts(settings_data.get("city"), settings_data.get("cc"), fetch=False)
    except Exception:
        _log.warning("myday: city stats unavailable", exc_info=True)
    topics = {}
    for item in found:
        if str(item.get("text") or "").strip():
            topics.setdefault(item.get("topic") or "people", []).append(item["text"])
    if not topics:
        return ""
    order = list(topics)
    texts = topics[order[day.toordinal() % len(order)]]
    return texts[(day.toordinal() // len(order)) % len(texts)]


def _premiere_of_day(cid):
    """Премьера сегодня из кэшей Досуга (без сети); сбой не мешает сводке."""
    try:
        import leisure_hub
        return leisure_hub.premiere_of_day(cid)
    except Exception:
        _log.warning("myday: premiere unavailable", exc_info=True)
        return None


def _holidays(settings_data, cid=None):
    """Праздники страны из Настроек (Nager.Date) строками и местные события города в день события словарями
    (`local_events.city_today`: афиша и недельный кэш, без сети); сбой — просто без строки."""
    today = datetime.now(config.TZ).date()
    lines = []
    try:
        import public_holidays
        lines = public_holidays.holiday_lines(settings_data.get("cc"), today)
    except Exception:
        _log.warning("myday: holidays unavailable", exc_info=True)
    if cid is not None:
        try:
            import local_events
            lines = [*lines, *local_events.city_today(cid, today)]  # события — словарями, одно на событие
        except Exception:
            _log.warning("myday: local events unavailable", exc_info=True)
    return lines


def _rail_works(cid):
    """Работы NS на станциях города; любой сбой NS — просто без строки."""
    try:
        import ns_alerts
        return ns_alerts.todays_works(cid)
    except Exception:
        _log.warning("myday: NS works unavailable cid=%s", cid, exc_info=True)
        return []


class _BlockOff(Exception):
    """Блок выключен пользователем — не ошибка, просто не показываем."""


def _trip_day(trip, today=None) -> int:
    """Номер дня поездки (первый день — 1) по дате начала отпуска; нет даты — 0."""
    try:
        since = date.fromisoformat(str(trip.get("since") or ""))
    except ValueError:
        return 0
    return max(1, ((today or datetime.now(TZ).date()) - since).days + 1)


def _trip_days(start, until) -> int:
    """Всего дней отпуска: от начала до дня возвращения (в этот день город уже домашний); без даты — 0."""
    try:
        return max(0, (date.fromisoformat(str(until or "")) - start).days) if start else 0
    except ValueError:
        return 0


def _vacation_blocks(cid) -> dict:
    """В отпуске: факты о стране с памяткой и фраза дня на языке страны; дома — {}."""
    import vacation
    if not vacation.active(cid):
        return {}
    from ui import vacation as vacation_ui
    import settings as user_settings
    guide = vacation.guide(cid)
    import day_menu
    import countries
    trip_cc = str(store.get_settings(cid).get("cc") or "").upper()
    home_cc = str(((vacation.state(cid) or {}).get("home") or {}).get("cc") or "").upper()
    return {
        # Справка о стране — две-три строки при первом показе после включения отпуска (дальше — в Досуге); в своей
        # стране её нет: столица, валюта и код и так знакомы.
        "country": (vacation_ui.country_summary(vacation.country_facts(cid), guide, countries.name_ru(trip_cc))
                    if trip_cc and trip_cc != home_cc and vacation.country_card_first_time(cid) else []),
        "word": vacation.phrase_today(cid) if vacation.replaces_learning(cid) else "",
        # Что попробовать сегодня — из меню Кухни, без AI.
        "try_dish": day_menu.trip_dish_today(cid) if user_settings.myday_block_on(cid, "dish") else {},
        "day": _trip_day({"since": start.isoformat()} if (start := vacation.trip_start(cid)) else {}),  # «Мой N день»
        "days": _trip_days(start, (vacation.state(cid) or {}).get("until")),  # всего дней — «3 из 7»
        # Факт дня о стране — свой на каждый день поездки; набор готовится фоном при начале отпуска.
        "country_fact": vacation.fact_of_day(cid, "country") if user_settings.myday_block_on(cid, "fact") else "",
    }


def _build_day_text(cid):
    import settings as user_settings

    def on(block):
        return user_settings.myday_block_on(cid, block)

    generation = _day_generation.get(str(cid), 0)
    s = store.get_settings(cid)
    try:
        if not on("weather"):
            raise _BlockOff()
        data = weather.fetch_weather(s["lat"], s["lon"], 2)
        # Текущее состояние (туман, дождь, снег) — всегда свежее (кэш 10 мин): в прогнозе оно до 3 часов старое.
        current = weather.fetch_current_conditions(s["lat"], s["lon"])
        if current and data:
            data = {**data, "current": {**(data.get("current") or {}), **current}}
        weather_error = None
    except Exception as e:
        _log.warning("myday: fetch_weather failed: %s", e)
        data = None
        weather_error = e

    current_code = None
    current_precipitation = ""
    forecast_lines = []
    if data and (data.get("daily") or {}).get("time"):
        d = data["daily"]
        day_str = d["time"][0]
        code = d["weathercode"][0]
        _tmin, tmax = weather._daytime_temperature_range(
            data, day_str, d["temperature_2m_min"][0], d["temperature_2m_max"][0],
        )
        rain_day = d["precipitation_probability_max"][0] or 0
        rain_mm_day = (d.get("precipitation_sum") or [None])[0] if d.get("precipitation_sum") else None
        wind_ms = d["windspeed_10m_max"][0] or 0
        daytime = weather.daytime_outfit_weather(
            data, day_str, tmax, wind_ms, rain_day, rain_mm_day, code,
        )
        rain = daytime["rain_prob"]
        rain_mm = daytime["rain_mm"]
        display_wind_ms = daytime.get("wind_ms") or wind_ms
        rain_p = weather._periods(data, day_str, "precipitation_probability", weather.RAIN_PROB_MIN)
        clouds = weather._mean(weather._daytime_values(data, day_str, "cloudcover"))
        # Те же периоды, что в «Полном прогнозе»: оставшаяся часть дня, а не всё окно 08–20.
        outlook = weather.today_outlook(data, datetime.now(config.TZ))
        fog_p = list((outlook or {}).get("fog_periods") or [])  # туман по прогнозу в оставшиеся части дня
        if outlook:
            tmax, rain, rain_mm = outlook["tmax"], outlook["rain"], outlook["rain_mm"]
            display_wind_ms, rain_p, clouds = outlook["wind_ms"], outlook["rain_periods"], outlook["clouds"]
        current_code = (data.get("current") or {}).get("weathercode")
        current_precipitation = weather.current_precipitation_text(current_code)
        # Туман: текущий код или видимость меньше километра, а в Нидерландах ещё и предупреждение KNMI — модели
        # туман часто не видят («ясно» при видимости 200 м).
        fog_alert, fog_item = weather.fog_warning(s, datetime.now(config.TZ))
        fog_now = not current_precipitation and (weather.fog_now(data.get("current")) or fog_alert == "now")
        if fog_alert == "later" and fog_item.get("onset"):
            hour = fog_item["onset"].hour
            label = "утром" if 8 <= hour < 12 else "днём" if 12 <= hour < 18 else "вечером" if hour >= 18 else "ночью"
            fog_p = fog_p if label in fog_p else [*fog_p, label]
        if current_precipitation:  # осадки идут сейчас — значок по текущему коду
            icon = weather.weather_icon(current_code, tmax, 100, display_wind_ms)
        elif fog_now:  # туман сейчас: облачность в тумане бывает низкой — иначе выходило «ясно»
            icon = weather.FOG_ICON
        else:
            icon = weather.weather_icon(code, tmax, rain, display_wind_ms, rain_mm, clouds)
            if fog_p and fog_p[0] == _weather_period().lower() and icon not in weather.PRECIPITATION_ICONS:
                icon = weather.FOG_ICON  # туман по прогнозу в текущую часть дня — тучей
        if len(rain_p) > 1:
            rain_when = ", ".join(rain_p[:-1]) + " и " + rain_p[-1]
        else:
            rain_when = "".join(rain_p)
        period = _weather_period()
        weather_icon = weather.evening_icon(icon, period)  # вечером и ночью — без солнца: ☁️
        if current_precipitation:
            rain_part = current_precipitation
            if rain_when:
                rain_part += f", {rain_when}"
        elif weather._rain_real(rain, rain_mm):
            rain_part = f"дождь {rain_when}".rstrip()
        else:
            rain_part = ""
        wind_part = _day_wind_text(display_wind_ms)
        # «облачно, до +2° · ветер до 7 м/с»: сначала небо, затем температура; после «·» — со строчной.
        # С дождём — он главный: «дождь днём, до +8° · ветер до 9 м/с».
        fog_when = ", ".join(fog_p[:-1]) + " и " + fog_p[-1] if len(fog_p) > 1 else "".join(fog_p)
        lead = rain_part or ("туман сейчас" if fog_now else f"туман {fog_when}" if fog_p
                             else weather.sky_word(clouds, code, period))
        weather_line = f"{lead[:1].lower()}{lead[1:]}, до {tmax:+.0f}° · {wind_part}"
        if fog_alert and fog_item:  # официальное предупреждение — коротко: «· жёлтый код KNMI»
            weather_line += f" · {fog_item.get('level_ru') or 'жёлтый'} код KNMI"
        air_note = _air_note(s, datetime.now(TZ).date()) if on("air") else ""
        if air_note:  # воздух — только очень плохой, хвостом погоды: «… · очень плохой воздух»
            weather_line += f" · {air_note}"
        import vacation
        local = vacation.local_tz(cid)  # в отпуске — часовой пояс места поездки, не Амстердама
        golden = (sun.evening_golden_range(s.get("lat"), s.get("lon"), datetime.now(local).date(), local)
                  if on("golden") else "")
        if golden:  # «· золотой час с 15:50 по 16:40, синий до 17:05»
            blue = sun.evening_blue_end(s.get("lat"), s.get("lon"), datetime.now(local).date(), local)
            weather_line += f" · золотой час {golden}" + (f", синий до {blue}" if blue else "")
        # Полный прогноз дня — под сводкой вместо отдельного экрана: восход/ощущения и строки по частям суток.
        now_dt = datetime.now(config.TZ)
        raw_periods = weather.forecast_periods(data, now_dt)
        fog_mark = weather.mark_fog(raw_periods, data.get("current") or {}, s, now_dt, (fog_alert, fog_item))
        feels = weather.feels_text(raw_periods)
        outlook_txt = weather.day_outlook(raw_periods)
        feels = f"{feels}, {outlook_txt}" if feels and outlook_txt else feels
        sunrise_line = weather._daylight_line(
            weather._clock((d.get("sunrise") or [""])[0], local),
            weather._clock((d.get("sunset") or [""])[0], local),
        )
        if feels:
            sunrise_line = f"{feels} · {sunrise_line[:1].lower()}{sunrise_line[1:]}" if sunrise_line else feels
        if sunrise_line:
            forecast_lines.append({"line": sunrise_line})
        for p in raw_periods:
            wet = weather._rain_real(p["rain"], p["rain_mm"])
            icon, _sp, label = weather.period_title(p).partition(" ")
            parts = [weather.degrees(p["tmax"]), f"ветер {weather._speed_range(p['winds'])} м/с"]
            if wet:
                parts.append(f"дождь {p['rain']:.0f}%")
            if wet and p.get("tmin", p["tmax"]) <= 0:
                parts.append("гололёд")
            if p.get("fog"):
                parts.append(weather.fog_text(p))
                if fog_mark.get("label") == p["label"]:
                    parts.append(f"{fog_mark.get('level', 'жёлтый')} код KNMI")
            forecast_lines.append({"icon": icon, "label": label, "value": " · ".join(parts)})
    else:
        rain = 0
        rain_mm = None
        tmax = None
        response = getattr(weather_error, "response", None)
        status = getattr(response, "status_code", None)
        weather_icon = "☁️"
        if isinstance(weather_error, _BlockOff):
            weather_line = ""  # блок «Погода» выключен в Настройках
        elif isinstance(weather_error, weather.WeatherDailyLimitExceeded) or status == 429:
            weather_line = weather.WEATHER_LIMIT_FALLBACK
        else:
            weather_line = "Погода сейчас недоступна — остальная сводка всё равно готова."

    now = datetime.now(TZ)
    weekday_name = _WEEKDAY_SHORT[now.weekday()]
    learning_enabled = store.learning_is_enabled(cid)
    trip = _vacation_blocks(cid)
    word_title = "Фраза дня"
    if trip.get("word"):  # в отпуске — фраза путешественника на языке страны поездки
        word_line, word_lang = (trip["word"], "") if on("word") else ("", "")
    else:
        word_line, word_lang = _word_of_day(cid) if learning_enabled and on("word") else ("", "")
    movie_rebus = {} if learning_enabled or trip.get("word") or not on("word") \
        else _movie_rebus_of_day(now.date())
    header = f"{weekday_name}, {now.day} {_MONTHS[now.month-1]}"
    quote = _daily_literary_quote(cid) if on("quote") else {}
    # В отпуске премьеры дня (новый альбом, кино) нет — сводка о поездке.
    premiere = _premiere_of_day(cid) if on("premiere") and not trip else None
    if premiere:  # показанное в «Моём дне» статья «Премьеры» следующих недель не повторит
        import leisure_hub
        leisure_hub.mark_premieres_shown(cid, [(premiere.get("kind"), premiere)], now.date())
    # Из соседних разделов — по строке: ближайшее событие недели и статья (Досуг); образа и блюда в сводке нет.
    holidays = _holidays(s, cid) if on("holidays") else []
    event = _event_of_day(cid, now.date(), holidays) if on("leisure") else None
    holidays, event = _city_today(holidays, event, s.get("city", ""), cid, now.date().isoformat())  # одно, по очереди
    city_fact = _city_fact(s, now.date()) if on("city") and not trip else ""
    bike = _bike_today(data, now) if on("bike") and not trip else ""
    sky_lines = _sky_tonight(cid, s, data) if on("sky") else []
    air = _air_line(s, now.date()) if on("air") else None
    fields = dict(
        header=header,
        city=s.get("city", ""),
        country=s.get("country", ""),
        flag=(
            util.flag_from_cc(s.get("cc", ""))
            or util.flag_from_cc(str(s.get("country", "")).upper())
            or util.country_flag(s.get("country", ""))
        ),
        weather_icon=weather_icon,
        weather_line=weather_line if not forecast_lines else "",
        forecast_lines=forecast_lines,
        air=air,
        word_line=word_line,
        word_lang=word_lang,
        word_title=word_title,
        movie_rebus=movie_rebus,
        quote_text=_clip_quote(quote.get("quote", "")),
        quote_author=quote.get("src", ""),
        rail_works=_rail_works(cid) if on("rail") else [],
        holidays=holidays,
        vacation=trip,
        premiere=premiere,
        event=event,
        city_fact=city_fact,
        bike=bike,
        sky=sky_lines,
    )
    if generation == _day_generation.get(str(cid), 0):  # сменили город посреди сборки — старые поля не нужны и сайту
        _day_fields[str(cid)] = {"date": now.date().isoformat(), "fields": fields,
                                 "hourly": (data or {}).get("hourly") or {}, "daily": (data or {}).get("daily") or {}}
    msg = myday_ui.day_summary(**fields)
    text = msg.text
    # weather-грейдер: предупреждение в логи, если в сводке упомянут зонт без дождя
    _, _uw = verify.grade_umbrella(
        text,
        weather._rain_real(rain, rain_mm)
        or current_code in weather.RAIN_WEATHER_CODES,
    )
    for w in _uw:
        _log.warning("[verify] weather: %s", w)
    return text, msg.entities

async def send_plany(bot, cid, force=False, status=None, reply_markup=None):
    """Собирает и отправляет сводку «Мой день». При inline-действии статус
    остаётся кнопкой под исходным экраном, а готовая сводка приходит отдельно.
    reply_markup — свои кнопки (утренняя рассылка в отпуске: «Настроить уведомления | Главная»)."""
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    cache = None if force else _load_day_cache(cid, today, fresh_weather=True)
    stale = cache is None
    if stale:
        if status is None:
            try:
                await bot.send_chat_action(chat_id=cid, action="typing")
            except Exception:
                _log.debug("send_plany: ignored error", exc_info=True)
        # Сводка за сегодня уже есть, но погода в ней старая: ждём пересборку не дольше _REBUILD_WAIT, иначе —
        # сохранённая сводка сразу, а пересборка доделывается фоном и сама обновляет кэш.
        fallback = None if force else _load_day_cache(cid, today, any_age=True)
        build = asyncio.ensure_future(_rebuild_day_cache(cid, today, force))
        try:
            if fallback is not None:
                cache = await asyncio.wait_for(asyncio.shield(build), _REBUILD_WAIT)
            elif status is not None:  # кнопка: сводки нет совсем — ждём не дольше _BUILD_WAIT
                cache = await asyncio.wait_for(asyncio.shield(build), _BUILD_WAIT)
            else:
                cache = await build
        except asyncio.TimeoutError:
            _log.info("myday: build slower than limit, saved summary or later cid=%s", cid)
            _PENDING_REBUILDS.add(build)
            build.add_done_callback(_rebuild_done)
            if fallback is None:  # сохранённой нет — честно «ещё собирается», сборка доделывается фоном
                msg = myday_ui.still_building("☀️ Мой день", "Сводка дня")
                await status.replace(msg.text, entities=msg.entities,
                                     reply_markup=InlineKeyboardMarkup([nav_row("m_menu")[-1:]]))
                return
            cache = fallback
        except Exception as e:
            if fallback is None:
                await verify.safe_error(bot, cid, e, back="m_myday"); return
            cache = fallback
    cached = cache
    if status is not None:
        await status.replace(
            cached["text"], entities=cached.get("entities"), reply_markup=_day_menu_kb(cid),
        )
        return
    await bot.send_message(
        chat_id=cid, text=cached["text"], entities=cached.get("entities"),
        reply_markup=reply_markup or _day_menu_kb(cid),
    )


_REBUILD_WAIT = 4  # сек: открытие «Моего дня» со старой сводкой — пересборку ждём не дольше, потом показываем сохранённую
_BUILD_WAIT = 30  # сек: сводки за сегодня нет совсем — кнопка ждёт сборку не дольше, потом «ещё собирается»
_PENDING_REBUILDS = set()  # пересборки, доделывающиеся фоном (ссылка, чтобы задачу не собрал сборщик)
_REFRESH_AGE = 20 * 60  # фоновый подогрев днём: сводка старше — пересобрать
_REFRESH_HOURS = ((6, 30), (23, 0))  # подогрев только днём


async def _rebuild_day_cache(cid, today, force=False):
    """Собирает и сохраняет сводку. Сброс посреди сборки (сменили город, блоки, вещи) — собранное устарело: собираем ещё
    раз; сбросили снова — показываем, но не сохраняем."""
    import time as _time
    for _attempt in range(2):
        generation = _day_generation.get(str(cid), 0)
        text, entities = await asyncio.to_thread(_build_day_text, cid)
        if generation == _day_generation.get(str(cid), 0):
            return _save_day_cache(cid, today, text, entities, _time.time())
    return {"text": text, "entities": entities}


def _rebuild_done(task):
    _PENDING_REBUILDS.discard(task)
    if not task.cancelled() and task.exception() is not None:
        _log.warning("myday: background rebuild failed", exc_info=task.exception())


async def refresh_day_cache(cid, now=None):
    """Подогрев днём (каждые 20 минут, bot.job_warm_myday): только сводка, без событий и статистики города —
    открытие «Моего дня» берёт свежий кэш сразу. Свежая — ничего; сбой — прежний кэш остаётся."""
    import time as _time
    now = now or datetime.now(TZ)
    if not _REFRESH_HOURS[0] <= (now.hour, now.minute) < _REFRESH_HOURS[1]:
        return False
    today = now.strftime("%Y-%m-%d")
    cached = _load_day_cache(cid, today)
    if cached is not None and _time.time() - float(cached.get("ts") or 0) < _REFRESH_AGE:
        return False
    started = _time.monotonic()
    await _warm_extras(cid)  # кэши Kp и цен на 12 ч: сеть — только когда они истекли
    try:
        await _rebuild_day_cache(cid, today)
    except Exception:
        _log.warning("myday warm: refresh failed cid=%s", cid, exc_info=True)
        return False
    _log.info("myday warm: built in %.1fs cid=%s", _time.monotonic() - started, cid)
    return True


_SOURCE_WAIT = 20  # сек: источник сводки (события, город в цифрах) при сборке ждём не дольше


async def warm_day_cache(cid, bot=None, force=False):
    """Фоново собирает «Мой день» один раз и сохраняет переживающий рестарт кэш; force — «Запустить сборку» в
    админке: события, город в цифрах и текущая погода — заново, мимо кэшей."""
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    try:
        import local_events
        # Местные события города — раз в неделю (кэш), до сборки сводки; не ждём дольше _SOURCE_WAIT — иначе
        # «Запустить сборку» висела на поиске событий: не успели — прежние события, свежие — к следующему разу.
        await asyncio.wait_for(asyncio.to_thread(local_events.events, cid, True, force), _SOURCE_WAIT)
    except Exception:
        _log.warning("myday warm: local events failed cid=%s", cid, exc_info=True)
    try:
        import air_quality  # воздух и пыльца на сегодня — в кэш (час), сводка сеть не ждёт
        place = store.get_settings(cid) or {}
        await asyncio.wait_for(asyncio.to_thread(air_quality.fetch, place.get("lat"), place.get("lon")), _SOURCE_WAIT)
    except Exception:
        _log.warning("myday warm: air quality failed cid=%s", cid, exc_info=True)
    try:
        import cbs
        place = store.get_settings(cid) or {}
        if str(place.get("cc") or "").upper() == "NL":  # город в цифрах — раз в месяц (кэш)
            await asyncio.wait_for(asyncio.to_thread(cbs.facts, place.get("city"), True, force), _SOURCE_WAIT)
    except Exception:
        _log.warning("myday warm: cbs failed cid=%s", cid, exc_info=True)
    try:
        import city_stats
        place = store.get_settings(cid) or {}
        if str(place.get("cc") or "").upper() == "NL":  # стоимость жизни, Европа, экономика, воздух — раз в неделю
            await asyncio.wait_for(asyncio.to_thread(city_stats.facts, place.get("city"), place.get("cc"),
                                                     place.get("lat"), place.get("lon"), True, force), _SOURCE_WAIT)
    except Exception:
        _log.warning("myday warm: city stats failed cid=%s", cid, exc_info=True)
    await _warm_extras(cid)
    cached = _load_day_cache(cid, today)
    if cached is not None and not force:
        return True
    await _rebuild_day_cache(cid, today)
    return True
