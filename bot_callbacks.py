"""Маршрутизация inline callback-кнопок."""

import asyncio
import logging
from collections.abc import Callable
from typing import NamedTuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import access
import callback_topics
import cleanup
import cooking
import dictionary_tts
import grammar_reference
import home_cache
import learning_dictionary as dictionary
import learning_game
import learning_settings
import learning_router
import leisure_article
import leisure_concerts
import leisure_events
import plan
import restaurants
from ui.navigation import nav_row
import leisure_hub
import leisure_movies
import leisure_music
import menu
import myday
import onboard
import retry_flow
import personal_collections
import settings
import store
import trainer
import util
import vacation
import verify
import language_journal
import style_journal
import wardrobe
import wardrobe_suitcase
import weather
import yearly_tops
from util import ack_loading as _ack
from ui import menu as menu_ui
from ui import leisure as leisure_ui

_log = logging.getLogger(__name__)

def _status_topic(data):
    """Совместимый внутренний вход для статусов ожидания."""
    return callback_topics.status_topic(data)


def _status_stages(data):
    """Фразы ожидания на нажатой кнопке: меняются, пока экран готовится, и говорят, что происходит."""
    topic = _status_topic(data)

    def progress(*texts):
        return tuple(zip((0, 1.5, 3.5, 6), texts))

    if data in ("m_food", "m_food_next", "food_pick") or data.startswith("food_go_"):
        return progress("🍳 Составляю меню...", "🌍 Выбираю кухню дня...", "🥕 Подбираю блюда...", "📝 Пишу меню...")
    if data.startswith("a_recipe_"):
        return progress("📖 Открываю книгу рецептов...", "🥄 Отмеряю ингредиенты...", "🔥 Пишу шаги...",
                        "✨ Добавляю совет шефа...")
    if data.startswith("food_mine"):
        return progress("🥕 Перебираю твои продукты...", "🍳 Придумываю блюдо...", "🧂 Подбираю специи...",
                        "📝 Пишу рецепт...")
    if data == "food_rest":
        return progress("🍽 Ищу лучшие рестораны...", "⭐ Сравниваю оценки гостей...", "📖 Листаю Michelin Guide...",
                        "📰 Верстаю статью...")
    if data.startswith(("as_food", "as_fridge_cook", "food_", "as_recipe")):
        return progress("⏳ Ищу рецепт...", "🥕 Сверяю продукты...", "🍳 Готовлю рецепт...", "📝 Пишу шаги...")
    if data in ("m_wardrobe", "w_look") or data.startswith(("w_lookst_", "w_with_")):
        return progress("👕 Открываю шкаф...", "🌦️ Смотрю на погоду...", "🎨 Подбираю цвета...", "🧩 Собираю образ...")
    if data == "w_style":
        return progress("📰 Листаю модные журналы...", "🧵 Выбираю тренды...", "🛍️ Ищу магазины города...",
                        "📝 Верстаю статью...")
    if data.startswith("w_pack"):
        return progress("🌦️ Смотрю погоду в поездке...", "👕 Перебираю шкаф...", "🧳 Складываю чемодан...",
                        "📝 Готовлю список...")
    if data == "lz_article":
        return progress("🎬 Смотрю премьеры недели...", "📺 Смотрю новые сериалы...", "🎧 Слушаю свежие альбомы...",
                        "📰 Верстаю статью...")
    if data in ("m_leisure", "lz_more", "watch", "read", "listen"):
        return progress("🎬 Смотрю афиши кинотеатров...", "📺 Смотрю новые сериалы...", "🎧 Слушаю свежие альбомы...",
                        "🍿 Собираю досуг...")
    if data == "plan_tomorrow":
        return progress("🌦️ Смотрю погоду на завтра...", "🎉 Проверяю праздники и события...",
                        "🎬 Ищу премьеры...", "🗓️ Собираю план...")
    if data == "lz_ev":
        return progress("🎫 Проверяю афиши...", "🎪 Ищу фестивали и выставки...", "🎉 Смотрю праздники...",
                        "🎬 Собираю премьеры...")
    if data in ("lz_reads", "lz_read_next"):
        return progress("📰 Листаю журналы...", "🔭 Ищу интересное о науке...", "🎨 Смотрю дизайн и фото...",
                        "📝 Пишу анонсы...")
    if data.startswith(("lz_reads_", "lz_rdone_")):  # «Ещё статья»
        return progress("📰 Загружаю статью...", "🖼️ Загружаю обложку...", "📝 Готовлю анонс...", "✨ Почти готово...")
    if data == "lz_concerts" or data.startswith(("a_concerts", "concerts_")):
        return progress("🎫 Проверяю афиши...", "🎸 Ищу твоих артистов...", "🏟️ Смотрю площадки рядом...",
                        "📝 Собираю концерты...")
    if data.startswith(("movie_", "a_watch", "mfi:", "m_movie", "tv_")):
        return progress("🎬 Перебираю фильмы...", "🍿 Сверяю с твоим вкусом...", "⭐ Смотрю оценки...",
                        "🎞️ Ищу трейлер...")
    if data.startswith(("music_", "listen", "a_listen", "artist_")):
        return progress("🎧 Слушаю новинки...", "🎸 Ищу похожих артистов...", "🎵 Подбираю треки...",
                        "📝 Готовлю карточку...")
    if data.startswith(("game", "a_game")):
        return progress("🕵️ Ищу загадку...", "📖 Пишу описание...", "🧩 Прячу подсказки...", "🔎 Проверяю ответ...")
    if data.startswith("a_dictchoice_"):  # перевод выбран — карточка встанет на место уточнения
        return progress("✨ Собираю карточку...", "🔤 Проверяю форму...", "🧩 Подбираю пример...", "📝 Почти готово...")
    if data.startswith(("a_dict", "word_", "gr_a_")):  # gr_a_ — слово из справочника «Грамматика» в словарь
        return progress("📖 Ищу слово...", "🔤 Проверяю форму...", "🗂️ Раскладываю по темам...", "📝 Готовлю карточку...")
    if data.startswith(("a_train", "a_cards_", "a_tr_", "ex_", "again_tr_", "vac_train")):
        return progress("🧠 Ищу задание...", "📚 Подбираю слова...", "🎯 Готовлю упражнение...", "✨ Почти готово...")
    if data in ("m_learn",) or topic == "learning":
        return progress("🧠 Открываю урок...", "📖 Выбираю тему дня...", "✍️ Пишу пример...", "✨ Почти готово...")
    if data in ("a_plany", "m_myday", "weather_myday"):
        return progress("☀️ Смотрю на погоду...", "🚆 Проверяю поезда...", "💭 Ищу цитату...", "📝 Собираю «Мой день»...")
    if data in ("a_w_full", "a_w_week") or data.startswith("weather"):
        return progress("🌦️ Смотрю прогноз...", "🌡️ Сверяю температуру...", "💨 Проверяю ветер...",
                        "📝 Готовлю прогноз...")
    if data.startswith("adm_"):
        return progress("🛠️ Проверяю систему...", "📊 Собираю данные...", "📝 Готовлю отчёт...", "✨ Почти готово...")
    if data.startswith("set_"):
        return progress("🎚️ Открываю настройки...", "🔍 Проверяю данные...", "📝 Собираю настройки...", "✨ Почти готово...")
    if data.startswith("as_"):  # свои списки: фильмотека, музыка, экспорт
        return progress("📂 Открываю список...", "🔍 Проверяю данные...", "📝 Собираю список...", "✨ Почти готово...")
    if topic == "wardrobe":
        return progress("👕 Открываю шкаф...", "🔍 Ищу вещи...", "🧩 Раскладываю вещи...", "✨ Почти готово...")
    if topic == "food":
        return progress("🍳 Заглядываю на кухню...", "🥕 Сверяю продукты...", "📝 Пишу меню...", "✨ Почти готово...")
    if topic == "leisure":
        return progress("✨ Ищу рекомендацию...", "🎯 Учитываю предпочтения...", "📝 Готовлю карточку...",
                        "🍿 Почти готово...")
    return progress("⏳ Готовлю ответ...", "🔍 Проверяю данные...", "📝 Собираю ответ...", "✨ Почти готово...")


