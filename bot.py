import asyncio
import logging
import time
from datetime import datetime, timezone

from telegram import InaccessibleMessage, ReplyKeyboardRemove, Update
from telegram.constants import ChatType
from telegram.error import Conflict, TelegramError
from telegram.request import HTTPXRequest
from telegram.ext import (Application, ApplicationHandlerStop, CommandHandler, MessageHandler, filters,
                          ContextTypes, CallbackQueryHandler, PollAnswerHandler, TypeHandler)

import config
import ai
import store
import storage_driver
import callback_topics
import access
import menu
import bot_callbacks
import bot_text
import myday
import wardrobe
import learning_dictionary as dictionary
import trainer
import learning
import settings
import leisure_movies
import leisure_collection
import leisure_concerts
import weather
import verify
import secure
import service_monitor
import home_cache
from process_guard import PollingLease, process_identity
import onboard
import tracking
import util
import vacation
from telegram_runtime import MenuCleanupBot as _MenuCleanupBot, RetryingHTTPXRequest as _RetryingHTTPXRequest
from deploy_report import (
    get_app_version,
    maybe_send_admin_deploy_notification,
)

_log = logging.getLogger(__name__)

TZ = config.TZ
CHAT_ID = config.CHAT_ID
_PROCESS_STARTED_AT = datetime.now(TZ).isoformat()
_RECENT_HOME_OPENINGS = {}
_HOME_OPENING_DEDUP_SECONDS = 3
_HOME_WARM_SCHEDULE = (
    ("wardrobe", "00:00"),
    ("cooking", "00:05"),
    ("learning", "00:10"),
    ("leisure", "00:15"),
    ("myday", "00:20"),
)
# Повторы ночного прогрева: перестраивают только разделы без кэша на сегодня.
_HOME_WARM_RETRY_TIMES = ("03:00", "06:00")


def _claim_home_opening(cid, message_id, data):
    """Не запускает повторно долгий главный экран от двойного тапа."""
    if data not in callback_topics.LONG_HOME_CALLBACKS:
        return True
    now = asyncio.get_running_loop().time()
    key = (str(cid), str(message_id or ""), data)
    expired = [item for item, seen_at in _RECENT_HOME_OPENINGS.items()
               if now - seen_at >= _HOME_OPENING_DEDUP_SECONDS]
    for item in expired:
        _RECENT_HOME_OPENINGS.pop(item, None)
    if key in _RECENT_HOME_OPENINGS:
        return False
    _RECENT_HOME_OPENINGS[key] = now
    return True


def _home_opening_done(cid, message_id, data):
    """Первое нажатие раздела закончилось: второе, ждавшее очереди чата, тоже повтор — отсчёт с конца первого."""
    key = (str(cid), str(message_id or ""), data)
    if key in _RECENT_HOME_OPENINGS:
        _RECENT_HOME_OPENINGS[key] = asyncio.get_running_loop().time()


async def _remove_reply_kb_once(bot, cid):
    """Разово снимает нижнюю Reply-клавиатуру «Ассистент» у профилей, где она уже
    была показана (Telegram держит клавиатуру, пока явно не пришлёт другую)."""
    prof = store.get_profile(cid)
    if prof.get(menu.REPLY_KB_REMOVED_FLAG):
        return
    try:
        msg = await bot.send_message(chat_id=cid, text=".", reply_markup=ReplyKeyboardRemove())
        await bot.delete_message(chat_id=cid, message_id=msg.message_id)
    except Exception:
        return
    store.mutate_profile(cid, lambda profile: (
        {**profile, menu.REPLY_KB_REMOVED_FLAG: True}, None,
    ))


# ---------- Доступ ----------
_NO_ACCESS = "🔒 Бот приватный. Попроси владельца прислать инвайт."
_NO_ACCESS_EVERY = 3600  # чужой пишет подряд — отказ раз в час


async def access_gate(update, context):
    """Единственная проверка доступа, раньше всех обработчиков: свои идут дальше, чужие — никогда. Отказ не отправился — тоже:
    после обычной ошибки PTB сам пускает обновление к следующим обработчикам. В личке id чата и человека — один; у ответа на
    викторину чата нет."""
    who = update.effective_chat or update.effective_user
    try:
        if who is not None and access.is_allowed(who.id):
            return
        await _meet_stranger(update, context.bot)
    except TelegramError as error:
        _log.info("access gate: answer not delivered chat=%s: %s", getattr(who, "id", "?"), error)
    except Exception:
        _log.exception("access gate failed chat=%s", getattr(who, "id", "?"))
    raise ApplicationHandlerStop


