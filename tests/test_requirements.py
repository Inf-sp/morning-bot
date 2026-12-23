"""requirements.txt закрепляет и зависимости зависимостей: сервер ставит ровно то, что проверено."""
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parent.parent


def test_every_dependency_is_pinned():
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    listed = [Requirement(line) for line in lines if line.strip() and not line.startswith("#")]
    pinned = {canonicalize_name(item.name): str(item.specifier) for item in listed}
    assert all(version.startswith("==") for version in pinned.values())
    queue, seen = list(listed), set()
    while queue:
        item = queue.pop()
        name = canonicalize_name(item.name)
        if (name, frozenset(item.extras)) in seen:
            continue
        seen.add((name, frozenset(item.extras)))
        assert name in pinned, f"{name} не закреплён"
        for text in metadata.requires(item.name) or []:
            need = Requirement(text)
            if need.marker is None or any(need.marker.evaluate({"extra": extra}) for extra in {"", *item.extras}):
                assert need.specifier.contains(pinned.get(canonicalize_name(need.name), "==0")[2:], prereleases=True), text
                queue.append(need)