_WAITING_AFTER = 0.7  # быстрый экран — без мигания; дольше — зелёная плашка ожидания на нажатой кнопке


def _edits_of(q):
    """Счётчик правок нажатого сообщения — до запуска обработчика (база для плашки ожидания)."""
    import telegram_runtime
    message = getattr(q, "message", None)
    if message is None or getattr(message, "message_id", None) is None:
        return 0
    return telegram_runtime.message_edits(message.chat_id, message.message_id)


async def _run_with_waiting(q, data, task, status_used, base=None):
    """Отложенный индикатор для любой кнопки: если ответ не готов за _WAITING_AFTER и у сценария нет
    своего статуса, на нажатой кнопке появляются меняющиеся фразы ожидания. Как только обработчик сам
    изменил сообщение (новый экран), индикатор останавливается и прежние кнопки не возвращает.
    base — счётчик правок до запуска обработчика: экран сменился ещё до 0,7 с — плашку не ставим."""
    import telegram_runtime
    done, _pending = await asyncio.wait({task}, timeout=_WAITING_AFTER)
    message = getattr(q, "message", None)
    if done or status_used() or data == "noop" or message is None:
        return await task
    chat_id, message_id = message.chat_id, message.message_id
    now = telegram_runtime.message_edits(chat_id, message_id)
    if base is not None and now != base:
        return await task  # обработчик уже показал свой экран или свою плашку
    base, own = now, 0
    original = message.reply_markup
    loop = asyncio.get_running_loop()
    started = loop.time()
    try:
        for delay, text in _status_stages(data):
            wait = delay - (loop.time() - started)
            if wait > 0:
                await asyncio.wait({task}, timeout=wait)
            if task.done() or status_used() or telegram_runtime.message_edits(chat_id, message_id) != base + own:
                break
            try:
                await message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton(text, callback_data="noop")]]))
                own += 1
            except Exception:
                break
        return await task
    finally:
        # Обработчик не трогал сообщение (прислал ответ отдельно) — возвращаем прежние кнопки.
        if own and telegram_runtime.message_edits(chat_id, message_id) == base + own:
            try:
                await message.edit_reply_markup(reply_markup=original)
            except Exception:
                _log.debug("waiting indicator: markup restore failed data=%s", data, exc_info=True)
        elif own:
            # Обработчик правил сообщение, но запрос плашки мог дойти до Telegram позже его правки и затереть новые
            # кнопки (листание статьи) — ставим кнопки обработчика ещё раз; совпали — «not modified», это норма.
            edited, markup = telegram_runtime.last_markup(chat_id, message_id)
            if edited:
                try:
                    await message.edit_reply_markup(reply_markup=markup)
                except Exception:
                    _log.debug("waiting indicator: handler markup reapply skipped data=%s", data, exc_info=True)


def _wardrobe_management():
    import wardrobe_management
    return wardrobe_management


class R(NamedTuple):
    """Правило маршрута. ``keys`` — строка или кортеж; ``*`` в конце ключа — префикс.

    ``sub`` называет под-роутер, которому уходит callback: его читает routing.py
    для статической проверки, поэтому ключи и ``sub`` пишутся только литералами.
    """
    keys: str | tuple
    handler: Callable
    sub: str | None = None


class Ctx(NamedTuple):
    bot: object
    cid: str
    q: object
    data: str
    status: Callable  # _inline_status: долгий сценарий с индикатором ожидания
    fresh: bool = False  # раздел открыт из главного меню — новым сообщением, меню остаётся в чате


class _DirectStatus:
    """Готовый экран без индикатора ожидания — с семантикой StatusManager.

    preserve_message=False заменяет текущее сообщение (вход в раздел, «Назад»),
    True присылает результат отдельным сообщением и оставляет прежнее в истории.
    """

    def __init__(self, bot, cid, q, preserve_message):
        self.bot, self.cid, self.q, self.preserve_message = bot, cid, q, preserve_message

    async def replace(self, text, **kwargs):
        if not self.preserve_message:
            try:
                await self.q.message.edit_text(text, **kwargs)
                return True
            except Exception as error:
                if util.not_modified(error):  # двойное «Назад»: экран уже такой — без дубля
                    return True
                _log.debug("_DirectStatus.replace: edit failed, sending new message", exc_info=True)
        await self.bot.send_message(chat_id=self.cid, text=text, **kwargs)
        return True

    async def stop(self, delete=True):
        return None


def _matches(keys, data):
    keys = (keys,) if isinstance(keys, str) else keys
    return any(data.startswith(k[:-1]) if k.endswith("*") else data == k for k in keys)


def _first(routes, data):
    return next((route for route in routes if _matches(route.keys, data)), None)


def _safe(handler):
    async def run(c):
        try:
            await handler(c)
        except Exception as e:
            await verify.safe_error(c.bot, c.cid, e)
    return run


async def _with_loader(c, call):
    """«⏳ Готовлю ответ…» на нажатой кнопке на время call; обработчик не тронул сообщение (пустой список, ошибка,
    ответ отдельным сообщением) — прежние кнопки возвращаются, плашка не остаётся навсегда."""
    message = getattr(c.q, "message", None)
    original = getattr(message, "reply_markup", None)
    await _ack(c.q)
    base = _edits_of(c.q)
    try:
        await call()
    finally:
        if message is not None and getattr(message, "message_id", None) is not None and _edits_of(c.q) == base:
            await _restore_markup(message, original, c.data)


async def _restore_markup(message, markup, data):
    async def restore():
        try:
            await message.edit_reply_markup(reply_markup=markup)
        except Exception as error:
            if not util.not_modified(error):
                _log.debug("markup restore skipped data=%s", data, exc_info=True)
    await util.restore_later(restore)


def _or_food(handler):
    """Старая кнопка Кухни без своей ветки (as_recipe*, as_food_*) — экран Кухни, а не тишина."""
    async def run(c):
        if await handler(c) is False:
            await menu.send_food_menu(c.bot, c.cid)
    return run


def _acked(handler):
    async def run(c):
        await _with_loader(c, lambda: handler(c))
    return run