async def _meet_stranger(update, bot):
    """Чужой: инвайт (/start <код>), приглашение владельца из контактов (t.me/botinvite/<bot>) или отказ — на кнопку
    всплывающим, на сообщения раз в час, на /start всегда. Вне лички бот молчит."""
    if update.callback_query:  # доступ закрыли, а кнопки в чате остались
        await update.callback_query.answer(_NO_ACCESS, show_alert=True)
        return
    message = update.message
    if message is None or message.chat.type != ChatType.PRIVATE:
        return
    cid = str(message.chat.id)
    if message.write_access_allowed:
        inviter = invite_inviter(message)
        if access.is_owner(inviter.get("id")):
            access.allow_user(cid)
            tracking.touch(cid)
            await onboard.start(bot, cid, inviter=str(inviter.get("first_name") or "").strip())
        return
    command, *args = (message.text or "").split() or [""]
    started = command.lower().split("@")[0] == "/start"
    if started and args:
        if access.use_invite(args[0], cid):
            tracking.touch(cid)
            await onboard.start(bot, cid)
        else:
            await bot.send_message(chat_id=cid, text="🔒 Инвайт не подходит или устарел. Попроси у владельца новый.")
        return
    if started or not util.ttl_get("no_access", cid, _NO_ACCESS_EVERY):
        util.ttl_set("no_access", cid, True)
        await bot.send_message(chat_id=cid, text=_NO_ACCESS)


async def start(update, context):
    cid = str(update.effective_chat.id)
    await _remove_reply_kb_once(context.bot, cid)
    msg = menu.welcome_for(cid)
    await context.bot.send_message(
        chat_id=cid,
        text=msg.text,
        entities=msg.entities,
        reply_markup=menu.main_menu_kb(),
        transient=True,
    )


# ---------- Диспетчер инлайн-кнопок ----------
async def _open_home_instead(q, bot):
    """Кнопка под слишком старым или удалённым сообщением — главное меню новым сообщением, а не тишина."""
    try:
        await q.answer()
    except Exception:
        _log.debug("home instead: answer failed", exc_info=True)
    cid = str(q.message.chat.id)
    msg = menu.welcome_for(cid)
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=menu.main_menu_kb(),
                           transient=True)


async def answer_callback(update, context):
    q = update.callback_query
    bot = context.bot
    if isinstance(q.message, InaccessibleMessage):  # Telegram уже не отдаёт это сообщение: править нечего
        await _open_home_instead(q, bot)
        return
    cid = str(q.message.chat_id)
    data = str(getattr(q, "data", "") or "")
    if not _claim_home_opening(cid, getattr(q.message, "message_id", None), data):
        await q.answer()
        return
    topic = bot_callbacks._status_topic(data) or "Меню"
    budget = 15 if topic in {"myday", "wardrobe", "food", "leisure"} else 10
    trace = tracking.start_action(cid, topic, data or "callback", budget_seconds=budget)
    home_section = home_cache.SECTION_BY_CALLBACK.get(data)
    opened_at = time.monotonic()
    ok = True
    marker = getattr(bot, "mark_transient_message", None)
    if marker and menu.is_main_menu_markup(getattr(q.message, "reply_markup", None)):
        marker(cid, q.message.message_id)
    import ack
    ack.set_callback(cid, getattr(q, "id", None))  # служебные фразы — эфемерным ответом на это нажатие
    answer_task = asyncio.create_task(q.answer())
    # Даём answerCallbackQuery начать отправку до синхронного чтения БД в обработчике.
    await asyncio.sleep(0)
    try:
        await bot_callbacks.handle(update, context, _remove_reply_kb_once)
    except Exception as e:
        ok = False
        # Страховка: необработанное исключение в ветке диспетчера без собственного
        # try/except иначе оставляло пользователя с "зависшей" кнопкой и без ответа.
        await verify.safe_error(bot, cid, e)
    finally:
        try:
            await answer_task
        except Exception:
            _log.debug("answer_callback: ignored error", exc_info=True)
        _home_opening_done(cid, getattr(q.message, "message_id", None), data)
        seconds = time.monotonic() - opened_at
        # Учёт активности и задержек пишет в БД — уже после ответа и вне event loop.
        await asyncio.to_thread(_record_callback, cid, trace, ok, home_section, seconds)


def _record_callback(cid, trace, ok, home_section, seconds):
    try:
        tracking.touch(cid)
        tracking.finish_action(trace, ok=ok)
        if home_section:
            tracking.touch_section(cid, home_section)
            cached = home_cache.is_ready(home_section, cid)
            _log.info("home_open section=%s seconds=%.2f cached=%s", home_section,
                      seconds, "yes" if cached else "no")
    except Exception:
        _log.exception("answer_callback: recording failed cid=%s", cid)


# ---------- Текстовый роутер ----------
async def text_router(update, context):
    cid = str(update.effective_chat.id)
    bot = context.bot
    trace = tracking.start_action(cid, "Ассистент", "text", budget_seconds=20)
    ok = True
    try:
        await bot_text.handle(update, context, _remove_reply_kb_once)
    except Exception as e:
        ok = False
        # Без этой страховки необработанное исключение внутри любой ветки роутера
        # (тренажёр, добавление в словарь и т.д.) оставляло пользователя без ответа.
        await verify.safe_error(bot, cid, e)
    finally:
        tracking.finish_action(trace, ok=ok)


STALE_MESSAGE_SECONDS = 10 * 60  # сообщение, пролежавшее дольше (бот был выключен), не обрабатываем


