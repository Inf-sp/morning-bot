"""Сайт (web/): тесты сервера и загрузки данных на node запускаются вместе со всеми."""
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"


@pytest.mark.skipif(not shutil.which("node"), reason="нет node")
def test_site_in_node():
    names = sorted(path.name for path in WEB.glob("*.test.mjs"))
    assert names == ["data.test.mjs", "sw.test.mjs", "ui.test.mjs", "worker.test.mjs"]
    done = subprocess.run(["node", "--test", *names], cwd=WEB, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout[-3000:]


def test_browser_night_mode_does_not_repaint_the_site():
    """Просто «light» перекраску не запрещает: в ночном режиме Chrome фон становился чёрным (docs/site.md, «Вид»)."""
    page, styles = ((WEB / "public" / name).read_text(encoding="utf-8") for name in ("index.html", "app.css"))
    assert '<meta name="color-scheme" content="only light">' in page and '<meta name="darkreader-lock">' in page
    assert "color-scheme: only light;" in styles
