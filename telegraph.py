"""Telegraph (telegra.ph): страницы-статьи, которые Telegram открывает через Instant View.

Аккаунт создаётся один раз (createAccount) и хранится в KV ``config.TELEGRAPH_KEY`` — внешнего секрета нет.
Страницы уходят по одной с промежутком; «FLOOD_WAIT_4» — не сбой, а просьба подождать: ждём и повторяем. Отказ по одной
странице другие не останавливает. Пауза (util.mark_failed) — только когда сервис не отвечает и со второй попытки."""
import json
import logging
import re
import threading
import time

import requests

import config
import store
import util

_log = logging.getLogger(__name__)
_API = "https://api.telegra.ph/"
_TIMEOUT_SECONDS = 10
_FAIL = ("telegraph", "api")
_GAP_SECONDS = 2       # между запросами: Telegraph отвечает FLOOD_WAIT на серию страниц подряд
_FLOOD_RETRIES = 2
_FLOOD_MAX_SECONDS = 30
_LOCK = threading.Lock()
_LAST = [0.0]
_sleep = time.sleep


def down() -> bool:
    return util.failed_recently(*_FAIL)


def _post(method, params) -> dict:
    """Ответ API; сеть не ответила — ещё одна попытка, затем исключение."""
    for attempt in range(2):
        wait = _LAST[0] + _GAP_SECONDS - time.monotonic()
        if wait > 0:
            _sleep(wait)
        try:
            response = requests.post(_API + method, data=params, timeout=_TIMEOUT_SECONDS)
            return response.json()
        except Exception:
            if attempt:
                raise
            _log.info("telegraph %s: second try", method.split("/")[0], exc_info=True)
        finally:
            _LAST[0] = time.monotonic()
    return {}


def _call(method, **params):
    name = method.split("/")[0]
    with _LOCK:
        if down():
            return None
        for attempt in range(_FLOOD_RETRIES + 1):
            try:
                body = _post(method, params)
            except Exception:
                _log.warning("telegraph %s failed", name, exc_info=True)
                util.mark_failed(*_FAIL)
                return None
            if body.get("ok"):
                return body.get("result") or {}
            error = str(body.get("error") or "")
            flood = re.fullmatch(r"FLOOD_WAIT_(\d+)", error)
            if not flood or attempt == _FLOOD_RETRIES or int(flood.group(1)) > _FLOOD_MAX_SECONDS:
                _log.warning("telegraph %s refused: %s", name, error)  # только эта страница: остальные работают
                return None
            _log.info("telegraph %s: %s, waiting", name, error)
            _sleep(int(flood.group(1)) + 1)
    return None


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