async def _skip_stale_message(update, _context):
    """Перезапуск больше не выбрасывает очередь: свежие сообщения обрабатываются, а пролежавшие дольше
    STALE_MESSAGE_SECONDS (долгий простой) — нет, чтобы бот не отвечал на старое. Нажатия кнопок — всегда.
    Правки отправленного (и каждый шаг трансляции геопозиции) — не новые сообщения: update.message у них нет."""
    if getattr(update, "edited_message", None) is not None:
        raise ApplicationHandlerStop
    message = getattr(update, "message", None)
    sent = getattr(message, "date", None)
    if sent is not None and (datetime.now(timezone.utc) - sent).total_seconds() > STALE_MESSAGE_SECONDS:
        _log.info("skip stale message chat=%s age=%.0fs", getattr(update.effective_chat, "id", "?"),
                  (datetime.now(timezone.utc) - sent).total_seconds())
        raise ApplicationHandlerStop


def invite_inviter(message) -> dict:
    """Кто пригласил по t.me/botinvite/<bot> (Bot API 10.5, `WriteAccessAllowed.inviter`); PTB 22.8 кладёт поле
    в api_kwargs. Нет приглашения — {}."""
    allowed = getattr(message, "write_access_allowed", None)
    inviter = getattr(allowed, "inviter", None) or (getattr(allowed, "api_kwargs", None) or {}).get("inviter")
    if inviter is not None and not isinstance(inviter, dict):
        inviter = inviter.to_dict()
    return inviter or {}


async def message_activity_handler(update, _context):
    """Учитывает любое сообщение, включая команды, документы и геопозицию."""
    tracking.touch(update.effective_chat.id)


async def document_handler(update, context):
    cid = str(update.effective_chat.id)
    if not store.add_wardrobe_mode.get(cid):
        return
    doc = update.message.document
    if (doc.file_size or 0) > secure.MAX_DOC_BYTES:
        await update.message.reply_text("Файл слишком большой. Пришли список вещей текстом или файлом до 100 КБ.")
        return
    try:
        f = await context.bot.get_file(doc.file_id)
        body = await f.download_as_bytearray()
        txt = secure.clamp(body.decode("utf-8", errors="ignore"))
    except Exception as e:
        await verify.safe_error(context.bot, cid, e)
        return
    await wardrobe.ingest(context.bot, cid, txt)


async def photo_handler(update, context):
    cid = str(update.effective_chat.id)
    tracking.touch(cid)
    pending = store.pending_input.get(cid)
    # Фото вещи — «Примерка» в Гардеробе: после «Добавить вещь» и просто так (другого ввода бот не ждёт).
    if pending not in (None, "wardrobe_add", "wardrobe_add_set", "wardrobe_fit"):
        return
    store.pending_input.pop(cid, None)
    photo = update.message.photo[-1]
    if (photo.file_size or 0) > 8 * 1024 * 1024:
        store.pending_input[cid] = pending
        await update.message.reply_text("Фото слишком большое. Пришли снимок до 8 МБ или опиши вещь текстом.")
        return
    try:
        f = await context.bot.get_file(photo.file_id)
        body = await f.download_as_bytearray()
    except Exception as e:
        await verify.safe_error(context.bot, cid, e)
        return
    await wardrobe.add_item_photo(
        context.bot, cid, body, "image/jpeg", secure.clamp(update.message.caption or ""))


async def poll_answer_handler(update, context):
    import learning_game
    if await learning_game.game_poll_answer(context.bot, update.poll_answer):
        return  # викторина-подсказка «Угадай слово»
    await trainer.handle_poll_answer(context.bot, update.poll_answer)


# ---------- Команды-обёртки ----------
async def settings_command(update, context):
    store.pending_input.pop(str(update.effective_chat.id), None)
    await settings.send_home(context.bot, update.effective_chat.id)

async def site_command(update, context):
    import daily_site
    cid = str(update.effective_chat.id)
    store.pending_input.pop(cid, None)
    await daily_site.send_screen(context.bot, cid)

async def admin_command(update, context):
    cid = update.effective_chat.id
    if not access.is_owner(cid):
        await settings.send_admin(context.bot, cid)
        return
    store.pending_input.pop(str(cid), None)
    await settings.send_admin(context.bot, cid)

async def menu_command(update, context):
    cid = str(update.effective_chat.id)
    store.pending_input.pop(cid, None)
    text, entities, kb = menu.main_menu_screen(cid)
    await context.bot.send_message(
        chat_id=cid,
        text=text,
        entities=entities,
        reply_markup=kb,
        transient=True,
    )


async def admin_debug_api_command(update, context):
    store.pending_input.pop(str(update.effective_chat.id), None)
    import admin as _admin
    await settings._admin_guard(context.bot, update.effective_chat.id, _admin.send_api_ai)


async def admin_debug_llm_command(update, context):
    store.pending_input.pop(str(update.effective_chat.id), None)
    import admin as _admin
    await settings._admin_guard(context.bot, update.effective_chat.id, _admin.send_api_ai)


async def admin_logs_command(update, context):
    store.pending_input.pop(str(update.effective_chat.id), None)
    import admin as _admin
    await settings._admin_guard(context.bot, update.effective_chat.id, _admin.send_logs)


