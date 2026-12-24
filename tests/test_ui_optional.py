"""The command line must work without the packages of the ``ui`` extra."""

from __future__ import annotations

import subprocess
import sys

BLOCK = """
import sys
for name in ("fastapi", "starlette", "uvicorn", "websockets"):
    sys.modules[name] = None  # makes `import name` raise ModuleNotFoundError
from radiokit.cli.main import app
app({args!r})
"""


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", BLOCK.format(args=list(args))],
        capture_output=True, text=True, timeout=60,
    )  # fmt: skip


def test_cli_works_without_the_ui_packages() -> None:
    result = run("presets")
    assert result.returncode == 0, result.stderr


def test_ui_command_says_what_to_install() -> None:
    result = run("ui", "--no-open")
    assert result.returncode == 1
    assert "radiokit[ui]" in result.stderr
