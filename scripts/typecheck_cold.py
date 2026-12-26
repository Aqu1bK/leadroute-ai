"""Type-check the API with mypy against a cache that cannot be stale (2026-12-26).

The rule this encodes: a local type check is only trustworthy when it is COLD. On
2026-12-25 (run #31) CI's cache-less Type-check failed on code that the warm local
``.mypy_cache`` had just passed. What is PROVEN is that outcome — warm said Success,
cold said 2 errors, same commit. HOW that cache went stale is NOT established: an
attempt to reproduce it by backdating a file's mtime failed (cold and warm then
agreed), so "OneDrive rewrote the mtimes" is a hypothesis, not a finding. The rule
does not depend on the mechanism — a fresh cache simply has no past to be wrong
about.

Why a fresh directory rather than deleting ``.mypy_cache``: deleting makes the next
ordinary ``mypy`` run cold too, which only moves the cost around, and a half-deleted
tree is its own failure mode. A private throwaway directory leaves the developer's
cache alone and is unconditionally cold on every run.

This is the one implementation behind the Makefile's ``typecheck`` target and the
documented pre-push command — a rule that lives only in someone's memory is the same
weakness as a manual re-bind somebody has to remember.

Usage (from anywhere; the script locates the package itself):

    uv run --locked python scripts/typecheck_cold.py
    make typecheck

Exits with mypy's own status, so it drops into CI and pre-push hooks unchanged.
Extra arguments are passed through to mypy.
"""

import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1] / "apps" / "api"


def main(argv: Sequence[str] = ()) -> int:
    """Run mypy on ``app`` with a private, freshly created cache directory.

    Returns mypy's exit status. Cleaning the throwaway directory happens after the
    status is captured, so a cleanup problem can never mask the check's result.
    """
    cache_dir = tempfile.mkdtemp(prefix="leadroute-mypy-")
    try:
        completed = subprocess.run(
            ["uv", "run", "--locked", "mypy", "app", f"--cache-dir={cache_dir}", *argv],
            cwd=API_DIR,
            check=False,
        )
    finally:
        shutil.rmtree(cache_dir, ignore_errors=True)
    return completed.returncode


if __name__ == "__main__":
    sys.exit(main())
