"""Журнал сервера без ключей: сбой сети пишет в него адрес запроса целиком, вместе с «?key=…»."""
import ast
import io
import logging
import re
from pathlib import Path

import pytest
import requests

import bot
import config
import secure

KEY = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def root_logger():
    """Корневой логгер как после запуска бота; потом — как был."""
    root = logging.getLogger()
    before = root.handlers[:], root.level, [logging.getLogger(name).level for name in ("httpx", "httpcore")]
    yield root
    root.handlers[:], root.level = before[:2]
    for name, level in zip(("httpx", "httpcore"), before[2]):
        logging.getLogger(name).setLevel(level)


def test_network_failure_is_logged_without_the_key(root_logger, monkeypatch):
    monkeypatch.setattr(config, "WEATHER_API_KEY", KEY)
    monkeypatch.setattr(config, "SITE_SECRET", KEY[::-1])
    monkeypatch.setattr(bot.storage_driver, "check_backend", lambda: (_ for _ in ()).throw(SystemExit))
    with pytest.raises(SystemExit):
        bot.main()  # журнал настроен, дальше запуск не нужен
    (handler,) = root_logger.handlers
    handler.setStream(io.StringIO())
    try:
        raise requests.ConnectionError(f"Max retries exceeded with url: /data/2.5/forecast?lat=52.63&appid={KEY}")
    except requests.ConnectionError as error:
        logging.getLogger("weather").warning("forecast failed: %s, %s", error, config.SITE_SECRET, exc_info=True)
    written = handler.stream.getvalue()
    assert KEY not in written and KEY[::-1] not in written
    assert "WARNING weather: forecast failed" in written and "lat=52.63" in written and "Traceback" in written  # остальное на месте


def test_every_key_from_config_is_masked(monkeypatch):
    """Новый ключ в config.py, забытый в secure, — падение теста, а не ключ в журнале."""
    secret = re.compile(r"[A-Z_]+_(?:KEY|TOKEN|SECRET)|DATABASE_URL")  # имя переменной окружения
    names = {node.targets[0].id for node in ast.parse(Path(config.__file__).read_text(encoding="utf-8")).body
             if isinstance(node, ast.Assign) and any(
                 isinstance(part, ast.Constant) and secret.fullmatch(str(part.value)) for part in ast.walk(node.value))}
    assert {"TELEGRAM_TOKEN", "SITE_SECRET", "UNSPLASH_ACCESS_KEY", "CF_API_TOKEN"} <= names
    for name in names:
        monkeypatch.setattr(config, name, f"value-of-{name}")
        assert f"value-of-{name}" not in secure.redact(f"url?x=value-of-{name}&y=1"), name
