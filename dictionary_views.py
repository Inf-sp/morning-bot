"""Dictionary Telegram views extracted from the dictionary controller."""

import logging
import re
from datetime import datetime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import config
import store
from dictionary_management import dict_entry_view_kb as _dict_entry_view_kb
from dictionary_model import (
    canonical_part_of_speech, display_term, entry_is_dictionary_word,
    normalize_term_case, study_card_is_complete,
)
from ui import dictionary as dict_ui
from ui.constants import delete_label
from ui.navigation import back_menu_keyboard, nav_row

_log = logging.getLogger(__name__)


async def _show_screen(
    bot, cid, text, entities=None, reply_markup=None, q=None, persistent_inline=False,
):
    """Навигация внутри словаря: редактирует текущее сообщение, если есть callback
    query, иначе (первый вход, текстовая команда) шлёт новое."""
    if q is not None:
        try:
            await q.message.edit_text(text, entities=entities, reply_markup=reply_markup)
            if persistent_inline:
                marker = getattr(bot, "mark_persistent_inline_message", None)
                if marker is not None:
                    marker(cid, getattr(q.message, "message_id", None))
            return
        except Exception:
            _log.debug("_show_screen: ignored error", exc_info=True)
    extra = {"persistent_inline": True} if persistent_inline else {}
    await bot.send_message(
        chat_id=cid,
        text=text,
        entities=entities,
        reply_markup=reply_markup,
        **extra,
    )


_DICT_ORIGIN_TO_BACK = {
    "menu": "m_learn",
    "mydata": "set_home",
    "learnset": "set_learning",
}
_DICT_BACK_TO_ORIGIN = {v: k for k, v in _DICT_ORIGIN_TO_BACK.items()}


async def send_dict(bot, cid, back="m_learn", q=None):
    c = learning_dictionary._dict_counts(cid)
    nl_total = c["nl"]
    en_total = c["en"]
    msg = dict_ui.dict_overview(nl_total, en_total)
    origin = _DICT_BACK_TO_ORIGIN.get(back, "menu")
    rows = [
        [InlineKeyboardButton(f"🇳🇱 Нидерландский ({nl_total})", callback_data=f"a_dictlang_nl_from_{origin}")],
        [InlineKeyboardButton(f"🇬🇧 Английский ({en_total})", callback_data=f"a_dictlang_en_from_{origin}")],
        [InlineKeyboardButton("📝 Выбрать предпочтения", callback_data="set_learning_dictionary")],
        nav_row(back),
    ]
    await _show_screen(bot, cid, msg.text, msg.entities, InlineKeyboardMarkup(rows), q=q)

_LEARNED_LEVEL = 4  # уровень SRS, с которого слово считается выученным (как на экране прогресса)


def _review_order(entries) -> list:
    """Слова на повторение сегодня — первыми, выученные — в конце; внутри — прежний порядок."""
    import srs

    def key(pair):
        state = srs.normalize_state(pair[1])
        return (not srs.is_due(state), state["srs_level"] >= _LEARNED_LEVEL, pair[0])

    return [item for _index, item in sorted(enumerate(entries), key=key)]


def _review_counts(entries) -> tuple:
    """(на повторение сегодня, выучено)."""
    import srs
    states = [srs.normalize_state(item) for item in entries]
    return (sum(1 for state in states if srs.is_due(state)),
            sum(1 for state in states if state["srs_level"] >= _LEARNED_LEVEL))


