"""フォルダを開く部品（gui/folders.py。REQ-58）：近い今あるフォルダを探す・作らずに開く・今の open_folder は今までどおり作ってから開く。
OS と subprocess は偽物に差し替える（本物のファイル管理アプリは開かない）。場所は一時フォルダ。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from commandpilot.gui import folders


class Recorder:
    """subprocess.run の偽物。渡されたコマンドを残す。"""

    def __init__(self, error: BaseException | None = None) -> None:
        self.commands: list[list[str]] = []
        self.error = error

    def __call__(self, command, **kwargs):
        self.commands.append(list(command))
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(command, 0)


# ---- 近い今あるフォルダ探し ----
def test_an_existing_folder_is_returned_as_it_is(tmp_path: Path):
    assert folders.nearest_existing_folder(tmp_path) == tmp_path


def test_a_missing_place_gives_the_nearest_existing_parent_and_creates_nothing(tmp_path: Path):
    missing = tmp_path / "a" / "b" / "c"
    assert folders.nearest_existing_folder(missing) == tmp_path
    assert not (tmp_path / "a").exists()
    (tmp_path / "a").mkdir()
    assert folders.nearest_existing_folder(missing) == tmp_path / "a"
    assert not (tmp_path / "a" / "b").exists()


def test_a_file_with_the_same_name_gives_its_parent_folder(tmp_path: Path):
    (tmp_path / "logs").write_text("これはファイル", encoding="utf-8")
    assert folders.nearest_existing_folder(tmp_path / "logs") == tmp_path
    assert folders.nearest_existing_folder(tmp_path / "logs" / "deeper") == tmp_path


# ---- 作らずに開く ----
def test_open_existing_folder_runs_open_on_mac_and_never_creates_the_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    recorder = Recorder()
    monkeypatch.setattr(folders.sys, "platform", "darwin")
    monkeypatch.setattr(folders.subprocess, "run", recorder)
    folders.open_existing_folder(tmp_path)
    assert recorder.commands == [["open", str(tmp_path)]]


def test_open_existing_folder_runs_xdg_open_on_other_systems(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    recorder = Recorder()
    monkeypatch.setattr(folders.sys, "platform", "linux")
    monkeypatch.setattr(folders.subprocess, "run", recorder)
    folders.open_existing_folder(tmp_path)
    assert recorder.commands == [["xdg-open", str(tmp_path)]]


def test_open_existing_folder_uses_startfile_on_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    started: list[Path] = []
    monkeypatch.setattr(folders.sys, "platform", "win32")
    monkeypatch.setattr(folders.os, "startfile", started.append, raising=False)
    folders.open_existing_folder(tmp_path)
    assert started == [tmp_path]


def test_open_existing_folder_raises_oserror_for_a_missing_folder_and_creates_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    recorder = Recorder()
    monkeypatch.setattr(folders.sys, "platform", "darwin")
    monkeypatch.setattr(folders.subprocess, "run", recorder)
    missing = tmp_path / "not-yet"
    with pytest.raises(OSError):
        folders.open_existing_folder(missing)
    assert recorder.commands == [] and not missing.exists()


def test_open_existing_folder_turns_a_failed_launch_into_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(folders.sys, "platform", "darwin")
    monkeypatch.setattr(folders.subprocess, "run", Recorder(FileNotFoundError("open")))
    with pytest.raises(OSError):
        folders.open_existing_folder(tmp_path)


# ---- 今の open_folder は変わらない ----
def test_open_folder_still_creates_the_folder_before_opening_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    recorder = Recorder()
    monkeypatch.setattr(folders.sys, "platform", "darwin")
    monkeypatch.setattr(folders.subprocess, "run", recorder)
    target = tmp_path / "new" / "logs"
    folders.open_folder(target)
    assert target.is_dir()
    assert recorder.commands == [["open", str(target)]]


def test_open_folder_turns_a_failed_launch_into_oserror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(folders.sys, "platform", "linux")
    monkeypatch.setattr(folders.subprocess, "run", Recorder(subprocess.CalledProcessError(1, "xdg-open")))
    with pytest.raises(OSError):
        folders.open_folder(tmp_path / "x")


# ---- ファイルを開く（REQ-85「ログを表示」）----
def _log_file(tmp_path: Path) -> Path:
    target = tmp_path / "a.log"
    target.write_text("x", encoding="utf-8")
    return target


def test_open_file_runs_open_on_mac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    target = _log_file(tmp_path)
    recorder = Recorder()
    monkeypatch.setattr(folders.sys, "platform", "darwin")
    monkeypatch.setattr(folders.subprocess, "run", recorder)
    folders.open_file(target)
    assert recorder.commands == [["open", str(target)]]


def test_open_file_runs_xdg_open_on_other_systems(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    target = _log_file(tmp_path)
    recorder = Recorder()
    monkeypatch.setattr(folders.sys, "platform", "linux")
    monkeypatch.setattr(folders.subprocess, "run", recorder)
    folders.open_file(target)
    assert recorder.commands == [["xdg-open", str(target)]]


def test_open_file_uses_startfile_on_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    target = _log_file(tmp_path)
    started: list[Path] = []
    monkeypatch.setattr(folders.sys, "platform", "win32")
    monkeypatch.setattr(folders.os, "startfile", started.append, raising=False)
    folders.open_file(target)
    assert started == [target]


def test_open_file_raises_oserror_for_a_missing_file_and_creates_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    recorder = Recorder()
    monkeypatch.setattr(folders.sys, "platform", "darwin")
    monkeypatch.setattr(folders.subprocess, "run", recorder)
    missing = tmp_path / "not-yet.log"
    with pytest.raises(OSError):
        folders.open_file(missing)
    assert recorder.commands == [] and not missing.exists()
    with pytest.raises(OSError):  # フォルダはファイルではない
        folders.open_file(tmp_path)
    assert recorder.commands == []


def test_open_file_turns_a_failed_launch_into_oserror_that_says_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    target = _log_file(tmp_path)
    monkeypatch.setattr(folders.sys, "platform", "darwin")
    monkeypatch.setattr(folders.subprocess, "run", Recorder(FileNotFoundError("open")))
    with pytest.raises(OSError, match="ファイル"):
        folders.open_file(target)
