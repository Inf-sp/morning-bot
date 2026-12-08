"""Музыкальные рекомендации и управление любимыми артистами."""

import asyncio
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import config
import settings
import store
from ui import leisure as leisure_ui
from leisure_collection import plain_label
from ui.navigation import nav_row
import rich_delivery

_log = logging.getLogger(__name__)
_BACKGROUND_TASKS = set()


_MUSIC_GENRES = [
    ("indie", "Инди", "инди-поп или инди-рок"),
    ("pop", "Поп", "современный поп"),
    ("electronic", "Электроника", "электронная музыка"),
    ("rnb", "R&B", "R&B или соул"),
    ("rock", "Рок", "рок"),
    ("hiphop", "Хип-хоп", "хип-хоп"),
]
_MUSIC_STYLE_KEY = "music_styles"


def favorite_artist_genre(cid, artist):
    """Возвращает подтверждённый локальный жанр без выдуманного «Без жанра»."""
    normalized = str(artist or "").strip().casefold()
    for key, candidates in _LOCAL_ARTIST_FALLBACKS.items():
        if any(str(item.get("artist") or "").strip().casefold() == normalized for item in candidates):
            return next((label for genre, label, _prompt in _MUSIC_GENRES if genre == key), "Другие артисты")
    return "Другие артисты"


def group_favorite_artist_items(cid, items):
    order = {label: index for index, (_key, label, _prompt) in enumerate(_MUSIC_GENRES)}
    # Артисты без жанра — первыми и без заголовка группы, чтобы не казались частью последнего жанра.
    order["Другие артисты"] = -1
    return sorted(
        list(items or []),
        key=lambda item: (
            order.get(favorite_artist_genre(cid, item[1]), len(order)),
            str(item[1] or "").casefold(),
        ),
    )