async def _noop(_c):
    return None


async def _open_collection_route(c):
    _, collection_id, back = c.data.split(":", 2)
    await cleanup.open_collection(c.bot, c.cid, collection_id, back=back)


async def _close(c):
    """«Назад» под ответом в чате: ответ остаётся в истории без кнопок, ниже — главное меню (раньше ответ
    затирался словом «Готово.»)."""
    try:
        await c.q.message.edit_reply_markup(reply_markup=None)
    except Exception:
        _log.debug("_close: ignored error", exc_info=True)
    await _main_menu(c)


async def _main_menu(c):
    text, entities, kb = menu.main_menu_screen(c.cid)
    # Главное меню открывается отдельным сообщением: полезная карточка
    # (рецепт, рекомендация, результат тренировки) остаётся в истории.
    await c.bot.send_message(
        chat_id=c.cid, text=text, reply_markup=kb, entities=entities, transient=True,
    )


async def _notify_learning(c):
    # Слова дня остаются в истории; учебный экран открывается отдельно.
    trainer.cancel(c.cid)
    text, entities, kb = menu.menu_screen("m_learn", c.cid)
    await c.bot.send_message(
        chat_id=c.cid, text=text, entities=entities, reply_markup=kb, transient=True,
    )


async def _submenu(c):
    # Навигация по подменю — редактируем сообщение на месте; из главного меню — новым сообщением.
    text, entities, kb = menu.menu_screen(c.data, c.cid)
    if c.fresh:
        await c.bot.send_message(chat_id=c.cid, text=text, reply_markup=kb, entities=entities)
        return
    try:
        await c.q.message.edit_text(text, reply_markup=kb, entities=entities)
    except Exception as error:
        if not util.not_modified(error):
            await c.bot.send_message(chat_id=c.cid, text=text, reply_markup=kb, entities=entities)


async def _set_city(c):
    await settings.send_city_input(c.bot, c.cid)


def _find_concerts(country):
    # Экран меняется на месте; при поиске сообщение само показывает «Проверяю афишу…».
    return lambda c: leisure_concerts.find_concerts(c.bot, c.cid, country(c), q=c.q)


def _food_menu(meal):
    return lambda c: c.status(lambda status: menu.send_food_menu(
        c.bot, c.cid, status=status, refresh=False, meal=meal))


# Действия a_<act>; учебные действия сначала получает learning_router.
ACTIONS = (
    R("plany", lambda c: c.status(
        lambda status: myday.send_plany(c.bot, c.cid, force=True, status=status))),
    R("w_week", lambda c: c.status(
        lambda status: weather.send_weather(c.bot, c.cid, "week", status=status))),
    R("w_full", lambda c: c.status(
        lambda status: weather.send_weather(c.bot, c.cid, "full", status=status))),
    R("setcity", _set_city),
    R(("watch", "read", "listen"), lambda c: leisure_hub.send_hub(c.bot, c.cid, q=c.q)),
    R(("watchlist", "watchclean"), lambda c: cleanup.open_collection(
        c.bot, c.cid, "cinema_favorites", back="movie_reco")),
    R(("concerts_find", "concerts_nearby", "artist_concerts"), _find_concerts(lambda _c: "home")),
    R("concerts_search", lambda c: leisure_concerts.prompt_artist_search(c.bot, c.cid)),
    R("concerts_pick", lambda c: leisure_concerts.concert_pick_country(c.bot, c.cid, q=c.q)),
    R(("concerts_nl", "concerts_be", "concerts_de", "concerts_fr", "concerts_gb",
       "concerts_es", "concerts_it", "concerts_at", "concerts_ch",
       "concerts_pl", "concerts_se", "concerts_dk", "concerts_pt"),
      _find_concerts(lambda c: c.data[2:].split("_")[1])),
    R(("food_breakfast", "recipe_breakfast"), _food_menu("breakfast")),
    R(("food_lunch", "recipe_lunch"), _food_menu("lunch")),
    R(("food_dinner", "recipe_dinner"), _food_menu("dinner")),
)


async def _action(c):
    act = c.data[2:]
    if act != "plany" and await learning_router.handle_action(c.bot, c.cid, c.q, act, c.status):
        return
    route = _first(ACTIONS, act)
    if route:
        await route.handler(c)


async def _yearly_tops(c):
    _prefix, kind, page = c.data.split(":", 2)
    if kind not in ("movie", "tv"):
        return
    if page == "open":
        await c.status(lambda status: yearly_tops.send(c.bot, c.cid, kind, status=status))
    elif page.isdigit():
        await _ack(c.q)
        await yearly_tops.show_page(c.q, kind, int(page))


def _food_recipe(c):
    """food_go_day_<кухня>: «Другое меню на сегодня» на весь день в выбранной кухне.

    Старые кнопки food_go_<приём пищи>_<кухня|any> тоже дают новое меню дня.
    """
    _meal, _sep, cuisine = c.data[len("food_go_"):].partition("_")
    return c.status(lambda status: menu.send_food_menu(
        c.bot, c.cid, status=status, refresh=True,
        cuisine=None if cuisine in ("", "any") else cuisine))


def _food_skip(c):
    """«Пропустить» под меню дня: меню следующей любимой кухни на весь день."""
    import day_menu
    current = (day_menu.get_cached_day_menu(c.cid) or {}).get("cuisine")
    return c.status(lambda status: menu.send_food_menu(
        c.bot, c.cid, status=status, refresh=True, cuisine=day_menu.next_cuisine(c.cid, current)))


def _card_args(c):
    """token, short_id, genre_index, page из «op:token:id:genre:page»."""
    _op, token, short_id, genre_index, page = c.data.split(":", 4)
    return token, short_id, int(genre_index), int(page)


def _genre_args(c):
    _op, token, genre_index, page = c.data.split(":", 3)
    return token, int(genre_index), int(page)


async def _delete_favorite_movie(c):
    parts = c.data.split(":")
    _op, token, short_id = parts[:3]
    genre_index = int(parts[3]) if len(parts) > 3 else None
    page = int(parts[4]) if len(parts) > 4 else 0
    await leisure_movies.delete_favorite_movie(c.bot, c.cid, token, short_id, genre_index, page, q=c.q)


def _tail_int(c):
    return int(c.data.split("_")[-1])


def _tail(c):
    """Ключ карточки кино в конце callback (movie_love_k603); старые кнопки — позиция («0»)."""
    return c.data.rsplit("_", 1)[-1]


def _swap_kb(make_kb):
    """«Другой…» / «Назад» в выборе жанра: меняются только кнопки под текущей карточкой."""
    async def swap(c):
        try:
            await c.q.message.edit_reply_markup(reply_markup=make_kb(c))
        except Exception:
            _log.debug("_swap_kb: keyboard not changed data=%s", c.data, exc_info=True)

    async def run(c):
        await _with_loader(c, lambda: swap(c))
    return run


