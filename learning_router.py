"""Callback-маршруты раздела «Обучение».

Модуль знает о callback_data и Telegram-переходах, а learning.py
остаётся модулем сценариев и бизнес-логики раздела.
"""

import logging
import learning
import learning_dictionary as dictionary
import dictionary_import
import dictionary_seed
import learning_game as game
import learning_settings as learning_preferences
import store
import trainer
import util
from ui import menu as menu_ui

_log = logging.getLogger(__name__)


async def handle_callback(bot, cid, data, run_with_status, q=None):
    """Callback-и заданий тренажёра с префиксом ex_."""
    if data.startswith("ex_remove_confirm_"):
        await trainer.remove_from_training(
            bot, cid, task_id=data[len("ex_remove_confirm_"):], q=q,
        )
    elif data.startswith("ex_remove_cancel_"):
        await trainer.cancel_remove_from_training(
            bot, cid, task_id=data[len("ex_remove_cancel_"):], q=q,
        )
    elif data.startswith("ex_remove_"):
        # Удаление из обучения сразу, без отдельного подтверждения.
        await trainer.remove_from_training(
            bot, cid, task_id=data[len("ex_remove_"):], q=q,
        )
    elif data.startswith("ex_next_"):
        await run_with_status(lambda _s: trainer.next_exercise(
            bot, cid, task_id=data[len("ex_next_"):]), preserve_message=True)
    elif data == "ex_next":
        return True
    elif data.startswith("ex_pick_"):
        task_id, _, index = data[len("ex_pick_"):].rpartition("_")
        if task_id and index.lstrip("-").isdigit():
            await run_with_status(lambda _s: trainer.pick_option(
                bot, cid, int(index), task_id=task_id))
    elif data.startswith("ex_answer_"):
        await trainer.request_text_answer(bot, cid, task_id=data[len("ex_answer_"):])
    elif data.startswith("ex_giveup_"):
        await run_with_status(lambda _s: trainer.give_up(
            bot, cid, task_id=data[len("ex_giveup_"):]))
    elif data == "ex_answer" or data == "ex_giveup":
        return True
    elif data.startswith("ex_tok_"):
        token = data[len("ex_tok_"):]
        if token.startswith("reset_"):
            await trainer.reset_tokens(bot, cid, task_id=token[len("reset_"):])
        else:
            task_id, _, index = token.rpartition("_")
            if task_id and index.lstrip("-").isdigit():
                await run_with_status(lambda _s: trainer.pick_token(
                    bot, cid, int(index), task_id=task_id))
    elif data.startswith("ex_word_"):
        task_id, _, index = data[len("ex_word_"):].rpartition("_")
        if task_id and index.lstrip("-").isdigit():
            await run_with_status(lambda _s: trainer.pick_token(
                bot, cid, int(index), task_id=task_id))
    else:
        return False
    return True


