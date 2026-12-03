import asyncio
import logging

import store
from ui import menu as menu_ui

_log = logging.getLogger(__name__)

REPLY_KB_REMOVED_FLAG = "reply_kb_removed_v7"  # разово снимаем нижнюю Reply-клавиатуру
                                                # «Ассистент» у профилей, где она уже была


def welcome_for(cid):
    """Приветствие с именем пользователя из профиля, если оно уже собрано онбордингом."""
    name = store.get_profile(cid).get("name", "") if cid is not None else ""
    return menu_ui.welcome(name)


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
    """Статус -> правка карточки -> новое сообщение."""
    if status is not None:
        await status.replace(msg.text, entities=msg.entities, reply_markup=msg.reply_markup, **extra)
        return
    if q is not None:
        try:
            await q.message.edit_text(
                msg.text, entities=msg.entities, reply_markup=msg.reply_markup, **extra)
            return
        except Exception:
            _log.debug("_deliver: ignored error", exc_info=True)
    await bot.send_message(
        chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=msg.reply_markup, **extra)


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
    return menu_ui.day_menu(
        menu, cuisine_label=menu.get("cuisine_label") or day_menu.cuisine_label(menu.get("cuisine")),
        # Описание кухни: дома — из списка кухонь; кухня страны отпуска — из гида поездки.
        # Дома — факт дня о кухне (по кругу без повторов), без фактов — описание кухни; в отпуске — из гида поездки.
        intro=(day_menu.cuisine_fact(cid, menu.get("cuisine")) if cid is not None and not vacation.active(cid) else "")
        or day_menu.CUISINE_INTRO.get(menu.get("cuisine"), "")
        or (vacation.local_cuisine_intro(cid) if cid is not None
            and str(menu.get("cuisine") or "").startswith(day_menu.LOCAL_PREFIX) else ""),
        flag=day_menu.cuisine_flag(menu.get("cuisine")),
        show_mine=cid is None or not vacation.active(cid), stats=stats, trip=trip,
        # В отпуске — одно блюдо, которое стоит попробовать, внизу курсивом — статистика поездки.
        trip_dish=day_menu.trip_dish(menu) if trip else None,
        trip_extra=(menu.get("extra") or {}) if trip else None,  # второе: десерт, напиток или закуска
        trip_stats=_trip_food_stats(cid, menu) if trip else None,
        eating_out=vacation.eating_out_line(cid) if trip else "",  # чаевые и курс — для кафе страны
    )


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


PIN_KEY = "food_pinned_recipe"  # один закреплённый рецепт «Из моих продуктов»: {"meal", "cuisine", "idea"}


def pinned_recipe(cid) -> dict | None:
    pin = store.get_profile(cid).get(PIN_KEY)
    return pin if isinstance(pin, dict) and isinstance(pin.get("idea"), dict) and pin["idea"].get("name") else None


def _is_pinned(cid, meal, idea) -> bool:
    pin = pinned_recipe(cid)
    return bool(pin and pin.get("meal") == meal
                and str(pin["idea"].get("name")) == str((idea or {}).get("name") or ""))


def _set_pin(cid, value=None):
    """Пишет или снимает только закрепление, остальной профиль не трогает."""
    def change(profile):
        profile = {key: item for key, item in profile.items() if key != PIN_KEY}
        if value:
            profile[PIN_KEY] = value
        return profile, None
    store.mutate_profile(cid, change)