# ---------- Расписание ----------
def _ptb_days(weekdays) -> tuple:
    """Дни недели Python (0 — понедельник) → дни JobQueue.run_daily (0 — воскресенье)."""
    return tuple((day + 1) % 7 for day in weekdays)


def _slot_due(context, cid, kind):
    """Рассылка запускается во все свои варианты времени; пользователю — только в выбранное."""
    return settings.notif_due(cid, kind, getattr(getattr(context, "job", None), "data", None))


async def job_weather_warn(context: ContextTypes.DEFAULT_TYPE):
    for cid in access.get_allowed_cids():
        if not settings.notif_on(cid, "weather_warn") or not _slot_due(context, cid, "weather_warn"):
            continue
        try:
            await settings.send_scheduled_notification(context.bot, cid, "weather_warn")
        except Exception:
            logging.exception("job_weather_warn failed for cid=%s", cid)


@ai.background_job
async def job_warm_myday(context: ContextTypes.DEFAULT_TYPE):
    """Днём каждые 20 минут: «Мой день» со свежей погодой в кэше — открывается сразу, а не собирается по нажатию; у кого
    открыт сайт — изменившийся день уходит туда же."""
    import daily_site
    import myday
    for cid in access.get_allowed_cids():
        if tracking.has_active_actions():
            return
        try:
            await myday.refresh_day_cache(cid)
            await daily_site.sync(cid)
        except Exception:
            logging.exception("job_warm_myday failed for cid=%s", cid)


@ai.background_job
async def job_warm_weather_cache(context: ContextTypes.DEFAULT_TYPE):
    seen = set()
    for cid in access.get_allowed_cids():
        try:
            s = store.get_settings(cid)
            key = (round(s["lat"], 2), round(s["lon"], 2))
            if key in seen:
                continue
            seen.add(key)
            await asyncio.to_thread(weather.fetch_weather, s["lat"], s["lon"], 2)
        except Exception:
            logging.exception("job_warm_weather_cache failed for cid=%s", cid)


@ai.background_job
async def job_warm_movie_premieres_cache(context: ContextTypes.DEFAULT_TYPE):
    """Ночью обновляет витрины кинопремьер по одной на страну."""
    seen_countries = set()
    for cid in access.get_allowed_cids():
        if tracking.has_active_actions():
            logging.info("movie premieres warm skipped: user action active")
            return
        try:
            country_code = str(store.get_settings(cid).get("cc") or "NL").upper()
            if country_code in seen_countries:
                continue
            seen_countries.add(country_code)
            await leisure_movies.warm_movie_premieres_cache(cid)
        except Exception:
            logging.exception("job_warm_movie_premieres_cache failed for cid=%s", cid)


async def job_new_seasons(context: ContextTypes.DEFAULT_TYPE):
    """«Новые сезоны» ночью: каждый день — только недавно добавленные сериалы, по понедельникам — все заново."""
    import leisure_movies
    force = datetime.now(config.TZ).weekday() == 0
    for cid in access.get_allowed_cids():
        try:
            await asyncio.to_thread(leisure_movies.favorite_new_seasons_report, cid, force=force)
        except Exception:
            logging.exception("job_new_seasons failed for cid=%s", cid)


async def job_site_pictures(context: ContextTypes.DEFAULT_TYPE):
    """Постеры и фото артистов для сайта — ночью, у тех, кто открыл сайт (docs/site.md)."""
    import daily_site
    for cid in access.get_allowed_cids():
        try:
            await daily_site.warm(cid)
        except Exception:
            logging.exception("job_site_pictures failed for cid=%s", cid)


async def job_db_backup(context: ContextTypes.DEFAULT_TYPE):
    """Раз в неделю копия базы уходит с сервера — файлом владельцу (docs/admin.md)."""
    import db_backup
    try:
        await db_backup.send(context.bot)
    except Exception:
        logging.exception("job_db_backup failed")


@ai.background_job
async def job_vacation_return(context: ContextTypes.DEFAULT_TYPE):
    """День возвращения из отпуска: домашний город обратно."""
    try:
        await vacation.finish_due(context.bot)
    except Exception:
        logging.exception("job_vacation_return failed")


async def job_daily_words(context: ContextTypes.DEFAULT_TYPE):
    for cid in access.get_allowed_cids():
        if not settings.notif_on(cid, "daily_words") or not _slot_due(context, cid, "daily_words"):
            continue
        if settings.notification_paused(cid, "daily_words"):
            continue  # в отпуске «Обучение» — на языке страны, рассылка слов на паузе
        try:
            await settings.send_scheduled_notification(context.bot, cid, "daily_words")
        except Exception:
            logging.exception("job_daily_words failed for cid=%s", cid)

async def job_evening_quiz(context: ContextTypes.DEFAULT_TYPE):
    """«Вечернее повторение»: викторина Telegram по утреннему слову дня — тем, у кого включено «Обучение языку»."""
    import dictionary_morning
    for cid in access.get_allowed_cids():
        import notif_options
        if (not settings.notif_on(cid, "daily_words") or settings.notification_paused(cid, "daily_words")
                or notif_options.get(cid, "daily_words", "quiz") == "off"):
            continue
        try:
            await dictionary_morning.send_evening_quiz(context.bot, cid)
        except Exception:
            logging.exception("job_evening_quiz failed for cid=%s", cid)