async def send_dict_lang(bot, cid, lang, back="m_learn", q=None, page=0):
    """Главный экран языкового словаря: категории вместо плоской сетки."""
    # Открытие словаря — быстрый UI-маршрут. Тяжёлые одноразовые AI-миграции
    # выполняет фоновая задача, здесь остаётся только локальное чтение/нормализация.
    entries = [item for item in _dict_lang_entries(cid, lang) if entry_is_dictionary_word(item)]
    flag = "🇳🇱" if lang == "nl" else "🇬🇧"
    rows = []
    rows.append([InlineKeyboardButton("✅ Добавить своё слово", callback_data=f"a_dictadd_smart_{lang}")])
    # Язык и уровень обучения (по уровню подбирается и грамматика дня) — зелёная, сразу под «Добавить».
    rows.append([InlineKeyboardButton("📝 Выбрать язык", callback_data="set_learning_dict")])
    if lang == "nl":  # темы «Обучение»: включить или выключить, изученные гаснут
        rows.append([InlineKeyboardButton("Темы обучения", callback_data="a_lthemes")])
    import dictionary_morning
    word_of_day = dictionary_morning.today_word(cid, lang, _entry_by_id)  # утренняя рассылка — найти и открыть
    if word_of_day:
        rows.append([InlineKeyboardButton(f"Слово дня · {word_of_day[1]}",
                                          callback_data=f"a_dictviewid_0_{word_of_day[0]}")])
    for category in _DICT_VISIBLE_CATEGORY_ORDER:
        index = _DICT_CATEGORY_ORDER.index(category)
        count = sum(1 for item in entries if _dictionary_category(item) == category)
        if not count:
            continue
        rows.append([InlineKeyboardButton(
            f"{category} · {count}", callback_data=f"a_dictcat_{lang}_{index}_0",
        )])
    rows.append([InlineKeyboardButton("✨ Сгенерировать набор слов", callback_data=f"a_dictseed_start_{lang}")])
    rows.append(nav_row(back))
    from ui.builder import MessageBuilder
    b = MessageBuilder()
    if entries:
        from ui.text import ru_plural
        total = len(entries)
        due, learned = _review_counts(entries)
        b.line(f"{flag} Мой словарь · {total} {ru_plural(total, 'слово', 'слова', 'слов')}")
        b.spacer()
        if word_of_day:  # «**Слово дня:** Wachten op → ждать» — то, что пришло утром
            b.labeled_line("Слово дня", f"{word_of_day[1]} → {word_of_day[2]}", lowercase=False)
        b.labeled_line("Повторить сегодня", f"{due} {ru_plural(due, 'слово', 'слова', 'слов')} · выучено {learned}",
                       lowercase=False)  # подпись жирным — двоеточие только после жирной подписи
        b.spacer()
        b.italic("Слова разложены по темам; в теме сначала те, что пора повторить.")
    else:
        b.line(f"{flag} Мой словарь")
        b.spacer()
        b.line("Пока здесь нет слов.")
    msg = b.build_stripped()
    await _show_screen(bot, cid, msg.text, msg.entities, InlineKeyboardMarkup(rows), q=q)


async def send_dict_category(bot, cid, lang, category_index, page=0, q=None):
    if not 0 <= category_index < len(_DICT_CATEGORY_ORDER):
        await send_dict_lang(bot, cid, lang, q=q)
        return
    category = _DICT_CATEGORY_ORDER[category_index]
    if not category:
        await send_dict_lang(bot, cid, lang, q=q)
        return
    entries = _review_order([
        item for item in _dict_lang_entries(cid, lang)
        if _dictionary_category(item) == category
    ])
    flag = "🇳🇱" if lang == "nl" else "🇬🇧"
    if not entries:
        rows = [nav_row(f"a_dictlang_{lang}")]
        await _show_screen(
            bot, cid, f"{flag} {category}\n\nПока здесь нет записей.", None,
            InlineKeyboardMarkup(rows), q=q,
        )
        return
    page = max(0, min(int(page), len(entries) - 1))
    entry = entries[page]
    msg = dict_ui.dict_category_entry(category, page, len(entries), entry)
    rows = []
    # «❌ Удалить» — первой строкой, над листанием.
    word_id = str(entry.get("id") or "")
    if word_id:
        rows.append([InlineKeyboardButton(
            delete_label("Удалить"),
            callback_data=f"a_dictcatdel_{lang}_{category_index}_{page}_{word_id}",
        )])
    if len(entries) > 1:
        rows.append([
            InlineKeyboardButton("◀️", callback_data=f"a_dictcat_{lang}_{category_index}_{(page - 1) % len(entries)}"),
            InlineKeyboardButton(f"{page + 1} / {len(entries)}", callback_data="noop"),
            InlineKeyboardButton("▶️", callback_data=f"a_dictcat_{lang}_{category_index}_{(page + 1) % len(entries)}"),
        ])
    rows.extend(_dict_tts_row(entry))
    rows.append([InlineKeyboardButton(
        "🔢 Показать списком",
        callback_data=f"a_dictcatlist_{lang}_{category_index}_0",
    )])
    rows.append(nav_row(f"a_dictlang_{lang}"))
    await _show_screen(
        bot, cid, msg.text, msg.entities, InlineKeyboardMarkup(rows),
        q=q, persistent_inline=True,
    )