# Последний резерв, когда все AI-провайдеры временно недоступны. Это реальные,
# достаточно известные артисты с существующими треками; выбор всё равно исключает
# уже знакомых, любимых, отклонённых и недавно показанных.
_LITTLE_SIMZ = {
    "artist": "Little Simz", "style": "британский хип-хоп",
    "desc": "Плотный, умный рэп на фоне оркестровых струнных, соула и джаза. Little Simz читает быстро и точно, "
            "но без показной агрессии — её песни больше похожи на честный разговор с собой.",
    "tracks": ["Introvert - кинематографичный, с оркестром и хором",
               "Woman - мягкий соул-грув, ода женщинам",
               "Gorilla - жёстче и веселее, на фанковом бите"],
    "fact": "Альбом «Sometimes I Might Be Introvert» получил Mercury Prize в 2022 году.",
}
_LOCAL_ARTIST_FALLBACKS = {
    "indie": [
        {"artist": "Big Thief", "style": "инди-фолк",
         "desc": "Песни Big Thief звучат так, будто их записали в одной комнате с первого дубля: тихие гитары, "
                 "шорох и голос Adrianne Lenker, который ломается на самых важных словах. Через минуту та же "
                 "песня может взорваться шумом и перегрузом.",
         "tracks": ["Masterpiece - тёплый гитарный инди-рок о памяти и близких",
                    "Not - то же напряжение, разогнанное до гитарного шторма",
                    "Simulation Swarm - тихий фолк с почти колыбельной мелодией"],
         "fact": "Альбом «Dragon New Warm Mountain I Believe in You» (2022) номинировали на «Грэмми» "
                 "как лучший альтернативный альбом."},
        {"artist": "Alvvays", "style": "дрим-поп",
         "desc": "Звонкие гитары в духе джэнгл-попа 80-х, лёгкий шум плёнки и чистый голос Molly Rankin поверх "
                 "него. Меланхоличные истории о неудачной любви звучат у них солнечно и почти беззаботно.",
         "tracks": ["Archie, Marry Me - солнечный хит с припевом, который хочется петь",
                    "Dreams Tonite - медленнее и мечтательнее, синты вместо напора",
                    "Belinda Says - нарастает от шёпота до шумной кульминации"],
         "fact": "Альбом «Blue Rev» (2022) номинировали на «Грэмми» как лучший альтернативный альбом."},
    ],
    "pop": [
        {"artist": "Caroline Polachek", "style": "арт-поп",
         "desc": "Поп, в котором голос делает невероятные кульбиты: от шёпота до почти оперных высот за одну фразу. "
                 "Под ним — блестящая электроника, волынки, фламенко-гитары и много воздуха, так что каждая песня "
                 "звучит как маленький фильм.",
         "tracks": ["So Hot You're Hurting My Feelings - лёгкий, почти танцевальный поп-хит",
                    "Bunny Is a Rider - минималистичнее и холоднее, на упругом басе",
                    "Welcome to My Island - громкий и театральный, с криком в начале"],
         "fact": "До сольной карьеры была вокалисткой и соавтором песен инди-поп-группы Chairlift."},
        {"artist": "Rina Sawayama", "style": "поп",
         "desc": "Нулевые в лучшем смысле: большие поп-припевы, ню-металовые гитары, R&B и клубные биты в одной "
                 "песне. Rina Sawayama поёт о семье, идентичности и потреблении — с юмором и без пафоса.",
         "tracks": ["XS - поп-сатира на тягу к роскоши с внезапными гитарами",
                    "STFU! - самая тяжёлая, почти ню-метал",
                    "This Hell - кантри-поп с весёлым драйвом"],
         "fact": "После её кампании BRIT Awards и Mercury Prize в 2021 году изменили правила и стали допускать "
                 "артистов без британского гражданства, давно живущих в UK."},
    ],
    "electronic": [
        {"artist": "Fred again..", "style": "хаус",
         "desc": "Музыка из голосовых сообщений, обрывков видео и случайно подслушанных фраз, собранная в "
                 "эйфорические хаус-треки. Она одновременно танцевальная и очень личная — будто чужой дневник под бит.",
         "tracks": ["Marea (We've Lost Dancing) - эйфорический хаус с голосом The Blessed Madonna",
                    "Delilah (pull me out of this) - драматичнее, на сэмпле Delilah Montagu",
                    "Jungle - жёстче и быстрее, почти рейв"],
         "fact": "В 2020 году получил BRIT Award как продюсер года — ещё до выхода первого сольного альбома."},
        {"artist": "Bicep", "style": "клубная электроника",
         "desc": "Тёплые синтезаторы, рейвовые брейкбиты и ностальгия по клубам 90-х. Треки раскручиваются "
                 "медленно, но к середине накрывают волной — под неё одинаково хорошо и танцевать, и ехать ночью "
                 "по трассе.",
         "tracks": ["Glue - медленный и щемящий гимн ностальгии по рейвам",
                    "Atlas - быстрее и светлее, с вокальным сэмплом",
                    "Apricots - мягче, на сэмплах старых хоровых записей"],
         "fact": "Начинали с музыкального блога Feel My Bicep, который потом вырос в их лейбл и клубные вечеринки."},
    ],
    "rnb": [
        {"artist": "Kelela", "style": "альтернативный R&B",
         "desc": "R&B, растворённый в клубной электронике: мягкий высокий голос плывёт над холодными синтами и "
                 "ломаными битами. Музыка звучит интимно и при этом футуристично — как поздний вечер в пустом городе.",
         "tracks": ["LMK - самый лёгкий и ироничный, почти поп",
                    "Rewind - быстрее, с клубным битом и нервным пульсом",
                    "Washed Away - почти без бита, медленный эмбиент"],
         "fact": "Дебютный альбом «Take Me Apart» (2017) вышел на британском лейбле Warp."},
        {"artist": "Jorja Smith", "style": "неосоул",
         "desc": "Тёплый низкий голос и сдержанный грув: Jorja Smith поёт негромко, но каждая фраза звучит как "
                 "признание. Под ней — джазовые аккорды, лёгкий гэридж и много пространства.",
         "tracks": ["Blue Lights - тихая песня под фортепиано о полицейских сиренах",
                    "Be Honest - солнечнее: афробит-ритм и дуэт с Burna Boy",
                    "Little Things - танцевальная, на быстром гэридж-бите"],
         "fact": "В 2019 году получила BRIT Award как лучшая британская исполнительница."},
    ],
    "rock": [
        {"artist": "Fontaines D.C.", "style": "пост-панк",
         "desc": "Дублинский пост-панк с шершавыми гитарами и вокалом Grian Chatten, который скорее читает стихи, "
                 "чем поёт. Песни звучат мрачно и упрямо, но в последних альбомах прорывается почти стадионная "
                 "мелодичность.",
         "tracks": ["Boys in the Better Land - быстрый и злой, как концерт в маленьком клубе",
                    "A Hero's Death - мантра «Life ain't always empty» на одном риффе",
                    "Starburster - тревожный, с одышкой и хип-хоп-битом"],
         "fact": "Альбом «A Hero's Death» (2020) номинировали на «Грэмми» как лучший рок-альбом."},
        {"artist": "Wolf Alice", "style": "альтернативный рок",
         "desc": "Группа, которая не сидит в одном жанре: шугейз-туман, гранжевый напор и почти поп-баллады "
                 "уживаются на одной пластинке. Голос Ellie Rowsell легко переходит от шёпота к крику.",
         "tracks": ["Don't Delete the Kisses - мечтательный синти-поп с проговорённым куплетом",
                    "Yuk Foo - две минуты чистой панк-ярости",
                    "The Last Man on Earth - фортепианная баллада с большим финалом"],
         "fact": "Альбом «Visions of a Life» получил Mercury Prize в 2018 году."},
    ],
    "hiphop": [
        dict(_LITTLE_SIMZ),
        {"artist": "Noname", "style": "джазовый рэп",
         "desc": "Рэп, который звучит как поэзия на джазовом концерте: тихая подача, живые клавишные и ироничные "
                 "строки о больших темах. Noname почти не повышает голос — сила в том, что она говорит.",
         "tracks": ["Diddy Bop - солнечный, с детскими воспоминаниями о Чикаго",
                    "Song 31 - упругий бас и острее по смыслу",
                    "Rainforest - медленный грув в духе неосоула"],
         "fact": "Дебютный микстейп «Telefone» (2016) выпустила самостоятельно, без лейбла."},
    ],
    "default": [
        {"artist": "FKA twigs", "style": "арт-поп",
         "desc": "Хрупкий высокий голос, ломаные электронные биты и много тишины между звуками. Её песни бывают "
                 "одновременно чувственными и пугающими — R&B, разобранный на детали и собранный заново.",
         "tracks": ["Two Weeks - самый тёплый и чувственный хит",
                    "cellophane - почти только голос и фортепиано",
                    "Eusexua - быстрее, в духе ночного техно"],
         "fact": "Дебютный альбом «LP1» (2014) номинировали на Mercury Prize."},
        {"artist": "Khruangbin", "style": "психоделический фанк",
         "desc": "Неспешная гитара с восточными ладами, упругий бас и барабаны, которые никуда не торопятся. Почти "
                 "без слов — музыка для долгой дороги, жаркого вечера или фона, к которому всё время возвращаешься.",
         "tracks": ["Time (You and I) - лёгкое диско для медленного танца",
                    "Maria También - быстрее и острее, на восточном риффе",
                    "Texas Sun - соул-баллада с голосом Leon Bridges"],
         "fact": "Название группы — тайское слово «самолёт»: на их звук сильно повлияли тайский фанк и рок 60–70-х."},
        dict(_LITTLE_SIMZ),
    ],
}