@ai.background_job
async def job_refresh_concerts_cache(context: ContextTypes.DEFAULT_TYPE):
    """Прогревает недельный кэш концертов перед уведомлением «Концерты недели» (пт, с 09:00),
    чтобы само уведомление и последующие интерактивные «Концерты» читали кэш, а не ждали Ticketmaster."""
    for cid in access.get_allowed_cids():
        if not settings.notif_on(cid, "weekend_events"):
            continue
        try:
            await leisure_concerts.refresh_concerts_cache(cid)
        except Exception:
            logging.exception("job_refresh_concerts_cache failed for cid=%s", cid)

async def job_weekend_events(context: ContextTypes.DEFAULT_TYPE):
    """«Концерты недели»: каждый день — анонсы и напоминания концертов твоих артистов, в пятницу — обзор."""
    for cid in access.get_allowed_cids():
        if not settings.notif_on(cid, "weekend_events") or not _slot_due(context, cid, "weekend_events"):
            continue
        try:
            await settings.send_scheduled_notification(context.bot, cid, "weekend_events")
        except Exception:
            logging.exception("job_weekend_events failed for cid=%s", cid)


@ai.background_job
async def job_ns_disruptions(context: ContextTypes.DEFAULT_TYPE):
    """Каждые 10 минут 06:00–23:00: новые сбои NS и восстановление движения."""
    import ns_alerts

    if not config.NS_API_KEY or not ns_alerts.is_active_time():
        return
    for cid in access.get_allowed_cids():
        for kind in (ns_alerts.KIND,):
            if not settings.notif_on(cid, kind) or not settings.notification_available(cid, kind):
                continue
            try:
                await settings.send_scheduled_notification(context.bot, cid, kind)
            except Exception:
                logging.exception("job_ns_disruptions failed for cid=%s kind=%s", cid, kind)


@ai.background_job
async def job_flight_deals(context: ContextTypes.DEFAULT_TYPE):
    """Каждые 10 минут 07:00–23:00: новые публикации авиадилов из Амстердама."""
    import flight_deals

    if not config.FLIGHT_DEAL_FEEDS or not flight_deals.is_active_time():
        return
    cids = [cid for cid in access.get_allowed_cids()
            if settings.notification_available(cid, flight_deals.KIND)
            and settings.notif_on(cid, flight_deals.KIND)]
    if not cids:
        return
    # Ленты читаются один раз на всех пользователей.
    deals = await asyncio.to_thread(flight_deals.current_deals)
    if deals is None:
        return
    for cid in cids:
        try:
            await flight_deals.check_user(
                settings._NotificationTrackingBot(context.bot, flight_deals.KIND), cid, deals)
        except Exception:
            logging.exception("job_flight_deals failed for cid=%s", cid)


async def job_evening_weather(context: ContextTypes.DEFAULT_TYPE):
    for cid in access.get_allowed_cids():
        if not settings.notif_on(cid, "evening_weather") or not _slot_due(context, cid, "evening_weather"):
            continue
        try:
            await settings.send_scheduled_notification(context.bot, cid, "evening_weather")
        except Exception:
            logging.exception("job_evening_weather failed for cid=%s", cid)


async def job_weather_warn_tomorrow(context: ContextTypes.DEFAULT_TYPE):
    """19:00: завтра гроза, шторм, сильный дождь, гололёд, снег, жара или мороз — предупреждение заранее."""
    for cid in access.get_allowed_cids():
        if not settings.notif_on(cid, "weather_warn") or settings.notification_paused(cid, "weather_warn"):
            continue
        try:
            await settings.send_weather_warn_tomorrow(context.bot, cid)
        except Exception:
            logging.exception("job_weather_warn_tomorrow failed for cid=%s", cid)


async def job_week_holidays(context: ContextTypes.DEFAULT_TYPE):
    """Понедельник: праздники и мероприятия города на неделю."""
    for cid in access.get_allowed_cids():
        if not settings.notif_on(cid, "week_holidays") or not _slot_due(context, cid, "week_holidays"):
            continue
        try:
            await settings.send_scheduled_notification(context.bot, cid, "week_holidays")
        except Exception:
            logging.exception("job_week_holidays failed for cid=%s", cid)


async def job_journal(context: ContextTypes.DEFAULT_TYPE):
    """«Журнал недели»: вторник — мода, четверг — премьеры, суббота — куда сходить поесть, воскресенье — язык."""
    import journal
    for cid in access.get_allowed_cids():
        if (not settings.notif_on(cid, "journal") or not _slot_due(context, cid, "journal")
                or not journal.issue(cid)):
            continue
        try:
            await settings.send_scheduled_notification(context.bot, cid, "journal")
        except Exception:
            logging.exception("job_journal failed for cid=%s", cid)


@ai.background_job
async def job_warm_journal(context: ContextTypes.DEFAULT_TYPE):
    """Каждые полчаса: статьи недели собраны заранее; не вышла — следующая попытка скоро (journal.warm)."""
    import journal
    for cid in access.get_allowed_cids():
        await asyncio.to_thread(journal.warm, cid)