def _replaced(handler, screens_only=False):
    """«Другой… / Пропустить / Новый… / выбор жанра или кухни»: новая карточка заменяет прежнюю —
    в чате остаётся одна актуальная. Обработчик правил сообщение сам — ничего не делаем; прислал новую
    карточку — прежнее сообщение удаляется; ошибка или ничего не пришло — прежнее остаётся.
    Открытые рецепты и детали — другие сообщения, их это не касается."""
    async def run(c):
        import telegram_runtime
        message = getattr(c.q, "message", None)
        if message is None or getattr(message, "message_id", None) is None:
            await handler(c)
            return
        chat_id, message_id = message.chat_id, message.message_id
        content, sends = (telegram_runtime.message_content_edits(chat_id, message_id),
                          telegram_runtime.chat_sends(chat_id))
        screen = store.last_inline_message.get(str(chat_id))
        marks = []
        token = verify.errors_in_action.set(marks)
        # Возврат прежних кнопок (плашка, «⏳ Готовлю ответ…») откладывается до решения: карточку удаляем — без
        # мигания старых кнопок перед удалением; оставляем — кнопки возвращаются.
        outer = util.pending_restores.get()
        restores = []
        restores_token = util.pending_restores.set(restores)
        try:
            await handler(c)
        finally:
            verify.errors_in_action.reset(token)
            util.pending_restores.reset(restores_token)
        if (marks or telegram_runtime.message_content_edits(chat_id, message_id) != content
                or telegram_runtime.chat_sends(chat_id) == sends
                or (screens_only and store.last_inline_message.get(str(chat_id)) in (screen, message_id, None))):
            # Ошибка, правка на месте или не новый экран (подтверждение, подсказка ввода) — прежний экран остаётся.
            if outer is not None:
                outer.extend(restores)
            else:
                for restore in restores:
                    await restore()
            return
        try:
            await message.delete()
        except Exception:
            _log.debug("_replaced: old card not deleted data=%s", c.data, exc_info=True)
    return run


_picked = _replaced  # выбор жанра/кухни/стиля — та же замена карточки

class _InPlaceBot:
    """Бот для кнопки внутри раздела: первый экран с инлайн-кнопками, который обработчик «присылает», встаёт на место
    нажатого сообщения (правка текста) — раздел остаётся одним сообщением, «Назад» работает в нём же. Правка не удалась
    (сообщение с фото, смена вида) — обычная отправка, прежнее убирает _replaced. Остальное — как у бота."""

    def __init__(self, bot, message):
        self._bot, self._message, self._used = bot, message, False

    @property
    def raw_bot(self):
        """Настоящий бот: ошибка (verify.safe_error) — отдельным сообщением, карточка не затирается."""
        return self._bot

    def __getattr__(self, name):
        return getattr(self._bot, name)

    async def send_message(self, *args, **kwargs):
        chat_id = kwargs.get("chat_id", args[0] if args else None)
        text = kwargs.get("text", args[1] if len(args) > 1 else None)
        markup = kwargs.get("reply_markup")
        message = self._message
        # api_kwargs — эфемерная подсказка (ack.notice): она не экран и не заменяет карточку.
        if (not self._used and len(args) <= 2 and isinstance(markup, InlineKeyboardMarkup) and message is not None
                and not kwargs.get("api_kwargs")
                and str(chat_id) == str(getattr(message, "chat_id", "")) and getattr(message, "text", None)
                and getattr(message, "message_id", None) is not None and text):
            self._used = True
            edit = {key: kwargs[key] for key in ("entities", "parse_mode", "link_preview_options") if key in kwargs}
            try:
                return await self._bot.edit_message_text(
                    text=text, chat_id=chat_id, message_id=message.message_id, reply_markup=markup,
                    disable_web_page_preview=True if "link_preview_options" not in edit else None, **edit)
            except Exception as error:
                if util.not_modified(error):  # экран уже такой (двойное нажатие) — без дубля
                    return message
                _log.debug("in-place screen: edit failed, sending new message", exc_info=True)
        return await self._bot.send_message(*args, **kwargs)


# Разделы главного меню: нажаты в самом главном меню — приходят новым сообщением.
_SECTION_ENTRIES = frozenset({"m_myday", "m_wardrobe", "m_food", "m_learn", "m_leisure", "m_settings"})
# Остаются в истории рядом с прежним экраном: рецепты, «Главная», уведомления, ответы ассистента, экспорт.
_KEEP = ("m_close", "a_recipe_*", "food_go_*", "food_mine_*", "as_recipe*", "as_food", "as_fridge_cook", "m_menu", "weather_myday", "notify_*",
         "set_myday_new", "chat_retry", "ans_*", "as_export", "noop",
         "a_train_nl", "a_train_en",  # тренировка — новым сообщением, экран Обучения остаётся
         "a_cards_nl", "a_cards_en",  # старая «Карточки» — тоже тренировка новым сообщением
         "game_opt_*", "game_reveal",  # разгадка — под загадкой, загадка остаётся
         "lz_article",  # статья «Премьеры» — новым сообщением, хаб остаётся
         "learn_week",  # статья о языке — новым сообщением, Обучение остаётся
         "w_style",  # статья «Мода недели» — новым сообщением, Гардероб остаётся
         "food_rest",  # статья «Лучшие рестораны» — новым сообщением, Кухня остаётся
         "gr_a_*")  # слово из справочника «Грамматика» — карточкой словаря, тема остаётся


def _page(c):
    return int(c.data.split(":", 1)[1])


def _tomorrow_kb(back="m_myday"):
    """«План на завтра»: «Назад» — откуда пришли (из «Настроить день» — туда, иначе сводка на сегодня), «Главная»."""
    return InlineKeyboardMarkup([nav_row(back)])


