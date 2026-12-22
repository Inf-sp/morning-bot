"""Досуг → «Премьеры»: статья недели в Telegraph (Instant View) — фильмы, сериалы и музыка из ленты премьер.

Одна страница на неделю: лента изменилась (описания, стоп-лист) — страница правится, ссылка та же. Кнопка сеть не
ждёт: готовая ссылка — сразу; сборка — в отдельном потоке в лимите действия, не уложилась — ссылка приходит позже.
Страница публична по ссылке: в ней только общедоступные премьеры, без данных пользователя."""
import asyncio
import hashlib
import json
import logging

import config
import leisure_hub
import store
import telegraph
import tmdb
import tracking
import util
from ui import article as article_ui
from ui import leisure as leisure_ui

_log = logging.getLogger(__name__)
PER_KIND = 5
_WARM_PAUSE = 600
_RUNNING = {}  # cid → задача сборки: двойное нажатие не собирает статью дважды


def _week(cid):
    return leisure_hub._week_start(leisure_hub._today_and_cc(cid)[0])


def article_sections(cid) -> list:
    """[(вид, пункты)] — до PER_KIND премьер каждого вида из ленты (только кэши, фильтры пользователя уже в ней).
    Показанное до понедельника этой недели — в прошлых статьях, «Досуге на сегодня», «Моём дне», «Плане на завтра» —
    не берётся (`leisure_hub.shown_before_week`): на его место встают следующие премьеры недели."""
    feed = leisure_hub.premieres_feed(cid)
    seen = leisure_hub.shown_before_week(cid, _today(cid))
    return [(kind, [item for entry_kind, item in feed
                    if entry_kind == kind and leisure_hub.shown_key(kind, item) not in seen][:PER_KIND])
            for kind in leisure_ui.WEEK_PAGES]


def _today(cid):
    return leisure_hub._today_and_cc(cid)[0]


