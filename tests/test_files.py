"""The user's folders, and writing small files."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from radiokit.files import cache_dir, config_dir, data_dir, replace_file


def test_folders(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for variable in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
        monkeypatch.delenv(variable)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert config_dir() == tmp_path / ".config" / "radiokit"
    assert cache_dir() == tmp_path / ".cache" / "radiokit"
    assert data_dir() == tmp_path / ".local" / "share" / "radiokit"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "elsewhere"))
    assert config_dir() == tmp_path / "elsewhere" / "radiokit"


def test_a_file_is_replaced(tmp_path: Path) -> None:
    file = tmp_path / "new" / "folder" / "a.json"
    before = os.umask(0o022)
    try:
        replace_file(file, "one\n")
        assert stat.S_IMODE(file.stat().st_mode) == 0o644
        file.with_suffix(".tmp").write_text("left from a crash, and readable for everybody")
        replace_file(file, "zwei – äöü\n", private=True)
    finally:
        os.umask(before)
    assert file.read_text("utf-8") == "zwei – äöü\n"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert list(file.parent.iterdir()) == [file]


def test_the_old_file_stays_if_the_new_one_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "a.json"
    replace_file(file, "old")

    def full(*_: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "open", full)
    with pytest.raises(OSError, match="No space"):
        replace_file(file, "new")
    assert file.read_text() == "old"