async def job_seasons(context: ContextTypes.DEFAULT_TYPE):
    """«📺 Новый сезон через неделю» — сериалы из фильмотеки; нечего — ничего."""
    for cid in access.get_allowed_cids():
        if not settings.notif_on(cid, "seasons") or not _slot_due(context, cid, "seasons"):
            continue
        try:
            await settings.send_scheduled_notification(context.bot, cid, "seasons")
        except Exception:
            logging.exception("job_seasons failed for cid=%s", cid)


async def job_trip_day(context: ContextTypes.DEFAULT_TYPE):
    """Утром в отпуске — план дня: сводка «Мой день в отпуске» в выбранный час (по умолчанию 08:00) по местному
    времени поездки, а не Амстердама; раз в день (отметка — по местной дате). Дома не приходит."""
    import vacation

    for cid in access.get_allowed_cids():
        if not settings.notif_on(cid, "trip_day") or not settings.notification_available(cid, "trip_day"):
            continue
        local = datetime.now(vacation.local_tz(cid))
        hour = int(settings.notif_time(cid, "trip_day").split(":")[0])
        today = local.date().isoformat()
        if local.hour != hour or settings.get(cid, "trip_day_sent") == today:
            continue
        settings.set_(cid, "trip_day_sent", today)  # раньше отправки: сбой не даст повторов каждые 15 минут
        try:
            await settings.send_scheduled_notification(context.bot, cid, "trip_day")
        except Exception:
            logging.exception("job_trip_day failed for cid=%s", cid)


async def job_vacation_offer(context: ContextTypes.DEFAULT_TYPE):
    """В день поездки из чемодана (с 08:00) — один раз спросить, включить ли режим отпуска; вечером накануне
    возвращения — продлить ли."""
    import vacation

    for cid in access.get_allowed_cids():
        try:
            await vacation.send_offer(context.bot, cid)
            await vacation.send_return_ask(context.bot, cid)  # вечер накануне возвращения: продлить?
        except Exception:
            logging.exception("job_vacation_offer failed for cid=%s", cid)


async def job_inactivity_reminders(context: ContextTypes.DEFAULT_TYPE):
    """Одно напоминание после 72 часов; новый цикл начинается с новой активности."""
    for cid, since_ts in tracking.due_inactivity_reminders(access.get_allowed_cids()):
        try:
            msg = menu.inactivity_reminder()
            await context.bot.send_message(
                chat_id=cid,
                text=msg.text,
                entities=msg.entities,
                reply_markup=msg.reply_markup,
                transient=True,
            )
            tracking.mark_inactivity_reminded(cid, since_ts)
        except Exception:
            logging.exception("job_inactivity_reminders failed for cid=%s", cid)


from bot_maintenance import (  # noqa: E402 — after definitions bot_maintenance uses
    job_retry_dictionary_adds,
    job_dictionary_maintenance,
    job_requested_dictionary_rechecks,
    job_normalize_favorite_collections,
    job_warm_home_pages,
    _schedule_myday_warm_retry,
    _job_options,
)


def _commands(owner=False) -> list:
    """Боковое меню Telegram: пункт отправляет команду, открыть ссылку сам он не может — «Открыть сайт» ведёт на кнопку входа."""
    import daily_site
    from telegram import BotCommand
    names = [("menu", "Главное меню")] + [("site", "Открыть сайт")] * daily_site.enabled() + [("settings", "Настройки")]
    return [BotCommand(*name) for name in names + [("admin", "Админ")] * owner]


async def post_init(app):
    from concurrent.futures import ThreadPoolExecutor
    # Свой пул вместо CPU + 4 потоков: фоновые разборы не держат очередь кнопок.
    asyncio.get_running_loop().set_default_executor(
        ThreadPoolExecutor(max_workers=config.THREAD_POOL_SIZE, thread_name_prefix="bot"))
    try:
        loaded = await asyncio.to_thread(storage_driver.preload)
        logging.info("Storage preload: %s keys cached", loaded)
    except Exception:
        logging.exception("Storage preload failed; keys will load on first use")
    initialized =tracking.initialize_inactivity_tracking(access.get_allowed_cids())
    if initialized:
        logging.info("Inactivity reminders: initialized %s users", initialized)
    try:
        if dictionary.migrate_dict_caps():
            logging.info("Dict caps migration: applied")
            # Сохранённые карточки дня могли содержать старый регистр. После
            # миграции строим их заново из единого словаря без AI-вызова.
            for cid in access.get_allowed_cids():
                learning.reset_daily_material_cache(cid)
                myday.reset_day_cache(cid)
    except Exception:
        logging.exception("Dict caps migration failed")
    try:
        if leisure_collection.dedupe_lists():
            logging.info("Dedupe lists: applied")
    except Exception:
        logging.exception("Dedupe lists failed")
    app.job_queue.run_once(
        job_normalize_favorite_collections,
        when=120,
        name="normalize_favorite_collections_once",
        job_kwargs={"id": "normalize_favorite_collections_once", "replace_existing": True},
    )
    # Статьи недели собраны сразу после старта: кнопки разделов — готовые ссылки, а не «собирается».
    app.job_queue.run_repeating(job_warm_journal, interval=1800, first=20, **_job_options("warm_journal"))
    from telegram import BotCommandScopeChat, BotCommandScopeDefault
    await app.bot.set_my_commands(_commands(), scope=BotCommandScopeDefault())
    if config.CHAT_ID:
        admin_chat_id = int(config.CHAT_ID) if str(config.CHAT_ID).lstrip("-").isdigit() else config.CHAT_ID
        await app.bot.set_my_commands(_commands(owner=True), scope=BotCommandScopeChat(chat_id=admin_chat_id))
    await maybe_send_admin_deploy_notification(app.bot)