async def handle_action(bot, cid, q, act, run_with_status):
    """Действия раздела «Обучение» из общего префикса a_."""
    if act == "learning_refresh":
        msg = menu_ui.learning_menu(learning.refresh_learning_home(cid))
        try:
            await q.message.edit_text(
                msg.text, entities=msg.entities, reply_markup=msg.reply_markup,
            )
        except Exception:
            await bot.send_message(
                chat_id=cid, text=msg.text,
                entities=msg.entities, reply_markup=msg.reply_markup,
            )
    elif act == "train":
        await learning.send_train_lang_select(bot, cid)
    elif act in ("train_nl", "train_en"):
        # Тренировка — новым сообщением, экран Обучения остаётся (a_train_nl/en — в bot_callbacks._KEEP).
        await run_with_status(lambda _s: trainer.start(
            bot, cid, act.rsplit("_", 1)[-1]), preserve_message=True)
    elif act in ("cards_nl", "cards_en"):
        # «Карточки» — HTML-виджет новым сообщением, экран Обучения остаётся (bot_callbacks._KEEP).
        import word_cards
        await run_with_status(lambda _s: word_cards.send(bot, cid, act.rsplit("_", 1)[-1]), preserve_message=True)
    elif act == "train_progress":
        await run_with_status(lambda _s: trainer.send_progress(bot, cid))
    elif act == "dict":
        await dictionary.send_dict(bot, cid, q=q)
    elif act == "dictconfirm_add":
        # Подтверждение добавления не должно превращать старую кнопку в
        # дублирующий inline-индикатор «Ищу…» / «Проверяю…».
        await util.clear_loading(q)
        await dictionary_import.confirm_pending_dict_add(bot, cid)
    elif act == "dictconfirm_retry":
        await util.clear_loading(q)
        await dictionary_import.retry_pending_dict_add(bot, cid)
    elif act == "dictconfirm_cancel":
        await dictionary_import.cancel_pending_dict_add(bot, cid)
    elif act.startswith("dictchoice_"):
        await dictionary_import.choose_dict_clarification(bot, cid, act[len("dictchoice_"):])
    elif act == "dictdone":
        store.pending_input.pop(str(cid), None)
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except Exception:
            _log.debug("handle_action: ignored error", exc_info=True)
        message_id = getattr(getattr(q, "message", None), "message_id", None)
        if store.last_inline_message.get(str(cid)) == message_id:
            store.last_inline_message.pop(str(cid), None)
    elif act == "dictbatch_add":
        # Кнопки снимаем до ответа: ответ встаёт на место этого сообщения, и его кнопки снимать нельзя.
        await util.clear_loading(q)
        await dictionary_import.confirm_dict_batch(bot, cid)
    elif act == "dictbatch_cancel":
        await util.clear_loading(q)
        await dictionary_import.cancel_dict_batch(bot, cid)
    elif act.startswith("dictseed_start_"):
        await dictionary_seed.seed_start(bot, cid, act.split("_")[-1], q=q)
    elif act.startswith("dictseed_phrases_"):
        # Совместимость со старыми сообщениями: подбор фраз удалён.
        await dictionary_seed.seed_start(bot, cid, act.split("_")[-1], kind="word", q=q)
    elif act.startswith("dictseed_toggle_"):
        await dictionary_seed.seed_toggle(bot, cid, act[len("dictseed_toggle_"):], q=q)
    elif act.startswith("dictseed_page_"):
        await dictionary_seed.seed_page(bot, cid, act[len("dictseed_page_"):], q=q)
    elif act == "dictseed_add":
        await dictionary_seed.seed_add_selected(bot, cid, q=q)
    elif act == "dictseed_later":
        await dictionary_seed.seed_later(bot, cid)
    elif act == "dictseed_level":
        await dictionary_seed.seed_choose_level(bot, cid, q=q)
    elif act.startswith("dictseedlvl_"):
        _, lang, level = act.split("_", 2)
        await dictionary_seed.seed_set_level(bot, cid, lang, level, q=q)
    elif act == "learn_skip":  # «Пропустить» на экране Обучения: тема изучена, сразу следующая
        import asyncio
        import menu as main_menu
        await asyncio.to_thread(learning.skip_theme, cid)
        text, entities, kb = main_menu.menu_screen("m_learn", cid)
        try:
            await q.message.edit_text(text, entities=entities, reply_markup=kb)
        except Exception:
            await bot.send_message(chat_id=cid, text=text, entities=entities, reply_markup=kb)
    elif act == "lthemes":
        await dictionary.send_learning_themes(bot, cid, q=q)
    elif act.startswith("lthemes_c_"):
        await dictionary.send_learning_theme_category(bot, cid, act[len("lthemes_c_"):], q=q)
    elif act.startswith("lthemes_t_"):
        import learning_themes
        number = act[len("lthemes_t_"):]
        found = learning_themes.theme(number)
        if found:
            learning_themes.toggle(cid, int(number))
            await dictionary.send_learning_theme_category(bot, cid, found[1], q=q)
    elif act in ("dictlang_nl_keep", "dictlang_en_keep"):
        await dictionary.send_dict_lang(bot, cid, act.split("_")[1])
    elif act == "dictlang_active":
        await dictionary.send_dict_lang(bot, cid, dictionary._active_language_code(cid), q=q)
    elif act.startswith("dictcheckall_"):
        await dictionary.request_dictionary_recheck(bot, cid, act.rsplit("_", 1)[-1], q=q)
    elif act.startswith("dictcheck_"):
        await dictionary.check_dictionary_entry(bot, cid, act[len("dictcheck_"):], q=q)
    elif act.startswith("dictcatdelok_"):
        parts = act[len("dictcatdelok_"):].split("_", 3)
        if (len(parts) == 4 and parts[0] in ("nl", "en")
                and parts[1].isdigit() and parts[2].isdigit()):
            await dictionary.del_dict_category_entry(
                bot, cid, parts[0], int(parts[1]), int(parts[2]), parts[3], q=q,
            )
    elif act.startswith("dictcatdel_"):
        parts = act[len("dictcatdel_"):].split("_", 3)
        if (len(parts) == 4 and parts[0] in ("nl", "en")
                and parts[1].isdigit() and parts[2].isdigit()):
            await dictionary.del_dict_category_entry(  # сразу, без подтверждения
                bot, cid, parts[0], int(parts[1]), int(parts[2]), parts[3], q=q,
            )
    elif act.startswith("dictcatlist_"):
        parts = act[len("dictcatlist_"):].split("_", 2)
        if (len(parts) == 3 and parts[0] in ("nl", "en")
                and parts[1].isdigit() and parts[2].isdigit()):
            await dictionary.send_dict_category_list(
                bot, cid, parts[0], int(parts[1]), int(parts[2]), q=q,
            )
    elif act.startswith("dictcat_"):
        parts = act.split("_")
        if len(parts) == 4 and parts[1] in ("nl", "en") and parts[2].isdigit() and parts[3].isdigit():
            await dictionary.send_dict_category(
                bot, cid, parts[1], int(parts[2]), page=int(parts[3]), q=q,
            )
    elif act in ("dictlang_nl", "dictlang_en"):
        await dictionary.send_dict_lang(bot, cid, act.rsplit("_", 1)[-1], q=q)
    elif ((act.startswith("dictlang_nl_") and act.rsplit("_", 1)[-1].isdigit())
          or (act.startswith("dictlang_en_") and act.rsplit("_", 1)[-1].isdigit())):
        lang = "nl" if act.startswith("dictlang_nl_") else "en"
        suffix = act[len(f"dictlang_{lang}_"):]
        if suffix.isdigit():
            await dictionary.send_dict_lang(bot, cid, lang, page=int(suffix), q=q)
    elif act.startswith(("dictlang_nl_from_", "dictlang_en_from_")):
        lang = "nl" if act.startswith("dictlang_nl_") else "en"
        origin = act[len(f"dictlang_{lang}_from_"):]
        await dictionary.send_dict_lang(
            bot, cid, lang,
            back=dictionary._DICT_ORIGIN_TO_BACK.get(origin, "m_learn"), q=q)
    elif act.startswith("dictadd_smart_"):
        await dictionary.send_dict_add_prompt(bot, cid, act.split("_")[2])
    elif act.startswith("dictadd_"):
        lang = act.split("_")[1]
        store.pending_input[str(cid)] = f"dictadd_{lang}"
        await bot.send_message(chat_id=cid, text=(
            "✏️ Пришли слова — можно сразу несколько, каждое с новой строки.\n"
            "Я приведу их в правильную форму, переведу и разберу."))
    elif act.startswith("dictsearch_"):
        await dictionary.send_dict_search_prompt(bot, cid, act.split("_")[1], q=q)
    elif act.startswith("dictviewdelid_"):
        _, page, word_id = act.split("_", 2)
        await dictionary.del_dict_entry_by_id(bot, cid, word_id, page=int(page), q=q)
    elif act.startswith("dictviewid_"):
        _, page, word_id = act.split("_", 2)
        await dictionary.send_dict_entry_view_by_id(bot, cid, int(page), word_id, q=q)
    elif act.startswith("dictviewdel_"):
        _, lang, page, term_key = act.split("_", 3)
        await dictionary.del_dict_entry_by_term(
            bot, cid, lang, term_key, page=int(page), q=q)
    elif act.startswith("dictview_"):
        _, lang, page, term_key = act.split("_", 3)
        await dictionary.send_dict_entry_view(bot, cid, lang, int(page), term_key, q=q)
    elif act.startswith("dictdelokid_"):
        await dictionary.del_dict_entry_by_id(bot, cid, act[len("dictdelokid_"):], q=q)
    elif act.startswith("dictmoveok_"):
        word_id, _, target_lang = act[len("dictmoveok_"):].rpartition("_")
        await dictionary.move_dict_entry_by_id(bot, cid, word_id, target_lang, q=q)
    elif act.startswith("dictmoveid_"):
        await dictionary.confirm_move_dict_entry_by_id(bot, cid, act[len("dictmoveid_"):], q=q)
    elif act.startswith("dictdelid_"):
        # Удаление из словаря сразу, без отдельного подтверждения.
        await dictionary.del_dict_entry_by_id(bot, cid, act[len("dictdelid_"):], q=q)
    elif act.startswith("dictdelok_"):
        _, lang, term_key = act.split("_", 2)
        await dictionary.del_dict_entry_by_term(bot, cid, lang, term_key, q=q)
    elif act.startswith("dictdel_"):
        _, lang, term_key = act.split("_", 2)
        await dictionary.del_dict_entry_by_term(bot, cid, lang, term_key, q=q)
    elif act.startswith("dicteditpage_"):
        lang, page = act[len("dicteditpage_"):].rsplit("_", 1)
        await dictionary.send_dict_manage(bot, cid, lang, page=int(page), q=q)
    elif act.startswith("dictedit_"):
        rest = act[len("dictedit_"):]
        if "_" in rest:
            lang, page = rest.rsplit("_", 1)
            await dictionary.send_dict_manage(bot, cid, lang, page=int(page), q=q)
        else:
            await dictionary.send_dict_manage(bot, cid, rest, q=q)
    elif act == "game":
        await run_with_status(
            lambda status: game.start(bot, cid, status=status),
            preserve_message=True,
        )
    elif act == "levels":
        await learning_preferences.send_levels(bot, cid, back="m_learn")
    else:
        return False
    return True
