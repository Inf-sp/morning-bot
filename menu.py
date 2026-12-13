import asyncio
import logging

import store
from ui import menu as menu_ui

_log = logging.getLogger(__name__)

REPLY_KB_REMOVED_FLAG = "reply_kb_removed_v7"  # разово снимаем нижнюю Reply-клавиатуру
                                                # «Ассистент» у профилей, где она уже была


def welcome_for(cid):
    """Приветствие с именем из профиля и городом из Настроек (в отпуске — город поездки), если они уже есть."""
    if cid is None:
        return menu_ui.welcome()
    import util
    place = store.get_settings(cid) or {}
    cc = str(place.get("cc") or "").upper()
    # Город и страна — «Alkmaar, NL», как в шапке «Моего дня» (домашний стиль бота).
    return menu_ui.welcome(store.get_profile(cid).get("name", ""), place.get("city", ""),
                           cc or str(place.get("country") or ""), util.flag_from_cc(cc))


def main_menu_kb():
    return menu_ui.main_menu_kb()


# Общие кнопки текущего и старого (с Кино/Музыкой/Книгами/Играми — их больше нет) главного меню:
# старые меню в истории чата тоже распознаются.
_MAIN_MENU_CALLBACKS = {"m_myday", "m_wardrobe", "m_food", "m_learn", "m_settings"}


def is_main_menu_markup(markup):
    """Распознаёт главное меню, включая сообщения из версии до персистентного id."""
    callbacks = {
        button.callback_data
        for row in getattr(markup, "inline_keyboard", [])
        for button in row
        if getattr(button, "callback_data", None)
    }
    return _MAIN_MENU_CALLBACKS.issubset(callbacks)


def main_menu_screen(cid=None):
    msg = welcome_for(cid)
    return msg.text, msg.entities, main_menu_kb()


def inactivity_reminder():
    return menu_ui.inactivity_reminder()


def menu_screen(key, cid=None):
    if key == "m_learn":
        import learning
        home = learning.build_learning_home(cid) if cid is not None else {"has_material": False, "lang_code": "nl"}
        msg = menu_ui.learning_menu(home)
    else:
        msg = menu_ui.menu_screen(key)
    return msg.text, msg.entities, msg.reply_markup


async def _deliver(bot, cid, msg, status=None, q=None, **extra):
    """Статус -> правка карточки -> новое сообщение. Возвращает сообщение экрана (если известно)."""
    if status is not None:
        await status.replace(msg.text, entities=msg.entities, reply_markup=msg.reply_markup, **extra)
        return getattr(status, "message", None)
    if q is not None:
        try:
            await q.message.edit_text(
                msg.text, entities=msg.entities, reply_markup=msg.reply_markup, **extra)
            return q.message
        except Exception:
            _log.debug("_deliver: ignored error", exc_info=True)
    return await bot.send_message(
        chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=msg.reply_markup, **extra)


def _dish_of_day_fact(menu) -> str:
    """Факт под заголовком Кухни про блюдо дня (то же, что на экране: ужин, иначе обед, иначе завтрак). Факта ещё
    нет (меню собрано раньше) — пусто, а факт дописывается фоном к следующему открытию."""
    import day_menu
    import util
    dishes = (menu or {}).get("dishes") or {}
    dish = next((dishes[meal] for meal in menu_ui.DISH_OF_DAY_ORDER if (dishes.get(meal) or {}).get("name")), None)
    if not dish:
        return ""
    fact = day_menu.dish_fact(menu.get("cuisine"), dish)
    if not fact:
        util.build_off_loop(("dish_fact", str(dish["name"])), day_menu.extend_dish_facts, (),
                            [(dish["name"], dish.get("note") or "")])
    return fact