def _add_unique(key, cid, value):
    value = plain_label(value)
    items = store.get_list(key, cid)
    if value and value.lower() not in {_item_text(item).lower() for item in items}:
        store.set_list(key, cid, [*items, value])


def _kick_off_new_artist_concert_check(cid, artist_names):
    """Сразу проверяет нового артиста через обычную концертную цепочку."""
    import leisure_concerts
    s = store.get_settings(cid)
    cc = (s.get("cc") or "NL").upper()
    cname = s.get("country") or "твоя страна"

    async def _run():
        for name in artist_names:
            try:
                await leisure_concerts.refresh_new_artist_concerts(cid, name, cc, cname)
            except Exception as e:
                _log.warning("new artist concert check failed for %r: %r", name, e)

    # Держим ссылку: иначе event loop хранит только weakref и задача может быть собрана GC.
    task = asyncio.create_task(_run())
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


def _favorite_artist_style_labels(cid):
    selected = set(_music_styles(cid))
    return [label for key, label, _prompt_name in _MUSIC_GENRES if key in selected]


def _favorite_artist_added_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Добавить ещё", callback_data="as_loveadd_artists")],
        [InlineKeyboardButton("🎚️ Настроить досуг", callback_data="artist_favorites")],
        nav_row("lz_prem_music"),
    ])


