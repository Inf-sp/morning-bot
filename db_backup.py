"""Копия базы вне сервера (docs/admin.md, «Копия базы»): раз в неделю — сжатым файлом в чат владельца.

Ежедневная копия лежит на том же диске, что и база: пропадёт диск — пропадёт всё."""
import asyncio
import gzip
import logging
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

import config
import util

_log = logging.getLogger(__name__)

MAX_BYTES = 49 * 1024 * 1024  # больше 50 МБ боту отправить нельзя
_UPLOAD_SECONDS = 180


def _make(folder) -> bytes:
    """Копия средствами SQLite — вместе с записями, которые ещё не дошли до файла; проверена и сжата."""
    raw, packed = Path(folder) / "bot.db", Path(folder) / "bot.db.gz"
    with closing(sqlite3.connect(config.DATABASE_PATH, timeout=10)) as source, closing(sqlite3.connect(raw)) as target:
        source.backup(target)
        target.execute("PRAGMA journal_mode=DELETE")  # один файл, без -wal рядом
        state = target.execute("PRAGMA integrity_check").fetchone()[0]
        if state != "ok":
            raise RuntimeError(f"copy is damaged: {state[:200]}")
    with open(raw, "rb") as source, gzip.open(packed, "wb", compresslevel=6) as target:
        shutil.copyfileobj(source, target)
    if packed.stat().st_size > MAX_BYTES:
        raise RuntimeError(f"copy is too big: {packed.stat().st_size} bytes")
    return packed.read_bytes()


async def send(bot):
    """Сделать копию и отправить владельцу; временные файлы удаляются при любом исходе."""
    if not config.DATABASE_PATH or not config.ADMIN_CHAT_ID:
        return
    now = datetime.now(config.TZ)
    try:
        with tempfile.TemporaryDirectory(prefix="morning-bot-") as folder:
            body = await asyncio.to_thread(_make, folder)
        await bot.send_document(
            chat_id=config.ADMIN_CHAT_ID, document=body, filename=f"morning-bot-{now:%Y-%m-%d}.db.gz",
            caption=f"Копия базы · {now.day} {util._MONTHS[now.month - 1]}\n\n"
                    "Внутри данные всех, кто пользуется ботом. Не пересылай этот файл.",
            disable_notification=True, read_timeout=_UPLOAD_SECONDS, write_timeout=_UPLOAD_SECONDS)
    except Exception:
        _log.exception("weekly database copy failed")
        await bot.send_message(
            chat_id=config.ADMIN_CHAT_ID, disable_notification=True,
            text="Не получилось сохранить копию базы в чат. Причина — в журнале на сервере, следующая попытка через неделю.")
