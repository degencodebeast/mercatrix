"""L65 git hooks: private-string scan, no binary file, no file over 1 MB. Run in scratch repos."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import REPO_ROOT

# Built from parts, so this file does not match the patterns it plants.
PLANTED = "zz" + "private-" + "marker"
HOME_PATH = "/Us" + "ers/someone/work"


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
    }
    return subprocess.run(["git", *args], cwd=repo, env=env, text=True, capture_output=True, check=check)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    shutil.copytree(REPO_ROOT / "scripts", r / "scripts")
    git(r, "add", "scripts")
    git(r, "commit", "-q", "--no-verify", "-m", "hooks")
    out = subprocess.run(["sh", "scripts/install-hooks.sh"], cwd=r, text=True, capture_output=True, check=True,
                         env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"})
    assert "created" in out.stdout
    with open(r / ".git" / "info" / "private-strings", "a") as fh:
        fh.write(PLANTED + "\n")
    return r


def commit(repo: Path, name: str, content: bytes, msg: str = "add") -> subprocess.CompletedProcess[str]:
    (repo / name).write_bytes(content)
    git(repo, "add", name)
    return git(repo, "commit", "-q", "-m", msg, check=False)


def test_install_defaults_and_keep(repo: Path) -> None:
    text = (repo / ".git" / "info" / "private-strings").read_text()
    assert "/Us" + "ers/" in text and "\\.scr" + "atch" in text
    again = subprocess.run(["sh", "scripts/install-hooks.sh"], cwd=repo, text=True, capture_output=True, check=True)
    assert "kept existing" in again.stdout
    # the committed scripts hold no default pattern
    for p in (REPO_ROOT / "scripts").rglob("*"):
        if p.is_file():
            body = p.read_text()
            assert "/Us" + "ers/" not in body and ".scr" + "atch" not in body


def test_hooks_pass_clean_commit(repo: Path) -> None:
    r = commit(repo, "ok.txt", b"plain text\n")
    assert r.returncode == 0, r.stderr


def test_hooks_reject_private_path(repo: Path) -> None:
    r = commit(repo, "a.md", f"see {HOME_PATH}/notes\n".encode())
    assert r.returncode != 0 and "private string" in r.stderr
    r = commit(repo, "b.md", f"x {PLANTED} y\n".encode())
    assert r.returncode != 0 and "private string" in r.stderr


def test_hooks_reject_private_commit_message(repo: Path) -> None:
    r = commit(repo, "c.txt", b"fine\n", msg=f"note {PLANTED}")
    assert r.returncode != 0 and "commit message" in r.stderr


def test_hooks_reject_binary(repo: Path) -> None:
    r = commit(repo, "img.bin", bytes(range(256)) * 4)
    assert r.returncode != 0 and "binary" in r.stderr


def test_hooks_reject_large_file(repo: Path) -> None:
    r = commit(repo, "big.txt", b"a" * int(1.1 * 1024 * 1024))
    assert r.returncode != 0 and "over 1 MB" in r.stderr


def test_hooks_fail_closed_without_patterns(repo: Path) -> None:
    (repo / ".git" / "info" / "private-strings").unlink()
    r = commit(repo, "ok2.txt", b"plain\n")
    assert r.returncode != 0 and "missing" in r.stderr


def test_hooks_use_common_dir_patterns_in_worktree(repo: Path, tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "t/x", str(wt))
    assert git(wt, "rev-parse", "--git-dir").stdout.strip() != git(wt, "rev-parse", "--git-common-dir").stdout.strip()
    r = commit(wt, "w.md", f"x {PLANTED}\n".encode())
    assert r.returncode != 0 and "private string" in r.stderr
    git(wt, "rm", "-q", "--cached", "w.md")
    r = commit(wt, "w2.md", b"clean\n")
    assert r.returncode == 0, r.stderr


def test_hooks_fail_closed_on_bad_pattern(repo: Path) -> None:
    with open(repo / ".git" / "info" / "private-strings", "a") as fh:
        fh.write("acme(corp\n")
    r = commit(repo, "home.md", f"see {HOME_PATH}/x\n".encode())
    assert r.returncode != 0
    git(repo, "rm", "-q", "--cached", "home.md")
    r = commit(repo, "clean.md", b"clean\n")
    assert r.returncode != 0  # a broken patterns file refuses every commit
    git(repo, "rm", "-q", "--cached", "clean.md")
    r = commit(repo, "c.txt", b"fine\n", msg="clean message")
    assert r.returncode != 0


def test_hooks_match_case_insensitive(repo: Path) -> None:
    r = commit(repo, "upper.md", f"x {PLANTED.upper()} y\n".encode())
    assert r.returncode != 0 and "private string" in r.stderr
    git(repo, "rm", "-q", "--cached", "upper.md")
    r = commit(repo, "c.txt", b"fine\n", msg=f"note {PLANTED.upper()}")
    assert r.returncode != 0 and "commit message" in r.stderr
