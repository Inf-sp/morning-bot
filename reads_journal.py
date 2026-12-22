"""Мой день → «Статьи»: что почитать сегодня — статья-дайджест в Telegraph со ссылками на оригиналы.

Набор дня собирает `leisure_reads` (ленты выбранных тем, перевод, картинка, краткое содержание); здесь — страница:
главная история, по одной истории каждой темы, остальное списком, внизу — статьи недели из других разделов. Каждый день
новая страница: Telegram помнит прежнюю по ссылке. Днём дописались переводы или сменились темы — правка той же.
В странице нет имени, id и города: она открыта по ссылке."""
import hashlib
import json
import logging
import threading
from datetime import datetime

import config
import leisure_reads
import store
import telegraph
import util
from ui import journal as journal_ui

_log = logging.getLogger(__name__)
_LOCK = threading.Lock()
_FAIL = "reads_journal"
PROFILE_KEY = "reads_page"  # {date, themes, hash, path, url} — страница дня; в профиле, чтобы удалялась вместе с ним


def _today():
    return datetime.now(config.TZ).date()


def _load(cid) -> dict:
    saved = (store.get_profile(cid) or {}).get(PROFILE_KEY)
    return saved if isinstance(saved, dict) else {}


def _week_articles(cid) -> list:
    """[(название, ссылка)] готовых статей недели из других разделов — без сети. Мода и рестораны не идут: в них город,
    а страница открыта по ссылке."""
    import language_journal
    import leisure_article
    found = [("Премьеры недели: фильмы, сериалы и альбомы", leisure_article.hub_url)]
    if language_journal.active(cid):
        found.append(("Книги и советы для нидерландского", language_journal.article_url))
    return [(title, url) for title, find in found if (url := find(cid))]


def _items(cid, today) -> list:
    """Готовые статьи дня; набора нет или часть без перевода — сначала сборка, не чаще раза в 10 минут."""
    if not util.failed_recently(_FAIL, str(cid)):
        try:
            leisure_reads.build(cid)
        except Exception:
            _log.warning("reads journal: build failed cid=%s", cid, exc_info=True)
        if not leisure_reads.ranked(cid, today):
            util.mark_failed(_FAIL, str(cid))
    return leisure_reads.ranked(cid, today)


def ensure(cid, today=None, built=False) -> dict:
    """{title, url, items, ready}: статьи дня и ссылка; сегодняшних ещё нет — ссылка на прошлый выпуск, ready False.
    built — набор только что собран: второй раз его не дописываем."""
    today = today or _today()
    with _LOCK:
        saved, items = _load(cid), leisure_reads.ranked(cid, today) if built else _items(cid, today)
        title = journal_ui.reads_title(today)
        result = {"title": title, "url": saved.get("url") or "", "items": items, "ready": False}
        if not items:
            return result
        nodes = journal_ui.reads_nodes(items, _week_articles(cid), today)
        digest = hashlib.sha1(json.dumps([title, nodes], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
        same = saved.get("date") == today.isoformat() and saved.get("path")
        if not same or saved.get("hash") != digest:
            page = (telegraph.edit_page(saved["path"], title, nodes, author="Мой день") if same
                    else telegraph.create_page(title, nodes, author="Мой день"))
            if not page:  # не вышло — кнопка открывает прежний выпуск
                return {**result, "ready": bool(same)}
            saved = {"date": today.isoformat(), "themes": list(leisure_reads.themes(cid)), "hash": digest, **page}
            store.mutate_profile(cid, lambda profile: ({**profile, PROFILE_KEY: saved}, None))
        _log.info("reads journal: items=%s", len(items))
        return {**result, "url": saved["url"], "ready": True}


def article_url(cid) -> str:
    """Ссылка кнопки «Статьи» без сети: выпуск дня, пока его нет — прошлый (и сборка фоном); "" — выпусков не было."""
    try:
        saved, themes = _load(cid), leisure_reads.themes(cid)
        fresh = saved.get("date") == _today().isoformat() and saved.get("url") and tuple(saved.get("themes") or ()) == themes
        if not fresh and not telegraph.down():
            util.build_off_loop(("reads_journal", str(cid), themes), ensure, cid)
        return str(saved.get("url") or "")
    except Exception:
        _log.debug("reads journal: cached url unavailable", exc_info=True)
        return ""


def offline(cid) -> dict:
    """Сборка упала — то, что уже есть в наборе дня."""
    today = _today()
    return {"title": journal_ui.reads_title(today), "url": "", "items": leisure_reads.ranked(cid, today), "ready": False}


def message(_cid, issue, _full=False):
    return journal_ui.reads_message(issue)
