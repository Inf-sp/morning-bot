"""«Карточки» — тренировка слов HTML-виджетом (Bot API 10.4): слово → «Показать перевод» → «Помню / Не помню».

Набор — до 8 слов словаря, которые пора повторить раньше других (srs_due_at, затем уровень). Сессия — в профиле
(`word_cards`: id сообщения, язык, слова, записанные ответы), одна на пользователя: новый набор заменяет старый,
запрос старого виджета получает «stale». Ответы пишутся в SRS как самопроверка `recall` (помню — RECALLED_FREE,
не помню — NOT_REMEMBERED). Telegram не принял виджет — обычная тренировка (`trainer.start`).
"""
import json
import logging

import access
import srs
import store
from dictionary_model import display_term, entry_term, entry_translation
from dictionary_repository import DictionaryRepository
from trainer_engine import EXERCISE_RECALL
from ui import word_cards as ui

_log = logging.getLogger(__name__)

CARDS = 8
_FLAGS = {"nl": "🇳🇱", "en": "🇬🇧"}
_KEY = "word_cards"


def _pick(entries, limit=CARDS):
    """Сначала просроченные к повторению, среди них — слабее выученные."""
    def order(entry):
        state = srs.normalize_state(entry)
        return state["srs_due_at"], state["srs_level"]
    return sorted(entries, key=order)[:limit]


def _short(text, limit=48):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip(" ,;") + "…"


async def send(bot, cid, lang):
    """Новый набор карточек; не вышло (пустой словарь, старый клиент, отказ API) — обычная тренировка."""
    import trainer
    lang = lang if lang in _FLAGS else "nl"
    picked = _pick(DictionaryRepository(cid).training_entries(lang))
    if not picked:
        await trainer.start(bot, cid, lang)  # там — «В словаре нет слов с переводом» с кнопкой словаря
        return
    flag = _FLAGS[lang]
    cards = [[display_term(entry_term(entry), entry.get("article") or ""), _short(entry_translation(entry))]
             for entry in picked]
    data = ui.chat_data(flag, cards)
    count = len(json.loads(data)["c"])  # сколько карточек влезло в 1024 байта
    msg = await _send_widget(bot, cid, data, ui.caption(flag, count))
    if msg is None:  # Telegram не принял виджет — честно говорим и даём прежний тренажёр
        import ack
        await ack.notice(bot, cid, "Карточки сейчас не открылись — вот обычная тренировка.")
        await trainer.start(bot, cid, lang)
        return
    terms = [entry_term(entry) for entry in picked[:count]]
    store.mutate_profile(cid, lambda profile: (
        {**profile, _KEY: {"message_id": msg.message_id, "lang": lang, "terms": terms, "done": ""}}, None))


async def _send_widget(bot, cid, data, caption):
    """sendWidget с клавиатурой «Назад | Главная»; отказ — ещё раз без неё. Не вышло — None, а точный ответ
    Telegram — в «⚠️ Ошибки» админки (пользователю сырой текст не показываем)."""
    error = None
    for markup in (ui.keyboard(), None):
        try:
            return await bot.send_widget(cid, ui.widget_html(), chat_data=data, caption=caption,
                                         allow_queries=True, reply_markup=markup)
        except Exception as failure:
            error = failure
            _log.warning("word cards: sendWidget failed (keyboard=%s): %s", markup is not None, failure)
    import tracking
    tracking.log_error("telegram", f"Карточки: Telegram не принял виджет — {error}", kind="widget",
                       section="Обучение", service="Telegram", fallback="обычная тренировка", exc=error)
    return None


def _record(cid, session, results) -> int:
    """Новые ответы из накопительной строки «10-…»; уже записанные не повторяются. Возвращает, сколько записано."""
    done = list(session.get("done") or "")
    terms = session.get("terms") or []
    done += ["-"] * (len(terms) - len(done))
    repository = DictionaryRepository(cid)
    saved = 0
    for index, mark in enumerate(results[:len(terms)]):
        if mark not in "01" or done[index] in "01":
            continue
        quality = srs.RECALLED_FREE if mark == "1" else srs.NOT_REMEMBERED
        repository.record_answer(session["lang"], terms[index], EXERCISE_RECALL, quality)
        done[index] = mark
        saved += 1
    if saved:
        value = "".join(done)
        store.mutate_profile(cid, lambda profile: (
            {**profile, _KEY: {**(profile.get(_KEY) or {}), "done": value}}, None))
    return saved


async def handle_query(bot, query: dict):
    """Запрос виджета (`widget_query`): `r:<ответы>` — записать, `m:<ответы>` — записать и прислать новый набор.
    Отвечаем на каждый запрос (иначе у виджета TIMEOUT); данные запроса — недоверенные, сверяем с сессией."""
    query_id = str(query.get("id") or "")
    user = str((query.get("from") or {}).get("id") or "")
    chat = str((query.get("chat") or {}).get("id") or "")
    data = str(query.get("data") or "")
    session = (store.get_profile(chat) or {}).get(_KEY) if chat else None
    valid = (chat and chat == user and access.is_allowed(chat) and isinstance(session, dict)
             and session.get("message_id") == query.get("message_id") and data[:2] in ("r:", "m:"))
    try:
        if valid:
            _record(chat, session, data[2:])
    except Exception:
        _log.warning("word cards: answers not recorded", exc_info=True)
    try:
        await bot.answer_widget_query(query_id, "ok" if valid else "stale")
    except Exception as error:
        _log.info("word cards: answer failed: %s", type(error).__name__)
    if valid and data.startswith("m:"):
        await send(bot, chat, session.get("lang") or "nl")
