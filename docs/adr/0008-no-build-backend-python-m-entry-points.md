# 0008 No build backend; `python -m` entry points

Status: accepted

## Decision

The project has no build backend: `pyproject.toml` has no `[build-system]`, and the `mercatrix` package is never installed. Tests, the Docker image and the CLI wrapper share one import root, `src/`: pytest sets `pythonpath = ["src"]`, and the image sets `PYTHONPATH=/app/src`.

The image installs only the locked dependencies (`uv sync --frozen --no-dev --no-install-project`, so `uv.lock` pins every package by hash).

Entry points are modules:

- `python -m mercatrix.agent` runs the agent (ticket 1b).
- `python -m mercatrix.kit` runs the kit CLI (ticket 6). A committed `./kit` wrapper (`exec python -m mercatrix.kit "$@"`) sits on PATH in the image, so the README's `kit init` and `kit start` lines run as written.

Tests prove each entry point runs from the import root alone: `test_agent_module_runs` and `test_kit_module_runs` start `python -m <module> --help` in a subprocess with only `PYTHONPATH` set.

## Why

One import root means the tests import the same files the image runs, with no install step that can go stale (an editable install, a wheel built from an old tree). A build backend would add a packaging step and console-script metadata that nothing here needs: the kit is never published to a package index.

## Cost

No console scripts: the `./kit` wrapper takes that role. A tool that expects an installed distribution (for example `importlib.metadata.version("mercatrix")`) finds none.