async def send_dict_category_list(bot, cid, lang, category_index, page=0, q=None):
    """Компактный список одной части речи: слово открывает прежнюю карточку."""
    if not 0 <= category_index < len(_DICT_CATEGORY_ORDER):
        await send_dict_lang(bot, cid, lang, q=q)
        return
    category = _DICT_CATEGORY_ORDER[category_index]
    entries = _review_order([
        item for item in _dict_lang_entries(cid, lang)
        if _dictionary_category(item) == category
    ])
    page_size = 12
    pages = max(1, (len(entries) + page_size - 1) // page_size)
    page = max(0, min(int(page), pages - 1))
    chunk = entries[page * page_size:(page + 1) * page_size]
    buttons = [InlineKeyboardButton(
        display_term(learning_dictionary._entry_term(item), item.get("article") or "")[:24],
        callback_data=f"a_dictcat_{lang}_{category_index}_{page * page_size + offset}",
    ) for offset, item in enumerate(chunk)]
    rows = [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
    if pages > 1:
        rows.append([
            InlineKeyboardButton("◀️", callback_data=f"a_dictcatlist_{lang}_{category_index}_{(page - 1) % pages}"),
            InlineKeyboardButton(f"{page + 1}/{pages}", callback_data="noop"),
            InlineKeyboardButton("▶️", callback_data=f"a_dictcatlist_{lang}_{category_index}_{(page + 1) % pages}"),
        ])
    rows.append(nav_row(f"a_dictlang_{lang}"))
    flag = "🇳🇱" if lang == "nl" else "🇬🇧"
    await _show_screen(
        bot, cid, f"{flag} {category} · {len(entries)}\n\nВыбери слово.", None,
        InlineKeyboardMarkup(rows), q=q,
    )


async def check_dictionary_entry(bot, cid, word_id, q=None):
    """Сразу перепроверяет одну карточку общей цепочкой Gemini → OpenRouter."""
    entry = _entry_by_id(cid, word_id)
    if not entry:
        await send_dict_lang(bot, cid, learning_dictionary._active_language_code(cid), q=q)
        return
    words = learning_dictionary.normalize_user_dictionary(cid)
    for item in words:
        if str(item.get("id") or "") == str(word_id):
            item["dictionary_rebuild_version"] = 0
            item["manual_rebuild_requested_at"] = datetime.now(config.TZ).isoformat()
            break
    store.set_list(config.DICT_KEY, cid, words)
    try:
        await learning_dictionary.rebuild_dictionary_entries(cid, force=True, word_id=word_id, max_batches=1)
    except learning_dictionary.DictionaryRebuildDeferred:
        answer = getattr(q, "answer", None)
        if callable(answer):
            try:
                await answer("Сейчас не получилось обновить. Сохранил прежнюю карточку.")
            except Exception:
                _log.debug("check_dictionary_entry: ignored error", exc_info=True)
    await send_dict_entry_view_by_id(bot, cid, 0, word_id, q=q)


async def request_dictionary_recheck(bot, cid, lang, q=None):
    """Совместимо запускает безопасную пакетную пересборку старых карточек."""
    code = lang if lang in ("nl", "en") else learning_dictionary._active_language_code(cid)

    def allow_retry(profile):
        profile.pop("dictionary_card_migration_stopped", None)
        return profile, None

    store.mutate_profile(cid, allow_retry)
    queued = queue_dictionary_rebuild(cid)
    text = (
        f"Обновляю карточки: {queued}.\n\n"
        "Можно пользоваться словарём — после завершения я пришлю результат."
        if queued else "Все карточки уже приведены к единому виду."
    )
    await _show_screen(
        bot, cid, text,
        None,
        back_menu_keyboard(f"a_dictlang_{code}"), q=q,
    )


def _pending_dictionary_rebuilds(cid):
    return [
        item for item in store.get_list(config.DICT_KEY, cid)
        if entry_is_dictionary_word(item)
        and (
            int(item.get("dictionary_rebuild_version") or 0)
            < learning_dictionary._DICTIONARY_REBUILD_VERSION
            or not study_card_is_complete(item)
        )
    ]


def queue_dictionary_rebuild(cid):
    """Ставит все legacy-карточки пользователя в постоянную миграцию."""
    pending = _pending_dictionary_rebuilds(cid)
    now = datetime.now(config.TZ).isoformat()

    def change(profile):
        profile.pop("dictionary_recheck_request", None)
        stopped = profile.get("dictionary_card_migration_stopped") or {}
        if (pending and int(stopped.get("version") or 0) == learning_dictionary._DICTIONARY_REBUILD_VERSION
                and len(pending) <= int(stopped.get("pending") or 0)):
            # AI уже не смог дособрать эти карточки: не тратим вызовы заново,
            # пока не появятся новые карточки или пользователь не попросит сам.
            profile.pop("dictionary_card_migration", None)
            return profile, None
        profile.pop("dictionary_card_migration_stopped", None)
        if not pending:
            profile.pop("dictionary_card_migration", None)
            return profile, None
        current = dict(profile.get("dictionary_card_migration") or {})
        if int(current.get("version") or 0) != learning_dictionary._DICTIONARY_REBUILD_VERSION:
            current = {
                "version": learning_dictionary._DICTIONARY_REBUILD_VERSION,
                "requested_at": now,
                "initial_total": len(pending),
                "rebuilt": 0,
                "attempts": 0,
                "retry_after_at": 0,
            }
        else:
            current["initial_total"] = max(
                int(current.get("initial_total") or 0), len(pending),
            )
        profile["dictionary_card_migration"] = current
        return profile, None

    store.mutate_profile(cid, change)
    return len(pending)


async def process_dictionary_rebuilds(bot, cids, limit=1):
    """Пересобирает один небольшой пакет legacy-карточек за проход."""
    attempted = 0
    for cid in cids:
        if attempted >= limit:
            break
        state = dict(store.get_profile(cid).get("dictionary_card_migration") or {})
        if int(state.get("version") or 0) != learning_dictionary._DICTIONARY_REBUILD_VERSION:
            continue
        now_ts = int(datetime.now(config.TZ).timestamp())
        if int(state.get("retry_after_at") or 0) > now_ts:
            continue
        pending_before = _pending_dictionary_rebuilds(cid)
        if not pending_before:
            def clear_empty(profile):
                profile.pop("dictionary_card_migration", None)
                return profile, None
            store.mutate_profile(cid, clear_empty)
            continue
        # После неудачных попыток пакет сдвигается, чтобы безнадёжные первые
        # карточки не мешали пересобрать остальные до остановки миграции.
        offset = int(state.get("attempts") or 0)
        lang = learning_dictionary._dict_lang(pending_before[
            (offset * learning_dictionary._DICTIONARY_REBUILD_BATCH_SIZE) % len(pending_before)
        ])
        attempted += 1
        await learning_dictionary.rebuild_dictionary_entries(cid, lang=lang, max_batches=1, offset=offset)
        pending_after = _pending_dictionary_rebuilds(cid)
        progress = len(pending_before) - len(pending_after)
        if progress <= 0:
            attempts = int(state.get("attempts") or 0) + 1
            if attempts >= learning_dictionary._DICTIONARY_MIGRATION_MAX_ATTEMPTS:
                def stop(profile):
                    profile.pop("dictionary_card_migration", None)
                    profile["dictionary_card_migration_stopped"] = {
                        "version": learning_dictionary._DICTIONARY_REBUILD_VERSION,
                        "pending": len(pending_after),
                        "stopped_at": datetime.now(config.TZ).isoformat(),
                    }
                    return profile, None
                store.mutate_profile(cid, stop)
                _log.warning(
                    "dictionary migration stopped cid=%s remaining=%s attempts=%s",
                    cid, len(pending_after), attempts,
                )
                continue

            def defer(profile):
                current = dict(profile.get("dictionary_card_migration") or state)
                current["attempts"] = attempts
                current["retry_after_at"] = now_ts + learning_dictionary._DICTIONARY_MIGRATION_RETRY_SECONDS
                current["last_failed_at"] = datetime.now(config.TZ).isoformat()
                profile["dictionary_card_migration"] = current
                return profile, None
            store.mutate_profile(cid, defer)
            _log.info(
                "dictionary migration deferred cid=%s remaining=%s attempt=%s retry_seconds=%s",
                cid, len(pending_after), attempts, learning_dictionary._DICTIONARY_MIGRATION_RETRY_SECONDS,
            )
            continue
        total = max(int(state.get("initial_total") or 0), len(pending_before))
        _log.info(
            "dictionary migration progress cid=%s rebuilt=%s remaining=%s",
            cid, progress, len(pending_after),
        )
        if pending_after:
            def save_progress(profile):
                current = dict(profile.get("dictionary_card_migration") or state)
                current.update({
                    "initial_total": total,
                    "rebuilt": max(0, total - len(pending_after)),
                    "attempts": 0,
                    "retry_after_at": 0,
                })
                profile["dictionary_card_migration"] = current
                return profile, None
            store.mutate_profile(cid, save_progress)
            continue

        def complete(profile):
            profile.pop("dictionary_card_migration", None)
            return profile, None
        store.mutate_profile(cid, complete)
        _log.info("dictionary migration complete cid=%s total=%s", cid, total)
        await bot.send_message(
            chat_id=cid,
            text=("✅ Словарь обновлён\n\n"
                  f"Все карточки приведены к единому виду: {total}"),
            reply_markup=back_menu_keyboard("m_learn"),
        )
    return attempted


async def process_requested_dictionary_rechecks(bot, cids, limit=1):
    """Совместимо завершает старые запросы с backoff после сбоя провайдеров."""
    handled = 0
    for cid in cids:
        request = store.get_profile(cid).get("dictionary_recheck_request") or {}
        lang = request.get("lang")
        if lang not in ("nl", "en") or handled >= limit:
            continue
        now_ts = int(datetime.now(config.TZ).timestamp())
        if int(request.get("retry_after_at") or 0) > now_ts:
            continue

        def defer(retry_after=0):
            def change(profile):
                current = dict(profile.get("dictionary_recheck_request") or {})
                if current.get("lang") != lang:
                    return profile, None
                attempts = int(current.get("attempts") or 0) + 1
                exponential = min(24 * 3600, 3600 * (2 ** min(attempts - 1, 5)))
                delay = max(60, int(retry_after or 0), exponential)
                current.update({
                    "attempts": attempts,
                    "retry_after_at": now_ts + delay,
                    "last_failed_at": datetime.now(config.TZ).isoformat(),
                })
                profile["dictionary_recheck_request"] = current
                return profile, None

            store.mutate_profile(cid, change)

        before = [dict(item) for item in _dict_lang_entries(cid, lang)]
        started_at = datetime.now(config.TZ).isoformat()
        try:
            await learning_dictionary.rebuild_dictionary_entries(cid, force=True, lang=lang)
        except learning_dictionary.DictionaryRebuildDeferred as error:
            defer(error.retry_after)
            continue
        after = [
            dict(item) for item in learning_dictionary.normalize_user_dictionary(cid)
            if learning_dictionary._dict_lang(item) == lang and entry_is_dictionary_word(item)
        ]
        checked = sum(
            1 for item in after
            if str(item.get("dictionary_rechecked_at") or "") >= started_at
        )
        if before and checked == 0:
            defer()
            continue
        before_by_id = {str(item.get("id") or ""): item for item in before}
        changed = moved = 0
        compared_fields = (
            "lang", "term", "translation", "article", "pos", "breakdown",
            "plural", "forms", "examples", "construction", "pronunciation",
            "essence", "insight", "exercise_ru", "exercise_answer",
        )
        for item in after:
            old = before_by_id.get(str(item.get("id") or ""))
            if not old:
                continue
            if any(old.get(field) != item.get(field) for field in compared_fields):
                changed += 1
            if _dictionary_category(old) != _dictionary_category(item):
                moved += 1

        def clear(profile):
            profile.pop("dictionary_recheck_request", None)
            return profile, None

        store.mutate_profile(cid, clear)
        handled += 1
        await bot.send_message(
            chat_id=cid,
            text=("✅ Словарь проверен\n\n"
                  f"Исправлено: {changed}\n"
                  f"Перенесено между категориями: {moved}\n"
                  f"Уже было правильно: {max(0, len(after) - changed)}"),
            reply_markup=back_menu_keyboard(f"a_dictlang_{lang}"),
        )
    return handled


async def send_dict_manage(bot, cid, lang, back="m_learn", q=None, page=0):
    """Список слов: тап открывает карточку
    с удалением) + приглашение написать слово текстом, чтобы добавить его."""
    store.pending_input[str(cid)] = f"dictadd_smart_{lang}"
    entries = _dict_lang_entries(cid, lang)
    flag = "🇳🇱" if lang == "nl" else "🇬🇧"
    lang_title = "нидерландского" if lang == "nl" else "английского"
    add_hint = (
        "Пришли слово для изучения — можно сразу несколько, каждое с новой строки.\n"
        "Я сам приведу в правильную форму, переведу и разберу."
    )
    if not entries:
        rows = [nav_row(f"a_dictlang_{lang}")]
        text = f"{flag} Словарь {lang_title} языка пока пуст.\n\n{add_hint}"
        await _show_screen(bot, cid, text, None, InlineKeyboardMarkup(rows), q=q)
        return
    total_pages = max(1, (len(entries) + _DICT_LIST_PAGE_SIZE - 1) // _DICT_LIST_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    start = page * _DICT_LIST_PAGE_SIZE
    chunk = entries[start:start + _DICT_LIST_PAGE_SIZE]
    word_buttons = []
    for item in chunk:
        word_id = str(item.get("id") or "")
        word_buttons.append(InlineKeyboardButton(
            normalize_term_case(learning_dictionary._entry_term(item), learning_dictionary._kind_of(learning_dictionary._entry_term(item)))[:20],
            callback_data=f"a_dictviewid_{page}_{word_id}",
        ))
    word_rows = [word_buttons[i:i + 2] for i in range(0, len(word_buttons), 2)]
    nav_rows = []
    if total_pages > 1:
        next_page = page + 1 if page < total_pages - 1 else 0
        nav_rows.append([InlineKeyboardButton("▶️", callback_data=f"a_dictedit_{lang}_{next_page}")])
    rows = word_rows + nav_rows + [nav_row(f"a_dictlang_{lang}")]
    text = (
        f"{flag} Показаны {start + 1}–{start + len(chunk)} из {len(entries)}. "
        "Нажми на слово, чтобы посмотреть перевод, пример и удалить его.\n\n"
        f"{add_hint}"
    )
    await _show_screen(bot, cid, text, None, InlineKeyboardMarkup(rows), q=q)


async def send_dict_add_prompt(bot, cid, lang):
    """Включает ввод новой записи и явно просит написать её в чат."""
    store.pending_input[str(cid)] = f"dictadd_smart_{lang}"
    await bot.send_message(
        chat_id=cid,
        text=(
            "✏️ Напиши слово в чат.\n\n"
            "Я приведу его в правильную форму, переведу и добавлю в твой словарь."
        ),
        reply_markup=InlineKeyboardMarkup([nav_row(f"a_dictlang_{lang}")]),
    )


def _dict_manage_kb(lang: str):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Добавить своё слово", callback_data=f"a_dictadd_smart_{lang}")],
        [InlineKeyboardButton("🎚️ Настроить словарь", callback_data=f"a_dictlang_{lang}")],
        nav_row(f"a_dictlang_{lang}"),
    ])


async def send_dict_search_prompt(bot, cid, lang, q=None):
    store.pending_input[str(cid)] = f"dictsearch_{lang}"
    kb = InlineKeyboardMarkup([nav_row(f"a_dictedit_{lang}")])
    await _show_screen(bot, cid, "🔍 Введи слово для поиска.", None, kb, q=q)


def _dict_tts_row(entry):
    if entry.get("lang") == "nl" and entry.get("id"):
        return [[InlineKeyboardButton("🔊 Прослушать", callback_data=f"tts_word:{entry['id']}")]]
    return []


def _dict_search_kb(entry, term_key):
    lang = learning_dictionary._dict_lang(entry)
    word_id = str(entry.get("id") or "")
    delete_row = ([[InlineKeyboardButton(delete_label("Удалить"), callback_data=f"a_dictdelid_{word_id}")]]
                  if word_id else [])
    return InlineKeyboardMarkup([
        *delete_row,
        *_dict_tts_row(entry),
        [InlineKeyboardButton("🎚️ Настроить словарь", callback_data=f"a_dictlang_{lang}_keep")],
        [InlineKeyboardButton("🔍 Искать ещё", callback_data=f"a_dictsearch_{lang}")],
        nav_row(f"a_dictlang_{lang}_keep"),
    ])


async def handle_dict_search(bot, cid, lang, query):
    """Ищет по подстроке термина в словаре, показывает карточку с кнопкой удаления."""
    query_norm = re.sub(r"\s+", " ", (query or "").strip()).casefold()
    if not query_norm:
        await bot.send_message(
            chat_id=cid,
            text="Пришли слово или его часть для поиска.",
            reply_markup=back_menu_keyboard(f"a_dictedit_{lang}"),
        )
        return
    words = [item for item in learning_dictionary._ensure_dict(cid) if entry_is_dictionary_word(item)]
    match = None
    for item in words:
        if learning_dictionary._dict_lang(item) != lang:
            continue
        term = learning_dictionary._entry_term(item)
        if query_norm in term.casefold():
            match = item
            break
    if not match:
        await bot.send_message(
            chat_id=cid,
            text="Не нашла в словаре. Попробуй другое слово или посмотри весь список.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📋 Мои слова", callback_data=f"a_dictedit_{lang}")],
                nav_row(f"a_dictlang_{lang}"),
            ]),
        )
        return
    if learning_dictionary._entry_needs_ai_refresh(match):
        match = await learning_dictionary._refresh_dict_entry(cid, match)
    msg = learning_dictionary._dict_entry_message(match, status="found")
    term_key = learning_dictionary._dict_item_key(lang, "", learning_dictionary._entry_term(match))[2]
    await bot.send_message(
        chat_id=cid, text=msg.text, entities=msg.entities,
        reply_markup=_dict_search_kb(match, term_key), persistent_inline=True)


