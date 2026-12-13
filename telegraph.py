"""Telegraph (telegra.ph): страницы-статьи, которые Telegram открывает через Instant View.

Аккаунт создаётся один раз (createAccount) и хранится в KV ``config.TELEGRAPH_KEY`` — внешнего секрета нет.
Сбой — пауза (util.mark_failed), пока она идёт, запросов нет: экран сразу говорит «недоступно»."""
import json
import logging

import requests

import config
import store
import util

_log = logging.getLogger(__name__)
_API = "https://api.telegra.ph/"
_TIMEOUT_SECONDS = 10
_FAIL = ("telegraph", "api")


def down() -> bool:
    return util.failed_recently(*_FAIL)


def _call(method, **params):
    if down():
        return None
    try:
        response = requests.post(_API + method, data=params, timeout=_TIMEOUT_SECONDS)
        body = response.json()
    except Exception:
        _log.warning("telegraph %s failed", method, exc_info=True)
        util.mark_failed(*_FAIL)
        return None
    if not body.get("ok"):
        _log.warning("telegraph %s refused: %s", method, body.get("error"))
        util.mark_failed(*_FAIL)
        return None
    return body.get("result") or {}


def _token():
    token = (store._load(config.TELEGRAPH_KEY) or {}).get("token")
    if token:
        return token
    account = _call("createAccount", short_name="morning-bot", author_name="Досуг")
    token = (account or {}).get("access_token")
    if token:
        store.mutate_kv(config.TELEGRAPH_KEY, lambda data: ({**data, "token": token}, None))
    return token


def _page(method, path, title, nodes, author="Досуг"):
    token = _token()
    if not token:
        return None
    params = {"access_token": token, "title": title[:256], "author_name": author,
              "content": json.dumps(nodes, ensure_ascii=False)}
    page = _call(f"{method}/{path}" if path else method, **params)
    if not page or not page.get("url"):
        return None
    return {"path": page.get("path") or path, "url": page["url"]}


def create_page(title, nodes, author="Досуг"):
    """Новая страница: {path, url} или None; author — подпись раздела под заголовком («Досуг», «Кухня»)."""
    return _page("createPage", "", title, nodes, author)


def edit_page(path, title, nodes, author="Досуг"):
    """Правка страницы по path — ссылка та же: {path, url} или None."""
    return _page("editPage", path, title, nodes, author)
