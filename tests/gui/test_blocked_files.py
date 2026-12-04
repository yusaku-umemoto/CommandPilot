"""Windows：「ネットから来た」印の付いた部品で画面を開けないとき、日本語で直し方を出す（2026-12-04 の Windows の報告）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from commandpilot.gui import blocked_files, launch

MARK = "[ZoneTransfer]\nZoneId=3\nHostUrl=https://example.com/a.zip\n"


@pytest.mark.parametrize("text, expected", [
    (MARK, True), ("[ZoneTransfer]\r\nZoneId = 4\r\n", True), ("[ZoneTransfer]\nZoneId=1\n", False), ("", False), ("ZoneId=33", False)])
def test_only_the_internet_and_restricted_zones_count(text: str, expected: bool):
    assert blocked_files.is_blocked(text) is expected


@pytest.fixture
def packed(tmp_path: Path, monkeypatch):
    """配布物の Windows 版のまね。部品は2つの DLL。"""
    (tmp_path / "pythonnet" / "runtime").mkdir(parents=True)
    (tmp_path / "pythonnet" / "runtime" / "Python.Runtime.dll").write_bytes(b"x")
    (tmp_path / "other.dll").write_bytes(b"x")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    return tmp_path


def test_one_marked_dll_shows_how_to_extract_again(packed):
    shown: list[str] = []
    assert blocked_files.explain(shown.append, lambda p: MARK if p.name == "Python.Runtime.dll" else "") is True
    assert len(shown) == 1 and "「許可する」にチェック" in shown[0] and "settings と data" in shown[0] and "隣に戻します" in shown[0]


def test_nothing_is_shown_without_marks_or_outside_the_windows_distribution(packed, monkeypatch):
    shown: list[str] = []
    assert blocked_files.explain(shown.append, lambda p: "") is False
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert blocked_files.explain(shown.append, lambda p: MARK) is False
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert blocked_files.explain(shown.append, lambda p: MARK) is False
    assert shown == []


def test_a_missing_mark_reads_as_empty(tmp_path: Path):
    path = tmp_path / "a.dll"
    path.write_bytes(b"x")
    assert blocked_files._read_stream(path) == ""


def _main_with_a_broken_window(monkeypatch, explained: bool) -> int:
    def broken(*args, **kwargs):
        raise RuntimeError("Failed to resolve Python.Runtime.Loader.Initialize")

    monkeypatch.setattr(launch, "_cleanup_stale", lambda: None)
    monkeypatch.setattr(launch, "prepare", lambda: object())
    monkeypatch.setattr(launch, "run", broken)
    monkeypatch.setattr(launch.blocked_files, "explain", lambda: explained)
    return launch.main([])


def test_main_ends_with_1_after_the_explanation_and_other_errors_stay_as_before(monkeypatch):
    assert _main_with_a_broken_window(monkeypatch, True) == 1
    with pytest.raises(RuntimeError, match="Python.Runtime"):
        _main_with_a_broken_window(monkeypatch, False)
