"""Every example script runs (file-based ones as-is, live ones with --simulate)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO_ROOT

EXAMPLES = REPO_ROOT / "examples"

CASES = {
    "record_fm.py": ["--simulate", "--duration", "300ms"],
    "demod_to_wav.py": [],
    "waterfall_from_file.py": [],
    "scan_fm_band.py": ["--simulate"],
    "run_decoder.py": [],
    "custom_decoder_plugin.py": [],
    "async_stream.py": ["--simulate"],
}


def test_every_example_is_covered() -> None:
    assert {p.name for p in EXAMPLES.glob("*.py")} == set(CASES)


@pytest.mark.slow
@pytest.mark.parametrize("script", sorted(CASES))
def test_example_runs(script: str, tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(EXAMPLES / script), *CASES[script]],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        env={"MPLBACKEND": "Agg", "PATH": "/usr/bin:/bin"},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    if script == "run_decoder.py":
        assert proc.stdout.count("b38f0a") == 3
    if script == "scan_fm_band.py":
        assert "100.1" in proc.stdout
    if script == "custom_decoder_plugin.py":
        assert proc.stdout.count("burst of") == 3