async def toggle_pin(bot, cid, data, q=None):
    """«Закрепить» (food_pin_<вид>_<кухня>): закрепляет рецепт этого вида на экране «Из моих продуктов»; повторное
    нажатие — снимает. Меняются только кнопки. Рецепта под сообщением нет в кэше — ничего не делаем."""
    import recipe_generation
    meal, _sep, cuisine = data.removeprefix("food_pin_").partition("_")
    cuisine = "" if cuisine in ("", "any") else cuisine
    message = getattr(q, "message", None)
    idea = await asyncio.to_thread(recipe_generation.get_cached_cooking_home_idea, cid, fridge=True, meal=meal)
    name = str((idea or {}).get("name") or "")
    pin = pinned_recipe(cid)
    if pin and pin.get("meal") == meal and (not name or str(pin["idea"].get("name")) in str(
            getattr(message, "text", "") or "")):
        _set_pin(cid)
        pinned = False
    elif name and (message is None or name in str(getattr(message, "text", "") or "")):
        _set_pin(cid, {"meal": meal, "cuisine": cuisine, "idea": idea})
        pinned = True
    else:
        return
    if message is not None:
        try:
            await message.edit_reply_markup(reply_markup=menu_ui.mine_recipe_kb(meal, cuisine, pinned=pinned))
        except Exception:
            _log.debug("toggle_pin: keyboard not changed", exc_info=True)


def mine_card_kb(cid, meal="", cuisine="", message=None):
    """Кнопки рецепта после «Назад» из выбора кухни: «Закрепить» горит, если под сообщением закреплённый рецепт."""
    pin = pinned_recipe(cid)
    pinned = bool(pin and pin.get("meal") == meal
                  and str(pin["idea"]["name"]) in str(getattr(message, "text", "") or ""))
    return menu_ui.mine_recipe_kb(meal, "" if cuisine == "any" else cuisine, pinned=pinned)


async def send_pinned(bot, cid, q=None):
    """«📌 Название» на экране «Из моих продуктов»: закреплённый рецепт на месте экрана; закрепления нет — экран."""
    pin = pinned_recipe(cid)
    if not pin:
        await send_mine_intro(bot, cid, q=q)
        return
    msg = menu_ui.food_menu(pin["idea"], meal=pin.get("meal") or "", from_fridge=True,
                            cuisine=pin.get("cuisine") or "", pinned=True)
    await _deliver(bot, cid, msg, q=q)


async def send_mine_intro(bot, cid, q=None):
    """«Из моих продуктов» (food_mine): экран меняется целиком — объяснение и выбор вида блюда; моих продуктов
    нет — сразу экран «Настроить продукты». Старый экран с чужими кнопками не остаётся."""
    from fridge_model import _fridge_available
    import config
    if not _fridge_available(store.get_list(config.FRIDGE_KEY, str(cid))):
        msg = menu_ui.fridge_empty_for_mine()
    else:
        pin = pinned_recipe(cid)
        msg = menu_ui.mine_intro_screen(pinned_name=str(pin["idea"]["name"]) if pin else "")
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

    if refresh:  # «Другой рецепт» снимает закрепление
        _set_pin(cid)

    async def build(status):
        kind = meal if meal in recipe_generation._HOME_MEAL_LABELS else recipe_generation._home_meal_for_hour(
            datetime.now(config.TZ).hour)
        # Без выбора кухни — любая: в приоритете блюда своей кулинарной книги (борщ, плов, болоньезе) под продукты;
        # «Другой рецепт» → кухня — строго эта кухня.
        known = cuisine in dict(settings.CUISINE_OPTIONS)  # кухня из callback — только из списка
        picked = cuisine if known else None
        chosen = {"meal": kind} if meal == kind else {}  # без выбора — приём пищи по времени суток внутри
        idea = await asyncio.to_thread(recipe_generation.get_cooking_home_idea, cid, None, refresh, picked, **chosen)
        msg = menu_ui.food_menu(idea, meal=kind, from_fridge=True, cuisine=picked or "",
                                pinned=_is_pinned(cid, kind, idea))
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

    if not refresh:
        ready = day_menu.get_cached_day_menu(cid)
        if ready is not None:
            await _deliver(bot, cid, _day_menu_message(ready, cid), status, q)
            return

    async def build_menu(status):
        menu = await asyncio.to_thread(day_menu.get_day_menu, cid, None, refresh, cuisine)
        msg = _day_menu_message(menu, cid)
        await status.replace(msg.text, entities=msg.entities, reply_markup=msg.reply_markup)

    await _with_food_status(bot, cid, status, q, build_menu)
