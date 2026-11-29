"""Low-priority maintenance jobs."""

import asyncio
import logging
import time

import ai
import access
import config
import day_menu
import home_cache
import learning
import learning_dictionary as dictionary
import leisure_collection
import leisure_hub
import myday
import store
import tracking
import wardrobe


def _job_options(job_id):
    return {
        "name": job_id,
        "job_kwargs": {"id": job_id, "replace_existing": True},
    }


@ai.background_job
async def job_retry_dictionary_adds(context):
    """Повторяет только сохранённые Add-запросы; пользователь ничего не вводит заново."""
    if tracking.has_active_actions():
        return
    import dictionary_import
    await dictionary_import.process_queued_dictionary_adds(
        context.bot, access.get_allowed_cids(), limit=1,
    )


async def job_dictionary_maintenance(context):
    """Нормализует словарь и ставит legacy-карточки в фоновую миграцию."""
    if tracking.has_active_actions():
        context.application.job_queue.run_once(
            job_dictionary_maintenance, when=60, name="dictionary_maintenance_once",
            job_kwargs={"id": "dictionary_maintenance_once", "replace_existing": True},
        )
        return
    for cid in access.get_allowed_cids():
        try:
            dictionary.normalize_user_dictionary(cid)
            dictionary.queue_dictionary_rebuild(cid)
        except Exception:
            logging.exception("Dictionary maintenance failed user_id=%s", cid)


@ai.background_job
async def job_requested_dictionary_rechecks(context):
    """Забирает пользовательские запросы полной проверки по одному за проход."""
    if tracking.has_active_actions():
        return
    handled = await dictionary.process_requested_dictionary_rechecks(
        context.bot, access.get_allowed_cids(), limit=1,
    )
    if not handled:
        await dictionary.process_dictionary_rebuilds(
            context.bot, access.get_allowed_cids(), limit=1,
        )


async def job_normalize_favorite_collections(context):
    """Один спокойный проход по старым личным спискам после запуска."""
    if tracking.has_active_actions():
        context.application.job_queue.run_once(
            job_normalize_favorite_collections, when=60,
            name="normalize_favorite_collections_once",
            job_kwargs={"id": "normalize_favorite_collections_once", "replace_existing": True},
        )
        return
    try:
        if await asyncio.to_thread(leisure_collection.normalize_favorite_collections, True):
            logging.info("Favorite collections: canonical labels applied")
    except Exception:
        logging.exception("Favorite collections normalization failed")


WARM_ACTIVE_DAYS = 3  # ночной прогрев — только тем, кто открывал бота за эти дни
WARM_SECTION_DAYS = 14  # и только разделы, которые человек открывал за эти дни (tracking.touch_section)


