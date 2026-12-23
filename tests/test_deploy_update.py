"""Автообновление на VM (deploy/gce/update.sh): настоящий git, подставные systemctl, runuser, pip, curl и sleep."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "deploy/gce/update.sh"
TOKEN = "123456:SECRET-token"

SYSTEMCTL = """#!/usr/bin/env bash
# Бот жив, если его код не сломан; упавшего systemd поднимает снова: перезапусков становится больше.
echo "systemctl $*" >> "$LAB/log"
case "$1" in
  restart) echo 0 > "$LAB/restarts"; grep -q '^refuse' "$LAB/repo/bot.py" && exit 1 || exit 0 ;;
  show) n=$(cat "$LAB/restarts"); echo "$n"; grep -q '^crash' "$LAB/repo/bot.py" && echo $((n + 1)) > "$LAB/restarts"; exit 0 ;;
  is-active) ! grep -q '^dead' "$LAB/repo/bot.py" ;;
esac
"""
RUNUSER = '#!/usr/bin/env bash\necho "runuser $*" >> "$LAB/log"\nwhile [ "$1" != -- ]; do shift; done; shift; exec "$@"\n'
PIP = '#!/usr/bin/env bash\ncat "${@: -1}" >> "$LAB/pip"\n'
CURL = '#!/usr/bin/env bash\necho "curl $*" >> "$LAB/log"\ncat >> "$LAB/sent"\n[ ! -e "$LAB/offline" ]\n'


def git(folder, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", "-C", str(folder), *who, *args], check=True, capture_output=True, text=True).stdout.strip()


class Lab:
    """Своя «VM»: origin — GitHub, repo — /opt/morning-bot."""

    def __init__(self, root):
        self.root, self.origin, self.repo = root, root / "origin", root / "repo"
        for name, text in (("systemctl", SYSTEMCTL), ("runuser", RUNUSER), ("curl", CURL), ("sleep", "#!/bin/sh\n"), ("venv/bin/pip", PIP)):
            path = root / "bin" / name if "/" not in name else root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            path.chmod(0o755)
        (root / "env").write_text(f'TELEGRAM_TOKEN="{TOKEN}"\nCHAT_ID=42\n# ADMIN_CHAT_ID=1\nOTHER=$(touch {root}/hacked)\n')
        script = SCRIPT.read_text()
        for name, value in {"REPO": self.repo, "VENV": root / "venv", "ENV_FILE": root / "env", "BAD": root / "bad"}.items():
            script, found = re.subn(rf"^{name}=.*$", f"{name}={value}", script, flags=re.M)
            assert found == 1, name
        (root / "update.sh").write_text(script)
        self.origin.mkdir()
        git(self.origin, "init", "-q", "-b", "main")
        self.first = self.push("ok 1", requirements="a==1\n")
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.repo)], check=True)

    def push(self, code, requirements=None):
        (self.origin / "bot.py").write_text(code + "\n")
        if requirements:
            (self.origin / "requirements.txt").write_text(requirements)
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "-q", "-m", code)
        return git(self.origin, "rev-parse", "HEAD")

    def update(self):
        env = {**os.environ, "LAB": str(self.root), "PATH": f"{self.root}/bin:{os.environ['PATH']}"}
        done = subprocess.run(["bash", str(self.root / "update.sh")], env=env, capture_output=True, text=True, timeout=60)
        return done.returncode, done.stdout + done.stderr

    @property
    def head(self):
        return git(self.repo, "rev-parse", "HEAD")

    def read(self, name):
        path = self.root / name
        return path.read_text() if path.exists() else ""


@pytest.fixture
def lab(tmp_path):
    if not shutil.which("bash") or not shutil.which("git"):
        pytest.skip("нет bash или git")
    return Lab(tmp_path)


def test_live_bot_stays_on_the_new_version(lab):
    assert lab.update() == (0, "") and "restart" not in lab.read("log")  # нового нет — бота не трогаем
    new = lab.push("ok 2", requirements="a==2\n")
    code, output = lab.update()
    assert code == 0 and f"{lab.first[:7]} -> {new[:7]}" in output
    assert lab.head == new and lab.read("pip") == "a==2\n" and lab.read("sent") == "" and not (lab.root / "bad").exists()


@pytest.mark.parametrize("broken", ["crash 2", "dead 2", "refuse 2"])
def test_broken_version_is_rolled_back_once_and_reported(lab, broken):
    bad = lab.push(broken, requirements="a==2\n")
    code, output = lab.update()
    assert code == 0 and lab.head == lab.first
    assert lab.read("pip") == "a==2\na==1\n"  # пакеты прошлой версии тоже вернулись
    sent = lab.read("sent")
    assert "Вернул прошлую версию" in sent and bad[:7] in sent and "chat_id=42" in sent
    assert f"/bot{TOKEN}/sendMessage" in sent and TOKEN not in lab.read("log") + output  # не в списке процессов и не в журнале
    assert not (lab.root / "hacked").exists()  # env читаем, а не выполняем

    restarts = lab.read("log").count("systemctl restart")
    assert lab.update()[0] == 0 and lab.head == lab.first and lab.read("sent") == sent  # тот же коммит больше не ставим
    assert lab.read("log").count("systemctl restart") == restarts

    fixed = lab.push("ok 3")
    assert lab.update()[0] == 0 and lab.head == fixed and lab.read("sent") == sent


def test_without_network_the_commit_is_tried_again(lab):
    """Telegram недоступен — упасть могла сеть, а не код: коммит плохим не считаем."""
    (lab.root / "offline").touch()
    bad = lab.push("crash 2")
    assert lab.update()[0] == 0 and lab.head == lab.first and not (lab.root / "bad").exists()
    (lab.root / "offline").unlink()
    assert lab.update()[0] == 0 and lab.head == lab.first and lab.read("bad").strip() == bad


def test_previous_version_that_fails_too_is_reported(lab):
    lab.push("crash 2")
    script = lab.root / "bin/systemctl"
    script.write_text(SYSTEMCTL.replace("'^dead'", "."))  # не поднимается ничего
    assert lab.update()[0] == 0 and lab.head == lab.first
    assert "Прошлая версия тоже не запускается" in lab.read("sent") and "бот работает" not in lab.read("sent")