def _entry_by_id(cid, word_id):
    return next((
        item for item in learning_dictionary._ensure_dict(cid)
        if (entry_is_dictionary_word(item)
            and str(item.get("id") or "") == str(word_id))
    ), None)


_DICT_LIST_PAGE_SIZE = 10
# Индекс 6 раньше открывал «Предложения». Оставляем пустой слот, чтобы старые
# сообщения не начали неожиданно открывать новую часть речи по тому же callback.
_DICT_LEGACY_PHRASES_SLOT = ""
_DICT_CATEGORY_ORDER = (
    "Прилагательные", "Глаголы", "Существительные", "Местоимения",
    "Наречия", "Предлоги", _DICT_LEGACY_PHRASES_SLOT, "Числительные",
    "Союзы", "Частицы", "Междометия",
)
_DICT_VISIBLE_CATEGORY_ORDER = tuple(
    category for category in _DICT_CATEGORY_ORDER if category
)


def _dictionary_category(entry):
    """Локально раскладывает одиночные слова по частям речи."""
    if not entry_is_dictionary_word(entry):
        return ""
    pos = canonical_part_of_speech(entry)
    aliases = {
        "adjective": "Прилагательные", "adj": "Прилагательные",
        "прилагательное": "Прилагательные", "bijvoeglijk naamwoord": "Прилагательные",
        "verb": "Глаголы", "глагол": "Глаголы", "werkwoord": "Глаголы",
        "noun": "Существительные", "существительное": "Существительные",
        "zelfstandig naamwoord": "Существительные",
        "pronoun": "Местоимения", "местоимение": "Местоимения", "voornaamwoord": "Местоимения",
        "adverb": "Наречия", "наречие": "Наречия", "bijwoord": "Наречия",
        "preposition": "Предлоги", "предлог": "Предлоги", "voorzetsel": "Предлоги",
        "numeral": "Числительные", "числительное": "Числительные", "telwoord": "Числительные",
        "conjunction": "Союзы", "союз": "Союзы", "voegwoord": "Союзы",
        "particle": "Частицы", "частица": "Частицы",
        "interjection": "Междометия", "междометие": "Междометия",
        "tussenwerpsel": "Междометия",
    }
    if pos in aliases:
        return aliases[pos]
    return "Существительные"


