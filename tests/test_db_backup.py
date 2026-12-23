"""Еженедельная копия базы в чат владельца (db_backup.py): целая, сжатая, временный файл не остаётся."""
import asyncio
import gzip
import sqlite3
import tempfile
from datetime import datetime
from types import SimpleNamespace

import pytest

import bot
import config
import db_backup


class Chat:
    def __init__(self, fail=None):
        self.files, self.texts, self.fail = [], [], fail

    async def send_document(self, **kwargs):
        if self.fail:
            raise self.fail
        self.files.append({**kwargs, "body": kwargs["document"]})

    async def send_message(self, **kwargs):
        self.texts.append(kwargs)


@pytest.fixture
def base(tmp_path, monkeypatch):
    """База, в которую бот пишет прямо сейчас: соединение открыто, часть записей ещё в -wal."""
    path = tmp_path / "bot.db"
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)")
    connection.executemany("INSERT INTO kv VALUES (?, ?)", [(f"profile:{n}", "данные " * 50) for n in range(500)])
    connection.commit()
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setattr(config, "DATABASE_PATH", str(path))
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", "42")
    yield SimpleNamespace(path=path, temp=temp, connection=connection)
    connection.close()


def test_copy_opens_and_nothing_is_left_on_the_server(base, tmp_path):
    chat = Chat()
    asyncio.run(db_backup.send(chat))
    (file,) = chat.files
    assert file["chat_id"] == "42" and file["disable_notification"] is True and not chat.texts
    assert file["filename"] == f"morning-bot-{datetime.now(config.TZ):%Y-%m-%d}.db.gz"
    assert "не пересылай" in file["caption"].casefold()
    copy = tmp_path / "restored.db"
    copy.write_bytes(gzip.decompress(file["body"]))
    assert len(file["body"]) < copy.stat().st_size / 2
    restored = sqlite3.connect(copy)
    assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert restored.execute("SELECT count(*) FROM kv").fetchone()[0] == 500  # вместе с тем, что было в -wal
    assert restored.execute("PRAGMA journal_mode").fetchone()[0] == "delete"  # один файл, без -wal рядом
    restored.close()
    assert not list(base.temp.iterdir())


@pytest.mark.parametrize("broken", ["send", "damaged", "big"])
def test_failure_is_said_plainly_and_leaves_no_files(base, monkeypatch, broken):
    chat = Chat(fail=RuntimeError("token 123:abc") if broken == "send" else None)
    if broken == "damaged":
        base.connection.close()
        body = bytearray(base.path.read_bytes())
        body[8192:20000] = b"\0" * (20000 - 8192)
        base.path.write_bytes(body)
    if broken == "big":
        monkeypatch.setattr(db_backup, "MAX_BYTES", 10)
    asyncio.run(db_backup.send(chat))
    assert not chat.files and not list(base.temp.iterdir())
    (message,) = chat.texts
    assert message["text"].startswith("Не получилось сохранить копию базы") and "123:abc" not in message["text"]


def test_nothing_to_send_without_base_or_owner(base, monkeypatch):
    chat = Chat()
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", "")
    asyncio.run(db_backup.send(chat))
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", "42")
    monkeypatch.setattr(config, "DATABASE_PATH", "")
    asyncio.run(db_backup.send(chat))
    assert not chat.files and not chat.texts


def test_job_runs_once_a_week_at_night(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_TOKEN", "123456:TESTTOKEN")
    app = bot._build_application()
    (job,) = [job for job in app.job_queue.jobs() if job.callback is bot.job_db_backup]
    fields = {field.name: str(field) for field in job.job.trigger.fields}
    assert (fields["day_of_week"], fields["hour"], fields["minute"]) == ("sun", "4", "20")
