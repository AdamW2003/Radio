"""Run ``radio`` as if no dongle were plugged in, for the browser tests. They must never use one."""

from __future__ import annotations

import sys

# Importing it now fails as it does where the driver isn't installed.
sys.modules["rtlsdr"] = None  # type: ignore[assignment]

from radiokit.cli.main import app  # noqa: E402

if __name__ == "__main__":
    app()