def _dict_lang_entries(cid, lang):
    """Записи языка, отсортированные по категории и алфавиту."""
    entries = [
        w for w in learning_dictionary._ensure_dict(cid)
        if learning_dictionary._dict_lang(w) == lang and entry_is_dictionary_word(w)
    ]
    category_index = {label: index for index, label in enumerate(_DICT_CATEGORY_ORDER)}
    return sorted(entries, key=lambda w: (
        category_index[_dictionary_category(w)], learning_dictionary._cap(learning_dictionary._entry_term(w)).casefold(),
    ))


async def send_dict_entry_view(bot, cid, lang, page, term_key, q=None):
    """Карточка слова из списка — тот же вид, что при добавлении, плюс удаление."""
    entries = _dict_lang_entries(cid, lang)
    match = next((w for w in entries if learning_dictionary._dict_entry_matches_key(w, lang, term_key)), None)
    if not match:
        await send_dict_lang(bot, cid, lang, page=page, q=q)
        return
    if learning_dictionary._entry_needs_ai_refresh(match):
        match = await learning_dictionary._refresh_dict_entry(cid, match)
    msg = learning_dictionary._dict_entry_message(match, status="found")
    await _show_screen(
        bot, cid, msg.text, msg.entities, _dict_entry_view_kb(match, page, term_key),
        q=q, persistent_inline=True)