def _day_menu_message(menu, cid=None):
    import config
    import day_menu
    import vacation
    stats = None
    if cid is not None and not vacation.active(cid):  # внизу — какая кухня завтра; в отпуске строки нет
        from datetime import datetime, timedelta
        import settings as user_settings
        tomorrow = datetime.now(config.TZ).date() + timedelta(days=1)
        # Завтра — та кухня, что реально будет: после «Пропустить» сегодня — без повтора сегодняшней.
        stats = {"tomorrow": day_menu.cuisine_label(day_menu.planned_cuisine(cid, tomorrow, menu.get("cuisine"))),
                 "favorites": len(user_settings.cuisines(cid) or [])}
    trip = cid is not None and vacation.active(cid)
    if not trip:  # у блюда дня — ингредиенты: из ответа ИИ или выверенной базы (меню, собранное раньше, — тоже)
        menu = {**menu, "dishes": {meal: {**dish, "ingredients": day_menu.dish_ingredients(menu.get("cuisine"), dish)}
                                   for meal, dish in (menu.get("dishes") or {}).items()}}
    return menu_ui.day_menu(
        menu, cuisine_label=menu.get("cuisine_label") or day_menu.cuisine_label(menu.get("cuisine")),
        # Дома — только факт про блюдо дня (data/dish_facts.json, факт кухни с этим блюдом или факт ИИ); нет —
        # строки нет: общее описание кухни — не факт. В отпуске — описание кухни; кухня страны — из гида поездки.
        intro=_dish_of_day_fact(menu) if cid is not None and not vacation.active(cid) else (
        day_menu.CUISINE_INTRO.get(menu.get("cuisine"), "")
        or (vacation.local_cuisine_intro(cid) if cid is not None
            and str(menu.get("cuisine") or "").startswith(day_menu.LOCAL_PREFIX) else "")),
        flag=day_menu.cuisine_flag(menu.get("cuisine")),
        show_mine=cid is None or not vacation.active(cid), stats=stats, trip=trip,
        # В отпуске — одно блюдо, которое стоит попробовать, внизу курсивом — статистика поездки.
        trip_dish=day_menu.trip_dish(menu) if trip else None,
        trip_extra=(menu.get("extra") or {}) if trip else None,  # второе: десерт, напиток или закуска
        trip_stats=_trip_food_stats(cid, menu) if trip else None,
        eating_out=vacation.eating_out_line(cid) if trip else "",  # чаевые и курс — для кафе страны
        restaurants_url=_restaurants_url(cid),  # «Куда сходить» — сразу ссылкой на статью
    )


def _link_when_ready(bot, cid, message, markup, building) -> None:
    """Статья «Куда сходить» собирается, а экран Кухни уже открыт: дождаться сборки фоном и заменить кнопку food_rest
    ссылкой на этом же экране — правкой одних кнопок и только если экран не менялся (пользователь не ушёл)."""
    message_id = getattr(message, "message_id", None)
    if building is None or message_id is None or markup is None:
        return
    import telegram_runtime
    import util
    edits = telegram_runtime.message_content_edits(cid, message_id)

    async def swap():
        await building
        import restaurants
        url = restaurants.article_url(cid)
        if not url or telegram_runtime.message_content_edits(cid, message_id) != edits:
            return
        try:
            await bot.edit_message_reply_markup(chat_id=cid, message_id=message_id,
                                                reply_markup=menu_ui.with_restaurants_url(markup, url))
        except Exception:
            _log.debug("restaurants link swap skipped", exc_info=True)

    util.background(swap(), "restaurants link")


def _restaurants_url(cid) -> str:
    if cid is None:
        return ""
    import restaurants
    return restaurants.article_url(cid)


def _trip_food_stats(cid, menu) -> dict:
    """День поездки: {day, days}."""
    import datetime as _dt
    import config
    import vacation
    current = vacation.state(cid) or {}
    today = _dt.datetime.now(config.TZ).date()
    try:
        since = _dt.date.fromisoformat(current.get("since") or "")
    except ValueError:
        since = None
    try:
        until = _dt.date.fromisoformat(current.get("until") or "")
    except ValueError:
        until = None
    return {"day": (today - since).days + 1 if since else 0,
            "days": (until - since).days + 1 if since and until else 0}


async def send_trip_dish(bot, cid, status=None, q=None):
    """«Другое блюдо» в отпуске: следующее блюдо набора, набор кончился — новый."""
    import asyncio
    import day_menu
    menu = await asyncio.to_thread(day_menu.next_trip_dish, cid)
    await _deliver(bot, cid, _day_menu_message(menu, cid), status, q)


async def _with_food_status(bot, cid, status, q, build):
    """Собирает экран Готовки с индикатором ожидания; ошибки — дружелюбным экраном."""
    import util
    import verify

    owns_status = status is None
    if status is None:
        if q is not None:
            status = await util.StatusManager.start_inline(
                q, bot=bot, cid=cid, stages=util.StatusManager.TOPIC_STAGES["food"],
                preserve_message=True,
            )
        else:
            status = await util.StatusManager.start(
                bot, cid, stages=util.StatusManager.TOPIC_STAGES["food"])
    try:
        await build(status)
    except Exception as error:
        await verify.safe_error(bot, cid, error, back="m_food")
    finally:
        if owns_status:
            await status.stop(delete=True)


async def send_mine_intro(bot, cid, q=None):
    """«Из моих продуктов» (food_mine): экран меняется целиком — объяснение и выбор вида блюда; моих продуктов
    нет — сразу экран «Настроить продукты». Старый экран с чужими кнопками не остаётся."""
    from fridge_model import _fridge_available
    import config
    if not _fridge_available(store.get_list(config.FRIDGE_KEY, str(cid))):
        msg = menu_ui.fridge_empty_for_mine()
    else:
        msg = menu_ui.mine_intro_screen()
    await _deliver(bot, cid, msg, q=q)


async def send_mine_cuisines(bot, cid, meal, q=None):
    """«Из моих продуктов» → вид блюда (food_mine_k_<вид>): экран меняется на выбор кухни; рецепт — после неё.
    Моих продуктов нет — экран «Настроить продукты»."""
    from fridge_model import _fridge_available
    import config
    import settings
    if not _fridge_available(store.get_list(config.FRIDGE_KEY, str(cid))):
        msg = menu_ui.fridge_empty_for_mine()
    else:
        msg = menu_ui.mine_cuisine_screen(meal, settings.CUISINE_OPTIONS)
    await _deliver(bot, cid, msg, q=q)