def _hash(title, nodes) -> str:
    return hashlib.sha1(json.dumps([title, nodes], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def _saved(cid) -> dict:
    return ((store._load(config.TELEGRAPH_KEY) or {}).get("pages") or {}).get(str(cid)) or {}


def _save(cid, page):
    def change(data):
        pages = dict(data.get("pages") or {})
        pages[str(cid)] = page
        return {**data, "pages": pages}, None
    store.mutate_kv(config.TELEGRAPH_KEY, change)


_TMDB_KIND = {"movie": "movie", "series": "tv"}


def _poster_key(kind, item) -> str:
    return f"{_TMDB_KIND[kind]}:{item['id']}" if kind in _TMDB_KIND and item.get("id") else ""


def _english_posters(sections, known) -> dict:
    """{«movie:123»: url} — англоязычный вертикальный постер TMDb каждого фильма и сериала статьи (сеть — только
    для тех, кого нет в known); нет английского — пустая строка, в статье останется постер из ленты."""
    posters = {}
    for kind, items in sections:
        for item in items:
            key = _poster_key(kind, item)
            if key:
                posters[key] = known[key] if key in known else str(
                    tmdb.english_poster(item["id"], _TMDB_KIND[kind]) or "")
    return posters


def _with_posters(sections, posters):
    """Пункты с английским постером в poster_vertical — его и берёт статья."""
    return [(kind, [{**item, "poster_vertical": posters[_poster_key(kind, item)]}
                    if posters.get(_poster_key(kind, item)) else item for item in items])
            for kind, items in sections]


def _fresh(cid, sections, posters=None):
    """Сохранённая страница этой недели с тем же содержимым или None; плюс заголовок, ноды и hash. Постеры —
    сохранённые со страницей (без сети)."""
    title = leisure_ui.premiere_article_title(_week(cid))
    saved = _saved(cid)
    posters = (saved.get("posters") or {}) if posters is None else posters
    nodes = leisure_ui.premiere_article_nodes(_with_posters(sections, posters),
                                              article_ui.turn(_week(cid).toordinal() // 7))
    digest = _hash(title, nodes)
    # Страница без английских постеров ("posters" нет — собрана до них) пересобирается.
    ready = (saved if saved.get("week") == _week(cid).isoformat() and saved.get("hash") == digest
             and "posters" in saved else None)
    return ready, title, nodes, digest


def ensure_article(cid, sections=None):
    """Страница статьи недели: {url, title, sections} или None (ленты нет, Telegraph недоступен). Сеть — только
    если страницы этой недели нет или лента изменилась."""
    sections = article_sections(cid) if sections is None else sections
    if not any(items for _kind, items in sections):
        return None
    posters = _english_posters(sections, _saved(cid).get("posters") or {})
    ready, title, nodes, digest = _fresh(cid, sections, posters)
    if ready is None:
        saved = _saved(cid)
        same_week = saved.get("week") == _week(cid).isoformat() and saved.get("path")
        page = telegraph.edit_page(saved["path"], title, nodes) if same_week else telegraph.create_page(title, nodes)
        if not page:
            return None
        ready = {"week": _week(cid).isoformat(), "hash": digest, "path": page["path"], "url": page["url"],
                 "posters": posters}
        _save(cid, ready)
        leisure_hub.mark_premieres_shown(cid, [(kind, item) for kind, items in sections for item in items], _today(cid))
    return {"url": ready["url"], "title": title, "sections": sections}


def hub_url(cid) -> str:
    """Ссылка статьи этой недели для кнопки хаба «Премьеры», без сети: есть — кнопка сразу открывает её ("" — нет,
    кнопка собирает по нажатию). Статьи нет или лента изменилась — сборка фоном (ссылка недели та же)."""
    saved = _saved(cid)
    url = str(saved.get("url") or "") if saved.get("week") == _week(cid).isoformat() and "posters" in saved else ""
    try:
        sections = article_sections(cid)
        if any(items for _kind, items in sections) and _fresh(cid, sections)[0] is None and not telegraph.down():
            util.build_off_loop(("lz_article", str(cid)), ensure_article, cid)
    except Exception:
        _log.debug("premiere article: background build skipped cid=%s", cid, exc_info=True)
    return url


async def warm_article(cid):
    """Ночной прогрев: статья собрана заранее — утром кнопка отдаёт готовую ссылку."""
    await asyncio.to_thread(ensure_article, cid)


async def _send(bot, cid, msg):
    await bot.send_message(chat_id=cid, text=msg.text, entities=msg.entities, reply_markup=msg.reply_markup)


async def _deliver(bot, cid, article):
    if article:
        # Ссылка — в кнопке «Открыть статью», без превью.
        await _send(bot, cid, leisure_ui.premiere_article_message(article["title"], article["sections"], article["url"]))
    elif telegraph.down():
        await _send(bot, cid, leisure_ui.premiere_article_note(
            "Статья сейчас недоступна — премьеры недели есть в «Фильмы», «Сериалы» и «Музыка»."))
    else:
        await _send(bot, cid, leisure_ui.premiere_article_note(
            "Премьеры недели ещё собираются — открой через минуту."))


async def send_article(bot, cid):
    """Кнопка «Премьеры»: готовая ссылка — сразу; иначе сборка в лимите действия, не уложилась — позже."""
    sections = await asyncio.to_thread(article_sections, cid)
    if not any(items for _kind, items in sections):
        if util.ttl_get("lz_article_warm", str(cid), _WARM_PAUSE) is None:  # не чаще раза в 10 минут
            util.ttl_set("lz_article_warm", str(cid), True)
            util.background(leisure_hub.warm_hub_cache(cid, leisure_hub.WARM_PARTS["premieres"]), "premieres warm")
        await _deliver(bot, cid, None)
        return
    ready, title, _nodes, _digest = _fresh(cid, sections)
    if ready:
        await _deliver(bot, cid, {"url": ready["url"], "title": title, "sections": sections})
        return
    if telegraph.down():
        await _deliver(bot, cid, None)
        return
    task = _RUNNING.get(cid)
    if task is None or task.done():
        task = _RUNNING[cid] = asyncio.ensure_future(asyncio.to_thread(ensure_article, cid, sections))
    remaining = tracking.remaining_action_seconds()
    try:
        article = await (task if remaining is None
                         else asyncio.wait_for(asyncio.shield(task), max(1.0, remaining - 1.0)))
    except asyncio.TimeoutError:
        await _send(bot, cid, leisure_ui.premiere_article_note("Верстаю статью — пришлю, как будет готова."))

        async def finish():
            await _deliver(bot, cid, await task)

        util.background(finish(), "premiere article later")
        return
    await _deliver(bot, cid, article)