@ai.background_job
async def job_warm_home_pages(context):
    """Молча готовит главные экраны на день.

    Ошибка одного раздела не мешает прогреть остальные. Пользователю ничего
    не отправляется; при открытии раздела бот читает уже готовый кэш. Финальная
    задача myday сначала дозаполняет всю цепочку зависимостей и только потом
    собирает сводку.
    """
    scheduled_section = str(getattr(getattr(context, "job", None), "data", "") or "")
    scheduled_section, _sep, attempt = scheduled_section.partition(":")  # «myday:2» — вторая повторная попытка
    attempt = int(attempt) if attempt.isdigit() else 0
    finalizing_myday = scheduled_section in ("", "myday")
    retry_missing = scheduled_section == "retry"
    retry_myday = False
    night = {}  # раздел → упавшие шаги по всем пользователям; None — раздел собрался
    # Только тем, кто был в боте за последние WARM_ACTIVE_DAYS дней: неактивному экраны соберутся при открытии,
    # а ночной прогрев «впрок» тратил ИИ на тех, кто их не увидит.
    cids = access.get_allowed_cids()
    active = tracking.recently_active(cids, WARM_ACTIVE_DAYS)
    if len(active) < len(cids):
        logging.info("home cache warm: %s of %s users active in %s days", len(active), len(cids), WARM_ACTIVE_DAYS)
    for cid in active:
        if tracking.has_active_actions():
            logging.info("home cache warm skipped: user action active")
            retry_myday = retry_myday or finalizing_myday
            break
        steps = (
            ("wardrobe", lambda: wardrobe.warm_home_cache(cid)),
            ("cooking", lambda: asyncio.to_thread(day_menu.warm_day_menu, cid)),
            ("learning", lambda: asyncio.to_thread(learning.warm_home_cache, cid)),
            ("leisure", lambda: leisure_hub.warm_hub_cache(cid)),
            ("myday", lambda: myday.warm_day_cache(cid, bot=context.bot)),
        )
        if scheduled_section and not finalizing_myday and not retry_missing:
            steps = tuple(step for step in steps if step[0] == scheduled_section)
        opened = tracking.opened_sections(cid, WARM_SECTION_DAYS)
        if opened is not None:  # раздел, который человек не открывает, соберётся при открытии
            steps = tuple(step for step in steps if step[0] in opened)
        warmed = []
        dependency_failed = False
        for name, call in steps:
            if tracking.has_active_actions():
                logging.info("home cache warm paused cid=%s before=%s", cid, name)
                dependency_failed = True
                break
            if name == "myday" and dependency_failed and not retry_missing:
                break
            # Повтор и финальный проход «Моего дня» не пересобирают разделы, уже готовые сегодня (00:00–00:15):
            # раньше 00:20 и каждый повтор тратили ИИ и лимиты на всё заново.
            if (retry_missing or (finalizing_myday and name != "myday")) and home_cache.is_ready(name, cid):
                continue
            await asyncio.sleep(0)
            try:
                result = await call()
                ready = (
                    bool(result.get("name")) if name == "cooking" and isinstance(result, dict)
                    else bool(any(result.values())) if isinstance(result, dict)
                    else result is not False
                )
                if ready:
                    warmed.append(name)
                    night.setdefault(name, None)
                else:
                    dependency_failed = True
                    _night_failed(night, name, cid)
                    logging.warning("home cache warm incomplete cid=%s section=%s", cid, name)
            except Exception:
                dependency_failed = True
                _night_failed(night, name, cid)
                logging.exception("home cache warm failed cid=%s section=%s", cid, name)
        if finalizing_myday and any(step[0] == "myday" for step in steps) and (
                dependency_failed or "myday" not in warmed):
            retry_myday = True
        logging.info("home cache warm complete cid=%s sections=%s", cid, ",".join(warmed))
    _save_night(night)
    if retry_myday:
        _schedule_myday_warm_retry(context, attempt=attempt)


def _night_failed(night, name, cid):
    steps = night.get(name) or []
    if name == "leisure":
        steps += [step for step in leisure_hub.failed_steps.get(str(cid), []) if step not in steps]
    night[name] = steps


def _save_night(night):
    """Итог прогрева по разделам для строки «🌙 Ночь» в админке; разделы, которые не прогревались, не трогает."""
    if not night:
        return
    now = int(time.time())

    def mutate(data):
        data = data if isinstance(data, dict) else {}
        for name, steps in night.items():
            data[name] = {"ts": now, "ok": steps is None, "steps": steps or []}
        return data, None
    store.mutate_kv(config.NIGHT_WARM_KEY, mutate)


MYDAY_RETRY_MAX = 3  # повторов финальной цепочки за ночь не больше: упавший источник не жжёт лимиты весь день


def _schedule_myday_warm_retry(context, delay_seconds=15 * 60, attempt=0):
    """Повторяет финальную цепочку (только неготовые разделы), если прогрев был прерван или неполон; не больше
    MYDAY_RETRY_MAX раз — дальше до следующей ночи, экраны соберутся при открытии."""
    job_queue = getattr(context, "job_queue", None)
    if job_queue is None:
        return False
    if attempt >= MYDAY_RETRY_MAX:
        logging.warning("home cache warm: retries exhausted (%s), next — tomorrow night", attempt)
        return False
    job_name = "warm_home_myday_retry"
    get_jobs_by_name = getattr(job_queue, "get_jobs_by_name", None)
    if callable(get_jobs_by_name) and get_jobs_by_name(job_name):
        return True
    job_queue.run_once(
        job_warm_home_pages,
        when=delay_seconds,
        data=f"myday:{attempt + 1}",
        **_job_options(job_name),
    )
    return True