ROUTES = (
    R("ob_*", lambda c: onboard.handle_callback(c.bot, c.cid, c.q, c.data), sub="onboard"),
    R(("collection_pick:*", "lovedel:*"), lambda c: personal_collections.handle_collection_callback(
        c.bot, c.cid, c.q, c.data), sub="personal_collections"),
    # Раздела игр и «Новинки» больше нет: их старые кнопки из истории чата открывают хаб «Досуг».
    R(("game_add_ok:*", "game_add_next:*", "game_premiere_page:*", "game_prefs", "game_love",
       "game_no", "vg_*", "nov_*", "lz_cfg_game"),
      lambda c: leisure_hub.send_hub(c.bot, c.cid, q=c.q)),
    # Старые callbacks карточек не меняют данные и ведут к актуальному экрану.
    R("fav_*", lambda c: personal_collections.handle_collection_callback(
        c.bot, c.cid, c.q, c.data), sub="personal_collections"),
    # answerCallbackQuery уже отправлен в bot.answer_callback: кнопка не крутится до озвучки.
    R("tts_word:*", lambda c: dictionary_tts.send_pronunciation(c.bot, c.cid, c.data.split(":", 1)[1])),
    R("ls_*", lambda c: personal_collections.handle_collection_callback(
        c.bot, c.cid, c.q, c.data), sub="personal_collections"),
    # Готовка vs личные коллекции.
    R(("as_food", "as_food_back", "as_fridge_cook"), lambda c: c.status(
        lambda status: cooking.handle_callback(c.bot, c.cid, c.q, c.data, status=status)), sub="cooking"),
    R(("as_food*", "as_fridge*", "as_recipe*"), _or_food(lambda c: cooking.handle_callback(
        c.bot, c.cid, c.q, c.data)), sub="cooking"),
    R("as_*", lambda c: personal_collections.handle_collection_callback(
        c.bot, c.cid, c.q, c.data), sub="personal_collections"),
    # Гардероб: инлайн-кабинет.
    R("w_look", _replaced(lambda c: c.status(
        lambda status: wardrobe.handle_callback(c.bot, c.cid, c.q, c.data, status=status))), sub="wardrobe"),
    # «Новый образ»: выбор направления под образом, затем новый образ в этом стиле.
    R("w_style", lambda c: style_journal.send(c.bot, c.cid)),  # «Мода и магазины»: статья недели (Telegraph)
    R("w_pick", _swap_kb(lambda c: wardrobe.style_picker_kb())),
    # «Назад» из выбора стиля или повода: образ дня целиком на месте экрана.
    R("w_card", lambda c: c.status(
        lambda status: wardrobe.send_home(c.bot, c.cid, status=status), preserve_message=False)),
    R("w_create", lambda c: wardrobe.send_occasion_intro(c.bot, c.cid, q=c.q)),  # «Пересобрать»: объяснение и поводы
    R("w_pack", lambda c: wardrobe_suitcase.send(c.bot, c.cid)),  # «Собрать чемодан»: дома — куда и когда
    R("w_pack_*", lambda c: wardrobe_suitcase.handle(c.bot, c.cid, c.data, c.q)),  # подтвердить / пересобрать
    # «Пересобрать» → повод: образ повода заменяет экран-объяснение на месте.
    R("w_lookst_occ_*", lambda c: c.status(
        lambda status: wardrobe.handle_callback(c.bot, c.cid, c.q, c.data, status=status), preserve_message=False)),
    R("w_occ_p_*", lambda c: wardrobe.studio_page(c.bot, c.cid, c.data, q=c.q)),  # «Другой образ» того же повода
    R("w_fit_add", lambda c: _wardrobe_management().fit_decision(c.bot, c.cid, True, q=c.q)),  # фото → в шкаф
    R("w_fit_skip", lambda c: _wardrobe_management().fit_decision(c.bot, c.cid, False, q=c.q)),  # фото → не нужно
    R("w_wear_*", lambda c: wardrobe.send_wear_with(c.bot, c.cid, c.data[len("w_wear_"):], q=c.q)),  # «Хочу надеть»
    R("w_lookst_*", _picked(lambda c: c.status(
        lambda status: wardrobe.handle_callback(c.bot, c.cid, c.q, c.data, status=status)))),
    # Кнопка вещи под образом: меняется только она, в том же сообщении.
    R("w_sw_*", lambda c: wardrobe.swap_item(c.bot, c.cid, int(c.data[5:]) if c.data[5:].isdigit() else -1, q=c.q)),
    R("w_*", lambda c: wardrobe.handle_callback(c.bot, c.cid, c.q, c.data), sub="wardrobe"),
    R("colr:*", _open_collection_route),
    # Настройки обучения и общие настройки.
    R(("set_learning", "set_learning_dict", "set_learning_dictionary",
       "toggle_learning_language", "toggle_learning_language_dict",
       "set_learning_language_*", "set_learning_level_*"),
      _safe(lambda c: learning_settings.handle_learning_settings_callback(c.bot, c.cid, c.q, c.data))),
    R(("set_*", "setadd_*", "setdel_*", "adm_*"),
      _safe(lambda c: settings.handle_callback(c.bot, c.cid, c.data, c.q)), sub="settings"),
    R("m_close", _close),
    R("m_settings", lambda c: settings.send_home(c.bot, c.cid, q=None if c.fresh else c.q)),
    R("m_notes", lambda c: settings.send_home(c.bot, c.cid)),
    R("m_food_next", _replaced(lambda c: c.status(
        lambda status: menu.send_food_menu(c.bot, c.cid, status=status, refresh=True)))),
    # Старая «Другое меню на сегодня» (food_pick) из истории чата: кухня → новое меню на день на месте прежнего
    # (предпочтения не меняются). m_food_next — новое меню той же кухни. food_meal_* — старые сообщения.
    R(("food_pick", "food_meal_*"), _swap_kb(lambda c: menu_ui.food_cuisine_kb(settings.CUISINE_OPTIONS))),
    R("food_skip", _replaced(_food_skip)),
    R("food_rest", lambda c: restaurants.send(c.bot, c.cid)),  # «Лучшие рестораны»: статья города (Telegraph)
    # «Назад» к Кухне (из «Из моих продуктов», выбора кухни): экран Кухни целиком на месте, из кэша.
    R("food_card", lambda c: c.status(
        lambda status: menu.send_food_menu(c.bot, c.cid, status=status), preserve_message=False)),
    R("food_go_*", _picked(_food_recipe)),
    # «Другое блюдо» в отпуске: следующее блюдо на месте прежнего.
    R("food_trip_next", _replaced(lambda c: c.status(
        lambda status: menu.send_trip_dish(c.bot, c.cid, status=status)))),
    R("m_menu", _main_menu),
    # Погодное предупреждение остаётся в истории, «Мой день» — отдельным сообщением.
    R("weather_myday", lambda c: c.status(lambda status: myday.send_plany(c.bot, c.cid, status=status))),
    R("notify_learning", _notify_learning),
    # Из главного меню раздел приходит новым сообщением (меню остаётся в чате); «Назад» внутри раздела — на месте.
    R("m_myday", lambda c: c.status(
        lambda status: myday.send_plany(c.bot, c.cid, status=status), preserve_message=c.fresh)),
    R("m_wardrobe", lambda c: c.status(
        lambda status: wardrobe.send_home(c.bot, c.cid, status=status), preserve_message=c.fresh)),
    # Рецепт дня текущего приёма пищи; новый вариант — только по m_food_next.
    R("m_food", lambda c: c.status(
        lambda status: menu.send_food_menu(c.bot, c.cid, status=status), preserve_message=c.fresh)),
    # Хаб читает только готовые кэши — без статуса ожидания.
    R("m_leisure", lambda c: leisure_hub.send_hub(c.bot, c.cid, q=None if c.fresh else c.q)),
    R("m_*", _submenu),
    R("a_*", _safe(_action), sub="actions"),
    # «Добавить в тренировку» под темой справочника: слово — в словарь, карточка темы остаётся (_KEEP).
    R("gr_a_*", lambda c: grammar_reference.add_to_training(c.bot, c.cid, c.data)),
    R("learn_week", lambda c: language_journal.send(c.bot, c.cid)),  # «Интересное о языке»: статья недели
    R("gr_*", lambda c: grammar_reference.send(c.bot, c.cid, c.data)),  # справочник «Грамматика»
    R("ex_*", lambda c: learning_router.handle_callback(c.bot, c.cid, c.data, c.status, q=c.q),
      sub="learning_router"),
    R("noop", _noop),
    # View-режим очистки (стабильный id + revision): двоеточие отличает его
    # от старого позиционного формата с подчёркиванием ниже.
    R(("clt:*", "clp:*", "cla:*", "clx:*", "cld:*", "cldc:*", "clact:*", "clactc:*",
       "clcancel:*", "cledit:*"), lambda c: cleanup.handle_view_callback(c.bot, c.cid, c.data, c.q)),
    R(("clt_*", "clp_*", "cla_*", "cld_*"), lambda c: cleanup.handle_cleanup(c.bot, c.cid, c.data, c.q)),
    # Старые кнопки удаления по позиции: список с тех пор менялся — не удаляем вслепую, открываем словарь.
    R("worddel_*", lambda c: dictionary.send_dict(c.bot, c.cid, q=c.q)),
    # Игра.
    R("game_again", lambda c: c.status(lambda status: learning_game.send_game(c.bot, c.cid, status=status))),
    R("game_hint", lambda c: learning_game.game_hint(c.bot, c.cid, c.q)),
    R("game_reveal", lambda c: learning_game.game_reveal(c.bot, c.cid, c.q)),
    R("game_opt_*", lambda c: learning_game.game_option(c.bot, c.cid, c.q, c.data[len("game_opt_"):])),
    # Старые кнопки общего экрана «Досуг» ведут в соответствующую категорию.
    R("leisure_prefs_movie", lambda c: leisure_movies.send_movie_prefs(c.bot, c.cid, c.q)),
    R("leisure_prefs_music", lambda c: leisure_music.send_music_preferences(c.bot, c.cid, c.q)),
    R("leisure_prefs_movie_favorites", lambda c: cleanup.open_collection(
        c.bot, c.cid, "cinema_favorites", back="movie_prefs")),
    R("leisure_prefs_music_favorites", lambda c: cleanup.open_collection(
        c.bot, c.cid, "music_favorite_artists", back="music_prefs")),
    R("movie_prefs", lambda c: leisure_movies.send_movie_prefs(c.bot, c.cid, c.q)),
    R("lz_article", lambda c: leisure_article.send_article(c.bot, c.cid)),  # «Премьеры»: статья недели (Telegraph)
    # «Пропустить» под премьерой фильма или сериала — кнопки меняются на «Добавить в фильмотеку / Не рекомендовать».
    # «Новых премьер» и «Другого варианта» больше нет: старые кнопки из истории чата открывают хаб.
    R(("lz_more", "lz_today_*"), lambda c: leisure_hub.send_hub(c.bot, c.cid, q=c.q)),
    # «Настроить досуг» в хабе; lz_lib — прежняя «Моя библиотека» из истории чата.
    R(("lz_settings", "lz_lib"), lambda c: leisure_hub.send_library_menu(c.bot, c.cid, q=c.q)),
    # Кино / Музыка в хабе: кнопки разделов на месте, «Назад» — кнопки хаба.
    # Прежние подменю «Кино» и «Музыка» — кнопки хаба.
    R(("lz_kb", "lz_kb_kino", "lz_kb_music"), _swap_kb(lambda c: leisure_ui.leisure_hub_kb())),
    R("lz_rt", lambda c: leisure_hub.send_read_themes(c.bot, c.cid, q=c.q)),  # темы статей
    R("lz_rt_*", lambda c: leisure_hub.send_read_themes(c.bot, c.cid, c.data.removeprefix("lz_rt_"), q=c.q)),
    R("lz_country", lambda c: leisure_hub.send_trip_country(c.bot, c.cid, q=c.q)),
    R("city_pick_*", lambda c: weather.pick_city(c.bot, c.cid, int(c.data.removeprefix("city_pick_") or -1),
                                                 q=c.q)),  # «Alkmaar, NL 🇳🇱» после ввода города  # «О стране» в Досуге отпуска
    # Старая кнопка «Посмотреть план на завтра» (убрана из «Настроить день») из истории чата: «Назад» — туда же.
    R("plan_tomorrow", lambda c: plan.send(c.bot, c.cid, reply_markup=_tomorrow_kb("set_myday"), q=c.q)),
    # Старая кнопка «Проверить поездку» (убрана) из истории чата — открывает «План на завтра».
    R("city_check", lambda c: plan.send(c.bot, c.cid, reply_markup=_tomorrow_kb(), q=c.q)),
    R("lz_ev", lambda c: leisure_events.send_events(c.bot, c.cid, q=c.q)),  # старая «События» из истории чата
    R("lz_ev_*", lambda c: leisure_events.send_events(c.bot, c.cid, c.data.removeprefix("lz_ev_"), q=c.q)),
    R("lz_reads", lambda c: leisure_hub.send_reads(c.bot, c.cid, q=c.q)),  # «Статьи» в хабе — первая карточка
    R("lz_reads_*", lambda c: leisure_hub.send_reads(c.bot, c.cid, c.data.removeprefix("lz_reads_"), q=c.q)),
    R("lz_rskip_*", lambda c: leisure_hub.send_reads(c.bot, c.cid, c.data.removeprefix("lz_rskip_"), q=c.q)),  # старая «Отметить»
    R("lz_cskip_*", _swap_kb(lambda c: leisure_ui.concert_skip_kb(c.data.removeprefix("lz_cskip_")))),
    R("lz_rdone_*", lambda c: leisure_hub.read_done(c.bot, c.cid, c.data.removeprefix("lz_rdone_"), q=c.q)),  # «Ещё статья»
    R("lz_read_next", lambda c: leisure_hub.send_reads(c.bot, c.cid, q=c.q)),  # старая «Другая статья»
    R("lz_concerts", lambda c: leisure_hub.send_concerts(c.bot, c.cid, q=c.q)),
    R("lz_conc_*", lambda c: leisure_hub.send_concerts(c.bot, c.cid, c.data.removeprefix("lz_conc_"), q=c.q)),
    R("lz_holidays", lambda c: leisure_hub.send_holidays(c.bot, c.cid, q=c.q)),  # «Праздники» в хабе
    R("vac_train", lambda c: vacation.send_quiz(c.bot, c.cid)),
    # «Из моих продуктов»: кнопки меняются на выбор — завтрак, обед, ужин, выпечка, закуска, суп.
    R("food_mine", lambda c: menu.send_mine_intro(c.bot, c.cid, q=c.q)),  # объяснение и выбор вида блюда
    # Вид блюда → экран выбора кухни на месте; кухня → рецепт на месте экрана (food_mine_c_<вид>_<кухня>).
    R("food_mine_k_*", lambda c: menu.send_mine_cuisines(c.bot, c.cid, c.data.removeprefix("food_mine_k_"), q=c.q)),
    R("food_mine_c_*", lambda c: c.status(lambda status: menu.send_mine_recipe(
        c.bot, c.cid, status=status, meal=c.data.removeprefix("food_mine_c_").split("_", 1)[0],
        cuisine=c.data.removeprefix("food_mine_c_").split("_", 1)[-1]), preserve_message=False)),
    # food_mine_pick_<вид>[_<кухня>] — список кухонь; «Назад» — прежние кнопки рецепта (food_mine_card_<вид>_<кухня>).
    R("food_mine_pick_*", _swap_kb(lambda c: menu_ui.food_cuisine_kb(
        settings.CUISINE_OPTIONS, prefix=f"food_mine_m_{c.data.removeprefix('food_mine_pick_').split('_', 1)[0]}_",
        back=f"food_mine_card_{c.data.removeprefix('food_mine_pick_')}"))),
    R("food_mine_card_*", _swap_kb(lambda c: menu_ui.mine_recipe_kb(
        *c.data.removeprefix("food_mine_card_").split("_", 1)))),
    R("food_mine_m_*", _picked(lambda c: c.status(lambda status: menu.send_mine_recipe(
        c.bot, c.cid, status=status, refresh=True, meal=c.data.removeprefix("food_mine_m_").split("_", 1)[0],
        cuisine=c.data.removeprefix("food_mine_m_").split("_", 1)[-1])))),
    # «Другой рецепт» из моих продуктов: кухня → новый рецепт из тех же продуктов на месте прежнего.
    # food_mine_new — старые кнопки: новый рецепт в кухне меню дня.
    R("food_mine_pick", _swap_kb(lambda c: menu_ui.food_cuisine_kb(
        settings.CUISINE_OPTIONS, prefix="food_mine_go_", back="food_mine_card"))),
    R("food_mine_card", _swap_kb(lambda c: menu_ui.mine_recipe_kb())),
    R("food_mine_go_*", _picked(lambda c: c.status(lambda status: menu.send_mine_recipe(
        c.bot, c.cid, status=status, refresh=True, cuisine=c.data.removeprefix("food_mine_go_"))))),
    R("food_mine_new", _replaced(lambda c: c.status(
        lambda status: menu.send_mine_recipe(c.bot, c.cid, status=status, refresh=True)))),
    # Старые кнопки «Топ-5» кино и сериалов из истории чата.
    R("yt:*", _yearly_tops),
    # Музыка.
    # Старые кнопки подбора артиста дня из истории чата — на экран «Музыка».
    R(("music_reco", "music_next", "music_pick", "music_card", "music_archive", "music_genre_menu",
       "listen_love", "listen_skip", "listen_card", "listen_seen", "listen_no"),
      lambda c: leisure_hub.send_concerts(c.bot, c.cid, q=c.q)),
    R("music_task_*", lambda c: leisure_hub.send_concerts(c.bot, c.cid, q=c.q)),
    # «Настроить» под карточкой Досуга: настройки раздела новым сообщением, карточка остаётся.
    R("lz_cfg_movie", lambda c: leisure_movies.send_favorite_movies(c.bot, c.cid)),
    R("lz_cfg_music", lambda c: cleanup.open_collection(c.bot, c.cid, "music_favorite_artists", back="lz_concerts")),
    R("music_g_*", lambda c: leisure_hub.send_concerts(c.bot, c.cid, q=c.q)),
    # Избранное кино.
    R("movie_favorites", lambda c: leisure_movies.send_favorite_movies(c.bot, c.cid, q=c.q)),
    R("movie_seasons", lambda c: leisure_hub.send_hub(c.bot, c.cid, q=c.q)),  # старая «Новые сезоны» — теперь в хабе
    R("mfg:*", lambda c: leisure_movies.send_favorite_movie_genre(c.bot, c.cid, *_genre_args(c), q=c.q)),
    R("mfl:*", lambda c: leisure_movies.send_favorite_movie_list(c.bot, c.cid, *_genre_args(c), q=c.q)),
    R("mfi:*", lambda c: leisure_movies.send_favorite_movie_card(c.bot, c.cid, *_card_args(c))),
    # Удаление сразу, без отдельного подтверждения (mfdok/bfdok — кнопки старых сообщений).
    R("mfd:*", _delete_favorite_movie),
    R("mfdok:*", _delete_favorite_movie),
    # Предпочтения.
    R("artist_favorites", lambda c: cleanup.open_collection(
        c.bot, c.cid, "music_favorite_artists", back="lz_concerts")),
    R("music_prefs", lambda c: leisure_music.send_music_preferences(c.bot, c.cid, c.q)),
    R("music_style_*", _acked(lambda c: leisure_music.toggle_music_style(
        c.bot, c.cid, c.data[len("music_style_"):], c.q))),
    R("mpref_*", _acked(lambda c: leisure_movies.toggle_movie_pref(c.bot, c.cid, c.data, c.q))),
    # Кино: явный запрос всегда получает новый вариант, а не карточку дня из кэша.
    R("movie_reco", lambda c: c.status(
        lambda status: leisure_movies.send_current_movie(c.bot, c.cid, status=status))),
    R("movie_next", _picked(lambda c: c.status(
        lambda status: leisure_movies.send_recos(c.bot, c.cid, "movie", status=status)))),
    # Старые «Отметить» / «Выбрать жанр» из истории — кнопки карточки (теперь сразу «Добавить / Не рекомендовать»).
    R(("movie_card_*", "movie_skip_*", "movie_pick_*"), _swap_kb(lambda c: leisure_movies._movie_kb(_tail(c)))),
    R("movie_premieres", lambda c: c.status(
        lambda status: leisure_movies.send_combined_premieres(c.bot, c.cid, status=status))),
    R("combined_premiere_page:*", lambda c: leisure_movies.show_combined_premiere_page(c.cid, c.q, _page(c))),
    R("movie_premiere_page:*", _acked(lambda c: leisure_movies.show_movie_premiere_page(
        c.cid, c.q, int(c.data.rsplit(":", 1)[1])))),
    R("series_premieres", lambda c: c.status(
        lambda status: leisure_movies.send_series_premieres(c.bot, c.cid, status=status))),
    R("series_premiere_page:*", _acked(lambda c: leisure_movies.show_series_premiere_page(
        c.cid, c.q, int(c.data.rsplit(":", 1)[1])))),
    # «Сериалы» в хабе: тот же подбор строго по сериалам, свои кнопки tv_*.
    R("tv_reco", lambda c: c.status(
        lambda status: leisure_movies.send_current_movie(c.bot, c.cid, status=status, kind="tv"))),
    R("tv_next", _picked(lambda c: c.status(
        lambda status: leisure_movies.send_recos(c.bot, c.cid, "tv", status=status)))),
    R(("tv_card_*", "tv_skip_*", "tv_pick_*"), _swap_kb(lambda c: leisure_movies._movie_kb(_tail(c), kind="tv"))),
    R("tv_seen_*", _replaced(lambda c: c.status(
        lambda _s: leisure_movies.movie_seen(c.bot, c.cid, _tail(c), kind="tv")))),
    R("tv_nope_*", _replaced(lambda c: c.status(  # «Не интересно» — как прежнее «Пропустить»
        lambda _s: leisure_movies.movie_dislike(c.bot, c.cid, _tail(c), kind="tv")))),
    R("tv_love_*", _replaced(lambda c: c.status(
        lambda _s: leisure_movies.movie_love(c.bot, c.cid, _tail(c), c.q, kind="tv")))),
    R("tv_no_*", _replaced(lambda c: c.status(
        lambda _s: leisure_movies.movie_dislike(c.bot, c.cid, _tail(c), kind="tv")))),
    # Реакции на карточки.
    R("movie_love_*", _replaced(lambda c: c.status(
        lambda _s: leisure_movies.movie_love(c.bot, c.cid, _tail(c), c.q)))),
    R("movie_nope_*", _replaced(lambda c: c.status(  # «Не интересно» — как прежнее «Пропустить»
        lambda _s: leisure_movies.movie_dislike(c.bot, c.cid, _tail(c))))),
    R("movie_seen_*", _replaced(lambda c: c.status(
        lambda _s: leisure_movies.movie_seen(c.bot, c.cid, _tail(c))))),
    R("movie_no_*", _replaced(lambda c: c.status(
        lambda _s: leisure_movies.movie_dislike(c.bot, c.cid, _tail(c))))),
    # «Продолжить / ещё раз» и «Короче / Глубже» для последнего ответа.
    R("chat_retry", lambda c: c.status(
        lambda status: retry_flow.retry_last_response(c.bot, c.cid, status=status))),
    R(("ans_short", "ans_deep"), lambda c: c.status(lambda _s: retry_flow.reword_last_response(
        c.bot, c.cid, "short" if c.data == "ans_short" else "deep"))),
)

