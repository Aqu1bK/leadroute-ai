"""The cold type-check helper's contract (scripts/typecheck_cold.py).

The helper is a gate, so it gets a test like one. What matters is not that mypy
runs — CI proves that — but the two properties the rule depends on: the cache
directory is a fresh one every call (never the developer's ``.mypy_cache``), and
mypy's own exit status comes back unchanged. A helper that swallowed a failure
would make ``make typecheck`` pass on broken code.
"""

import importlib.util
import subprocess
from pathlib import Path

import pytest

# tests/ -> api/ -> apps/ -> repository root, where scripts/ lives.
_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPT = _REPO_ROOT / "scripts" / "typecheck_cold.py"


def _load():
    spec = importlib.util.spec_from_file_location("typecheck_cold", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_api_dir_is_the_real_package() -> None:
    module = _load()
    assert (module.API_DIR / "pyproject.toml").is_file()
    assert (module.API_DIR / "app").is_dir()


def test_every_call_gets_its_own_fresh_cache_dir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two calls must never share a cache directory — and never touch .mypy_cache."""
    module = _load()
    seen: list[str] = []

    def fake_run(command, cwd, check):  # noqa: ANN001 — stands in for subprocess.run
        seen.append(next(arg for arg in command if arg.startswith("--cache-dir=")))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    monkeypatch.setattr(module.shutil, "rmtree", lambda *a, **k: None)
    assert module.main(()) == 0
    assert module.main(()) == 0
    first, second = (arg.split("=", 1)[1] for arg in seen)
    assert first != second  # unconditionally cold: a new directory each call
    assert ".mypy_cache" not in first and ".mypy_cache" not in second
    assert "leadroute-mypy-" in first  # and recognisably ours, so it is cleanable


def test_mypy_failure_propagates_as_the_exit_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing check must fail the helper — this is the whole point of it."""
    module = _load()
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda command, cwd, check: subprocess.CompletedProcess(command, 1),
    )
    monkeypatch.setattr(module.shutil, "rmtree", lambda *a, **k: None)
    assert module.main(()) == 1


def test_the_cache_directory_is_removed_after_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The throwaway directory must be thrown away, or every check leaks one."""
    module = _load()
    created: list[str] = []
    removed: list[str] = []
    real_mkdtemp = module.tempfile.mkdtemp

    def tracking_mkdtemp(*args: str, **kwargs: str) -> str:
        path = real_mkdtemp(*args, **kwargs)
        created.append(path)
        return path

    monkeypatch.setattr(module.tempfile, "mkdtemp", tracking_mkdtemp)
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda command, cwd, check: subprocess.CompletedProcess(command, 0),
    )

    def rmdir(path: str, **kwargs: bool) -> None:
        removed.append(path)
        Path(path).rmdir()

    monkeypatch.setattr(module.shutil, "rmtree", rmdir)
    assert module.main(()) == 0
    assert removed == created  # exactly the directory this call created, nothing else
    assert created and not Path(created[0]).exists()


def test_extra_arguments_reach_mypy(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load()
    captured: list[list[str]] = []

    def fake_run(command, cwd, check):  # noqa: ANN001
        captured.append(list(command))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    monkeypatch.setattr(module.shutil, "rmtree", lambda *a, **k: None)
    module.main(("--verbose",))
    assert "--verbose" in captured[0]
    assert captured[0][:5] == [
        "uv",
        "run",
        "--locked",
        "mypy",
        "app",
    ]
    assert captured[0][5].startswith("--cache-dir=")


def test_runs_in_the_api_directory_through_the_locked_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--locked` and the API's cwd are what make this the check CI runs, not a
    drifting cousin of it."""
    module = _load()
    captured: list[tuple[list[str], object]] = []

    def fake_run(command, cwd, check):  # noqa: ANN001
        captured.append((list(command), cwd))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    monkeypatch.setattr(module.shutil, "rmtree", lambda *a, **k: None)
    module.main(())
    command, cwd = captured[0]
    assert "--locked" in command
    assert cwd == module.API_DIR