async def global_error_handler(update, context):
    error = context.error
    identity = process_identity(_PROCESS_STARTED_AT)
    if isinstance(error, Conflict):
        context.application.bot_data["polling_conflict"] = True
        _log.critical(
            "Telegram polling conflict; stopping this process pid=%s hostname=%s",
            identity["pid"], identity["hostname"],
        )
        context.application.stop_running()
        return
    _log.error(
        "Unhandled Telegram error pid=%s hostname=%s",
        identity["pid"], identity["hostname"],
        exc_info=(type(error), error, error.__traceback__),
    )


def _build_application():
    request = _RetryingHTTPXRequest(
        connection_pool_size=16,
        connect_timeout=7,
        read_timeout=20,
        write_timeout=20,
        pool_timeout=5,
    )
    updates_request = HTTPXRequest(
        connection_pool_size=2,
        connect_timeout=10,
        read_timeout=35,
        write_timeout=10,
        pool_timeout=5,
    )
    bot = _MenuCleanupBot(
        token=config.TELEGRAM_TOKEN,
        request=request,
        get_updates_request=updates_request,
    )
    import update_processor  # разные чаты — параллельно, один чат — по очереди (не ждут чужого ИИ)
    app = (Application.builder().bot(bot).post_init(post_init)
           .concurrent_updates(update_processor.PerChatUpdateProcessor()).build())
    app.add_error_handler(global_error_handler)
    app.add_handler(TypeHandler(Update, access_gate), group=-3)
    app.add_handler(MessageHandler(filters.ALL, _skip_stale_message), group=-2)
    app.add_handler(MessageHandler(filters.ALL, message_activity_handler), group=-1)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("menu", menu_command))
    app.add_handler(CommandHandler("site", site_command))
    app.add_handler(CommandHandler("settings", settings_command))
    app.add_handler(CommandHandler("setup", settings_command))
    app.add_handler(CommandHandler("admin", admin_command))
    app.add_handler(CommandHandler("admin_debug_api", admin_debug_api_command))
    app.add_handler(CommandHandler("admin_debug_llm", admin_debug_llm_command))
    app.add_handler(CommandHandler("admin_logs", admin_logs_command))
    app.add_handler(CallbackQueryHandler(answer_callback))
    app.add_handler(PollAnswerHandler(poll_answer_handler))
    app.add_handler(MessageHandler(filters.LOCATION, weather.location_handler))
    app.add_handler(MessageHandler(filters.Document.ALL, document_handler))
    app.add_handler(MessageHandler(filters.PHOTO, photo_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_router))

    jq = app.job_queue
    def _t(hm):
        return datetime.strptime(hm, "%H:%M").replace(tzinfo=TZ).timetz()
    jq.run_once(
        job_dictionary_maintenance,
        when=1,
        **_job_options("dictionary_maintenance_once"),
    )
    # После перезапуска (в том числе после каждого обновления кода) — только разделы без сегодняшнего кэша:
    # полная сборка всех разделов на каждом рестарте тратила ИИ и лимиты впустую.
    jq.run_once(job_warm_home_pages, when=5, data="retry", **_job_options("warm_home_startup"))
    jq.run_once(service_monitor.monitoring_job, when=10, **_job_options("monitoring_startup"))
    jq.run_repeating(
        service_monitor.monitoring_job,
        interval=300,
        first=310,
        **_job_options("monitoring_repeating"),
    )
    jq.run_repeating(job_warm_myday, interval=1200, first=240, **_job_options("warm_myday_repeating"))
    jq.run_repeating(
        job_ns_disruptions,
        interval=600,
        first=120,
        **_job_options("ns_disruptions_repeating"),
    )
    jq.run_repeating(
        job_flight_deals,
        interval=600,
        first=180,
        **_job_options("flight_deals_repeating"),
    )
    jq.run_repeating(
        job_retry_dictionary_adds,
        interval=300,
        first=90,
        **_job_options("dictionary_add_retry_repeating"),
    )
    jq.run_repeating(
        job_requested_dictionary_rechecks,
        interval=60,
        first=30,
        **_job_options("dictionary_recheck_repeating"),
    )
    for section, time_label in _HOME_WARM_SCHEDULE:
        jq.run_daily(
            job_warm_home_pages,
            time=_t(time_label),
            days=tuple(range(7)),
            data=section,
            **_job_options(f"warm_home_{section}_daily"),
        )
    for time_label in _HOME_WARM_RETRY_TIMES:
        jq.run_daily(
            job_warm_home_pages, time=_t(time_label), days=tuple(range(7)), data="retry",
            **_job_options(f"warm_home_retry_{time_label.replace(':', '')}"),
        )
    jq.run_daily(job_vacation_return, time=_t("00:01"), days=tuple(range(7)),
                 **_job_options("vacation_return_daily"))
    jq.run_daily(job_warm_weather_cache, time=_t("07:55"), days=tuple(range(7)), **_job_options("warm_weather_cache_daily"))
    # Внешние афиши прогреваются отдельно: премьеры — каждую ночь (анонсы стримингов выходят среди недели),
    # концерты — перед пятничной подборкой. Внутренние TTL не дают дублировать запросы.
    jq.run_daily(
        job_warm_movie_premieres_cache, time=_t("02:10"), days=tuple(range(7)),
        **_job_options("movie_premieres_cache_daily"),
    )
    jq.run_daily(job_new_seasons, time=_t("03:20"), days=tuple(range(7)), **_job_options("new_seasons_daily"))
    jq.run_daily(job_site_pictures, time=_t("03:40"), days=tuple(range(7)), **_job_options("site_pictures_daily"))
    jq.run_daily(job_db_backup, time=_t("04:20"), days=_ptb_days((6,)), **_job_options("db_backup_weekly"))  # воскресенье
    # Концерты прогреваются до самого раннего времени «Концертов недели» (09:00).
    jq.run_daily(
        job_refresh_concerts_cache, time=_t("08:30"), days=tuple(range(7)),  # анонсы — каждый день
        **_job_options("concerts_cache_weekly"),
    )
    # Каждая рассылка — во все свои варианты времени; job.data — слот «HH:MM». Дни здесь как в datetime.weekday()
    # (0 — понедельник), а run_daily считает с воскресенья — переводит _ptb_days.
    notification_jobs = (
        ("weather_warn", job_weather_warn, tuple(range(7))),
        ("weekend_events", job_weekend_events, tuple(range(7))),  # анонсы — ежедневно, обзор — в пт
        ("daily_words", job_daily_words, tuple(range(7))),
        ("evening_weather", job_evening_weather, tuple(range(7))),
        ("week_holidays", job_week_holidays, (0,)),
        ("seasons", job_seasons, tuple(range(7))),
        ("journal", job_journal, (1, 3, 5, 6)),
    )
    for kind, job, days in notification_jobs:
        for slot in settings.NOTIF_TIMES[kind][1]:
            jq.run_daily(job, time=_t(slot), days=_ptb_days(days), data=slot,
                         **_job_options(f"{kind}_{slot.replace(':', '')}"))
    jq.run_daily(job_evening_quiz, time=_t(settings.EVENING_QUIZ_TIME), **_job_options("evening_quiz"))
    jq.run_daily(job_weather_warn_tomorrow, time=_t(settings.WARN_TOMORROW_TIME),
                 **_job_options("weather_warn_tomorrow"))
    # «План дня в отпуске» — по местному времени поездки: проверка каждые 15 минут, отправка в выбранный час.
    jq.run_repeating(job_trip_day, interval=900, first=60, **_job_options("trip_day_repeating"))
    jq.run_repeating(job_vacation_offer, interval=900, first=90, **_job_options("vacation_offer_repeating"))
    jq.run_daily(job_inactivity_reminders, time=_t("09:00"), days=tuple(range(7)), **_job_options("inactivity_reminders_daily"))
    _log.info("Scheduler configured jobs=%s", len(jq.jobs()))
    return app