async def send_favorite_artists_added_card(bot, cid, artists):
    """Показывает результат ручного добавления, не подменяя его списком."""
    artists = [str(artist or "").strip() for artist in artists or [] if str(artist or "").strip()]
    if not artists:
        return
    if len(artists) == 1:
        msg = leisure_ui.favorite_artist_added_card(artists[0], _favorite_artist_style_labels(cid))
    else:
        msg = leisure_ui.favorite_artists_added_card(artists, _favorite_artist_style_labels(cid))
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities,
                           reply_markup=_favorite_artist_added_kb())


def _music_styles(cid):
    selected = settings.get(cid, _MUSIC_STYLE_KEY, [])
    if not isinstance(selected, list):
        return []
    valid = {key for key, _label, _prompt_name in _MUSIC_GENRES}
    return [key for key in selected if key in valid]


def _music_preferences_kb(cid):
    selected = set(_music_styles(cid))
    buttons = [
        InlineKeyboardButton(("✅ " if key in selected else "⬜ ") + label,
                             callback_data=f"music_style_{key}")
        for key, label, _prompt_name in _MUSIC_GENRES
    ]
    rows = [[button] for button in buttons]
    rows.append(nav_row("artist_favorites"))
    return InlineKeyboardMarkup(rows)


async def send_music_preferences(bot, cid, q=None):
    text = "🎧 Музыка\n\nВыбери хотя бы один стиль — рекомендации будут только из отмеченных жанров."
    kb = _music_preferences_kb(cid)
    await rich_delivery.show(bot, cid, text, reply_markup=kb, query=q)


async def toggle_music_style(bot, cid, style_key, q=None):
    valid = {key for key, _label, _prompt_name in _MUSIC_GENRES}
    if style_key not in valid:
        return
    selected = _music_styles(cid)
    if style_key in selected:
        selected.remove(style_key)
    else:
        selected.append(style_key)
    settings.set_(cid, _MUSIC_STYLE_KEY, selected)
    await send_music_preferences(bot, cid, q)

def _item_text(item):
    """Текст элемента списка: элемент может быть строкой или {"id":..., "value": строка}
    (после захода в удаление, см. store.ensure_list_ids_via)."""
    if isinstance(item, dict):
        return str(item.get("value", "")).strip()
    return str(item or "").strip()


def _ensure_artists(cid):
    """Единая нормализация списка артистов для музыкальных рекомендаций."""
    return [_item_text(item) for item in store.get_list(config.FAVORITE_ARTISTS_KEY, cid)
            if _item_text(item)]


# Совсем безвестных отсеиваем, остальных ранжируем: жёсткий порог в 30 тыс. отсекал Overmono, Kelela, Alvvays —
# у британской и европейской сцены на Deezer (аудитория — Франция, Бразилия) поклонников немного.


# Описание из Википедии — до 4 запросов с паузами MusicBrainz и Wikidata; не дождались — берём следующего
# кандидата, а поток дописывает кэш, и в следующий раз описание есть сразу.