# Удалённые разделы и старые главные экраны: (ключи, актуальный callback).
LEGACY_ALIASES = (
    (("m_travel*", "a_trav_*"), "m_menu"),
    (("m_movie", "m_music", "m_books", "m_games", "movie_now_playing"), "m_leisure"),
    # Книг в Досуге больше нет: старые кнопки книг из истории чата открывают хаб.
    (("book_*", "bookpref_*", "bfg:*", "bfl:*", "bfi:*", "bfd:*", "bfdok:*", "lz_cfg_book",
      "leisure_prefs_books*", "as_loveadd_books", "ls_loveadd_books", "lv_books", "lvls_books", "hid_books", "yt:book:*",
      "a_read*"), "m_leisure"),
    ("m_food_gen", "m_food"),  # прежняя кнопка «🍳 Что приготовить»
    # Ленты премьер больше нет (премьеры — статья «Премьеры», lz_article): старые кнопки листания, «Отметить» и
    # разделов ведут на экраны хаба — Фильмы → подбор фильма, Сериалы → подбор сериала, Музыка → концерты.
    (("lz_prem_series", "lz_prem_s_*", "lz_prem_x_s_*", "lz_prem_skip_s_*", "lz_prem_love_s_*", "lz_prem_seen_s_*"),
     "tv_reco"),
    (("lz_prem_music", "lz_prem_m_*", "lz_prem_x_m_*", "lz_prem_skip_m_*", "lz_prem_love_m_*", "lz_prem_seen_m_*"),
     "lz_concerts"),
    (("lz_prem", "lz_prem_*"), "movie_reco"),
    (("movie_g_*", "movie_genre_menu"), "movie_reco"),  # «Выбрать жанр» убран: жанры — в предпочтениях фильмотеки
    ("tv_g_*", "tv_reco"),
    # Гардероб: прежние «Теплее / Прохладнее» и кнопки «Других образов» (поводы, «Ещё сочетания») — главный экран.
    (("w_warm", "w_cool", "w_occ_more_*", "w_occ_go_*", "w_occ_list_*", "w_occ_card_*"), "m_wardrobe"),
)


