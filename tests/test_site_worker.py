"""Сервер сайта (web/worker.js): его тесты на node запускаются вместе со всеми."""
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"


@pytest.mark.skipif(not shutil.which("node"), reason="нет node")
def test_worker():
    done = subprocess.run(["node", "--test", "worker.test.mjs"], cwd=WEB, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout[-3000:]