async def _with_country(data):
    """Жанр (ключ стиля из подбора → «Инди»), страна артиста и годы группы из MusicBrainz (один запрос);
    нет данных — без них."""
    labels = {key: label for key, label, _prompt in _MUSIC_GENRES}
    data = {**data, "genre_label": data.get("genre_label") or labels.get(str(data.get("genre") or "").casefold(), "")}
    need_country, need_years = data.get("country_label") is None, data.get("years") is None
    need_photo = data.get("photo") is None
    if not (need_country or need_years or need_photo):
        return data
    import countries
    artist = data.get("artist", "")

    def lookup():
        return (countries.artist_label(artist) if need_country else data["country_label"],
                countries.artist_years(artist) if need_years else data["years"],
                countries.artist_photo(artist) if need_photo else data["photo"])

    try:
        label, years, photo = await asyncio.wait_for(asyncio.to_thread(lookup), 6)
    except Exception:
        label, years, photo = data.get("country_label") or "", data.get("years") or "", data.get("photo") or ""
    return {**data, "country_label": label, "years": years, "photo": photo}


async def favorite_artist_card(cid, artist):
    """Карточка артиста из «Моих артистов»: как в «Музыке» — флаг, имя, жанр · страна · годы, описание без AI
    и фото сверху; сбой источников — без этих строк. Возвращает (MessageSpec, фото)."""
    import apple_music
    import countries
    artist = str(artist or "").strip()
    genre = favorite_artist_genre(cid, artist)

    async def safe(fn, default):
        # Источник не успел — без его строки; поток доработает и сохранит в кэш к следующему открытию.
        try:
            return await asyncio.wait_for(asyncio.to_thread(fn, artist), _FAVORITE_CARD_WAIT)
        except Exception:
            return default

    desc, tracks, album, tag_genre = await asyncio.gather(
        safe(countries.artist_summary, ""), safe(apple_music.top_tracks, []), safe(countries.artist_latest_album, {}),
        safe(countries.artist_genre, ""))
    data = await _with_country({
        # Жанр — из твоих стилей; нет его там (BTS) — по тегам MusicBrainz («K-pop»).
        "artist": artist, "genre_label": tag_genre if genre == "Другие артисты" else genre, "desc": desc or "",
        # «С чего начать:» — самые популярные треки Deezer со ссылкой на YouTube Music.
        "tracks": [{"title": title, "url": leisure_ui.youtube_music_link(title, artist)} for title in tracks or []],
        "tracks_label": "Хиты:",  # исполнитель уже твой — не «С чего начать»
        "album": album or {},
    })
    return leisure_ui.artist_card(data), data.get("photo") or ""


_FAVORITE_CARD_WAIT = 10  # карточка артиста из «Моей музыки» ждёт источники не дольше


_CAPTION_MAX = 1024  # лимит подписи к фото в Telegram


async def send_photo_card(bot, cid, msg, reply_markup, photo, *, status=None, q=None) -> bool:
    """Карточка артиста обычным фото с подписью (не превью ссылки). Подпись длиннее лимита — фото, под ним текст
    с кнопками. Прежний экран (статус ожидания или нажатое сообщение q) убирается — в чате одна карточка. Фото не
    отправилось — False (вызывающий показывает текстом)."""
    if not str(photo or "").startswith("https://"):
        return False
    try:
        if len(msg.text) <= _CAPTION_MAX:
            await bot.send_photo(chat_id=cid, photo=photo, caption=msg.text, caption_entities=msg.entities,
                                 reply_markup=reply_markup)
        else:
            await bot.send_photo(chat_id=cid, photo=photo)
            await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=reply_markup,
                                   disable_web_page_preview=True)
    except Exception:
        _log.info("artist card: photo not sent cid=%s", cid, exc_info=True)
        return False
    if status is not None:
        try:
            await status.stop(delete=True)
        except Exception:
            _log.debug("artist card: status not stopped", exc_info=True)
    message = getattr(q, "message", None)
    if message is not None:
        try:
            await message.delete()
        except Exception:
            _log.debug("artist card: old message not deleted", exc_info=True)
    return True


async def _deliver_artist_card(bot, cid, msg, reply_markup, *, status=None, photo=""):
    """Карточка артиста: с фото — обычным фото с подписью (send_photo_card); без фото или сбой — текстом через
    статусный сценарий либо новым сообщением."""
    if await send_photo_card(bot, cid, msg, reply_markup, photo, status=status):
        return
    if status is not None:
        await status.replace(msg.text, entities=msg.entities, reply_markup=reply_markup,
                             disable_web_page_preview=True)
        return
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=reply_markup,
                           disable_web_page_preview=True)