async def send_mine_recipe(bot, cid, status=None, refresh=False, cuisine=None, meal=None):
    """«Из моих продуктов»: рецепт из отмеченных моих продуктов. meal — выбор: завтрак, обед, ужин, выпечка,
    закуска, суп (без выбора — по времени суток). cuisine — кухня из «Другого рецепта»; без неё — любая."""
    import recipe_generation
    from datetime import datetime
    from fridge_model import _fridge_available
    import config
    import settings

    if not _fridge_available(store.get_list(config.FRIDGE_KEY, str(cid))):
        msg = menu_ui.fridge_empty_for_mine()
        await _deliver(bot, cid, msg, status)
        return

    async def build(status):
        kind = meal if meal in recipe_generation._HOME_MEAL_LABELS else recipe_generation._home_meal_for_hour(
            datetime.now(config.TZ).hour)
        # Без выбора кухни — любая: в приоритете блюда своей кулинарной книги (борщ, плов, болоньезе) под продукты;
        # «Другой рецепт» → кухня — строго эта кухня.
        known = cuisine in dict(settings.CUISINE_OPTIONS)  # кухня из callback — только из списка
        picked = cuisine if known else None
        chosen = {"meal": kind} if meal == kind else {}  # без выбора — приём пищи по времени суток внутри
        again = refresh
        if not again and chosen:
            # Та же кухня ещё раз (через «Назад») — новый рецепт, а не тот же из кэша.
            ready = await asyncio.to_thread(recipe_generation.get_cached_cooking_home_idea, cid, fridge=True, **chosen)
            again = ready is not None and recipe_generation.cuisine_matches(ready.get("cuisine"), picked)
        try:
            idea = await asyncio.to_thread(recipe_generation.get_cooking_home_idea, cid, None, again, picked,
                                           **chosen)
        except recipe_generation.CuisineUnavailable:
            msg = menu_ui.mine_cuisine_unavailable(kind, picked)  # не чужая кухня вместо выбранной
            await status.replace(msg.text, entities=msg.entities, reply_markup=msg.reply_markup)
            return
        msg = menu_ui.food_menu(idea, meal=kind, from_fridge=True, cuisine=picked or "")
        await status.replace(msg.text, entities=msg.entities, reply_markup=msg.reply_markup)

    await _with_food_status(bot, cid, status, None, build)


async def send_food_menu(bot, cid, status=None, refresh=False, q=None, meal=None, cuisine=None):
    """Главный экран Готовки — меню на день; meal — полный рецепт блюда этого приёма пищи.

    Меню дня берётся из кэша мгновенно (ночной прогрев); без кэша или по
    «✨ Другое меню на сегодня» (refresh, cuisine) собирается один раз с индикатором.
    """
    import asyncio
    import day_menu

    if meal in day_menu.MEALS:
        async def build_recipe(status):
            try:
                idea = await asyncio.to_thread(day_menu.dish_recipe, cid, meal)
            except Exception:
                # Рецепт другого блюда не подставляем — честно говорим, что сейчас не собрать, а не общую ошибку.
                _log.warning("dish recipe not ready cid=%s meal=%s", cid, meal, exc_info=True)
                dish = ((day_menu.get_cached_day_menu(cid) or {}).get("dishes") or {}).get(meal) or {}
                msg = menu_ui.dish_recipe_unavailable(dish.get("name"), meal)
            else:
                msg = menu_ui.food_menu(idea, meal=meal)
            await status.replace(msg.text, entities=msg.entities, reply_markup=msg.reply_markup)

        await _with_food_status(bot, cid, status, q, build_recipe)
        return

    building = None
    try:  # статьи темы недели ещё нет — собирается фоном; статьи в городе не было — кнопка станет ссылкой на экране
        import restaurants
        building = restaurants.kick(cid)
        if restaurants.article_url(cid):
            building = None  # кнопка уже ссылка (прежняя статья города)
    except Exception:
        _log.debug("restaurants kick skipped", exc_info=True)

    if not refresh:
        ready = day_menu.get_cached_day_menu(cid)
        if ready is not None:
            msg = _day_menu_message(ready, cid)
            _link_when_ready(bot, cid, await _deliver(bot, cid, msg, status, q), msg.reply_markup, building)
            return

    async def build_menu(status):
        menu = await asyncio.to_thread(day_menu.get_day_menu, cid, None, refresh, cuisine, False)
        msg = _day_menu_message(menu, cid)
        await status.replace(msg.text, entities=msg.entities, reply_markup=msg.reply_markup)
        _link_when_ready(bot, cid, getattr(status, "message", None), msg.reply_markup, building)

    await _with_food_status(bot, cid, status, q, build_menu)