# В отпуске у Досуга один экран — досуг страны: старые кнопки премьер, рекомендаций и концертов ведут в него.
TRIP_LEISURE_KEYS = ("lz_article", "movie_reco", "tv_reco", "lz_concerts", "lz_conc_*", "lz_reads*", "lz_rdone*", "lz_read_next", "lz_ev*",
                     "lz_lib", "lz_settings")


def _legacy_alias(data, cid=None):
    data = next((target for keys, target in LEGACY_ALIASES if _matches(keys, data)), data)
    if cid is not None and _matches(TRIP_LEISURE_KEYS, data) and vacation.active(cid):
        return "m_leisure"
    return data


async def handle(update, context, remove_reply_keyboard):
    q = update.callback_query
    cid = str(q.message.chat_id)
    bot = context.bot
    data = _legacy_alias(q.data, cid)

    status_used = []

    async def _inline_status(call, *, preserve_message=None):
        if preserve_message is None:  # внутри раздела — на месте; результаты из _KEEP — новым сообщением
            preserve_message = _matches(_KEEP, data)
        status_used.append(True)  # у сценария свой индикатор — отложенный не нужен
        section = home_cache.SECTION_BY_CALLBACK.get(data)
        if section and home_cache.is_ready(section, cid):
            # Экран раздела уже готов («Назад», повторный вход): без индикатора.
            try:
                return await call(_DirectStatus(bot, cid, q, preserve_message))
            except Exception as e:
                _log.error("_inline_status: direct call failed data=%s cid=%s: %r", data, cid, e, exc_info=True)
                await verify.safe_error(bot, cid, e)
                return None
        topic = _status_topic(data)
        stages = _status_stages(data)
        _log.info("_inline_status: data=%s topic=%s cid=%s q_message_id=%s",
                  data, topic, cid, getattr(q.message, "message_id", None))
        status = await util.StatusManager.start_inline(
            q,
            bot=bot,
            cid=cid,
            stages=stages,
            preserve_message=preserve_message,
        )
        # Единый индикатор для долгих inline-сценариев: StatusManager сам
        # ставит тематическую одноколоночную кнопку и обновляет её по этапам.
        try:
            return await call(status)
        except Exception as e:
            _log.error("_inline_status: call failed data=%s cid=%s: %r", data, cid, e, exc_info=True)
            await verify.safe_error(bot, cid, e)
            return None
        finally:
            await status.stop(delete=True)
            _log.info("_inline_status: done data=%s cid=%s", data, cid)

    if not access.is_allowed(cid):
        await bot.send_message(chat_id=cid, text="🔒 Бот приватный. Попроси владельца прислать инвайт.")
        return
    if data in ("m_learn", "m_menu"):
        trainer.cancel(cid)
    if not data.startswith(("game", "a_game")) and data != "noop":
        # Ушёл из игры (Настройки, отпуск, другой раздел): следующий текст в чате — уже не ответ на загадку.
        learning_game.drop_round(cid)
    route = _first(ROUTES, data)
    if route:
        fresh = data in _SECTION_ENTRIES and menu.is_main_menu_markup(getattr(q.message, "reply_markup", None))
        # Один раздел — одно сообщение: новый экран с кнопками заменяет прежний (кроме входа из главного меню и
        # результатов, которые остаются в истории — _KEEP).
        keep = fresh or _matches(_KEEP, data)
        handler = route.handler if keep else _replaced(route.handler, screens_only=True)
        screen_bot = bot if keep else _InPlaceBot(bot, getattr(q, "message", None))
        base = _edits_of(q)
        marks = util.status_marks.set(status_used)  # свой StatusManager обработчика — плашка роутера не нужна
        try:
            task = asyncio.ensure_future(handler(Ctx(screen_bot, cid, q, data, _inline_status, fresh)))
        finally:
            util.status_marks.reset(marks)
        await _run_with_waiting(q, data, task, lambda: bool(status_used), base)