def main():
    log = logging.StreamHandler()
    log.setFormatter(secure.LogFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[log], force=True)
    # HTTPX пишет полный Telegram URL вместе с bot token — не допускаем токен в логах.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    identity = process_identity(_PROCESS_STARTED_AT)
    version = get_app_version()
    _log.info(
        "Process starting version=%s pid=%s ai_route_version=%s hostname=%s started_at=%s",
        version, identity["pid"],
        ai.FREE_CHAT_ROUTE_VERSION,
        identity["hostname"], identity["started_at"],
    )
    storage_driver.check_backend()
    import http_pool
    http_pool.install()  # keep-alive для всех внешних API и ИИ: без нового TLS на каждый запрос
    lease = PollingLease()
    if not lease.acquire():
        raise SystemExit("Polling lease was not acquired")
    app = None
    try:
        app = _build_application()
        _log.info(
            "Polling starting pid=%s hostname=%s application=%s",
            identity["pid"], identity["hostname"], id(app),
        )
        # Сообщения и нажатия, присланные во время перезапуска (каждый пуш в main — деплой), не выбрасываются:
        # старые текстовые сообщения после долгого простоя отсекает _skip_stale_message.
        app.run_polling(drop_pending_updates=False, bootstrap_retries=0)
    finally:
        _log.info(
            "Process stopping pid=%s hostname=%s",
            identity["pid"], identity["hostname"],
        )
        lease.release()


if __name__ == "__main__":
    main()