async def send_dict_entry_view_by_id(bot, cid, page, word_id, q=None):
    match = _entry_by_id(cid, word_id)
    if not match:
        await send_dict_lang(bot, cid, learning_dictionary._active_language_code(cid), page=page, q=q)
        return
    if learning_dictionary._entry_needs_ai_refresh(match):
        match = await learning_dictionary._refresh_dict_entry(cid, match)
    msg = learning_dictionary._dict_entry_message(match, status="found")
    await _show_screen(
        bot, cid, msg.text, msg.entities, _dict_entry_view_kb(match, page, ""),
        q=q, persistent_inline=True)




# ---------- «Темы обучения»: категории → темы ✅ / □ ----------
async def send_learning_themes(bot, cid, q=None):
    """«Настроить словарь → Темы обучения»: пять категорий, без числа тем на кнопках."""
    import learning_themes
    from ui import learning as learning_ui
    rows = [[InlineKeyboardButton(full, callback_data=f"a_lthemes_c_{number}")]
            for number, full, _short in learning_themes.CATEGORIES]
    rows.append(nav_row("a_dictlang_nl"))
    msg = learning_ui.learning_themes_home()
    await _show_screen(bot, cid, msg.text, msg.entities, InlineKeyboardMarkup(rows), q=q)


async def send_learning_theme_category(bot, cid, category, q=None):
    """Темы категории: ✅ — включена и не изучена (зелёная), □ — выключена или изучена; нажатие переключает."""
    import learning_themes
    from ui import learning as learning_ui
    found = next((item for item in learning_themes.CATEGORIES if item[0] == int(category)), None)
    if not found:
        await send_learning_themes(bot, cid, q=q)
        return
    current = learning_themes.state(cid)
    rows = [[InlineKeyboardButton(("✅ " if learning_themes.is_on(cid, theme[0]) else "□ ") + theme[2],
                                  callback_data=f"a_lthemes_t_{theme[0]}")]
            for theme in learning_themes.THEMES if theme[1] == found[0]]
    rows.append(nav_row("a_lthemes"))
    themes = [(theme[2], theme[3], theme[0] in current["done"]) for theme in learning_themes.THEMES
              if theme[1] == found[0]]
    msg = learning_ui.learning_theme_category(found[1], themes)
    await _show_screen(bot, cid, msg.text, msg.entities, InlineKeyboardMarkup(rows), q=q)


# В конце: learning_dictionary сам импортирует имена отсюда, поэтому к этому моменту
# они уже должны быть определены (иначе цикл ломается при импорте dictionary_views первым).
import learning_dictionary  # noqa: E402
