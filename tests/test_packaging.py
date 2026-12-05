"""R84 (local part) and R125: one Dockerfile, uv.lock pins every package, src/ is the one import root."""

from __future__ import annotations

import re
import tomllib

from conftest import REPO_ROOT

DOCKERFILE = REPO_ROOT / "Dockerfile"


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def test_uv_lock_pins_every_package() -> None:
    lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text())
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())
    pkgs = {_norm(p["name"]): p for p in lock["package"]}
    wanted = pyproject["project"]["dependencies"] + pyproject["dependency-groups"]["dev"]
    for spec in wanted:
        name = _norm(re.split(r"[<>=!~\[; ]", spec, maxsplit=1)[0])
        assert name in pkgs, name
    for name, p in pkgs.items():
        if name == "mercatrix":
            continue
        assert p.get("version"), name
        files = p.get("wheels", []) + ([p["sdist"]] if "sdist" in p else [])
        assert files and all(f.get("hash", "").startswith("sha256:") for f in files), name


def test_no_build_backend() -> None:
    """ADR 0008: no [build-system]; the package is imported from src/, never installed."""
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())
    assert "build-system" not in pyproject
    assert pyproject["tool"]["pytest"]["ini_options"]["pythonpath"] == ["src"]


def test_dockerfile_shape() -> None:
    text = DOCKERFILE.read_text()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    froms = [ln for ln in lines if ln.startswith("FROM ")]
    assert len(froms) == 1
    assert re.fullmatch(r"FROM python:3\.13-slim@sha256:[0-9a-f]{64}", froms[0])
    assert "ENV PYTHONPATH=/app/src" in lines
    assert any(ln.startswith("RUN uv sync --frozen --no-dev --no-install-project") for ln in lines)
    assert 'CMD ["python", "-m", "mercatrix.agent"]' in lines
    user = [ln for ln in lines if ln.startswith("USER ")]
    assert user and user[-1] not in ("USER root", "USER 0")
    # only named paths go in: never the whole build context (no .env, no .git, no logs)
    copies = [ln for ln in lines if ln.startswith("COPY ") and "--from=" not in ln]
    assert all(" . " not in ln and not ln.startswith("COPY . ") for ln in copies)
    ignore = (REPO_ROOT / ".dockerignore").read_text().split()
    for pattern in (".env*", ".git", ".venv", "logs"):
        assert pattern in ignore
